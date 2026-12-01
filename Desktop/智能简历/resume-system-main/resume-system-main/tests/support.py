"""
测试支撑代码：环境隔离、临时数据库、Flask 测试客户端、Mock 大模型服务。

设计原则：
  1. 不依赖 pytest —— 用标准库 unittest，`python tests/run_tests.py` 即可运行
  2. 不联网、不花钱 —— USE_LLM 强制 false，大模型路径用本地 Mock 验证
  3. 不污染真实数据 —— 数据库指向临时文件
"""

import hashlib
import json
import os
import random
import sys
import tempfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(PROJECT_ROOT, 'backend')
FRONTEND_DIR = os.path.join(PROJECT_ROOT, 'frontend')


# ============================================================
# 一、环境隔离（必须发生在 import server / db / agent 之前）
# ============================================================
def _pick_writable_dir():
    """优先系统临时目录；沙箱里不可写时退回项目内目录"""
    candidates = [tempfile.mkdtemp(prefix='resume_tests_'),
                  os.path.join(PROJECT_ROOT, '.tmp-tests')]
    for path in candidates:
        try:
            os.makedirs(path, exist_ok=True)
            probe = os.path.join(path, '.write_probe')
            with open(probe, 'w', encoding='utf-8') as handle:
                handle.write('ok')
            os.remove(probe)
            return path
        except OSError:
            continue
    raise RuntimeError('找不到可写的临时目录，无法运行测试')


TEST_TMP_DIR = _pick_writable_dir()

# 测试结束后清理临时数据库（失败也不影响测试结果）
import atexit  # noqa: E402
import shutil  # noqa: E402

atexit.register(lambda: shutil.rmtree(TEST_TMP_DIR, ignore_errors=True))

if not os.environ.get('RESUME_TEST_ENV_READY'):
    os.environ['RESUME_DB_PATH'] = os.path.join(TEST_TMP_DIR, 'test.db')
    os.environ['USE_LLM'] = 'false'
    os.environ['JWT_SECRET_KEY'] = 'unit-test-secret-key-0123456789abcdef0123456789'
    os.environ['LOG_LEVEL'] = 'CRITICAL'
    os.environ['RESUME_TEST_ENV_READY'] = '1'

if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import db as db_module          # noqa: E402  （环境变量设置后才能导入）
import agent as agent_module    # noqa: E402
import server as server_module  # noqa: E402

server_module.app.config.update(TESTING=True)

# 把错误日志压掉，避免测试输出被日志淹没；断言失败信息仍然完整
import logging  # noqa: E402

logging.getLogger('resume').setLevel(logging.CRITICAL)
logging.getLogger('resume.agent').setLevel(logging.CRITICAL)


# ============================================================
# 二、常用工具
# ============================================================
def unique_email(prefix='user'):
    return f'{prefix}_{uuid.uuid4().hex[:10]}@example.com'


def unique_ip():
    return f'10.{random.randint(1, 250)}.{random.randint(1, 250)}.{random.randint(1, 250)}'


def new_client(ip=None):
    """
    每次调用返回一个全新的 Flask 测试客户端（cookie 互不影响）。
    默认给一个独立 IP，避免测试之间互相触发接口限流。
    """
    client = server_module.app.test_client()
    client.environ_base['REMOTE_ADDR'] = ip or unique_ip()
    return client


def register(client, email=None, password='secret123', name='测试用户', headers=None):
    email = email or unique_email()
    response = client.post('/api/register',
                           json={'name': name, 'email': email, 'password': password},
                           headers=headers or {'X-Forwarded-For': unique_ip()})
    return email, password, response


def login(client, email, password, headers=None):
    return client.post('/api/login',
                       json={'email': email, 'password': password},
                       headers=headers or {'X-Forwarded-For': unique_ip()})


def auth_headers(client, email=None, password='secret123'):
    """注册 + 登录，返回 (headers, email, token)"""
    ip_headers = {'X-Forwarded-For': unique_ip()}
    email, password, response = register(client, email=email, password=password, headers=ip_headers)
    assert response.status_code == 200, response.get_json()
    data = login(client, email, password, headers=ip_headers).get_json()
    assert data.get('success'), data
    token = data['token']
    return {'Authorization': f'Bearer {token}'}, email, token


