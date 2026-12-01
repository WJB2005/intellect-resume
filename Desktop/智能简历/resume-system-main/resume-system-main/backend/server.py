"""
============================================================
文件名：server.py
功能：Flask 后端服务 —— 整个系统的"中转站"
作用：
  1. 提供 Web 服务器，让浏览器能访问前端页面
  2. 接收前端发来的请求（生成/优化/评分/面试等）
  3. 调用 agent.py 中的 AI Agent 进行智能处理
  4. 将处理结果返回给前端；AI 不可用时如实告知前端"当前为规则模式"

启动方式：python server.py
访问地址：http://127.0.0.1:5001

环境变量：
  PORT / HOST           监听端口与地址（默认 127.0.0.1:5001）
  JWT_SECRET_KEY        令牌签名密钥；不设置时自动生成并保存到 backend/.jwt_secret
  ALLOWED_ORIGINS       允许跨域的来源，逗号分隔；默认只允许本机
  REQUIRE_LOGIN_FOR_AI  为 1 时，所有消耗大模型额度的接口必须登录
  LOG_LEVEL             日志级别，默认 INFO

依赖说明：
  - Flask：轻量级 Web 框架
  - flask_cors：处理跨域请求（只放行白名单来源）
============================================================
"""

import functools
import logging
import os
import re
import secrets
import sys
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

# 把当前目录加入 Python 搜索路径，确保能 import agent 模块
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from flask import Flask, request, jsonify, send_from_directory, g
from flask_cors import CORS
from werkzeug.exceptions import HTTPException
import jwt

from agent import ResumeAgent, InterviewAgent
from db import (
    create_user, authenticate_user, create_token, validate_token, revoke_token,
    get_user_by_id, update_user_profile, update_user_password,
    delete_user, get_user_resumes, get_user_resume, save_resume, update_resume, delete_resume
)
import file_parser
import job_research
import project_analyzer
import skills as skill_utils


# ============================================================
# 第1步：基础配置
# ============================================================

def _resolve_secret_key():
    """
    取令牌签名密钥：
      1. 优先用环境变量 JWT_SECRET_KEY（部署时使用）
      2. 其次读取 backend/.jwt_secret（首次运行自动生成，已加入 .gitignore）
      3. 都无法落盘时退化为进程内随机值（重启后需重新登录，但不影响安全）
    """
    env_key = os.getenv('JWT_SECRET_KEY', '').strip()
    if env_key:
        return env_key

    key_path = os.path.join(BASE_DIR, '.jwt_secret')
    try:
        if os.path.exists(key_path):
            with open(key_path, 'r', encoding='utf-8') as f:
                saved = f.read().strip()
            if saved:
                return saved
        generated = secrets.token_hex(32)
        with open(key_path, 'w', encoding='utf-8') as f:
            f.write(generated)
        return generated
    except OSError:
        return secrets.token_hex(32)


SECRET_KEY = _resolve_secret_key()
TOKEN_TTL_DAYS = 7
FRONTEND_FOLDER = os.path.join(BASE_DIR, '..', 'frontend')

logging.basicConfig(
    level=getattr(logging, os.getenv('LOG_LEVEL', 'INFO').upper(), logging.INFO),
    format='%(asctime)s %(levelname)-5s %(message)s',
)
logger = logging.getLogger('resume')

# ============================================================
# 第2步：创建 Flask 应用
# ============================================================
app = Flask(__name__)
# Flask 的兜底上限取上传上限；普通 JSON 请求另有更严格的检查（见 before_request）
MAX_JSON_BODY = 2 * 1024 * 1024
MAX_UPLOAD_BODY = 10 * 1024 * 1024
app.config['MAX_CONTENT_LENGTH'] = MAX_UPLOAD_BODY

# 只放行白名单来源（本项目前后端同源，其实无需跨域；保留配置便于分离部署）
_PORT = os.getenv('PORT', '5001')
_DEFAULT_ORIGINS = ','.join([
    f'http://127.0.0.1:{_PORT}', f'http://localhost:{_PORT}',
    'http://127.0.0.1:5001', 'http://localhost:5001',
    'http://127.0.0.1:5000', 'http://localhost:5000',
])
ALLOWED_ORIGINS = [o.strip() for o in os.getenv('ALLOWED_ORIGINS', _DEFAULT_ORIGINS).split(',') if o.strip()]
CORS(app, resources={r'/api/*': {'origins': ALLOWED_ORIGINS}})

