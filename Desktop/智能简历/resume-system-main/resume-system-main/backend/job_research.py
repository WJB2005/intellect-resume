"""
岗位信息研究：输入岗位名称 → 联网搜索 → 大模型整理成结构化的岗位要求。

流程：
    1. 先查本地缓存（7 天有效），避免重复搜索/重复消耗额度
    2. 有搜索能力时联网搜索（Tavily / 博查 / Serper / Bing 网页，可选）
    3. 把搜索结果交给大模型，整理成 JSON：简介、技能要求、岗位职责、关键词
    4. 没有大模型或没有网络时，退化为本地岗位技能库（明确标注来源）

环境变量（都在 backend/.env 里配置）：
    SEARCH_PROVIDER   auto（默认）| tavily | bocha | serper | bing | off
    TAVILY_API_KEY / BOCHA_API_KEY / SERPER_API_KEY
    SEARCH_TIMEOUT    搜索超时秒数，默认 8

返回值结构：
    {
      "jobTitle": "Java开发工程师",
      "summary": "...",
      "skills": [{"name": "Java", "detail": "掌握集合/多线程", "weight": "必须"}],
      "responsibilities": ["负责后端服务开发", ...],
      "keywords": ["Java", "Spring Boot", ...],
      "sources": [{"title": "...", "url": "...", "snippet": "..."}],
      "mode": "web" | "knowledge" | "local",
      "modeText": "联网搜索 + AI 整理" / "AI 知识库（未联网）" / "本地岗位技能库",
      "updatedAt": "2026-12-01T20:00:00"
    }
"""

import json
import logging
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime

import db
import skills as skill_utils

logger = logging.getLogger('resume.job')

CACHE_TTL_DAYS = 7
MAX_SKILLS = 12
MAX_RESPONSIBILITIES = 6
MAX_SOURCES = 5
MAX_SNIPPET_CHARS = 300

MODE_TEXT = {
    'web': '联网搜索 + AI 整理',
    'knowledge': 'AI 知识库（本次未联网）',
    'local': '本地岗位技能库',
}


# ============================================================
# 一、联网搜索
# ============================================================
def _http_json(url, *, payload=None, headers=None, timeout=8):
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    request = urllib.request.Request(url, data=data, method='POST' if data else 'GET')
    request.add_header('User-Agent', 'Mozilla/5.0 (ResumeAssistant/1.0)')
    request.add_header('Accept', 'application/json')
    if data:
        request.add_header('Content-Type', 'application/json')
    for key, value in (headers or {}).items():
        request.add_header(key, value)

    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode('utf-8', errors='ignore') or '{}')


def _http_text(url, timeout=8):
    request = urllib.request.Request(url)
    request.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                                     '(KHTML, like Gecko) Chrome/120.0 Safari/537.36')
    request.add_header('Accept-Language', 'zh-CN,zh;q=0.9')
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode('utf-8', errors='ignore')


def _strip_tags(html):
    text = re.sub(r'<[^>]+>', '', html or '')
    text = text.replace('&nbsp;', ' ').replace('&amp;', '&').replace('&quot;', '"')
    text = text.replace('&#39;', "'").replace('&lt;', '<').replace('&gt;', '>')
    return re.sub(r'\s+', ' ', text).strip()


def _provider_name():
    provider = (os.getenv('SEARCH_PROVIDER') or 'auto').strip().lower()
    if provider != 'auto':
        return provider
    if os.getenv('TAVILY_API_KEY'):
        return 'tavily'
    if os.getenv('BOCHA_API_KEY'):
        return 'bocha'
    if os.getenv('SERPER_API_KEY'):
        return 'serper'
    return 'bing'


def search_web(query, limit=MAX_SOURCES):
    """联网搜索；任何异常都只记日志并返回空列表，不影响主流程"""
    provider = _provider_name()
    if provider == 'off':
        return []

    timeout = int(os.getenv('SEARCH_TIMEOUT', '8'))
    try:
        if provider == 'tavily':
            return _search_tavily(query, limit, timeout)
        if provider == 'bocha':
            return _search_bocha(query, limit, timeout)
        if provider == 'serper':
            return _search_serper(query, limit, timeout)
        return _search_bing(query, limit, timeout)
    except Exception as exc:
        logger.warning('搜索失败（provider=%s）：%s', provider, str(exc)[:200])
        return []


def _clean_results(items, limit):
    results = []
    for item in items or []:
        title = str(item.get('title') or '').strip()
        url = str(item.get('url') or '').strip()
        snippet = str(item.get('snippet') or '').strip()[:MAX_SNIPPET_CHARS]
        if not (title or snippet):
            continue
        results.append({'title': title[:120], 'url': url[:500], 'snippet': snippet})
        if len(results) >= limit:
            break
    return results