def upload_project(client, filename, content, job_title='', job_skills=None):
    """上传项目文件（multipart）"""
    from io import BytesIO

    payload = {
        'file': (BytesIO(content), filename),
        'jobTitle': job_title,
        'jobSkills': json.dumps(job_skills or [], ensure_ascii=False),
    }
    return client.post('/api/project/analyze', data=payload, content_type='multipart/form-data')


def rules_agent():
    """不触发网络初始化的规则模式 Agent"""
    instance = agent_module.ResumeAgent.__new__(agent_module.ResumeAgent)
    instance.use_llm = False
    instance.client = None
    instance.last_error = None
    instance.last_mode = 'rules'
    instance.fail_count = 0
    instance.disabled_until = 0.0
    return instance


def llm_agent(base_url, timeout=2.0):
    """把 Agent 指向本地 Mock 服务，用于验证大模型代码路径"""
    from openai import OpenAI

    instance = agent_module.ResumeAgent.__new__(agent_module.ResumeAgent)
    instance.use_llm = True
    instance.client = OpenAI(api_key='test-key', base_url=base_url,
                             timeout=timeout, max_retries=0)
    instance.last_error = None
    instance.last_mode = 'rules'
    instance.fail_count = 0
    instance.disabled_until = 0.0
    return instance