REQUIRE_LOGIN_FOR_AI = os.getenv('REQUIRE_LOGIN_FOR_AI', '0').strip().lower() in ('1', 'true', 'yes')

# 消耗大模型额度的接口前缀
AI_PATHS = (
    '/api/optimize', '/api/generate', '/api/score',
    '/api/interview', '/api/match-jd', '/api/interview-questions',
    '/api/competitiveness', '/api/test-ai',
    '/api/job-research', '/api/project/analyze', '/api/experience/polish',
)

# ============================================================
# 第3步：创建 AI Agent 实例
# ============================================================
agent = ResumeAgent()
interview_agent = InterviewAgent(resume_agent=agent)


# ============================================================
# 第4步：公共工具（请求日志、限流、输入裁剪、统一响应）
# ============================================================

@app.before_request
def _start_timer():
    g.rid = request.headers.get('X-Request-Id') or uuid.uuid4().hex[:8]
    g.started_at = time.time()

    # 请求体过大时提前拒绝，避免进入路由后再抛 413 被当成 500
    limit = MAX_UPLOAD_BODY if request.path == '/api/project/analyze' else MAX_JSON_BODY
    if request.content_length and request.content_length > limit:
        return jsonify({
            'success': False,
            'error': f'提交内容过大（普通请求上限 {MAX_JSON_BODY // 1024 // 1024}MB，'
                     f'项目文件上限 {MAX_UPLOAD_BODY // 1024 // 1024}MB）'
        }), 413

    # 可选：强制 AI 接口必须登录（REQUIRE_LOGIN_FOR_AI=1）
    if REQUIRE_LOGIN_FOR_AI and request.path.startswith(AI_PATHS):
        auth_header = request.headers.get('Authorization', '')
        token = auth_header[7:].strip() if auth_header.startswith('Bearer ') else ''
        try:
            decoded = jwt.decode(token, SECRET_KEY, algorithms=['HS256']) if token else {}
        except jwt.InvalidTokenError:
            decoded = {}
        user_id = decoded.get('user_id')
        if not user_id or validate_token(token) != user_id:
            return jsonify({'success': False, 'error': '该功能需要登录后使用'}), 401


@app.after_request
def _access_log(response):
    cost = int((time.time() - getattr(g, 'started_at', time.time())) * 1000)
    logger.info('%s %s -> %s (%dms) rid=%s',
                request.method, request.path, response.status_code, cost,
                getattr(g, 'rid', '-'))
    # 基础安全响应头
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Referrer-Policy', 'no-referrer')
    return response


@app.errorhandler(413)
def _too_large(_e):
    return jsonify({'success': False, 'error': '提交内容过大（上限 2MB），请检查是否上传了大图片'}), 413


@app.errorhandler(Exception)
def _unhandled(e):
    # 保留 404/405 等 HTTP 语义，不要一律变成 500
    if isinstance(e, HTTPException):
        return e
    logger.exception('未处理异常 rid=%s', getattr(g, 'rid', '-'))
    message = str(e)[:200] if os.getenv('FLASK_DEBUG') else '服务器内部错误，请查看后端日志'
    return jsonify({'success': False, 'error': message}), 500


# --- 轻量内存限流：同一个 IP 对同一接口在时间窗内的调用次数 ---
_RATE_BUCKETS = defaultdict(deque)


def rate_limit(limit=20, per_seconds=60):
    """滑动窗口限流，避免匿名请求把大模型额度刷光"""
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            ip = (request.headers.get('X-Forwarded-For', '').split(',')[0].strip()
                  or request.remote_addr or 'unknown')
            key = f'{func.__name__}:{ip}'
            now = time.time()
            bucket = _RATE_BUCKETS[key]
            while bucket and now - bucket[0] > per_seconds:
                bucket.popleft()
            if len(bucket) >= limit:
                logger.warning('触发限流 %s', key)
                return jsonify({'success': False, 'error': '请求过于频繁，请稍后再试'}), 429
            bucket.append(now)
            if len(_RATE_BUCKETS) > 5000:      # 防止极端情况下内存无限增长
                _RATE_BUCKETS.clear()
            return func(*args, **kwargs)
        return wrapper
    return decorator


