"""
测试数据集（Test Cases / Fixtures）。

涵盖：完整、最小、空、超长、多语言、含证件照、恶意输入（XSS）、字段缺失，
以及 JD、面试对话等场景。所有字典都是"模板"，请用 `resume(**overrides)` 之类
的工厂函数取副本，避免测试之间互相污染。
"""

import copy

# ============================================================
# 一、简历样例
# ============================================================
RESUME_FULL = {
    'name': '张三',
    'targetJob': 'Java开发工程师',
    'phone': '13800138000',
    'email': 'zhangsan@example.com',
    'city': '北京',
    'school': '某某大学',
    'degree': '本科',
    'major': '计算机科学与技术',
    'gradYear': '2026',
    'gpa': '3.8/4.0',
    'skills': 'Java：掌握集合与多线程\nMySQL：掌握索引优化\nRedis：了解缓存设计',
    'selfEval': '学习能力强，乐于沟通，具备扎实的编程基础。',
    'certificates': 'CET-6，蓝桥杯省一等奖',
    'experiences': [{
        'company': '某某科技',
        'role': 'Java开发实习生',
        'start': '2025.06',
        'end': '2025.09',
        'description': '参与订单系统开发，优化接口响应时间 50%',
    }],
    'projects': [{
        'name': '校园二手交易平台',
        'role': '后端开发',
        'description': '基于 Spring Boot + MySQL 的前后端分离项目',
        'contribution': '负责订单与用户模块接口开发\n设计数据库表结构与索引',
    }],
}

RESUME_MINIMAL = {
    'name': '李四',
    'targetJob': '前端开发工程师',
    'skills': 'JavaScript, Vue, CSS',
}

RESUME_EMPTY = {}

RESUME_NO_SKILLS = {
    'name': '王五',
    'targetJob': '数据分析师',
    'school': '某某学院',
    'degree': '硕士',
    'selfEval': '熟悉 Python 与 SQL，做过课程数据分析项目。',
    'experiences': [],
    'projects': [],
}

RESUME_MULTILINGUAL = {
    'name': 'Zoë 张',
    'targetJob': 'Product Manager / 产品经理',
    'phone': '+86 138 0013 8000',
    'email': 'zoe.zhang@example.com',
    'city': '上海',
    'school': 'The University of Hong Kong 香港大学',
    'degree': '硕士',
    'major': 'Information Management 信息管理',
    'gradYear': '2025',
    'gpa': '3.9/4.0',
    'skills': 'English：IELTS 7.5\nSQL：JOIN / Window Functions\nFigma：高保真原型',
    'selfEval': '中英文双语沟通，擅长需求分析与跨团队协作 🚀。',
    'certificates': 'PMP，CET-6',
    'experiences': [{
        'company': 'ACME Inc.',
        'role': 'Product Intern',
        'start': '2024.07',
        'end': '2024.12',
        'description': 'Owned the onboarding flow redesign, lifting activation by 12%.',
    }],
    'projects': [{
        'name': 'Campus Marketplace',
        'role': 'Product Owner',
        'description': 'A two-sided marketplace for second-hand books.',
        'contribution': 'Led requirement discovery\nShipped MVP in 6 weeks',
    }],
}

RESUME_XSS = {
    'name': '<script>alert("name")</script>',
    'targetJob': '"><img src=x onerror=alert(1)>',
    'phone': '13800138000',
    'email': 'xss@example.com',
    'city': '<svg onload=alert(2)>',
    'school': '"><iframe src=javascript:alert(3)>',
    'degree': '本科',
    'major': '<b onmouseover=alert(4)>计算机</b>',
    'gradYear': '2026',
    'gpa': '3.8',
    'skills': 'Java：<script>alert("skills")</script>\nSQL：正常内容',
    'selfEval': '<img src=x onerror=alert("selfEval")>',
    'certificates': '<a href="javascript:alert(5)">证书</a>',
    'experiences': [{
        'company': '<script>alert("company")</script>',
        'role': '"><img src=x onerror=alert(6)>',
        'start': '2025.06',
        'end': '2025.09',
        'description': '<script>alert("desc")</script>',
    }],
    'projects': [{
        'name': '<script>alert("project")</script>',
        'role': '<img src=x onerror=alert(7)>',
        'description': '<svg/onload=alert(8)>',
        'contribution': '<script>alert("contrib")</script>',
    }],
}

# 超长内容：用于验证"截断 / 不炸 / 不把 base64 塞进 prompt"
RESUME_LONG = {
    'name': '超长测试',
    'targetJob': 'Java开发工程师',
    'skills': 'Java：' + '很长的技能描述' * 500,
    'selfEval': '自我评价' * 1200,
    'certificates': 'CET-6，' * 200,
    'experiences': [
        {
            'company': f'公司{i}',
            'role': '实习生',
            'start': '2024.01',
            'end': '2024.06',
            'description': f'第 {i} 段经历，' + '描述' * 80,
        }
        for i in range(1, 15)
    ],
    'projects': [
        {
            'name': f'项目{i}',
            'role': '后端开发',
            'description': f'第 {i} 个项目，' + '说明' * 80,
            'contribution': '负责接口开发\n设计表结构',
        }
        for i in range(1, 15)
    ],
}

