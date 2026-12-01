"""
============================================================
文件名：agent.py
功能：AI Agent —— 整个系统的"智能大脑"
作用：
  1. 优化简历：改进措辞、提炼亮点、量化成果
  2. 生成简历：根据基本信息生成一份完整简历
  3. 评分简历：从多个维度打分并给出改进建议

两种工作模式：
  【模式一】本地规则模式（默认，无需配置）
    - 使用内置模板和规则引擎
    - 不依赖任何外部服务
    - 适合本地测试和快速体验

  【模式二】大模型模式（需要配置 API Key）
    - 调用 OpenAI 兼容接口（支持 OpenAI / DeepSeek / 通义千问 / 智谱 等）
    - 生成的简历质量更高
    - 需要配置 .env 文件

如何切换到模式二：
  1. 复制 .env.example 为 .env
  2. 填写 LLM_API_KEY（从对应平台获取）
  3. 填写 LLM_BASE_URL（对应平台的 API 地址）
  4. 将 USE_LLM 改为 true
  5. 常见平台配置：
     - OpenAI官方：BASE_URL=https://api.openai.com/v1, MODEL_NAME=gpt-4o-mini
     - DeepSeek：  BASE_URL=https://api.deepseek.com/v1, MODEL_NAME=deepseek-chat
     - 通义千问：  BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1, MODEL_NAME=qwen-plus
     - 智谱AI：    BASE_URL=https://open.bigmodel.cn/api/paas/v4, MODEL_NAME=chatglm3-6b

============================================================
"""

import json
import logging
import os
import re
import time

import skills as skill_utils

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logger = logging.getLogger('resume.agent')


def _get_env_bool(key, default=False):
    value = os.getenv(key, str(default)).strip().lower()
    return value in ('true', '1', 'yes', 'y')


def _get_env_int(key, default):
    try:
        return int(os.getenv(key, default))
    except ValueError:
        return default


def _get_env_float(key, default):
    try:
        return float(os.getenv(key, default))
    except ValueError:
        return default


USE_LLM = _get_env_bool('USE_LLM', False)
API_KEY = os.getenv('LLM_API_KEY', '')
BASE_URL = os.getenv('LLM_BASE_URL', 'https://ark.cn-beijing.volces.com/api/v3')
MODEL_NAME = os.getenv('LLM_MODEL_NAME', 'doubao-pro')
TIMEOUT = _get_env_int('LLM_TIMEOUT', 45)
MAX_TOKENS = _get_env_int('LLM_MAX_TOKENS', 4000)
TEMPERATURE = _get_env_float('LLM_TEMPERATURE', 0.7)