# 各字段长度上限：既防止把超长文本塞进 prompt，也避免入库垃圾数据
FIELD_LIMITS = {
    'name': 40, 'targetJob': 60, 'phone': 20, 'email': 120, 'city': 30,
    'school': 80, 'degree': 20, 'major': 60, 'gradYear': 20, 'gpa': 20,
    'selfEval': 600, 'certificates': 300, 'skills': 2000,
}


def sanitize_resume(data):
    """
    裁剪简历数据：
      - 丢弃证件照（base64 动辄几 MB，绝不能进 prompt）
      - 超长字符串截断
      - 经历/项目最多各 10 条
    """
    if not isinstance(data, dict):
        return {}

    out = {}
    for key, value in data.items():
        if key == 'photo':
            continue
        if isinstance(value, str):
            out[key] = value[:FIELD_LIMITS.get(key, 2000)]
        else:
            out[key] = value

    for key in ('experiences', 'projects'):
        # 只有原始数据里带了这个字段才处理，避免把空请求"补"成非空对象，
        # 导致接口层无法判断"用户其实什么都没提交"
        if key not in out:
            continue
        items = out.get(key)
        cleaned = []
        if isinstance(items, list):
            for item in items[:10]:
                if isinstance(item, dict):
                    cleaned.append({k: (v[:600] if isinstance(v, str) else v) for k, v in item.items()})
        out[key] = cleaned

    return out


def sanitize_history(history, max_rounds=20, max_len=2000):
    """裁剪面试对话历史，避免请求体随轮次无限增长"""
    cleaned = []
    for item in (history or [])[-max_rounds:]:
        if not isinstance(item, dict):
            continue
        role = item.get('role')
        if role not in ('user', 'assistant'):
            continue
        cleaned.append({'role': role, 'content': str(item.get('content', ''))[:max_len]})
    return cleaned


def ai_reply(result, fallback_mode='rules'):
    """统一 AI 接口返回，前端据此提示"AI 模式 / 本地规则模式" """
    mode = getattr(agent, 'last_mode', None) or fallback_mode
    body = {'success': True, 'data': result, 'mode': mode}
    if mode != 'llm' and getattr(agent, 'last_error', None):
        body['notice'] = '本次未使用大模型，已回退到本地规则模式'
    return jsonify(body)


def _json_body():
    return request.get_json(silent=True) or {}


# ============================================================
# 第5步：页面路由
# ============================================================
def _send_home():
    home_path = os.path.join(FRONTEND_FOLDER, 'home.html')
    if os.path.exists(home_path):
        with open(home_path, 'r', encoding='utf-8') as f:
            return f.read()
    return send_from_directory(FRONTEND_FOLDER, 'home.html')


@app.route('/')
def home():
    """返回首页（着陆页）"""
    return _send_home()


@app.route('/home.html')
def home_page():
    """返回首页文件"""
    return _send_home()


@app.route('/index.html')
def workspace():
    """返回简历工作台页面"""
    return send_from_directory(FRONTEND_FOLDER, 'index.html')


@app.route('/api/health')
def health():
    """健康检查：部署平台探活 / 本地自检"""
    return jsonify({
        'success': True,
        'llm': bool(getattr(agent, 'use_llm', False) and getattr(agent, 'client', None)),
        'llm_ready': agent._llm_available(),
        'model': os.getenv('LLM_MODEL_NAME', ''),
    })


# ============================================================
# 第6步：AI 相关接口
# ============================================================

# --- 路由：AI 优化简历 ---
@app.route('/api/optimize', methods=['POST'])
@rate_limit(limit=12, per_seconds=60)
def optimize_resume():
    """
    接口：/api/optimize
    功能：接收用户填写的简历数据，调用 AI 优化措辞和内容
    返回：{"success": true, "data": {...}, "mode": "llm" | "rules"}
    """
    try:
        resume_data = sanitize_resume(_json_body())
        if not resume_data:
            return jsonify({'success': False, 'error': '请提供简历数据'}), 400

        logger.info('收到优化请求，求职意向：%s', resume_data.get('targetJob', '未填写'))
        result = agent.optimize_resume(resume_data)
        return ai_reply(result)
    except Exception as e:
        logger.exception('优化失败')
        return jsonify({'success': False, 'error': f'优化失败：{str(e)[:200]}'}), 500