def _search_tavily(query, limit, timeout):
    key = os.getenv('TAVILY_API_KEY', '')
    data = _http_json('https://api.tavily.com/search', payload={
        'api_key': key,
        'query': query,
        'max_results': limit,
        'search_depth': 'basic',
        'include_answer': False,
    }, timeout=timeout)
    items = [{'title': item.get('title'), 'url': item.get('url'),
              'snippet': item.get('content')} for item in data.get('results', [])]
    return _clean_results(items, limit)


def _search_bocha(query, limit, timeout):
    key = os.getenv('BOCHA_API_KEY', '')
    data = _http_json('https://api.bochaai.com/v1/web-search', payload={
        'query': query,
        'count': limit,
        'summary': True,
    }, headers={'Authorization': f'Bearer {key}'}, timeout=timeout)

    pages = ((data.get('data') or {}).get('webPages') or {}).get('value') or []
    items = [{'title': page.get('name'), 'url': page.get('url'),
              'snippet': page.get('snippet') or page.get('summary')} for page in pages]
    return _clean_results(items, limit)


def _search_serper(query, limit, timeout):
    key = os.getenv('SERPER_API_KEY', '')
    data = _http_json('https://google.serper.dev/search', payload={'q': query, 'num': limit},
                      headers={'X-API-KEY': key}, timeout=timeout)
    items = [{'title': item.get('title'), 'url': item.get('link'),
              'snippet': item.get('snippet')} for item in data.get('organic', [])]
    return _clean_results(items, limit)


def _search_bing(query, limit, timeout):
    """无需 Key 的兜底方案：抓取 Bing 搜索结果页；解析失败就返回空"""
    url = 'https://cn.bing.com/search?' + urllib.parse.urlencode({
        'q': query, 'setlang': 'zh-CN', 'count': max(limit, 5),
    })
    html = _http_text(url, timeout=timeout)

    results = []
    for block in re.findall(r'<li class="b_algo".*?</li>', html, flags=re.S):
        title_match = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, flags=re.S)
        if not title_match:
            continue
        snippet_match = re.search(r'<p[^>]*>(.*?)</p>', block, flags=re.S)
        results.append({
            'title': _strip_tags(title_match.group(2))[:120],
            'url': title_match.group(1)[:500],
            'snippet': _strip_tags(snippet_match.group(1) if snippet_match else '')[:MAX_SNIPPET_CHARS],
        })
    return _clean_results(results, limit)


# ============================================================
# 二、整理成岗位画像
# ============================================================
def build_profile(agent, job_title, force=False):
    """入口：返回岗位画像（优先缓存）"""
    title = str(job_title or '').strip()[:60]
    if not title:
        raise ValueError('请先填写目标岗位')

    if not force:
        cached = db.get_job_profile(title, ttl_days=CACHE_TTL_DAYS)
        if cached:
            return cached

    sources = search_web(f'{title} 岗位要求 技能 职责 招聘')
    profile = None

    if getattr(agent, 'use_llm', False) and getattr(agent, 'client', None):
        profile = _summarize_with_llm(agent, title, sources)

    if profile is None:
        profile = _rules_profile(agent, title)

    profile['sources'] = sources[:MAX_SOURCES]
    profile.setdefault('jobTitle', title)
    profile['modeText'] = MODE_TEXT.get(profile.get('mode'), '')
    profile['updatedAt'] = datetime.now().isoformat(timespec='seconds')

    db.save_job_profile(title, profile, profile.get('mode', 'local'))
    return profile


def _summarize_with_llm(agent, title, sources):
    system = """你是招聘信息分析助手。请根据给定的岗位名称和搜索片段，整理这个岗位的通用要求。

要求：
1. 只输出纯 JSON，不要 markdown、不要解释
2. skills 6-12 项，优先列出技术/工具/证书等硬性要求，weight 取"必须"或"加分"
3. detail 写 1 句话说明该技能要掌握到什么程度（不要编造具体公司信息）
4. responsibilities 3-6 条，是岗位职责，不是候选人经历
5. 如果搜索片段为空或明显无关，就基于行业通用认知整理，不要编造具体公司/薪资
6. 不要输出"要求中的技能由..."这类废话

输出格式：
{"summary":"80字以内的岗位概述","skills":[{"name":"Java","detail":"掌握集合/多线程，能开发后端服务","weight":"必须"}],"responsibilities":["负责后端接口设计与开发"],"keywords":["Java","Spring Boot"]}"""

    evidence = ''
    if sources:
        lines = []
        for index, item in enumerate(sources[:MAX_SOURCES], start=1):
            title = item.get('title', '')
            url = item.get('url', '')
            head = f'[{index}] {title}' + (f'（{url}）' if url else '')
            lines.append(f'{head}\n{item.get("snippet", "")}')
        evidence = '\n\n'.join(lines)
        user = f'岗位名称：{title}\n\n搜索结果片段：\n{evidence}\n\n请整理该岗位要求。'
    else:
        user = f'岗位名称：{title}\n\n（本次没有可用的联网搜索结果，请基于行业通用认知整理。）'

    text = agent._call_llm(system, user, max_tokens=900, temperature=0.3, json_mode=True)
    if not text:
        return None

    data = agent._parse_json_response(text)
    if not isinstance(data, dict):
        return None

    profile = _normalize_profile(agent, title, data)
    profile['mode'] = 'web' if sources else 'knowledge'
    return profile