class ResumeAgent:

    def __init__(self):
        self.use_llm = USE_LLM
        self.client = None
        self.last_error = None
        # 最近一次处理实际使用的模式：'llm' 或 'rules'，由 server 返回给前端
        self.last_mode = 'rules'
        # 熔断：连续失败若干次后短暂停用大模型，避免每次点按钮都等超时
        self.fail_count = 0
        self.disabled_until = 0.0

        if self.use_llm:
            try:
                from openai import OpenAI
                from openai import APIConnectionError, APIError, RateLimitError

                if not API_KEY or API_KEY == 'your-api-key-here':
                    raise ValueError("LLM_API_KEY 未配置，请在 .env 文件中填写")

                self.client = OpenAI(
                    api_key=API_KEY,
                    base_url=BASE_URL,
                    timeout=TIMEOUT,
                    # 关掉 SDK 自带重试，避免和下面的重试逻辑叠加导致等待过久
                    max_retries=0
                )
                print(f"[Agent] [OK] 大模型模式已启用")
                print(f"[Agent]       模型: {MODEL_NAME}")
                print(f"[Agent]       端点: {BASE_URL}")

            except ValueError as e:
                print(f"[Agent] [!] {e}，回退到本地规则模式")
                self.use_llm = False
            except ImportError:
                print(f"[Agent] [!] 未安装 openai 库，回退到本地规则模式")
                print(f"[Agent]    运行: pip install openai")
                self.use_llm = False
            except Exception as e:
                print(f"[Agent] [!] 初始化大模型失败: {e}，回退到本地规则模式")
                self.use_llm = False

        if not self.use_llm:
            print(f"[Agent] [*] 使用本地规则模式（无需 API Key）")

    def optimize_resume(self, data):
        self.last_mode = 'rules'
        if self._llm_available():
            result = self._optimize_with_llm(data)
            if result is not None:
                self.last_mode = 'llm'
                return self._postprocess(result)
            logger.warning('大模型优化失败，回退到规则模式：%s', self.last_error)
        return self._optimize_with_rules(data)

    def generate_resume(self, data):
        self.last_mode = 'rules'
        if self._llm_available():
            result = self._generate_with_llm(data)
            if result is not None:
                self.last_mode = 'llm'
                return self._postprocess(result)
            logger.warning('大模型生成失败，回退到规则模式：%s', self.last_error)
        return self._generate_with_rules(data)

    def score_resume(self, data):
        self.last_mode = 'rules'
        if self._llm_available():
            result = self._score_with_llm(data)
            if result is not None:
                self.last_mode = 'llm'
                return result
            logger.warning('大模型评分失败，回退到规则模式：%s', self.last_error)
        return self._score_with_rules(data)

    def get_last_error(self):
        return self.last_error

    # 连续失败 N 次后暂停调用大模型，冷却期内直接走规则模式
    FAIL_THRESHOLD = 3
    COOLDOWN_SECONDS = 120

    def _llm_available(self):
        if not (self.use_llm and self.client):
            return False
        return time.time() >= self.disabled_until

    def _note_llm_success(self):
        self.fail_count = 0
        self.disabled_until = 0.0

    def _note_llm_failure(self):
        self.fail_count += 1
        if self.fail_count >= self.FAIL_THRESHOLD:
            self.disabled_until = time.time() + self.COOLDOWN_SECONDS
            self.fail_count = 0
            logger.error('大模型连续调用失败，%d 秒内直接使用本地规则模式', self.COOLDOWN_SECONDS)

    # ============================================================
    # 大模型模式实现
    # ============================================================

    def _call_llm(self, system_prompt, user_prompt, max_tokens=None, max_retries=1,
                  temperature=None, json_mode=False):
        """
        调用大模型，返回纯文本；失败返回 None。

        - 只对"可重试"的错误重试（限流、5xx、网络超时），参数错误/鉴权失败立即返回
        - json_mode=True 时请求 JSON 输出；接口不支持时自动降级为纯文本
        """
        self.last_error = None
        if max_tokens is None:
            max_tokens = MAX_TOKENS
        if temperature is None:
            temperature = TEMPERATURE

        kwargs = {
            'model': MODEL_NAME,
            'messages': [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': user_prompt},
            ],
            'temperature': temperature,
            'max_tokens': max_tokens,
        }
        if json_mode:
            kwargs['response_format'] = {'type': 'json_object'}

        for attempt in range(max_retries + 1):
            try:
                response = self.client.chat.completions.create(**kwargs)
                content = response.choices[0].message.content
                # 成功了就把之前重试留下的错误清掉，避免日志/前端看到过期的失败原因
                self.last_error = None
                self._note_llm_success()
                return content.strip() if content else None

            except Exception as e:
                status = getattr(e, 'status_code', None) or getattr(
                    getattr(e, 'response', None), 'status_code', None)
                message = str(e)
                self.last_error = f'{type(e).__name__}: {message[:300]}'

                # 部分兼容接口不支持 response_format：仅在错误信息确实与格式相关时降级重试，
                # 避免把鉴权失败/参数错误也误当成"格式不支持"而多打一次请求
                if (kwargs.get('response_format') and status == 400
                        and any(word in message.lower() for word in ('response_format', 'format', 'json'))):
                    logger.warning('当前接口不支持 JSON 模式，改为纯文本解析后重试')
                    kwargs.pop('response_format', None)
                    continue

                retryable = (
                    status in (None, 408, 409, 429, 500, 502, 503, 504)
                    or isinstance(e, (ConnectionError, TimeoutError))
                )
                if retryable and attempt < max_retries:
                    wait_time = 2 ** attempt
                    logger.warning('LLM 调用失败(%d/%d)，%ds 后重试：%s',
                                   attempt + 1, max_retries + 1, wait_time, message[:200])
                    time.sleep(wait_time)
                    continue

                logger.error('LLM 调用最终失败（不重试）：%s', message[:300])
                break

        self._note_llm_failure()
        return None

    def _optimize_with_llm(self, data):
        system_prompt = """你是一位资深的 HR 和简历优化专家，专门优化应届生简历。

优化原则：
1. 使用 STAR 法则（情境-任务-行动-结果）
2. 用专业动词开头：主导、负责、实现、优化、设计、搭建、开发、重构
3. 量化成果：提升XX%、减少XX%、处理XX数据、完成XX任务、节省XX时间
4. 突出个人贡献，避免模糊表述
5. 每条描述不超过2行，语言简洁专业

优化范围（以下字段需要修改，其他字段保持原样）：

【1. 技能细化（skills）——重点】
- 先识别用户填写的技能名（如 Python、Java、MySQL），逐个保留
- 再结合 targetJob，写出"在该技能中具体掌握了哪些内容"
- 输出格式：每个技能独占一行，格式为"技能名：具体掌握内容"
- 具体内容必须与目标岗位强相关，写 1-2 项关键知识点或实际用法，例如：
  Python：熟练使用 NumPy/Pandas 进行数据清洗与统计分析，掌握 Flask 开发 RESTful 接口
  Java：掌握面向对象、集合与多线程，熟悉 Spring Boot 开发后端服务
  MySQL：掌握索引优化、事务与多表联查，能编写复杂业务 SQL
- 删除与 targetJob 无关的技能（如 Office、PS、驾驶等）
- 按重要性排序，核心技能在前，共输出 4-8 行
- skills 字段内部用换行符 \n 分隔，绝对不要用逗号串联多个技能
- 如果用户没有填写技能，直接根据 targetJob 生成 4-8 项技能

【2. 项目经历补全（projects）——重点】
- projects[].description：用户填写的项目简介，保留核心信息并轻微润色（不超过80字）
- projects[].contribution：你需要新生成的字段，表示"个人在项目中做的事情"
  · 根据 targetJob、projects[].role（用户填写的担任角色）和项目简介生成
  · role 为"独自完成""独立完成""个人项目"等：按独立完成全流程来写
    （需求分析 → 技术选型 → 编码实现 → 测试上线）
  · role 为"项目负责人/组长/队长"：写团队分工、方案设计、核心模块开发、进度把控
  · role 为"后端/前端/测试/产品/设计"等具体角色：只写该角色职责范围内的工作
  · 输出 2-3 条，每条一行，以专业动词开头，包含技术细节或可量化结果，每条不超过40字
  · 不要编造项目简介中不存在的功能，技术栈以项目简介和 targetJob 为准
- 如果 projects[].contribution 已有内容，在此基础上润色即可

【3. 自我评价完善】
- 删除对求职不利的内容（如"性格内向"、"缺乏经验"、"还在学习中"、"抗压能力一般"等）
- 替换为积极表述（如"性格沉稳"、"学习能力强"、"快速适应"、"抗压能力强"）
- 突出与岗位匹配的核心优势（50-100字）
- 避免空话套话，用具体能力支撑

【4. 经历润色】
- experiences[].description：逐条优化，添加量化数据和技术栈

优化示例：
【技能细化】
目标岗位：Java开发工程师
优化前：Java, MySQL, Office, PS
优化后：Java：掌握面向对象、集合与多线程，熟悉 Spring Boot 开发后端服务\nMySQL：掌握索引优化、事务与多表联查，能编写复杂业务 SQL\nGit：熟练使用分支管理与代码评审流程

【项目职责生成】
目标岗位：后端开发工程师
项目简介：基于 Spring Boot + Vue 的校园二手交易平台
担任角色：独自完成
contribution：独立完成需求分析与技术选型，确定 Spring Boot + Vue 的前后端分离方案\n独立实现用户认证、商品发布、订单管理等核心接口，设计 MySQL 表结构与索引\n完成接口自测与服务器部署，支持日活 500+ 用户稳定运行

【自我评价优化】
优化前：性格内向，缺乏工作经验，但学习能力还可以
优化后：学习能力强，具备扎实的Java基础和良好的编程习惯，能够快速适应团队协作环境

【经历润色】
优化前：参与电商平台后端开发
优化后：负责电商订单系统后端开发，使用Spring Boot + Redis实现高并发缓存，优化接口响应时间从200ms降至50ms

重要约束：
- 必须保留原始JSON中的所有字段名和结构，不得增删字段
- experiences 和 projects 数组中的对象必须保持原有字段（company, role, start, end, name等），
  projects 中额外输出 contribution 字段
- 仅修改字段内容，不改变数据结构
- 输出必须是合法的JSON格式，不要包含任何markdown标记、代码块或额外说明

输出JSON结构（必须严格遵守）：
{
  "name": "string",
  "targetJob": "string",
  "phone": "string",
  "email": "string",
  "city": "string",
  "school": "string",
  "degree": "string",
  "major": "string",
  "gradYear": "string",
  "gpa": "string",
  "skills": "string（每行一项，格式：技能名：具体掌握内容，用 \\n 分隔）",
  "selfEval": "string（50-100字）",
  "certificates": "string",
  "experiences": [{
    "company": "string",
    "role": "string",
    "start": "string",
    "end": "string",
    "description": "string（优化后的描述）"
  }],
  "projects": [{
    "name": "string",
    "role": "string",
    "description": "string（项目简介，80字内）",
    "contribution": "string（2-3条个人职责，每条一行，用 \\n 分隔）"
  }]
}

请直接返回优化后的完整JSON，不要包含任何markdown标记、代码块或额外说明。"""

        user_prompt = f"请优化以下应届生简历（根据targetJob进行技能清理、自我评价完善和经历润色）：\n{json.dumps(self._prepare_payload(data), ensure_ascii=False, indent=2)}"

        result_text = self._call_llm(system_prompt, user_prompt, max_tokens=2000,
                                     temperature=0.6, json_mode=True)
        return self._parse_json_response(result_text) if result_text else None

    def _generate_with_llm(self, data):
        system_prompt = """你是一位资深简历顾问，负责把用户已经填写的信息整理成一份完整简历。
最重要的一条：绝对不能编造用户没有提供的内容。

生成规则：
1. 只能使用用户已提供的信息。用户没写的公司、学校、项目、技能、证书、奖项、数据，一律不得出现
2. experiences（实习/工作）：用户没有提供就返回空数组 []，禁止虚构任何实习公司或经历
3. projects（项目）：用户没有提供就返回空数组 []，禁止虚构项目；contribution 只能基于用户写的项目简介，不能添加简介里没有的技术、功能或成果
4. skills：只整理用户已填写的技能，不得新增用户没写过的技能；按"技能名：具体掌握内容"逐行输出
5. selfEval：可以结合 targetJob 写，但只能描述通用能力倾向，不得声称具体经历或成果
6. 用户没填的字段保持空字符串；数组没有内容就保持 []
7. 输出必须是合法 JSON，不要 markdown 代码块，不要任何解释

输出 JSON 结构：
{
  "name": "string",
  "targetJob": "string",
  "phone": "string",
  "email": "string",
  "city": "string",
  "school": "string",
  "degree": "string",
  "major": "string",
  "gradYear": "string",
  "gpa": "string",
  "skills": "string（只整理用户已填写的技能，每行一项，用 \\n 分隔；没有就留空）",
  "selfEval": "string（50-100字，只描述通用能力）",
  "certificates": "string",
  "experiences": [{
    "company": "string",
    "role": "string",
    "start": "string",
    "end": "string",
    "description": "string（只能基于用户提供的信息）"
  }],
  "projects": [{
    "name": "string",
    "role": "string",
    "description": "string（只能基于用户提供的信息）",
    "contribution": "string（只能基于项目简介里已有的内容，没有依据就留空）"
  }]
}

再次强调：不要出现"XX科技""校园实践项目"这类示例内容；用户没有提供的经历和项目，必须返回空数组。"""

        user_prompt = f"请根据以下基本信息整理简历（没有提供的内容一律留空，不要编造）：\n{json.dumps(self._prepare_payload(data), ensure_ascii=False, indent=2)}"

        result_text = self._call_llm(system_prompt, user_prompt, max_tokens=3000,
                                     temperature=0.3, json_mode=True)
        return self._parse_json_response(result_text) if result_text else None

    def _score_with_llm(self, data):
        system_prompt = """你是一位资深的 HR 面试官，专门评估应届生简历。

评分标准（总分=内容完整度*0.3 + 岗位匹配度*0.4 + 表达专业度*0.3）：

内容完整度评分细则：
- 100分：包含姓名、求职意向、电话、邮箱、学校、专业、学历、技能、自我评价、经历/项目
- 80分：缺少1-2项次要信息（如证书、GPA）
- 60分：缺少关键信息（如求职意向、电话）
- 40分：内容严重缺失

岗位匹配度评分细则：
- 100分：技能与岗位高度匹配，经历/项目与目标岗位直接相关
- 80分：技能基本匹配，经历有一定相关性
- 60分：部分技能相关，经历相关性较低
- 40分：技能和经历与岗位无关

表达专业度评分细则：
- 100分：使用STAR法则，有量化数据，动词专业，语言简洁
- 80分：描述较完整，部分量化，动词较专业
- 60分：描述一般，缺少量化，语言尚可
- 40分：描述模糊，无数据支撑，语言口语化

返回格式（JSON对象形式，不要markdown）：
{
  "totalScore": 数字,
  "contentScore": 数字,
  "matchScore": 数字,
  "expressionScore": 数字,
  "suggestions": ["问题1+具体建议", "问题2+具体建议", "问题3+具体建议"],
  "highlights": ["亮点1", "亮点2", "亮点3"]
}

suggestions要求：
- 列出3-5个具体问题和改进建议
- 每条建议要有可操作性，例如"在经历描述中添加量化成果，如'优化接口响应时间50%'"
- 按优先级排序

highlights要求：
- 列出2-4个简历亮点
- 具体说明为什么是亮点

请直接返回JSON，不要包含任何markdown标记或额外说明。"""

        user_prompt = f"请评估这份应届生简历并给出具体建议：\n{json.dumps(self._prepare_payload(data), ensure_ascii=False, indent=2)}"

        result_text = self._call_llm(system_prompt, user_prompt, max_tokens=1000,
                                     temperature=0.2, json_mode=True)
        if not result_text:
            return None

        result = self._parse_json_response(result_text)
        if isinstance(result, dict) and 'totalScore' in result:
            return result
        logger.warning('评分结果结构不完整，回退规则模式')
        return None

    def _parse_json_response(self, text):
        """解析模型返回的 JSON；失败返回 None（由调用方决定是否降级，不再伪装成功）"""
        try:
            data = json.loads(self._clean_json(text))
        except (json.JSONDecodeError, TypeError):
            logger.warning('大模型返回内容不是合法 JSON')
            self.last_error = '大模型返回内容无法解析为 JSON'
            return None
        if not isinstance(data, dict):
            logger.warning('大模型返回的不是 JSON 对象')
            self.last_error = '大模型返回的不是 JSON 对象'
            return None
        return data

    def _clean_json(self, text):
        """去掉 markdown 代码块，并截取最外层 {}，提高解析成功率"""
        text = (text or '').strip()
        text = re.sub(r'^```[a-zA-Z]*\s*', '', text)
        text = re.sub(r'\s*```$', '', text)
        start, end = text.find('{'), text.rfind('}')
        if start != -1 and end > start:
            text = text[start:end + 1]
        return text.strip()

    def _prepare_payload(self, data):
        """发给大模型前的兜底：剔除证件照、截断超长字段"""
        if not isinstance(data, dict):
            return {}
        clean = {k: v for k, v in data.items() if k != 'photo'}
        for key, value in list(clean.items()):
            if isinstance(value, str) and len(value) > 2000:
                clean[key] = value[:2000]
        for key in ('experiences', 'projects'):
            items = clean.get(key)
            if isinstance(items, list):
                clean[key] = [i for i in items[:10] if isinstance(i, dict)]
        return clean

    # ============================================================
    # 本地规则模式实现
    # ============================================================

    def _optimize_with_rules(self, data):
        result = data.copy()
        target = result.get('targetJob', '软件开发')

        if result.get('selfEval'):
            original = result['selfEval']
            if not any(original.startswith(w) for w in ['热爱', '善于', '具备', '拥有']):
                result['selfEval'] = f"具备{original}" if len(original) < 50 else original
            if len(result['selfEval']) < 30:
                result['selfEval'] += "，期望在贵公司获得成长和发展的机会"

        if result.get('experiences'):
            for exp in result['experiences']:
                if exp.get('description'):
                    desc = exp['description']
                    action_words = ['负责', '参与', '主导', '协助', '独立完成', '设计', '开发', '优化']
                    if not any(desc.startswith(w) for w in action_words):
                        exp['description'] = '参与' + desc

        if result.get('projects'):
            for proj in result['projects']:
                if proj.get('description'):
                    desc = proj['description']
                    action_words = ['负责', '基于', '使用', '实现', '设计', '开发', '搭建']
                    if not any(desc.startswith(w) for w in action_words):
                        proj['description'] = '基于' + desc
                # 注意：不再自动生成 contribution —— 没有依据的个人职责就是编造

        if result.get('skills'):
            result['skills'] = self._normalize_skills(result['skills'], target)

        return result

    def _count_skills(self, skills):
        """技能条数：兼容换行、分号、逗号三种分隔写法"""
        return len([s for s in re.split(r'[\n;；,，]+', str(skills or '')) if s.strip()])

    def _normalize_skills(self, skills, target_job):
        """把技能整理为"技能名：具体掌握内容"的逐行格式"""
        text = str(skills)
        lines = [ln.strip() for ln in re.split(r'[\n;；]+', text) if ln.strip()]
        # 兼容大模型把多个技能挤在一行、用逗号分隔的情况
        merged = []
        for line in lines:
            parts = re.split(r'[，,](?=[^，,：:]{1,14}[：:])', line)
            merged.extend(p.strip() for p in parts if p.strip())
        if len(merged) == 1 and '：' not in merged[0]:
            # 旧格式：逗号分隔的技能名，逐个细化
            names = [s.strip() for s in re.split(r'[,，]', merged[0]) if s.strip()]
            return self._detail_skills(names, target_job)
        return '\n'.join(merged)

    def _postprocess(self, result):
        """对大模型返回结果做兜底：只做技能格式归一化，不补造任何内容"""
        if not isinstance(result, dict):
            return result
        target = result.get('targetJob', '')
        if result.get('skills'):
            result['skills'] = self._normalize_skills(result['skills'], target)
        return result

    def _detail_skills(self, names, target_job):
        """根据技能名为每个技能补充具体掌握的要点"""
        details = {
            'python': '熟练使用 NumPy/Pandas 进行数据处理，掌握 Flask/Django 开发 RESTful 接口',
            'java': '掌握面向对象、集合与多线程，熟悉 Spring Boot 开发后端服务',
            'spring boot': '熟悉自动配置与依赖注入，能独立开发 RESTful 接口与业务模块',
            'spring': '掌握 IoC/AOP 核心机制，能基于 Spring 搭建后端业务框架',
            'mybatis': '掌握 Mapper 映射与动态 SQL，能编写复杂业务查询',
            'c++': '掌握 STL、内存管理与面向对象编程，具备算法实现能力',
            'c/c++': '掌握指针、内存管理与 STL，具备算法与系统编程能力',
            'c#': '掌握面向对象与委托事件机制，能进行桌面端或 Unity 脚本开发',
            'go': '掌握 Goroutine 与 Channel 并发模型，熟悉 Gin 开发后端服务',
            'javascript': '掌握 ES6+ 语法、异步编程与 DOM 操作，能独立完成前端交互开发',
            'typescript': '掌握类型系统、泛型与接口定义，能开发类型安全的前端应用',
            'html/css': '掌握响应式布局、Flex/Grid 与常见页面还原，能独立完成页面开发',
            'vue': '掌握组件化开发、响应式原理与 Vue Router/Vuex，能独立搭建前端项目',
            'vue.js': '掌握组件化开发与响应式原理，能使用 Vue Router/Vuex 搭建前端项目',
            'react': '掌握 Hooks、组件通信与状态管理，能开发单页应用',
            'node.js': '掌握 Express/Koa 开发接口，熟悉中间件机制与异步编程',
            'mysql': '掌握索引优化、事务与多表联查，能编写复杂业务 SQL',
            'sql': '掌握多表关联查询、聚合统计与索引优化，能独立完成数据查询分析',
            'redis': '掌握缓存设计、过期策略与分布式锁，能实现热点数据缓存',
            'mongodb': '掌握文档模型设计与聚合查询，能完成数据存储与检索',
            'linux': '熟练使用常用命令与 Shell 脚本，能完成服务部署与日志排查',
            'git': '熟练使用分支管理、合并与代码评审流程，具备团队协作开发经验',
            'docker': '掌握镜像构建与容器编排，能完成项目容器化部署',
            'kubernetes': '掌握 Pod/Deployment/Service 编排，能完成服务集群部署与运维',
            'spring cloud': '掌握服务注册发现、网关与熔断限流，能搭建微服务体系',
            'hadoop': '掌握 HDFS 与 MapReduce 原理，能进行离线数据处理',
            'spark': '掌握 RDD/DataFrame 编程，能完成大规模数据计算任务',
            'flask': '掌握路由、蓝图与请求处理，能开发轻量级后端接口',
            'django': '掌握 ORM、路由与中间件，能快速开发完整后端服务',
            'pytorch': '掌握张量操作与模型训练流程，能复现常见深度学习模型',
            'tensorflow': '掌握计算图与模型训练部署流程，能完成模型开发与调优',
            'pandas': '熟练使用 DataFrame 进行数据清洗、分组聚合与统计分析',
            'numpy': '掌握数组运算与广播机制，能进行高效数值计算',
            'excel': '熟练使用函数、透视表与图表，能完成数据统计与报表分析',
            'figma': '熟练使用组件、自动布局与原型交互，能独立完成界面设计',
            'photoshop': '熟练使用图层、蒙版与调色，能完成视觉设计与修图',
            'selenium': '掌握元素定位与等待机制，能编写 Web 自动化测试脚本',
            'jmeter': '掌握脚本录制、参数化与压测报告分析，能完成接口性能测试',
        }
        result = []
        for name in names:
            key = name.strip().lower()
            detail = details.get(key)
            if not detail:
                detail = f'掌握{name.strip()}的核心概念与常用用法，能在{target_job}相关项目中独立应用'
            result.append(f'{name.strip()}：{detail}')
        return '\n'.join(result)

    def _generate_with_rules(self, data):
        """
        规则模式生成：只整理用户已经填写的内容。
        没有实习/项目/技能就保持为空 —— 不虚构任何经历（需求明确要求）。
        """
        result = data.copy()
        target = result.get('targetJob', '') or '目标岗位'

        if result.get('skills'):
            result['skills'] = self._normalize_skills(result['skills'], target)

        # 保证结构完整，但不填充任何虚构数据
        result['skills'] = result.get('skills') or ''
        result['experiences'] = result.get('experiences') or []
        result['projects'] = result.get('projects') or []

        if not result.get('selfEval'):
            result['selfEval'] = self._generate_self_eval(target, result)

        return result

    def _score_with_rules(self, data):
        scores = {
            'contentScore': 0,
            'matchScore': 0,
            'expressionScore': 0,
            'totalScore': 0,
            'suggestions': [],
            'highlights': []
        }

        fields = ['name', 'targetJob', 'phone', 'email', 'school', 'degree', 'major']
        filled = sum(1 for f in fields if data.get(f))
        scores['contentScore'] = min(100, filled * 14)

        target = data.get('targetJob', '')
        if target:
            scores['matchScore'] += 40
            if self._count_skills(data.get('skills')) >= 3:
                scores['matchScore'] += 30
            has_exp = any(e.get('description', '') for e in (data.get('experiences') or []))
            has_proj = any(p.get('description', '') for p in (data.get('projects') or []))
            if has_exp: scores['matchScore'] += 15
            if has_proj: scores['matchScore'] += 15
        scores['matchScore'] = min(100, scores['matchScore'])

        if data.get('selfEval'):
            length = len(data['selfEval'])
            if 30 <= length <= 200:
                scores['expressionScore'] += 40
            elif length > 10:
                scores['expressionScore'] += 20

        all_desc = ''
        for e in (data.get('experiences') or []):
            all_desc += e.get('description', '')
        for p in (data.get('projects') or []):
            all_desc += p.get('description', '')
        if re.search(r'\d+', all_desc):
            scores['expressionScore'] += 30
        if len(all_desc) > 50:
            scores['expressionScore'] += 30
        scores['expressionScore'] = min(100, scores['expressionScore'])

        scores['totalScore'] = int(
            scores['contentScore'] * 0.3 +
            scores['matchScore'] * 0.4 +
            scores['expressionScore'] * 0.3
        )

        if not data.get('targetJob'):
            scores['suggestions'].append('[!] 缺少求职意向，建议明确目标岗位')
        if self._count_skills(data.get('skills')) < 3:
            scores['suggestions'].append('[!] 技能标签太少，建议添加更多专业技能关键词')
        if not any(e.get('description', '') for e in (data.get('experiences') or [])):
            scores['suggestions'].append('[!] 建议补充实习或工作经历')
        if not any(p.get('description', '') for p in (data.get('projects') or [])):
            scores['suggestions'].append('[!] 建议添加1-2个项目经验')
        if not data.get('selfEval') or len(data.get('selfEval', '')) < 20:
            scores['suggestions'].append('[!] 自我评价过于简短，建议20-100字')
        if not re.search(r'\d+', all_desc):
            scores['suggestions'].append('[!] 经历描述中缺少数据支撑，建议用量化成果（如提升30%）')

        if not scores['suggestions']:
            scores['suggestions'].append('[OK] 简历整体不错！可以进一步使用 AI 优化功能润色')

        if data.get('gpa'):
            scores['highlights'].append(f"[+] GPA {data['gpa']} 是加分项")
        if data.get('certificates') and len(data.get('certificates', '')) > 5:
            scores['highlights'].append('[+] 证书和获奖经历丰富')
        if self._count_skills(data.get('skills')) >= 5:
            scores['highlights'].append('[+] 技能栈较为全面')
        if scores['expressionScore'] >= 70:
            scores['highlights'].append('[+] 表达较为专业')

        if not scores['highlights']:
            scores['highlights'].append('[*] 建议补充更多信息以增强竞争力')

        scores['suggestions'] = '\n'.join(scores['suggestions'])
        scores['highlights'] = '\n'.join(scores['highlights'])

        return scores

    # ============================================================
    # 辅助方法
    # ============================================================

    def _infer_skills(self, target_job):
        skill_map = {
            'java': 'Java, Spring Boot, MyBatis, MySQL, Redis, Git, Linux',
            'python': 'Python, Django/Flask, MySQL, Linux, Git, Docker',
            '前端': 'HTML/CSS, JavaScript, Vue.js/React, TypeScript, Git, Webpack',
            '前端开发': 'HTML/CSS, JavaScript, Vue.js/React, TypeScript, Git, Webpack',
            '后端': 'Java/Python/Go, MySQL, Redis, Linux, Git, Docker, 微服务',
            '测试': 'Python/Java, Selenium, JMeter, SQL, Linux, Git, 自动化测试',
            '数据分析': 'Python, SQL, Excel, Tableau, Pandas, NumPy, 机器学习基础',
            '产品': 'Axure, XMind, SQL, 需求分析, 竞品分析, 项目管理',
            '算法': 'Python, C++, 数据结构, 机器学习, PyTorch/TensorFlow, 数学基础',
            '运维': 'Linux, Docker, Kubernetes, Jenkins, Shell, Python, Nginx',
            'android': 'Java/Kotlin, Android SDK, Git, MVVM, Retrofit, Room',
            'ios': 'Swift, Objective-C, Xcode, Git, UIKit, SwiftUI',
            '动画': 'Adobe After Effects, Adobe Photoshop, Adobe Illustrator, Premiere Pro, C4D, Blender, 动画原理',
            '动画设计': 'Adobe After Effects, Adobe Photoshop, Adobe Illustrator, Premiere Pro, C4D, Blender, 动画原理',
            '机器学习': 'Python, PyTorch/TensorFlow, Scikit-learn, NumPy, Pandas, 深度学习, 数学基础',
            'ai': 'Python, PyTorch/TensorFlow, Scikit-learn, NumPy, Pandas, 深度学习, 数学基础',
            '深度学习': 'Python, PyTorch/TensorFlow, CNN/RNN/Transformer, NumPy, Pandas, 数学基础',
            '全栈': 'HTML/CSS, JavaScript, Vue.js/React, Node.js/Python, MySQL, Git, Linux',
            '全栈工程师': 'HTML/CSS, JavaScript, Vue.js/React, Node.js/Python, MySQL, Git, Linux',
            '游戏设计': 'Unity, Unreal Engine, C#, C++, 游戏引擎, 关卡设计, 游戏策划, Maya',
            '游戏开发': 'Unity, Unreal Engine, C#, C++, 游戏引擎, 渲染技术, 物理引擎, Git',
            'ui设计': 'Adobe Photoshop, Adobe Illustrator, Figma, Sketch, UI设计规范, 用户体验设计',
            '交互设计': 'Adobe Photoshop, Adobe Illustrator, Figma, 用户研究, 交互原型, 用户体验设计',
            '视觉设计': 'Adobe Photoshop, Adobe Illustrator, Figma, 色彩理论, 排版设计, 品牌设计',
            '嵌入式': 'C/C++, STM32, 单片机, Linux驱动, RTOS, PCB设计, 硬件基础',
            '物联网': 'C/C++, Python, MQTT, CoAP, 传感器, 嵌入式开发, Linux',
            '大数据': 'Java/Scala, Hadoop, Spark, Hive, Kafka, HBase, Linux',
            '云计算': 'Linux, Docker, Kubernetes, AWS/Azure/阿里云, Terraform, 网络基础',
            '安全': '渗透测试, 网络安全, 安全审计, Linux, Python, 漏洞分析, 安全工具',
            '网络': 'TCP/IP, Linux, 路由交换, Firewall, 网络协议, Wireshark',
            '数据挖掘': 'Python, SQL, Pandas, NumPy, Scikit-learn, 统计学, 数据清洗',
            '推荐算法': 'Python, PyTorch, 协同过滤, 矩阵分解, 深度学习推荐, Spark',
            '自然语言处理': 'Python, PyTorch/TensorFlow, BERT, NLTK, 分词, 情感分析, 文本挖掘',
            '计算机视觉': 'Python, PyTorch/TensorFlow, OpenCV, CNN, 目标检测, 图像分类',
            '视频开发': 'FFmpeg, C/C++, 流媒体协议, WebRTC, RTMP, H.264/H.265',
            '音视频': 'FFmpeg, C/C++, 流媒体协议, WebRTC, RTMP, H.264/H.265',
            '小程序': '微信小程序, UniApp, Taro, JavaScript, TypeScript, Node.js',
            'go': 'Go, Gin/Beego, MySQL, Redis, Linux, Git, 微服务',
            'golang': 'Go, Gin/Beego, MySQL, Redis, Linux, Git, 微服务',
            'c++': 'C++, STL, Qt, MySQL, Linux, Git, 数据结构',
            'c/c++': 'C/C++, STL, Qt, MySQL, Linux, Git, 数据结构',
            'php': 'PHP, Laravel/Symfony, MySQL, Apache/Nginx, Git, Linux',
            'ruby': 'Ruby, Ruby on Rails, MySQL, Linux, Git, 敏捷开发',
            'scala': 'Scala, Spark, Akka, Kafka, Hadoop, Linux',
            'rust': 'Rust, Tokio, Actix, Linux, Git, 系统编程',
            'nodejs': 'Node.js, Express/Koa, MongoDB/MySQL, JavaScript, TypeScript, Git',
            'node.js': 'Node.js, Express/Koa, MongoDB/MySQL, JavaScript, TypeScript, Git',
            '大数据开发': 'Java/Scala, Hadoop, Spark, Hive, Kafka, HBase, Linux',
            '数据工程': 'Python, SQL, Airflow, Kafka, Spark, 数据仓库',
            'ETL': 'Python, SQL, Airflow, Kafka, Spark, 数据仓库',
            'BI': 'SQL, Tableau, Power BI, Excel, 数据可视化, 业务分析',
            '商业分析': 'SQL, Excel, Tableau, Power BI, 数据分析, 商业洞察',
            '运营': 'Excel, SQL, 数据分析, 活动策划, 用户增长, 内容运营',
            '用户运营': 'Excel, SQL, 用户分析, 活动策划, 用户增长, 社群运营',
            '内容运营': 'Excel, 文案写作, 活动策划, 内容创作, 用户增长',
            '市场': 'Excel, SQL, 市场分析, 品牌推广, 活动策划, 竞品分析',
            '销售': '沟通能力, 商务谈判, 客户管理, 销售技巧, CRM',
            '人力资源': '人力资源管理, 招聘, 员工关系, 绩效评估, 劳动法规',
            '财务': '财务分析, Excel, 财务报表, 预算管理, 税务知识',
            '会计': '财务会计, Excel, 财务报表, 税务申报, 审计基础',
            '行政': '办公软件, 会议组织, 文件管理, 后勤管理, 沟通协调',
            '文秘': '办公软件, 公文写作, 会议组织, 文件管理, 沟通协调',
            '法务': '法律知识, 合同审查, 法律文书, 知识产权, 合规管理',
            '审计': '财务审计, 内部审计, Excel, 风险管理, 合规检查',
            '供应链': '供应链管理, Excel, 采购管理, 物流管理, 库存管理',
            '物流': '物流管理, Excel, 仓储管理, 运输管理, 供应链优化',
            '采购': '采购管理, Excel, 供应商管理, 成本控制, 谈判技巧',
        }

        target_lower = target_job.lower()
        for key, skills in skill_map.items():
            if key in target_lower:
                return skills

        return 'Office, Python基础, SQL基础, Git, 英语(CET-4/CET-6)'

    def _generate_self_eval(self, target, data):
        """自我评价：只写通用能力倾向，不声称任何具体经历或成果"""
        degree = data.get('degree', '') or '本科'
        return (
            f'{degree}学历，求职意向为{target}。'
            f'具备较强的学习能力和沟通协作意识，'
            f'希望在{target}方向长期发展。'
        )

    # ============================================================
    # 实习经历润色：只改写用户已写的内容，不新增事实
    # ============================================================
    def polish_experience(self, text, job_title='', job_skills=None):
        """
        对用户填写的实习描述做措辞润色。
        硬性约束：不得添加原文里没有的技术、公司、数据。
        规则模式下只做基础整理，不改写内容。
        """
        original = str(text or '').strip()[:600]
        if not original:
            raise ValueError('请先填写工作内容')

        self.last_mode = 'rules'
        if not self._llm_available():
            return {'text': original, 'mode': 'rules',
                    'notice': 'AI 未启用，未做改写；请自行补充细节'}

        system = """你是简历措辞润色助手。请润色用户写的实习/工作内容。

硬性规则：
1. 只能改写表达方式，不能添加原文里没有的技术、工具、公司、项目、数据或成果
2. 不许编造数字；原文没有量化数据就不要补
3. 用专业动词开头，语言简洁，2-3 句，不超过 120 字
4. 只输出润色后的正文，不要解释、不要引号、不要 markdown
5. 如果原文信息太少、无法润色，就原样返回"""

        user = (f'目标岗位：{job_title or "未填写"}\n'
                f'岗位常见要求（仅作措辞参考，不得据此新增内容）：'
                f'{"、".join(job_skills or []) or "未提供"}\n\n'
                f'原文：\n{original}')

        reply = self._call_llm(system, user, max_tokens=300, temperature=0.3)
        if not reply:
            return {'text': original, 'mode': 'rules',
                    'notice': 'AI 调用失败，已保留原文'}

        polished = reply.strip().strip('"“”').replace('\n', ' ').strip()[:300]

        # 事实校验：润色后出现的技能必须原文里也有
        source_skills = {name.lower() for name in skill_utils.find_skills(original)}
        output_skills = {name.lower() for name in skill_utils.find_skills(polished)}
        ungrounded = output_skills - source_skills
        if ungrounded:
            logger.warning('润色结果出现原文没有的技能，已放弃改写：%s', ungrounded)
            return {'text': original, 'mode': 'rules',
                    'notice': '润色结果包含原文没有的技术，已保留原文'}

        self.last_mode = 'llm'
        return {'text': polished, 'mode': 'llm'}

    # ============================================================
    # 新功能1：JD 匹配分析
    # ============================================================
    def match_jd(self, resume_data, jd_text):
        """
        JD 匹配分析
        输入：简历数据 + JD 文本
        输出：{"matchScore": 数字, "matched": [...], "missing": [...], "suggestions": "..."}
        """
        self.last_mode = 'rules'
        if self._llm_available():
            result = self._match_jd_with_llm(resume_data, jd_text)
            if result is not None:
                self.last_mode = 'llm'
                result.setdefault('source', 'llm')
                return result
        result = self._match_jd_with_rules(resume_data, jd_text)
        result.setdefault('source', 'rule_based')
        return result

    def _match_jd_with_llm(self, resume_data, jd_text):
        system = """你是一位资深 HR。对比候选人简历和岗位JD，给出匹配分析。

分析步骤：
1. 从JD中提取关键技能要求、经验要求、学历要求
2. 逐一对比简历中的技能、经历、项目是否覆盖这些要求
3. 给出匹配度评分（0-100）
4. 列出已匹配的关键点和缺失的关键点
5. 给出针对缺失点的修改建议（100字内）

输出格式（纯 JSON，不要 markdown）：
{
  "matchScore": 数字0-100,
  "matched": ["已匹配点1", "已匹配点2"],
  "missing": ["缺失点1", "缺失点2"],
  "suggestions": "针对缺失的修改建议（100字内）"
}

示例：
简历：{"targetJob":"Java开发","skills":"Java, Spring Boot, MySQL","experiences":[{"description":"负责订单系统开发"}]}
JD："岗位职责：负责Java后端开发，使用Spring Boot框架，熟悉Redis缓存技术，有微服务开发经验者优先"

输出：
{"matchScore":70,"matched":["Java技能匹配","Spring Boot框架匹配","有后端开发经验"],"missing":["Redis缓存技术","微服务开发经验"],"suggestions":"建议在简历中补充Redis使用经验和微服务相关项目经验"}

请返回纯 JSON，不要包含任何markdown标记或额外说明。"""
        user = f"简历：\n{json.dumps(self._prepare_payload(resume_data), ensure_ascii=False, indent=2)}\n\nJD：\n{jd_text}"
        result_text = self._call_llm(system, user, max_tokens=600, temperature=0.2, json_mode=True)
        return self._parse_json_response(result_text) if result_text else None

    def _match_jd_with_rules(self, resume_data, jd_text):
        """本地规则：关键词匹配"""
        matched, missing, score_pts = [], [], 0
        # 提取简历中的所有文本
        resume_text = ' '.join([
            resume_data.get('skills',''), resume_data.get('selfEval',''),
            resume_data.get('targetJob',''), resume_data.get('major',''),
            resume_data.get('certificates','')
        ] + [
            e.get('description','') for e in (resume_data.get('experiences') or [])
        ] + [
            p.get('description','') for p in (resume_data.get('projects') or [])
        ]).lower()

        # 从 JD 中提取关键词
        jd_lower = jd_text.lower()
        kw_map = {
            'java': 'Java', 'python': 'Python', 'spring': 'Spring',
            'mysql': 'MySQL', 'redis': 'Redis', 'docker': 'Docker',
            'git': 'Git', 'linux': 'Linux', 'vue': 'Vue', 'react': 'React',
            'javascript': 'JavaScript', 'typescript': 'TypeScript',
            'go': 'Go', 'c++': 'C++', 'sql': 'SQL', 'k8s': 'Kubernetes',
            'ai': 'AI/机器学习', '数据分析': '数据分析', '测试': '测试',
            '运维': '运维', 'hadoop': 'Hadoop', 'spark': 'Spark',
            '微服务': '微服务', '分布式': '分布式', '高并发': '高并发',
            '沟通': '沟通能力', '团队': '团队协作', '英语': '英语能力',
        }
        for en, cn in kw_map.items():
            if en in jd_lower:
                if en in resume_text or cn.lower() in resume_text:
                    matched.append(cn)
                    score_pts += 1
                else:
                    missing.append(cn)

        match_score = min(95, max(5, int(score_pts / max(1, score_pts + len(missing)) * 100)))
        if not matched: matched.append('根据 JD 进行了初步匹配')
        if not missing: missing.append('暂未发现明显缺口')
        suggestions = '建议在简历中补充以下缺失技能：' + '、'.join(missing[:5]) if missing else '当前简历与JD匹配度较高，可针对性地在自我评价中突出相关关键词。'

        return {'matchScore': match_score, 'matched': matched[:8], 'missing': missing[:8], 'suggestions': suggestions}

    # ============================================================
    # 新功能2：面试问题生成
    # ============================================================
    def generate_interview_questions(self, resume_data, jd_text=''):
        """
        根据简历生成面试问题
        输入：简历数据 + 可选 JD 文本
        输出：{"questions": [{"question": "问题", "reference": "参考答案", "type": "技术/行为"}, ...]}
        """
        self.last_mode = 'rules'
        if self._llm_available():
            result = self._gen_questions_with_llm(resume_data, jd_text)
            if result is not None:
                self.last_mode = 'llm'
                result.setdefault('source', 'llm')
                return result
        result = self._gen_questions_with_rules(resume_data, jd_text)
        result.setdefault('source', 'rule_based')
        return result

    def _gen_questions_with_llm(self, resume_data, jd_text):
        system = """你是资深面试官。根据候选人简历生成10道高频面试题，每道题附带基于简历内容的参考答案。

出题原则：
1. 题目类型分布：技术类40%、行为类30%、综合类30%
2. 技术类问题：围绕简历中的技能和项目展开
3. 行为类问题：围绕实习经历、项目经验展开
4. 综合类问题：职业规划、岗位认知、公司选择等
5. 参考答案要基于简历内容，给出具体可参考的回答方向

输出格式（纯 JSON，不要 markdown）：
{
  "questions": [
    {"question": "问题内容", "reference": "参考答案（80字内）", "type": "技术/行为/综合"}
  ]
}

示例：
简历：{"name":"张三","targetJob":"Java开发工程师","skills":"Java, Spring Boot, MySQL","experiences":[{"company":"XX科技","role":"Java开发实习生","description":"负责电商订单系统开发"}]}

输出：
{"questions":[{"question":"请介绍一下你在XX科技实习期间负责的电商订单系统项目？","reference":"该项目使用Spring Boot+MySQL技术栈，我负责订单创建、支付回调等核心模块开发，优化了订单处理性能。","type":"行为"},{"question":"Spring Boot的自动配置原理是什么？","reference":"Spring Boot通过@EnableAutoConfiguration注解，扫描classpath下的META-INF/spring.factories文件，自动装配配置类。","type":"技术"},{"question":"你的职业规划是什么？未来3年想达到什么水平？","reference":"短期1年内积累实战经验，3年内成长为团队技术骨干，能够独立负责核心模块开发。","type":"综合"}]}

请返回纯 JSON，不要包含任何markdown标记或额外说明。"""
        context = f"简历：\n{json.dumps(self._prepare_payload(resume_data), ensure_ascii=False, indent=2)}"
        if jd_text: context += f"\n\nJD：\n{jd_text}"
        result_text = self._call_llm(system, context, max_tokens=1200, temperature=0.5, json_mode=True)
        return self._parse_json_response(result_text) if result_text else None

    def _gen_questions_with_rules(self, resume_data, jd_text=''):
        """本地规则：根据简历内容生成面试题"""
        questions = []
        name = resume_data.get('name', '同学')
        target = resume_data.get('targetJob', '该岗位')
        school = resume_data.get('school', '')
        major = resume_data.get('major', '')
        skills = resume_data.get('skills', '')

        # 技术类问题
        if skills:
            skill_list = []
            for item in re.split(r'[\n;；,，]+', skills):
                name = re.split(r'[：:]', item.strip())[0].strip()
                if name:
                    skill_list.append(name)
                if len(skill_list) >= 3:
                    break
            for sk in skill_list:
                questions.append({'question': f'请说说你对{sk}的理解，以及你在项目中是如何使用它的？', 'reference': f'结合项目经验，说明{sk}的核心概念、使用场景和最佳实践。', 'type': '技术'})
        questions.append({'question': '请描述一个你遇到的最有挑战性的技术问题，以及你是如何解决的？', 'reference': '使用STAR法则：背景-任务-行动-结果。重点突出你的思考过程和解决方案。', 'type': '技术'})

        # 行为类问题
        questions.append({'question': '请介绍一下你自己，以及为什么选择这个岗位？', 'reference': f'我是{name}，{school}{major}专业毕业。我对{target}有浓厚兴趣，在校期间通过实习和项目积累了相关经验...', 'type': '行为'})
        exps = resume_data.get('experiences', [])
        for exp in exps[:1]:
            if exp.get('company'):
                questions.append({'question': f'你在{exp["company"]}实习期间最大的收获是什么？', 'reference': f'我在{exp["company"]}实习期间，参与了{exp.get("description","核心项目")}，学会了团队协作和解决实际问题的能力。', 'type': '行为'})
        projs = resume_data.get('projects', [])
        for proj in projs[:1]:
            if proj.get('name'):
                questions.append({'question': f'请详细介绍一下你做过的「{proj["name"]}」项目。', 'reference': f'该项目使用了{proj.get("description","主流技术栈")}，我主要负责{proj.get("role","核心功能开发")}，项目取得了...', 'type': '行为'})
        questions.append({'question': '你的职业规划是什么？未来3年你想达到什么水平？', 'reference': f'短期1年内扎根{target}领域积累实战经验，3年内成为团队技术骨干，能独立负责核心模块。', 'type': '行为'})
        questions.append({'question': '你最大的缺点是什么？你是如何克服的？', 'reference': '选择一个真实但不致命的缺点，重点说明你为了克服它做了什么努力，展示自我认知和成长心态。', 'type': '行为'})
        # 综合类
        questions.append({'question': f'你对{target}这个岗位的理解是什么？你认为做好这个岗位需要哪些能力？', 'reference': f'{target}需要扎实的{skills}等技术功底、良好的问题解决能力和团队沟通协作能力。', 'type': '综合'})
        questions.append({'question': '你为什么选择我们公司？你对这个行业有什么看法？', 'reference': '提前了解公司业务和行业趋势，表达对公司价值观的认同和发展前景的信心。', 'type': '综合'})
        questions.append({'question': '你有什么问题想问我的？', 'reference': '可以问：团队的技术栈、新人培养机制、目前正在做的核心项目、对这个岗位的期望等。', 'type': '综合'})

        return {'questions': questions[:10]}

    # ============================================================
    # 新功能3：简历竞争力分析
    # ============================================================
    def analyze_competitiveness(self, resume_data):
        """
        简历竞争力分析
        输入：简历数据
        输出：{"totalRank": 数字, "dimensions": [...], "summary": "总结", "strengths": [...], "weaknesses": [...]}
        """
        self.last_mode = 'rules'
        if self._llm_available():
            result = self._analyze_comp_with_llm(resume_data)
            if result is not None:
                self.last_mode = 'llm'
                result.setdefault('source', 'llm')
                return result
        result = self._analyze_comp_with_rules(resume_data)
        result.setdefault('source', 'rule_based')
        return result

    def _analyze_comp_with_llm(self, resume_data):
        system = """你是资深 HR 和行业分析师。分析这位应届生候选人的简历竞争力，以同届同岗位求职者为参照。

分析维度：
1. 学历背景：学校层次、学历等级、专业相关性
2. 实习经验：实习公司背景、实习时长、实习内容质量
3. 项目经历：项目复杂度、技术栈丰富度、个人贡献度
4. 技能匹配：技能数量、技能与岗位匹配度、技能深度
5. 证书奖项：证书含金量、奖项级别

评分标准（每个维度0-100分）：
- 90-100：优秀，远超同届平均水平
- 75-89：良好，高于同届平均水平
- 60-74：中等，达到同届平均水平
- 60以下：需提升

输出格式（纯 JSON，不要 markdown）：
{
  "totalRank": 数字65-95,
  "dimensions": [
    {"name": "学历背景", "score": 数字, "comment": "一句话评价"},
    {"name": "实习经验", "score": 数字, "comment": "一句话评价"},
    {"name": "项目经历", "score": 数字, "comment": "一句话评价"},
    {"name": "技能匹配", "score": 数字, "comment": "一句话评价"},
    {"name": "证书奖项", "score": 数字, "comment": "一句话评价"}
  ],
  "summary": "一段话（80字内）总结竞争力：在同届同岗位求职者中大约排在什么位置，整体竞争力如何。",
  "strengths": ["优势1", "优势2", "优势3"],
  "weaknesses": ["弱势1", "弱势2", "弱势3"]
}

示例：
简历：{"name":"张三","targetJob":"Java开发工程师","school":"清华大学","degree":"本科","major":"计算机科学","skills":"Java, Spring Boot, MySQL, Redis","experiences":[{"company":"阿里巴巴","description":"负责订单系统开发，优化接口性能50%"}],"projects":[{"name":"校园二手交易平台","description":"基于Spring Boot开发，支持日活5000+"}],"certificates":"CET-6, 蓝桥杯省一等奖"}

输出：
{"totalRank":88,"dimensions":[{"name":"学历背景","score":92,"comment":"清华大学计算机本科，学历背景优秀"},{"name":"实习经验","score":85,"comment":"阿里巴巴实习，有大厂经验加分"},{"name":"项目经历","score":82,"comment":"有实际项目经验，技术栈明确"},{"name":"技能匹配","score":88,"comment":"技能全面，与Java岗位高度匹配"},{"name":"证书奖项","score":75,"comment":"CET-6和竞赛奖项，有亮点"}],"summary":"在同届Java开发求职者中排在前15%，整体竞争力较强，有大厂实习经历是主要优势。","strengths":["清华学历背景优秀","阿里巴巴大厂实习经历","技能栈与岗位高度匹配"],"weaknesses":["项目数量较少，建议补充更多项目经验","证书奖项可以更加丰富"]}

请返回纯 JSON，不要包含任何markdown标记或额外说明。"""
        user = f"候选人简历：\n{json.dumps(self._prepare_payload(resume_data), ensure_ascii=False, indent=2)}"
        result_text = self._call_llm(system, user, max_tokens=800, temperature=0.2, json_mode=True)
        result = self._parse_json_response(result_text) if result_text else None
        if result is None:
            return None
        result.setdefault('dimensions', [])
        if 'totalRank' not in result and 'overallScore' in result:
            result['totalRank'] = result['overallScore']
        return result

    def _analyze_comp_with_rules(self, resume_data):
        """本地规则分析竞争力"""
        dims = []

        # -- 辅助：避免 f-string-in-dict 导致解析错误 --
        def add_dim(name, score, comment):
            dims.append({'name': name, 'score': score, 'comment': comment})

        # 学历背景
        degree = resume_data.get('degree', '')
        school = resume_data.get('school', '')
        school_score = 70
        if school:
            top_schools = ['清华', '北大', '浙大', '上交', '复旦', '中科大', '南京', '哈工大', '西安交大', '华科']
            is_985 = any(s in str(school) for s in ['大学', '学院']) and len(str(school)) <= 6
            is_top = any(t in str(school) for t in top_schools)
            if is_top: school_score = 92
            elif is_985: school_score = 82
            else: school_score = 72
        if degree in ('硕士', '博士'): school_score = min(95, school_score + 8)
        edu_cmt = (school or '未知院校') + ' · ' + (degree or '未知学历')
        add_dim('学历背景', school_score, edu_cmt)

        # 实习经验
        exps = resume_data.get('experiences', [])
        has_exp = any(e.get('company') or e.get('description') for e in exps)
        exp_desc = ' '.join(e.get('description', '') for e in exps)
        has_data = bool(re.search(r'\d+', exp_desc))
        exp_score = 50
        if has_exp and has_data: exp_score = 82
        elif has_exp: exp_score = 65
        if has_exp:
            exp_cnt = len([e for e in exps if e.get('company')])
            exp_cmt = str(exp_cnt) + '段实习' + (' · 有数据支撑' if has_data else ' · 缺少量化成果')
        else:
            exp_cmt = '暂无实习经历'
        add_dim('实习经验', exp_score, exp_cmt)

        # 项目经历
        projs = resume_data.get('projects', [])
        has_proj = any(p.get('name') or p.get('description') for p in projs)
        proj_desc = ' '.join(p.get('description', '') for p in projs)
        has_tech = bool(re.search(r'(vue|react|spring|django|python|java|mysql|redis|docker|linux|git|api|数据库|框架|前端|后端|部署)', proj_desc.lower()))
        proj_score = 50
        if has_proj and has_tech: proj_score = 80
        elif has_proj: proj_score = 65
        if has_proj:
            proj_cmt = str(len(projs)) + '个项目' + (' · 技术栈明确' if has_tech else ' · 建议补充技术细节')
        else:
            proj_cmt = '暂无项目经验'
        add_dim('项目经历', proj_score, proj_cmt)

        # 技能匹配
        skill_count = self._count_skills(resume_data.get('skills'))
        skill_score = 40
        if skill_count >= 6: skill_score = 82
        elif skill_count >= 3: skill_score = 65
        elif skill_count >= 1: skill_score = 50
        if skill_count >= 6: sk_cmt = str(skill_count) + '项技能 · 全面'
        elif skill_count >= 3: sk_cmt = str(skill_count) + '项技能 · 基础'
        elif skill_count >= 1: sk_cmt = str(skill_count) + '项技能 · 建议补充'
        else: sk_cmt = '未填写技能'
        add_dim('技能匹配', skill_score, sk_cmt)

        # 证书奖项
        certs = resume_data.get('certificates', '')
        cert_count = len([c.strip() for c in re.split(r'[,，;；\n]+', certs) if c.strip()]) if certs else 0
        cert_score = 40
        if cert_count >= 3: cert_score = 75
        elif cert_count >= 1: cert_score = 55
        if cert_count >= 3: ct_cmt = str(cert_count) + '项 · 丰富'
        elif cert_count >= 1: ct_cmt = str(cert_count) + '项 · 有亮点'
        else: ct_cmt = '暂无证书奖项'
        add_dim('证书奖项', cert_score, ct_cmt)

        # 总分：五个维度的平均分（之前这里写成了 total/5，而 total 从未累加，恒为 0）
        total = sum(d['score'] for d in dims)
        avg = round(total / len(dims)) if dims else 0

        # 优势
        strengths = []
        for d in sorted(dims, key=lambda x: x['score'], reverse=True)[:3]:
            if d['score'] >= 60:
                s = d['name'] + '得分' + str(d['score']) + '分——' + d['comment'].split('·')[0].strip()
                strengths.append(s)

        # 弱势
        weaknesses = []
        for d in sorted(dims, key=lambda x: x['score'])[:3]:
            if d['score'] < 70:
                w = d['name'] + '仅' + str(d['score']) + '分——' + d['comment']
                weaknesses.append(w)

        if not strengths: strengths = ['暂无明显突出优势，建议全面提升']
        if not weaknesses: weaknesses = ['各维度表现均衡，继续保持']

        # 总结
        percentile = max(5, min(95, 100 - avg))
        level_str = '较强' if avg >= 75 else ('中等偏上' if avg >= 60 else '有待提升')
        weak_dims = [w['name'] for w in dims if w['score'] < 65]
        focus_str = '、'.join(weak_dims) if weak_dims else '暂无突出短板'
        summary = '在同届同岗位求职者中大约排在前' + str(percentile) + '%，整体竞争力' + level_str + '。建议重点提升：' + focus_str + '。'

        return {
            'totalRank': avg,          # 兼容旧前端：0-100 综合得分
            'overallScore': avg,
            'percentile': percentile,  # 大约超过百分之多少的同届求职者
            'dimensions': dims,
            'summary': summary,
            'strengths': strengths[:3],
            'weaknesses': weaknesses[:3],
            'source': 'rule_based'
        }