# --- 路由：AI 生成简历 ---
@app.route('/api/generate', methods=['POST'])
@rate_limit(limit=8, per_seconds=60)
def generate_resume():
    """
    接口：/api/generate
    功能：根据用户的基本信息（求职意向等），AI 生成一份完整简历
    """
    try:
        resume_data = sanitize_resume(_json_body())
        if not resume_data:
            return jsonify({'success': False, 'error': '请提供基本信息'}), 400

        logger.info('收到生成请求，求职意向：%s', resume_data.get('targetJob', '未填写'))
        result = agent.generate_resume(resume_data)
        return ai_reply(result)
    except Exception as e:
        logger.exception('生成失败')
        return jsonify({'success': False, 'error': f'生成失败：{str(e)[:200]}'}), 500


# --- 路由：AI 简历评分 ---
@app.route('/api/score', methods=['POST'])
@rate_limit(limit=15, per_seconds=60)
def score_resume():
    """
    接口：/api/score
    功能：AI 对简历进行多维度评分，并给出改进建议
    """
    try:
        resume_data = sanitize_resume(_json_body())
        if not resume_data:
            return jsonify({'success': False, 'error': '请提供简历数据'}), 400

        result = agent.score_resume(resume_data)
        return ai_reply(result)
    except Exception as e:
        logger.exception('评分失败')
        return jsonify({'success': False, 'error': f'评分失败：{str(e)[:200]}'}), 500


# --- 路由：开始面试 ---
@app.route('/api/interview/start', methods=['POST'])
@rate_limit(limit=12, per_seconds=60)
def start_interview():
    """
    接口：/api/interview/start
    功能：根据简历数据开始模拟面试，返回面试官的第一句话
    """
    try:
        resume_data = sanitize_resume(_json_body())
        if not resume_data:
            return jsonify({'success': False, 'error': '请提供简历数据'}), 400

        logger.info('开始模拟面试，候选人：%s', resume_data.get('name', '未知'))
        result = interview_agent.start_interview(resume_data)
        return ai_reply(result)
    except Exception as e:
        logger.exception('面试开始失败')
        return jsonify({'success': False, 'error': f'面试开始失败：{str(e)[:200]}'}), 500


# --- 路由：面试对话 ---
@app.route('/api/interview/chat', methods=['POST'])
@rate_limit(limit=40, per_seconds=60)
def interview_chat():
    """
    接口：/api/interview/chat
    功能：进行一轮面试对话
    """
    try:
        payload = _json_body()
        user_msg = str(payload.get('message', '')).strip()[:2000]
        if not user_msg:
            return jsonify({'success': False, 'error': '请提供对话内容'}), 400

        history = sanitize_history(payload.get('history'))
        resume_data = sanitize_resume(payload.get('resume') or {})
        result = interview_agent.chat(user_msg, history, resume_data)
        return ai_reply(result)
    except Exception as e:
        logger.exception('面试对话失败')
        return jsonify({'success': False, 'error': f'面试对话失败：{str(e)[:200]}'}), 500


# --- 路由：面试评价 ---
@app.route('/api/interview/evaluate', methods=['POST'])
@rate_limit(limit=6, per_seconds=60)
def evaluate_interview():
    """
    接口：/api/interview/evaluate
    功能：对整个面试过程进行专业评价
    """
    try:
        payload = _json_body()
        history = sanitize_history(payload.get('history'), max_rounds=40)
        if not history:
            return jsonify({'success': False, 'error': '请提供面试对话历史'}), 400

        resume_data = sanitize_resume(payload.get('resume') or {})
        result = interview_agent.evaluate(history, resume_data)
        return ai_reply(result)
    except Exception as e:
        logger.exception('面试评价失败')
        return jsonify({'success': False, 'error': f'面试评价失败：{str(e)[:200]}'}), 500