PHOTO_DATA_URL = 'data:image/png;base64,' + 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==' * 20

# 各种"担任角色"，用于验证项目职责生成
PROJECT_TEXT = """校园二手交易平台
基于 Spring Boot + MySQL + Redis 开发，实现商品发布、订单管理、用户认证等功能。
负责订单模块接口开发，设计订单表结构与索引。
使用 Redis 缓存热点商品，接口耗时从 300ms 降到 80ms。
"""

JOB_TITLE = 'Java开发工程师'
JOB_SKILLS = ['Java', 'Spring Boot', 'MySQL', 'Docker']

# 目标岗位 → 期望出现的技能关键词（验证 _infer_skills）
TARGET_SKILL_CASES = [
    ('Java开发工程师', 'Spring Boot'),
    ('Python后端', 'Django/Flask'),
    ('前端开发工程师', 'Vue.js/React'),
    ('数据分析师', 'Pandas'),
    ('算法工程师', 'PyTorch'),
    ('测试工程师', 'Selenium'),
    ('运维工程师', 'Kubernetes'),
    ('产品经理', 'Axure'),
    ('UI设计', 'Figma'),
    ('大数据开发', 'Hadoop'),
    ('网络安全工程师', '渗透测试'),
    ('未知岗位XYZ', 'Office'),
]

# ============================================================
# 二、JD 样例
# ============================================================
JD_JAVA = """岗位职责：
1. 负责后端服务的设计与开发，使用 Java / Spring Boot；
2. 熟悉 MySQL、Redis，了解微服务架构；
3. 有良好的沟通能力和团队协作精神。

任职要求：
- 本科及以上学历，计算机相关专业；
- 熟悉 Linux、Git，有 Docker 使用经验者优先。
"""

JD_FRONTEND = """岗位职责：负责公司 Web 产品的前端开发。
要求：
1. 精通 JavaScript / TypeScript，熟悉 Vue 或 React；
2. 熟悉 HTML/CSS，了解 Webpack 构建；
3. 有性能优化经验者优先。
"""

JD_EMPTY = ''

JD_NO_KEYWORDS = '我们希望找一个踏实、细心、有责任心的人。'

JD_LONG = ('岗位职责：负责后端开发，熟悉 Java、MySQL、Redis、Docker、Linux。\n' * 500)

JD_WITH_XSS = '要求熟悉 <script>alert(1)</script> 与 "Java" 开发，处理 5 万 QPS。'

# ============================================================
# 三、面试对话样例
# ============================================================
INTERVIEW_GOOD = [
    {'role': 'assistant', 'content': '请先做个自我介绍。'},
    {'role': 'user', 'content': '我是张三，计算机专业，做过校园二手交易平台，负责后端接口开发。'},
    {'role': 'assistant', 'content': '这个项目里你遇到的最大难点是什么？'},
    {'role': 'user', 'content': '订单并发时出现超卖，我用 Redis 分布式锁加库存预扣解决，压测后 QPS 从 200 提升到 800，错误率为 0。'},
    {'role': 'assistant', 'content': '如果让你重新设计，你会怎么改？'},
    {'role': 'user', 'content': '我会先做领域建模，把订单和库存拆成独立服务，再用消息队列削峰，同时补充幂等设计和监控告警。'},
]

INTERVIEW_WEAK = [
    {'role': 'assistant', 'content': '请先做个自我介绍。'},
    {'role': 'user', 'content': '没什么好说的。'},
    {'role': 'assistant', 'content': '能具体讲讲你的项目吗？'},
    {'role': 'user', 'content': '忘了。'},
]

INTERVIEW_EMPTY = []

INTERVIEW_UNPAIRED = [
    {'role': 'user', 'content': '我先说一句，没有对应的问题。'},
    {'role': 'assistant', 'content': '请介绍一个项目。'},
    {'role': 'assistant', 'content': '再问一个问题？'},
    {'role': 'user', 'content': '做过一个图书管理系统，用了 Java 和 MySQL。'},
]

# ============================================================
# 四、工厂函数
# ============================================================
def resume(base=None, **overrides):
    """取一份简历副本并可覆盖字段"""
    data = copy.deepcopy(RESUME_FULL if base is None else base)
    data.update(overrides)
    return data


def with_photo(**overrides):
    return resume(photo=PHOTO_DATA_URL, **overrides)


def interview(history=None):
    return copy.deepcopy(INTERVIEW_GOOD if history is None else history)


# 校验 API 返回结构时复用的字段清单
RESUME_TEXT_FIELDS = [
    'name', 'targetJob', 'phone', 'email', 'city',
    'school', 'degree', 'major', 'gradYear', 'gpa',
    'skills', 'selfEval', 'certificates',
]