# ============================================================
# 第2部分：面试 Agent —— 模拟面试官进行 AI 面试
# ============================================================
class InterviewAgent:
    """
    模拟面试官 Agent
    根据简历内容向候选人提问，支持多轮对话
    """

    def __init__(self, resume_agent=None):
        """
        resume_agent: 一个 ResumeAgent 实例，用于复用 LLM 客户端
        """
        self.resume_agent = resume_agent
        self.use_llm = resume_agent.use_llm if resume_agent else False
        self.client = resume_agent.client if resume_agent else None
        self.last_mode = 'rules'

    def _mark(self, mode):
        """把本次实际使用的模式同步给 ResumeAgent，供 server 返回给前端"""
        self.last_mode = mode
        if self.resume_agent is not None:
            self.resume_agent.last_mode = mode

    def _llm_available(self):
        """追问 ResumeAgent 当前是否还能调大模型（含熔断状态）"""
        if self.resume_agent is not None:
            return self.resume_agent._llm_available()
        return bool(self.use_llm and self.client)

    def _call_llm(self, system_prompt, user_prompt, max_tokens=800, json_mode=False):
        """复用 ResumeAgent 的 LLM 调用能力"""
        if self.resume_agent:
            return self.resume_agent._call_llm(
                system_prompt, user_prompt, max_tokens=max_tokens, json_mode=json_mode)
        return None

    def start_interview(self, resume_data):
        """
        开始面试 —— 生成面试官的开场白和第一个问题
        输入：简历数据 dict
        输出：{"message": "面试官的开场白+第一个问题", "history": [...]}
        """
        name = resume_data.get('name', '同学') or '同学'
        target = resume_data.get('targetJob', '该岗位') or '该岗位'

        if self._llm_available():
            llm_result = self._start_with_llm(resume_data)
            if llm_result is not None:
                self._mark('llm')
                return llm_result

        # 本地规则模式
        self._mark('rules')
        school = resume_data.get('school', '')
        # 挑选一个问题（True 表示"开场第一问"）
        q = self._pick_question(resume_data, True)

        greeting = f"你好 {name}！我是今天的面试官。我看了你的简历，对你应聘「{target}」很感兴趣。"
        if school:
            greeting += f"你在{school}的学习经历给你带来了哪些收获？"
        else:
            greeting += " 请简单介绍一下你自己。"

        return {
            'message': greeting,
            'first_question': q,
            'history': [{'role': 'assistant', 'content': greeting}]
        }

    def _start_with_llm(self, resume_data):
        """使用大模型生成开场白；失败返回 None 交由上层降级"""
        system = """你是一位专业、经验丰富的技术面试官，正在面试一位应聘""" + (resume_data.get('targetJob', '') if resume_data else '') + """岗位的应届生候选人。

开场要求：
1. 面试官口吻，自然口语化
2. 开头简短打招呼，然后提出第一个问题
3. 问题要针对候选人简历中的关键信息（教育背景、项目经验、技能等）
4. 回复控制在120字以内
5. 不要使用 markdown 格式

请仔细分析候选人的简历，提出第一个有针对性的问题。"""
        payload = self.resume_agent._prepare_payload(resume_data) if self.resume_agent else resume_data
        user = f"候选人简历：\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n\n请以面试官身份开场并提出第一个问题。"
        result = self._call_llm(system, user)
        if not result:
            return None
        text = result.strip()
        return {'message': text, 'first_question': text,
                'history': [{'role': 'assistant', 'content': text}]}

    def chat(self, user_message, history, resume_data=None):
        """
        面试对话 —— 根据候选人的回答，面试官给出下一句话
        输入：
          user_message: 候选人刚说的话
          history: 之前的对话列表 [{"role":"user/assistant", "content":"..."}, ...]
          resume_data: 简历数据（可选，用于上下文）
        输出：{"message": "面试官的回复", "history": [...]}
        """
        if self._llm_available():
            result = self._chat_with_llm(user_message, history, resume_data)
            if result is not None:
                self._mark('llm')
                return result

        # 本地规则模式
        self._mark('rules')
        return self._chat_with_rules(user_message, history, resume_data)

    def _chat_with_llm(self, user_message, history, resume_data):
        """使用大模型进行对话"""
        system_prompt = """你是一位专业、经验丰富的技术面试官，正在面试一位应聘""" + (resume_data.get('targetJob', '') if resume_data else '') + """岗位的应届生候选人。

面试规则：
1. 根据候选人的简历内容（教育背景、实习经历、项目经验、技能掌握等）提出针对性问题
2. 如果候选人提到了具体的项目或技能，要深入追问技术细节
3. 如果候选人回答消极或缺乏实际经验，要通过追问来挖掘更多信息
4. 问题要专业、有深度，能够考察候选人的真实能力
5. 语气自然友好，避免生硬的审问式提问
6. 每次只问1个问题，控制在100字以内
7. 面试大约持续8-10个问题，当你认为已经充分了解候选人能力后，可以说"面试到此结束，感谢你的时间"
8. 不要使用 markdown 格式，使用纯文本

请仔细分析候选人的简历，针对以下方面进行提问：
- 技术技能：询问具体技术的掌握程度和应用经验
- 项目经验：询问项目中的技术选型、遇到的挑战、解决方案
- 实习经历：询问实习中的具体工作内容和收获
- 学习能力：询问学习新技术的经历和方法
- 问题解决：询问遇到困难时的处理方式

如果候选人回答简短或内容空洞，要继续追问以获取更多信息。"""

        messages = [{"role": "system", "content": system_prompt}]

        if resume_data:
            payload = self.resume_agent._prepare_payload(resume_data) if self.resume_agent else resume_data
            messages.append({"role": "user", "content": f"候选人简历：\n{json.dumps(payload, ensure_ascii=False, indent=2)}"})

        for h in history[-10:]:
            messages.append({"role": h['role'], "content": h['content']})

        messages.append({"role": "user", "content": user_message})

        try:
            response = self.client.chat.completions.create(
                model=MODEL_NAME,
                messages=messages,
                temperature=0.5,
                max_tokens=250
            )
            result = response.choices[0].message.content
            if result:
                reply = result.strip()
                history.append({'role': 'user', 'content': user_message})
                history.append({'role': 'assistant', 'content': reply})
                return {'message': reply, 'history': history}
        except Exception as e:
            logger.warning('面试对话调用失败，回退规则模式：%s', str(e)[:200])

        return None

    def _chat_with_rules(self, user_message, history, resume_data):
        """本地规则模式的对话逻辑"""
        history.append({'role': 'user', 'content': user_message})
        # 数一下已经问了多少轮
        asked_count = sum(1 for h in history if h['role'] == 'assistant')
        q = self._pick_question(resume_data, asked_count - 1) if resume_data else self._generic_question(asked_count)
        history.append({'role': 'assistant', 'content': q})
        return {'message': q, 'history': history}

    # ------------------------------------------------------------------
    # 面试评价
    # ------------------------------------------------------------------
    @staticmethod
    def _build_qa_pairs(history):
        """把对话历史整理成 (问题, 回答) 列表"""
        pairs = []
        last_question = None
        for msg in history or []:
            if not isinstance(msg, dict):
                continue
            role = msg.get('role')
            content = str(msg.get('content', '')).strip()
            if role == 'assistant':
                last_question = content
            elif role == 'user' and last_question:
                pairs.append({'question': last_question, 'answer': content})
                last_question = None
        return pairs

    def evaluate(self, history, resume_data):
        """
        对整场面试做评价。
        规则模式下如实标注 source=rule_based，不再用公式"编"出一个像模像样的 AI 分数。
        """
        if self._llm_available():
            result = self._evaluate_with_llm(history, resume_data)
            if result is not None:
                self._mark('llm')
                result['source'] = 'llm'
                return result
            logger.warning('面试评价回退规则模式：%s',
                           getattr(self.resume_agent, 'last_error', None))

        self._mark('rules')
        result = self._evaluate_with_rules(history, resume_data)
        result['source'] = 'rule_based'
        return result

    def _evaluate_with_llm(self, history, resume_data):
        system_prompt = """你是一位资深的技术面试官，拥有丰富的面试经验。请根据面试对话历史，对候选人的表现进行专业、客观、严格的评价。

评价要求：
1. 综合评分范围为0-100分，必须严格根据回答质量打分
2. 如果候选人回答简短、空洞、消极或缺乏实际经验，应给出相应的低分
3. 评价要结合目标岗位的要求，评估候选人的匹配度
4. 每个问题都要单独评分和点评
5. 必须返回纯JSON格式，不要任何markdown标记或额外文字

评分标准（严格执行）：
- 90-100：优秀 - 回答专业、深入，有实际经验支撑
- 80-89：良好 - 回答较完整，有一定深度
- 70-79：中等 - 回答基本合格，但不够深入
- 60-69：及格 - 回答勉强达标，内容较浅
- 60以下：不及格 - 回答空洞、消极、缺乏实际内容

输出格式（必须是纯JSON）：
{"score":75,"overall_comment":"总体评价（1-2句话）","strengths":["优势1（具体）","优势2"],"weaknesses":["不足1（具体）","不足2"],"improvement":["建议1（具体可行）","建议2"],"questions":[{"question":"问题内容","score":70,"comment":"针对该回答的详细点评"}]}"""

        target_job = resume_data.get('targetJob', '') or '未填写'
        name = resume_data.get('name', '') or '候选人'
        payload = self.resume_agent._prepare_payload(resume_data) if self.resume_agent else resume_data
        pairs = self._build_qa_pairs(history)

        user_prompt = f"""候选人姓名：{name}
目标岗位：{target_job}

候选人简历：
{json.dumps(payload, ensure_ascii=False, indent=2)}

面试问答（按顺序）：
{json.dumps(pairs, ensure_ascii=False, indent=2)}

请对上述面试过程进行评价。注意：
1. 如果候选人回答简短、消极或缺乏实际经验，要给出相应的低分
2. 评价要结合目标岗位的技术要求
3. 每个问题的评分要准确反映回答质量
4. 给出具体的改进建议"""

        text = self._call_llm(system_prompt, user_prompt, max_tokens=2000, json_mode=True)
        if not text:
            return None

        result = self.resume_agent._parse_json_response(text) if self.resume_agent else None
        if not isinstance(result, dict) or 'score' not in result:
            return None

        result.setdefault('overall_comment', '')
        for key in ('strengths', 'weaknesses', 'improvement', 'questions'):
            if not isinstance(result.get(key), list):
                result[key] = []
        return result

    def _evaluate_with_rules(self, history, resume_data):
        """规则模式：只根据"回答了多少轮、多长、有没有数据"做透明评估"""
        name = resume_data.get('name', '') or '候选人'
        target = resume_data.get('targetJob', '') or '本次岗位'
        pairs = self._build_qa_pairs(history)
        answers = [p['answer'] for p in pairs]
        avg_len = int(sum(len(a) for a in answers) / len(answers)) if answers else 0

        if not pairs:
            score = 0
        else:
            score = min(95, 50 + len(pairs) * 5 + min(15, avg_len // 60))

        answer_text = ' '.join(answers)
        has_numbers = bool(re.search(r'\d', answer_text))
        has_actions = any(w in answer_text for w in ('负责', '实现', '优化', '设计', '解决', '项目'))

        strengths, weaknesses, improvement = [], [], []
        if len(pairs) >= 3:
            strengths.append(f'完成 {len(pairs)} 轮问答，参与度不错')
        if avg_len >= 60:
            strengths.append(f'平均每次回答 {avg_len} 字，表达较完整')
        if has_numbers:
            strengths.append('回答中带有数据或具体信息')
        if has_actions:
            strengths.append('回答包含"负责/实现/优化"等具体动作描述')

        if avg_len < 40:
            weaknesses.append('回答普遍偏短，缺少细节')
            improvement.append('每个问题至少说清"背景 - 做法 - 结果"三层')
        if not has_numbers:
            weaknesses.append('几乎没有量化数据')
            improvement.append('补充具体数字，例如"接口耗时从 300ms 降到 80ms"')
        if len(pairs) < 3:
            weaknesses.append('完成的问答轮次较少')
            improvement.append('完整走完 8-10 轮面试，练习效果更好')
        if not has_actions:
            improvement.append('用 STAR 结构组织回答，先讲情境再讲行动')

        if not strengths: strengths.append('已经开始练习，保持下去')
        if not weaknesses: weaknesses.append('暂未发现明显问题')
        if not improvement: improvement.append('继续练习，尝试更深入的技术追问')

        question_reviews = []
        for qa in pairs[:8]:
            q_len = len(qa['answer'])
            question_reviews.append({
                'question': qa['question'][:80] + ('...' if len(qa['question']) > 80 else ''),
                'score': max(40, min(90, 45 + q_len // 6)),
                'comment': f'回答 {q_len} 字' + ('，信息量较足' if q_len >= 60 else '，可以再展开一些'),
            })

        return {
            'score': score,
            'overall_comment': f'{name}在「{target}」模拟面试中共回答 {len(pairs)} 个问题，平均 {avg_len} 字/答。',
            'strengths': strengths[:4],
            'weaknesses': weaknesses[:4],
            'improvement': improvement[:4],
            'questions': question_reviews,
            'note': '当前为本地规则模式的粗略评估（仅依据回答轮数与长度），不代表专业面试评价；配置大模型后重新评价会更准确。',
        }

    def _pick_question(self, resume_data, idx_or_first):
        """根据简历内容挑选面试问题"""
        questions = []

        # 自我介绍类
        if isinstance(idx_or_first, bool) and idx_or_first:
            questions.append("请简单介绍一下你自己，以及你为什么选择这个岗位？")

        # 教育相关
        if resume_data.get('school'):
            questions.append(f"你在{resume_data['school']}学习{resume_data.get('major','')}期间，哪门课对你影响最大？为什么？")
        if resume_data.get('gpa'):
            questions.append(f"你的GPA是{resume_data['gpa']}，你是如何平衡学习和实践的？")

        # 实习/项目经历相关
        exps = resume_data.get('experiences', [])
        for exp in exps:
            if exp.get('company'):
                questions.append(f"你在{exp['company']}实习期间，遇到的最大挑战是什么？你是如何解决的？")
                questions.append(f"在{exp['company']}的实习经历中，你最大的收获是什么？")
                break  # 只取一条经历

        projs = resume_data.get('projects', [])
        for proj in projs:
            if proj.get('name'):
                questions.append(f"请详细介绍一下你做的「{proj['name']}」项目，你主要负责哪些部分？")
                questions.append(f"在「{proj['name']}」项目中，如果让你重新做一次，你会改进什么？")
                break

        # 技能相关
        if resume_data.get('skills'):
            first_item = re.split(r'[\n;；,，]', str(resume_data['skills']))[0].strip()
            skill_name = re.split(r'[：:]', first_item)[0].strip() or first_item
            questions.append(f"简历中提到你掌握了{skill_name}，能说说你的学习路径吗？")

        # 通用问题
        questions.extend([
            "你的职业规划是怎样的？未来3-5年你想达到什么水平？",
            "你最大的优点和缺点分别是什么？",
            "为什么选择我们公司？你对这个行业有什么看法？",
            "你有没有什么问题想问我的？",
        ])

        # 根据索引选问题
        if isinstance(idx_or_first, bool):
            idx = 0
        else:
            idx = idx_or_first % len(questions) if questions else 0

        return questions[idx] if questions else "请继续，我还有一个问题..."

    def _generic_question(self, count):
        """没有简历数据时的通用问题"""
        qs = [
            "请简单介绍一下你自己。",
            "你最大的优势是什么？",
            "描述一次你解决难题的经历。",
            "你理想的工作环境是什么样的？",
            "你有什么职业规划？",
            "你有什么问题想问我吗？",
            "面试到这里就差不多了，感谢你的时间和真诚的分享！",
        ]
        return qs[min(count, len(qs) - 1)]


# ============================================================
# 本地自测（不调用大模型，零费用；正式测试见 tests/）
# ============================================================
if __name__ == '__main__':
    print("=" * 60)
    print("  ResumeAgent 本地规则模式自测（不消耗 API 额度）")
    print("=" * 60)

    local_agent = ResumeAgent.__new__(ResumeAgent)
    local_agent.use_llm = False
    local_agent.client = None
    local_agent.last_error = None
    local_agent.last_mode = 'rules'

    test_data = {
        'name': '张三',
        'targetJob': 'Java开发工程师',
        'phone': '13800138000',
        'email': 'zhangsan@qq.com',
        'city': '北京',
        'school': '清华大学',
        'degree': '本科',
        'major': '计算机科学与技术',
        'gradYear': '2026',
        'gpa': '3.8/4.0',
        'skills': 'Java, Python, MySQL',
        'selfEval': '热爱编程，有良好的学习能力',
        'certificates': 'CET-6, 蓝桥杯省一等奖',
        'experiences': [{
            'company': '阿里巴巴',
            'role': 'Java开发实习生',
            'start': '2025.06',
            'end': '2025.09',
            'description': '参与电商平台后端开发'
        }],
        'projects': [{
            'name': '校园二手交易平台',
            'role': '后端开发',
            'description': '使用Spring Boot开发REST API'
        }]
    }

    print("\n【1：优化简历】")
    optimized = local_agent.optimize_resume(test_data)
    print("  技能：\n   ", optimized.get('skills', 'N/A').replace('\n', '\n    '))

    print("\n【2：评分简历】")
    scores = local_agent.score_resume(test_data)
    print(f"  综合 {scores['totalScore']} / 内容 {scores['contentScore']}"
          f" / 匹配 {scores['matchScore']} / 表达 {scores['expressionScore']}")

    print("\n【3：竞争力分析】")
    comp = local_agent.analyze_competitiveness(test_data)
    print(f"  综合得分：{comp['totalRank']}，百分位：{comp.get('percentile')}")
    print(f"  总结：{comp['summary']}")

    print("\n【4：面试评价（规则模式，明确标注来源）】")
    history = [
        {'role': 'assistant', 'content': '请介绍一下你的项目'},
        {'role': 'user', 'content': '我做了校园二手交易平台，负责后端接口开发，用 Spring Boot + MySQL，优化后接口耗时从 300ms 降到 80ms。'},
    ]
    evaluation = InterviewAgent(resume_agent=local_agent).evaluate(history, test_data)
    print(f"  评分：{evaluation['score']}，来源：{evaluation['source']}")
    print(f"  说明：{evaluation.get('note', '')[:60]}...")

    print("\n[OK] 本地自测完成（未调用任何大模型接口）")