# --- 路由：JD 匹配分析 ---
@app.route('/api/match-jd', methods=['POST'])
@rate_limit(limit=12, per_seconds=60)
def match_jd():
    """
    接口：/api/match-jd
    功能：对比简历和岗位 JD，返回匹配度分析
    """
    try:
        payload = _json_body()
        jd_text = str(payload.get('jd', '')).strip()[:20000]
        if not jd_text:
            return jsonify({'success': False, 'error': '请提供岗位JD文本'}), 400

        result = agent.match_jd(sanitize_resume(payload.get('resume') or {}), jd_text)
        return ai_reply(result)
    except Exception as e:
        logger.exception('JD匹配失败')
        return jsonify({'success': False, 'error': f'JD匹配失败：{str(e)[:200]}'}), 500


# --- 路由：面试问题生成 ---
@app.route('/api/interview-questions', methods=['POST'])
@rate_limit(limit=10, per_seconds=60)
def interview_questions():
    """
    接口：/api/interview-questions
    功能：根据简历（+可选 JD）生成 10 道高频面试题
    """
    try:
        payload = _json_body()
        resume_data = sanitize_resume(payload.get('resume') or {})
        jd_text = str(payload.get('jd', '')).strip()[:20000]
        result = agent.generate_interview_questions(resume_data, jd_text)
        return ai_reply(result)
    except Exception as e:
        logger.exception('面试题生成失败')
        return jsonify({'success': False, 'error': f'面试题生成失败：{str(e)[:200]}'}), 500


# --- 路由：简历竞争力分析 ---
@app.route('/api/competitiveness', methods=['POST'])
@rate_limit(limit=10, per_seconds=60)
def competitiveness():
    """
    接口：/api/competitiveness
    功能：分析简历在同届求职者中的竞争力
    """
    try:
        resume_data = sanitize_resume(_json_body().get('resume') or {})
        if not resume_data:
            return jsonify({'success': False, 'error': '请提供简历数据'}), 400

        result = agent.analyze_competitiveness(resume_data)
        return ai_reply(result)
    except Exception as e:
        logger.exception('竞争力分析失败')
        return jsonify({'success': False, 'error': f'竞争力分析失败：{str(e)[:200]}'}), 500


def _parse_job_skills(raw):
    """前端可能传 JSON 数组、逗号字符串或换行字符串，统一规范成技能名列表"""
    if isinstance(raw, list):
        return skill_utils.normalize_skill_list(raw, limit=20)

    text = str(raw or '').strip()
    if not text:
        return []
    if text.startswith('['):
        try:
            import json as _json
            return skill_utils.normalize_skill_list(_json.loads(text), limit=20)
        except (ValueError, TypeError):
            pass
    return skill_utils.normalize_skill_list(text, limit=20)


# --- 路由：岗位信息研究（联网搜索 + 大模型整理） ---
@app.route('/api/job-research', methods=['POST'])
@rate_limit(limit=8, per_seconds=60)
def job_research_route():
    """
    接口：/api/job-research
    功能：根据用户输入的岗位名称，联网搜索并整理岗位要求
    请求：{"jobTitle": "Java开发工程师", "force": false}
    返回：{"success": true, "data": {岗位画像}, "hints": [实习写作提示], "mode": "web|knowledge|local"}
    """
    try:
        payload = _json_body()
        job_title = str(payload.get('jobTitle', '')).strip()[:60]
        if not job_title:
            return jsonify({'success': False, 'error': '请先填写目标岗位'}), 400

        profile = job_research.build_profile(agent, job_title, force=bool(payload.get('force')))
        return jsonify({
            'success': True,
            'data': profile,
            'hints': job_research.experience_hints(profile),
            'mode': profile.get('mode', 'local'),
        })
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)[:200]}), 400
    except Exception as e:
        logger.exception('岗位研究失败')
        return jsonify({'success': False, 'error': f'岗位研究失败：{str(e)[:200]}'}), 500