def _normalize_profile(agent, title, data):
    raw_skills = data.get('skills') or []
    skill_items = []
    seen = set()

    for item in raw_skills:
        if isinstance(item, dict):
            name = skill_utils.canonical_skill(item.get('name', ''))
            detail = str(item.get('detail') or '').strip()[:80]
            weight = str(item.get('weight') or '').strip()
        else:
            name = skill_utils.canonical_skill(item)
            detail, weight = '', ''

        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)

        if not detail:
            # 词典里有的技能补一句通用说明，避免前端只有干巴巴的名字
            lines = agent._detail_skills([name], title).split('\n')
            detail = lines[0].split('：', 1)[-1][:80] if lines else ''
        if weight not in ('必须', '加分'):
            weight = '必须' if len(skill_items) < 6 else '加分'

        skill_items.append({'name': name, 'detail': detail, 'weight': weight})
        if len(skill_items) >= MAX_SKILLS:
            break

    responsibilities = [
        str(item).strip()[:80] for item in (data.get('responsibilities') or [])
        if str(item).strip()
    ][:MAX_RESPONSIBILITIES]

    keywords = skill_utils.normalize_skill_list(data.get('keywords') or [n['name'] for n in skill_items],
                                                limit=MAX_SKILLS)

    summary = str(data.get('summary') or '').strip()[:160]
    if not summary:
        names = '、'.join(item['name'] for item in skill_items[:5])
        summary = f'{title}岗位通常要求掌握 {names} 等技能。' if names else f'{title}岗位要求。'

    return {
        'jobTitle': title,
        'summary': summary,
        'skills': skill_items,
        'responsibilities': responsibilities,
        'keywords': keywords,
    }


def _rules_profile(agent, title):
    """没有大模型时的兜底：用内置岗位技能库 + 通用职责模板"""
    raw_skills = agent._infer_skills(title)
    names = skill_utils.normalize_skill_list(raw_skills, limit=MAX_SKILLS)

    details = agent._detail_skills(names, title).split('\n')
    skill_items = []
    for index, name in enumerate(names):
        detail = ''
        if index < len(details) and '：' in details[index]:
            detail = details[index].split('：', 1)[1].strip()[:80]
        skill_items.append({
            'name': name,
            'detail': detail,
            'weight': '必须' if index < 5 else '加分',
        })

    responsibilities = [
        f'负责{title}相关的功能设计、开发与维护',
        f'与产品、测试、设计协作，推动{title}需求按期交付',
        '编写技术文档与单元测试，保证代码质量',
        '持续优化性能与稳定性，排查线上问题',
    ]

    keywords = [item['name'] for item in skill_items]
    summary = (f'本地岗位技能库：{title}通常要求掌握 ' + '、'.join(keywords[:6]) + ' 等技能。'
               if keywords else f'{title}岗位要求。')

    return {
        'mode': 'local',
        'jobTitle': title,
        'summary': summary,
        'skills': skill_items,
        'responsibilities': responsibilities,
        'keywords': keywords,
    }


# ============================================================
# 三、给实习经历用的写作提示
# ============================================================
def experience_hints(profile):
    """
    把岗位技能转成"实习中可以写什么"的提示。
    只做提示，不代表用户真的做过；前端必须让用户自己确认/修改。
    """
    if not profile:
        return []

    hints = []
    for item in (profile.get('skills') or [])[:8]:
        name = item.get('name', '')
        detail = item.get('detail', '')
        if not name:
            continue
        hints.append({
            'name': name,
            'weight': item.get('weight', ''),
            'hint': f'如果做过与 {name} 相关的功能，可以写清：做了什么、用了哪些接口/模块、结果如何'
                    + (f'（参考：{detail}）' if detail else ''),
        })
    return hints
