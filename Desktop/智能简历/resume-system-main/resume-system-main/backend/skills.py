"""
技能词典与匹配工具。

被 job_research（岗位要求）与 project_analyzer（项目文件分析）共用：
  - 从一段文本里找出「确实出现过」的技术名词（严格匹配，宁缺毋滥）
  - 规范技能名，方便和岗位技能求交集
"""

import re

# (规范名, 别名列表)；别名按小写匹配
TECH_SKILLS = [
    ('Java', ['java']),
    ('Python', ['python']),
    ('C++', ['c++', 'cpp']),
    ('C#', ['c#', 'csharp']),
    ('C', ['c语言']),
    ('Go', ['golang', 'go语言']),
    ('JavaScript', ['javascript', 'js']),
    ('TypeScript', ['typescript', 'ts']),
    ('HTML/CSS', ['html', 'css', 'html5', 'css3']),
    ('Vue', ['vue', 'vue.js', 'vuejs']),
    ('React', ['react', 'react.js']),
    ('Node.js', ['node.js', 'nodejs', 'node']),
    ('Spring Boot', ['spring boot', 'springboot']),
    ('Spring Cloud', ['spring cloud', 'springcloud']),
    ('Spring', ['spring']),
    ('MyBatis', ['mybatis']),
    ('Django', ['django']),
    ('Flask', ['flask']),
    ('MySQL', ['mysql']),
    ('PostgreSQL', ['postgresql', 'postgres']),
    ('Redis', ['redis']),
    ('MongoDB', ['mongodb', 'mongo']),
    ('SQL', ['sql']),
    ('Linux', ['linux']),
    ('Git', ['git']),
    ('Docker', ['docker']),
    ('Kubernetes', ['kubernetes', 'k8s']),
    ('Hadoop', ['hadoop']),
    ('Spark', ['spark']),
    ('Hive', ['hive']),
    ('Kafka', ['kafka']),
    ('Elasticsearch', ['elasticsearch', 'es搜索']),
    ('Nginx', ['nginx']),
    ('MQTT', ['mqtt']),
    ('STM32', ['stm32']),
    ('PyTorch', ['pytorch']),
    ('TensorFlow', ['tensorflow']),
    ('Scikit-learn', ['scikit-learn', 'sklearn']),
    ('Pandas', ['pandas']),
    ('NumPy', ['numpy']),
    ('OpenCV', ['opencv']),
    ('Figma', ['figma']),
    ('Photoshop', ['photoshop', 'ps']),
    ('Selenium', ['selenium']),
    ('JMeter', ['jmeter']),
    ('Jenkins', ['jenkins']),
    ('Maven', ['maven']),
    ('Gradle', ['gradle']),
    ('RESTful API', ['restful', 'rest api', 'rest接口']),
    ('微信小程序', ['微信小程序', 'miniprogram']),
    ('Unity', ['unity']),
    ('Unreal Engine', ['unreal']),
    ('微服务', ['微服务']),
    ('分布式', ['分布式']),
    ('高并发', ['高并发']),
    ('机器学习', ['机器学习']),
    ('深度学习', ['深度学习']),
    ('自然语言处理', ['自然语言处理', 'nlp']),
    ('计算机视觉', ['计算机视觉', 'cv']),
    ('数据分析', ['数据分析']),
    ('数据挖掘', ['数据挖掘']),
    ('需求分析', ['需求分析']),
    ('产品设计', ['产品设计']),
    ('项目管理', ['项目管理']),
    ('单元测试', ['单元测试']),
    ('性能优化', ['性能优化']),
]

_ALIAS_INDEX = {}
for canonical, aliases in TECH_SKILLS:
    for alias in aliases:
        _ALIAS_INDEX[alias.lower()] = canonical

# ASCII 别名需要词边界，避免 go 命中 google、c 命中 abc
_ASCII_CACHE = {}


def _ascii_pattern(alias):
    if alias not in _ASCII_CACHE:
        _ASCII_CACHE[alias] = re.compile(
            r'(?<![A-Za-z0-9+#.])' + re.escape(alias) + r'(?![A-Za-z0-9+#])',
            re.IGNORECASE,
        )
    return _ASCII_CACHE[alias]


def _is_ascii(text):
    return all(ord(ch) < 128 for ch in text)


def find_skills(text, limit=40):
    """返回文本中【确实出现】的规范技能名（按出现顺序、去重）"""
    if not text:
        return []

    lowered = str(text).lower()
    found = []
    seen = set()

    for alias, canonical in _ALIAS_INDEX.items():
        if canonical in seen:
            continue
        if _is_ascii(alias):
            hit = bool(_ascii_pattern(alias).search(lowered))
        else:
            hit = alias in lowered
        if hit:
            found.append(canonical)
            seen.add(canonical)
            if len(found) >= limit:
                break

    # 避免父子技能重复：有 Spring Boot / Cloud 时不再单列 Spring
    if 'Spring' in found and ('Spring Boot' in found or 'Spring Cloud' in found):
        found.remove('Spring')

    return found


def split_skill_name(item):
    """把 "Java：掌握集合" 这类写法拆出技能名"""
    text = str(item or '').strip()
    if not text:
        return ''
    return re.split(r'[：:]', text, maxsplit=1)[0].strip()


def canonical_skill(item):
    """把一个技能项规范成词典里的名字；词典里没有就返回原名字"""
    name = split_skill_name(item)
    if not name:
        return ''
    lowered = name.lower()
    if lowered in _ALIAS_INDEX:
        return _ALIAS_INDEX[lowered]
    for alias, canonical in _ALIAS_INDEX.items():
        if name == canonical:
            return canonical
    return name


def normalize_skill_list(items, limit=20):
    """输入字符串或列表，输出规范、去重、保序的技能名列表"""
    if items is None:
        return []
    if isinstance(items, str):
        raw = re.split(r'[\n;；,，、]+', items)
    else:
        raw = list(items)

    result = []
    seen = set()
    for item in raw:
        name = canonical_skill(item)
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(name)
        if len(result) >= limit:
            break
    return result