# --- 路由：项目文件分析（上传文件 → 提取真实项目信息） ---
@app.route('/api/project/analyze', methods=['POST'])
@rate_limit(limit=6, per_seconds=60)
def project_analyze_route():
    """
    接口：/api/project/analyze
    表单字段：file（项目文件）、jobTitle（可选）、jobSkills（可选，JSON 数组或逗号分隔）
    功能：从文件里提取项目信息，并对照岗位技能，只保留文件里有依据的内容
    """
    try:
        upload = request.files.get('file')
        if not upload or not upload.filename:
            return jsonify({'success': False, 'error': '请选择要上传的项目文件'}), 400

        data = upload.read(MAX_UPLOAD_BODY + 1)
        if len(data) > MAX_UPLOAD_BODY:
            return jsonify({'success': False, 'error': '文件超过 10MB 限制'}), 413

        filename = os.path.basename(upload.filename)[:120]
        parsed = file_parser.parse_upload(filename, data)

        job_title = str(request.form.get('jobTitle', '')).strip()[:60]
        job_skills = _parse_job_skills(request.form.get('jobSkills'))

        result = project_analyzer.analyze(
            agent, parsed['text'], filename, job_title=job_title, job_skills=job_skills)

        return jsonify({
            'success': True,
            'data': result,
            'mode': result.get('mode', 'rules'),
            'meta': parsed['meta'],
        })
    except file_parser.ParseError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)[:200]}), 400
    except Exception as e:
        logger.exception('项目文件分析失败')
        return jsonify({'success': False, 'error': f'项目文件分析失败：{str(e)[:200]}'}), 500


# --- 路由：实习描述润色（只改写，不新增事实） ---
@app.route('/api/experience/polish', methods=['POST'])
@rate_limit(limit=10, per_seconds=60)
def experience_polish_route():
    """
    接口：/api/experience/polish
    请求：{"text": "我负责...", "jobTitle": "...", "skills": ["Java"]}
    返回：{"success": true, "data": {"text": "...", "mode": "llm|rules", "notice": "..."}}
    """
    try:
        payload = _json_body()
        text = str(payload.get('text', '')).strip()
        if not text:
            return jsonify({'success': False, 'error': '请先填写工作内容'}), 400

        result = agent.polish_experience(
            text,
            job_title=str(payload.get('jobTitle', '')).strip()[:60],
            job_skills=_parse_job_skills(payload.get('skills')),
        )
        return jsonify({'success': True, 'data': result, 'mode': result['mode']})
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)[:200]}), 400
    except Exception as e:
        logger.exception('实习描述润色失败')
        return jsonify({'success': False, 'error': f'润色失败：{str(e)[:200]}'}), 500


# --- 路由：AI 连通性自测（需要登录，避免匿名消耗额度） ---
@app.route('/api/test-ai', methods=['GET', 'POST'])
@rate_limit(limit=5, per_seconds=60)
def test_ai():
    """测试大模型调用是否正常：返回是否启用、模型名与一小段示例输出"""
    try:
        if not (agent.use_llm and agent.client):
            return jsonify({'success': True, 'use_llm': False, 'result': 'AI未启用，当前为本地规则模式'})

        result = agent._call_llm('你是测试助手', '请回答：测试成功了吗？', max_tokens=32)
        return jsonify({
            'success': bool(result),
            'use_llm': True,
            'model': os.getenv('LLM_MODEL_NAME', ''),
            'result': (result or '')[:100],
            'error': None if result else (agent.last_error or '调用失败'),
        })
    except Exception as e:
        logger.exception('AI 自测失败')
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


# ============================================================
# 第7步：用户认证
# ============================================================

def generate_token(user_id):
    """签发 JWT：带 iat/exp，数据库只存摘要"""
    now = datetime.now(timezone.utc)
    payload = {
        'user_id': user_id,
        'jti': str(uuid.uuid4()),
        'iat': now,
        'exp': now + timedelta(days=TOKEN_TTL_DAYS),
    }
    token = jwt.encode(payload, SECRET_KEY, algorithm='HS256')
    create_token(user_id, token)
    return token


def require_auth(func):
    @functools.wraps(func)
    def decorated_function(*args, **kwargs):
        auth_header = request.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer '):
            return jsonify({'success': False, 'error': '未登录，请先登录'}), 401

        token = auth_header[7:].strip()
        try:
            decoded = jwt.decode(token, SECRET_KEY, algorithms=['HS256'])
            user_id = decoded.get('user_id')

            if not user_id or validate_token(token) != user_id:
                return jsonify({'success': False, 'error': '登录已过期，请重新登录'}), 401

            user = get_user_by_id(user_id)
            if not user:
                return jsonify({'success': False, 'error': '用户不存在'}), 401

            g.user = user
            g.user_id = user_id
            g.token = token
        except jwt.ExpiredSignatureError:
            return jsonify({'success': False, 'error': '登录已过期，请重新登录'}), 401
        except jwt.InvalidTokenError:
            return jsonify({'success': False, 'error': '无效的登录信息'}), 401

        return func(*args, **kwargs)
    return decorated_function


EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$')


@app.route('/api/register', methods=['POST'])
@rate_limit(limit=10, per_seconds=300)
def register():
    try:
        data = _json_body()
        name = str(data.get('name', '')).strip()[:40]
        email = str(data.get('email', '')).strip().lower()[:120]
        password = str(data.get('password', ''))

        if not name or not email or not password:
            return jsonify({'success': False, 'error': '请填写所有必填字段'}), 400
        if not EMAIL_RE.match(email):
            return jsonify({'success': False, 'error': '邮箱格式不正确'}), 400
        if len(password) < 6:
            return jsonify({'success': False, 'error': '密码长度至少6位'}), 400
        if len(password) > 128:
            return jsonify({'success': False, 'error': '密码长度不能超过128位'}), 400

        success, error = create_user(name, email, password)
        if success:
            return jsonify({'success': True})
        return jsonify({'success': False, 'error': error}), 400
    except Exception as e:
        logger.exception('注册失败')
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


@app.route('/api/login', methods=['POST'])
@rate_limit(limit=10, per_seconds=60)
def login():
    try:
        data = _json_body()
        email = str(data.get('email', '')).strip().lower()[:120]
        password = str(data.get('password', ''))

        if not email or not password:
            return jsonify({'success': False, 'error': '请填写邮箱和密码'}), 400

        user = authenticate_user(email, password)
        if user:
            token = generate_token(user['id'])
            return jsonify({'success': True, 'user': user, 'token': token})
        return jsonify({'success': False, 'error': '邮箱或密码错误'}), 401
    except Exception as e:
        logger.exception('登录失败')
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


@app.route('/api/logout', methods=['POST'])
@require_auth
def logout():
    """注销：从数据库删除当前令牌，避免退出后 token 仍可用"""
    try:
        revoke_token(g.token)
        return jsonify({'success': True})
    except Exception as e:
        logger.exception('注销失败')
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


@app.route('/api/user/profile', methods=['GET'])
@require_auth
def get_user_profile():
    return jsonify({'success': True, 'data': g.user})


@app.route('/api/user/profile', methods=['PUT'])
@require_auth
def update_profile():
    try:
        success, error = update_user_profile(g.user_id, _json_body())
        if success:
            return jsonify({'success': True, 'data': get_user_by_id(g.user_id)})
        return jsonify({'success': False, 'error': error}), 400
    except Exception as e:
        logger.exception('更新资料失败')
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


@app.route('/api/user/password', methods=['PUT'])
@require_auth
def update_password():
    try:
        data = _json_body()
        old_password = str(data.get('old_password', ''))
        new_password = str(data.get('new_password', ''))

        if not old_password or not new_password:
            return jsonify({'success': False, 'error': '请填写原密码和新密码'}), 400
        if len(new_password) < 6:
            return jsonify({'success': False, 'error': '新密码长度至少6位'}), 400

        success, error = update_user_password(g.user_id, old_password, new_password)
        if success:
            return jsonify({'success': True})
        return jsonify({'success': False, 'error': error}), 400
    except Exception as e:
        logger.exception('修改密码失败')
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


@app.route('/api/user', methods=['DELETE'])
@require_auth
def remove_user():
    try:
        if delete_user(g.user_id):
            return jsonify({'success': True})
        return jsonify({'success': False, 'error': '删除失败'}), 400
    except Exception as e:
        logger.exception('删除账户失败')
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


# ============================================================
# 第8步：简历存档
# ============================================================

@app.route('/api/user/resumes', methods=['GET'])
@require_auth
def get_resumes():
    try:
        return jsonify({'success': True, 'data': get_user_resumes(g.user_id)})
    except Exception as e:
        logger.exception('读取简历列表失败')
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