def sha256(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


# ============================================================
# 三、Mock 大模型服务（OpenAI 兼容）
# ============================================================
SCORE_RESULT = {
    'totalScore': 82, 'contentScore': 85, 'matchScore': 80, 'expressionScore': 81,
    'suggestions': ['补充量化结果', '技能按岗位排序', '自我评价更聚焦'],
    'highlights': ['有实习经历', '技能匹配', '表达专业'],
}

OPTIMIZED_RESULT = {
    'name': '张三', 'targetJob': 'Java开发工程师', 'phone': '13800138000',
    'email': 'zhangsan@example.com', 'city': '北京', 'school': '某大学',
    'degree': '本科', 'major': '计算机科学与技术', 'gradYear': '2026', 'gpa': '3.8',
    'skills': 'Java：掌握集合与多线程\nMySQL：掌握索引优化',
    'selfEval': '学习能力强，具备扎实的 Java 基础，能快速适应团队协作。',
    'certificates': 'CET-6',
    'experiences': [{'company': '某某科技', 'role': 'Java开发实习生',
                     'start': '2025.06', 'end': '2025.09',
                     'description': '负责订单接口开发，响应时间降低 50%'}],
    'projects': [{'name': '校园二手交易平台', 'role': '后端开发',
                  'description': '基于 Spring Boot 的前后端分离项目',
                  'contribution': '负责接口开发\n设计数据库表结构'}],
}

EVALUATION_RESULT = {
    'score': 76,
    'overall_comment': '基础扎实，回答可以更具体。',
    'strengths': ['项目描述清晰'],
    'weaknesses': ['缺少量化数据'],
    'improvement': ['补充具体指标'],
    'questions': [{'question': '介绍项目', 'score': 78, 'comment': '结构完整'}],
}

JOB_PROFILE_RESULT = {
    'summary': '负责后端服务开发，要求熟悉 Java 与主流框架。',
    'skills': [
        {'name': 'Java', 'detail': '掌握集合、多线程', 'weight': '必须'},
        {'name': 'Spring Boot', 'detail': '能开发 REST 接口', 'weight': '必须'},
        {'name': 'MySQL', 'detail': '掌握索引与事务', 'weight': '必须'},
        {'name': 'Redis', 'detail': '了解缓存设计', 'weight': '加分'},
    ],
    'responsibilities': ['负责后端接口设计与开发', '参与系统性能优化'],
    'keywords': ['Java', 'Spring Boot', 'MySQL', 'Redis'],
}

# 故意包含一条"文件里没有 Docker"的职责，用来验证事实校验会丢弃它
PROJECT_RESULT = {
    'name': '校园二手交易平台',
    'description': '基于 Spring Boot + MySQL 的校园二手交易平台，实现商品发布与订单管理。',
    'contribution': '负责订单模块接口开发\n使用 Docker 完成容器化部署',
    'tech': ['Spring Boot', 'MySQL', 'Docker'],
    'evidences': [{'text': '负责订单模块接口开发', 'skills': []}],
}

POLISHED_TEXT = '负责订单系统后端接口开发，使用 Spring Boot 完成核心业务实现。'


class MockLLM:
    """
    本地 OpenAI 兼容服务。

    mode:
      auto           —— 按请求内容返回对应 JSON；带 response_format 时返回 400（模拟不支持 JSON 模式）
      score/optimize/evaluate —— 固定返回对应结构
      bad_json       —— 返回 200，但正文不是 JSON
      http_400       —— 永远 400（模拟鉴权/参数错误，用于验证"不该重试"）
      always_500     —— 永远 500（用于验证重试）
    """

    def __init__(self, mode='auto'):
        self.mode = mode
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get('Content-Length', 0))
                raw = self.rfile.read(length) if length else b'{}'
                try:
                    body = json.loads(raw or b'{}')
                except ValueError:
                    body = {}
                outer.requests.append(body)
                status, payload = outer._handle(body)
                data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    # --- 生命周期 ---
    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc_info):
        self.stop()

    @property
    def base_url(self):
        return f'http://127.0.0.1:{self.port}/v1'

    # --- 响应逻辑 ---
    @staticmethod
    def _wrap(content):
        return {
            'id': 'chatcmpl-mock', 'object': 'chat.completion', 'model': 'mock',
            'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': content},
                         'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2},
        }

    def _handle(self, body):
        if self.mode == 'http_400':
            return 400, {'error': {'message': 'invalid api key', 'type': 'auth_error'}}
        if self.mode == 'always_500':
            return 500, {'error': {'message': 'server exploded'}}
        if self.mode == 'bad_json':
            return 200, self._wrap('抱歉，我无法按要求输出 JSON。')

        # 模拟"接口不支持 JSON 模式"
        if self.mode == 'auto' and 'response_format' in body:
            return 400, {'error': {'message': 'response_format is not supported',
                                   'type': 'invalid_request_error'}}

        messages = body.get('messages', [])
        system_text = ' '.join(m.get('content', '') for m in messages if m.get('role') == 'system')
        user_text = ' '.join(m.get('content', '') for m in messages if m.get('role') == 'user')

        if self.mode == 'score':
            return 200, self._wrap(json.dumps(SCORE_RESULT, ensure_ascii=False))
        if self.mode == 'optimize':
            return 200, self._wrap(json.dumps(OPTIMIZED_RESULT, ensure_ascii=False))
        if self.mode == 'evaluate':
            return 200, self._wrap(json.dumps(EVALUATION_RESULT, ensure_ascii=False))
        if self.mode == 'job':
            return 200, self._wrap(json.dumps(JOB_PROFILE_RESULT, ensure_ascii=False))
        if self.mode == 'project':
            return 200, self._wrap(json.dumps(PROJECT_RESULT, ensure_ascii=False))
        if self.mode == 'polish':
            return 200, self._wrap(POLISHED_TEXT)

        if '请评估这份应届生简历' in user_text:
            return 200, self._wrap(json.dumps(SCORE_RESULT, ensure_ascii=False))
        if '面试问答' in user_text or '面试对话' in user_text:
            return 200, self._wrap(json.dumps(EVALUATION_RESULT, ensure_ascii=False))
        if '请整理该岗位要求' in user_text:
            return 200, self._wrap(json.dumps(JOB_PROFILE_RESULT, ensure_ascii=False))
        if '请严格按规则整理项目经历' in user_text:
            return 200, self._wrap(json.dumps(PROJECT_RESULT, ensure_ascii=False))
        if '润色' in system_text:
            return 200, self._wrap(POLISHED_TEXT)
        if '优化' in system_text or '生成' in system_text:
            return 200, self._wrap(json.dumps(OPTIMIZED_RESULT, ensure_ascii=False))
        return 200, self._wrap('好的')