@app.route('/api/user/resumes', methods=['POST'])
@require_auth
def add_resume():
    """新增或更新简历：body 里带 resumeId 且归属当前用户时执行更新"""
    try:
        payload = _json_body()
        if not payload:
            return jsonify({'success': False, 'error': '请提供简历数据'}), 400

        resume_id = payload.pop('resumeId', None)
        if resume_id:
            try:
                resume_id = int(resume_id)
            except (TypeError, ValueError):
                return jsonify({'success': False, 'error': 'resumeId 不合法'}), 400
            updated = update_resume(resume_id, g.user_id, payload)
            if not updated:
                return jsonify({'success': False, 'error': '简历不存在或无权修改'}), 404
            return jsonify({'success': True, 'data': {'id': resume_id, 'updated': True}})

        new_id = save_resume(g.user_id, payload)
        return jsonify({'success': True, 'data': {'id': new_id, 'updated': False}})
    except Exception as e:
        logger.exception('保存简历失败')
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


@app.route('/api/resumes/<int:resume_id>', methods=['GET'])
@require_auth
def get_resume_detail(resume_id):
    """简历详情（含证件照），供个人中心预览与编辑"""
    try:
        resume = get_user_resume(resume_id, g.user_id)
        if not resume:
            return jsonify({'success': False, 'error': '简历不存在'}), 404
        return jsonify({'success': True, 'data': resume})
    except Exception as e:
        logger.exception('读取简历详情失败')
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


@app.route('/api/resumes/<int:resume_id>', methods=['PUT'])
@require_auth
def update_resume_detail(resume_id):
    try:
        payload = _json_body()
        if not payload:
            return jsonify({'success': False, 'error': '请提供简历数据'}), 400
        if not update_resume(resume_id, g.user_id, payload):
            return jsonify({'success': False, 'error': '简历不存在或无权修改'}), 404
        return jsonify({'success': True, 'data': {'id': resume_id}})
    except Exception as e:
        logger.exception('更新简历失败')
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


@app.route('/api/resumes/<int:resume_id>', methods=['DELETE'])
@require_auth
def remove_resume(resume_id):
    try:
        if delete_resume(resume_id, g.user_id):
            return jsonify({'success': True})
        return jsonify({'success': False, 'error': '简历不存在或无权删除'}), 404
    except Exception as e:
        logger.exception('删除简历失败')
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


# ============================================================
# 第9步：静态文件（必须放在所有路由的最后）
# ============================================================
@app.route('/<path:filename>')
def static_files(filename):
    """返回前端静态文件"""
    return send_from_directory(FRONTEND_FOLDER, filename)


# ============================================================
# 第10步：启动服务器
# ============================================================
if __name__ == '__main__':
    host = os.getenv('HOST', '127.0.0.1')
    port = int(os.getenv('PORT', '5001'))

    print("=" * 60)
    print("  应届生智能简历系统 - 后端服务")
    print("=" * 60)
    print(f"  访问地址：http://{host}:{port}")
    print(f"  大模型模式：{'已启用' if agent.use_llm and agent.client else '未启用（本地规则模式）'}")
    print(f"  接口一览：")
    print(f"     POST /api/register             - 用户注册")
    print(f"     POST /api/login                - 用户登录")
    print(f"     POST /api/logout               - 注销（吊销令牌）")
    print(f"     GET  /api/user/profile         - 获取用户信息")
    print(f"     PUT  /api/user/profile         - 更新用户信息")
    print(f"     PUT  /api/user/password        - 修改密码")
    print(f"     GET  /api/user/resumes         - 简历列表")
    print(f"     POST /api/user/resumes         - 保存简历（带 resumeId 则更新）")
    print(f"     GET  /api/resumes/<id>         - 简历详情")
    print(f"     PUT  /api/resumes/<id>         - 更新简历")
    print(f"     DELETE /api/resumes/<id>       - 删除简历")
    print(f"     DELETE /api/user               - 删除账户")
    print(f"     POST /api/optimize             - 优化简历")
    print(f"     POST /api/generate             - 生成简历")
    print(f"     POST /api/score                - 评分简历")
    print(f"     POST /api/interview/start      - 开始模拟面试")
    print(f"     POST /api/interview/chat       - 面试对话")
    print(f"     POST /api/interview/evaluate   - 面试评价")
    print(f"     POST /api/match-jd             - JD匹配分析")
    print(f"     POST /api/interview-questions  - 面试题生成")
    print(f"     POST /api/competitiveness      - 竞争力分析")
    print(f"     GET  /api/health               - 健康检查")
    print(f"  [!] 按 Ctrl+C 停止服务")
    print("=" * 60)

    app.run(debug=os.getenv('FLASK_DEBUG') == '1', host=host, port=port)
