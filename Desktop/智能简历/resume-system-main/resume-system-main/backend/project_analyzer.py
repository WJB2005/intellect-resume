"""
项目文件分析：从用户上传的项目文件里提取"真实存在"的项目信息，并对照岗位技能。

核心约束（对应需求"生成时不要生成项目里没有的东西"）：
  1. 只使用文件里出现过的技术、功能、数据
  2. 大模型生成后还要过一遍「事实校验」：提到但文件里没有的技术，整句丢弃并提示
  3. 文件里找不到证据就留空，不猜测、不补全

返回结构：
    {
      "project": {"name": "...", "description": "...", "contribution": "..."},
      "tech": ["Java", "MySQL"],
      "matchedSkills": ["Java"],
      "missingSkills": ["Redis"],
      "evidences": [{"text": "原文句子", "skills": ["Java"]}],
      "warnings": ["..."],
      "mode": "llm" | "rules",
      "fileName": "xxx.docx",
      "charCount": 1234
    }
"""

import os
import re

import skills as skill_utils

MAX_PROMPT_CHARS = 6000
MAX_CONTRIBUTION_LINES = 4

ACTION_WORDS = ('负责', '实现', '开发', '设计', '搭建', '优化', '完成', '参与',
                '重构', '部署', '测试', '主导', '独立', '编写', '接入', '维护')

# 更像"个人做了什么"的句子开头（优先采用）
START_WORDS = ('我', '本人', '负责', '参与', '主导', '独立', '完成', '使用', '通过',
               '优化', '设计', '开发', '实现', '搭建', '编写', '接入', '部署', '维护', '测试')


def analyze(agent, text, filename, job_title='', job_skills=None):
    """分析项目文件；优先大模型，不可用时走规则抽取"""
    text = str(text or '')
    job_skills = skill_utils.normalize_skill_list(job_skills or [], limit=20)
    found = skill_utils.find_skills(text)

    base = _rules_result(text, filename, found)
    warnings = list(base['warnings'])
    result = base
    mode = 'rules'

    if getattr(agent, 'use_llm', False) and getattr(agent, 'client', None):
        llm_result = _analyze_with_llm(agent, text, filename, job_title, job_skills, found)
        if llm_result is not None:
            result, ground_warnings = _ground_and_clean(llm_result, text, filename, found, base)
            warnings.extend(ground_warnings)
            mode = 'llm'

    matched = [name for name in job_skills if name.lower() in {f.lower() for f in found}]
    missing = [name for name in job_skills if name.lower() not in {f.lower() for f in found}]

    if missing:
        warnings.append('以下岗位技能在项目文件里没有找到证据，已不会写进简历：' + '、'.join(missing))

    return {
        'project': result['project'],
        'tech': found,
        'matchedSkills': matched,
        'missingSkills': missing,
        'evidences': result['evidences'][:6],
        'warnings': _dedupe(warnings),
        'mode': mode,
        'fileName': filename,
        'charCount': len(text),
    }


# ============================================================
# 规则抽取
# ============================================================
def _rules_result(text, filename, found):
    warnings = []
    name = _guess_name(text, filename)

    sentences = _split_sentences(text)
    description = _pick_description(sentences, name)
    contribution_lines = _pick_contribution(sentences, found)

    if not contribution_lines:
        warnings.append('文件里没有找到"谁做了什么"的描述，个人职责已留空，请自己补充')

    return {
        'project': {
            'name': name,
            'description': description,
            'contribution': '\n'.join(contribution_lines),
        },
        'evidences': _build_evidences(sentences, found),
        'warnings': warnings,
    }


def _guess_name(text, filename):
    stem = os.path.splitext(os.path.basename(str(filename or '')))[0]
    stem = re.sub(r'[-_]+', ' ', stem).strip()

    for line in text.split('\n')[:8]:
        line = line.strip().lstrip('#').strip()
        if 2 <= len(line) <= 30 and not re.search(r'[。！？!?：:]', line):
            return line

    return stem[:40] or '项目'


def _split_sentences(text):
    text = re.sub(r'```.*?```', ' ', text, flags=re.S)   # 代码块太长，先去掉
    text = re.sub(r'^\s*[-*+]\s+', '', text, flags=re.M)  # 列表符号
    parts = re.split(r'(?<=[。！？!?；;\n])', text)
    sentences = []
    for part in parts:
        line = re.sub(r'\s+', ' ', part).strip(' -—·•\t')
        if 8 <= len(line) <= 200:
            sentences.append(line)
    return sentences[:120]


def _pick_description(sentences, name=''):
    picked = []
    total = 0
    for sentence in sentences:
        if sentence.startswith(('#', '//', '/*', '#')):
            continue
        # 第一行通常就是项目名，别在简介里重复一遍
        if name and sentence.strip(' ：:') == name:
            continue
        picked.append(sentence.rstrip('。；;，,'))
        total += len(sentence)
        if len(picked) >= 3 or total >= 120:
            break
    description = '；'.join(picked)[:160]
    return description


def _pick_contribution(sentences, found):
    """优先挑"我/负责/使用……"这类个人动作句；一条都没有时再放宽条件"""
    primary = _collect_contribution(sentences, found, require_start=True)
    if primary:
        return primary
    return _collect_contribution(sentences, found, require_start=False)


def _collect_contribution(sentences, found, require_start):
    lines = []
    lowered_skills = {name.lower() for name in found}

    for sentence in sentences:
        if len(lines) >= MAX_CONTRIBUTION_LINES:
            break
        starts_with_action = sentence.startswith(START_WORDS)
        has_action_word = any(word in sentence for word in ACTION_WORDS)
        if require_start:
            if not starts_with_action:
                continue
        elif not (starts_with_action or has_action_word):
            continue
        mentioned = {name.lower() for name in skill_utils.find_skills(sentence)}
        if mentioned and not mentioned <= lowered_skills:
            continue
        text = sentence.strip('。；;，,').strip()
        if len(text) > 60:
            text = text[:60]
        if text and text not in lines:
            lines.append(text)

    return lines


def _build_evidences(sentences, found):
    evidences = []
    for sentence in sentences:
        skills = skill_utils.find_skills(sentence)
        if not skills:
            continue
        evidences.append({'text': sentence[:120], 'skills': skills})
        if len(evidences) >= 6:
            break
    return evidences


# ============================================================
# 大模型抽取
# ============================================================
def _analyze_with_llm(agent, text, filename, job_title, job_skills, found):
    system = f"""你是严谨的简历助手，只负责把"项目文件"整理成项目经历，绝对不能编造。

目标岗位：{job_title or '未填写'}
该岗位要求（仅用于判断重点，不代表项目里一定具备）：{'、'.join(job_skills) or '未提供'}

硬性规则：
1. 只能使用文件内容中明确出现的技术、功能、模块、数据
2. 文件里没写的技术、功能、指标一律不许出现；不确定就留空
3. description 是对项目的客观介绍，不超过 120 字，不要写"我认为/我认为该项目"这类主观评价
4. contribution 写"个人在这个项目里做了什么"，2-4 条，每条一行，以动词开头，不超过 50 字；
   只有文件里能看出负责内容时才写，看不出来就返回空字符串
5. 不要输出 markdown，不要解释，只输出 JSON

输出格式（纯 JSON）：
{{"name":"项目名","description":"项目简介","contribution":"第一条\\n第二条","tech":["Java","MySQL"],"evidences":[{{"text":"原文中的句子","skills":["Java"]}}]}}"""

    clipped = text[:MAX_PROMPT_CHARS]
    user = f'文件名：{filename}\n\n文件内容：\n{clipped}\n\n请严格按规则整理项目经历。'

    reply = agent._call_llm(system, user, max_tokens=1200, temperature=0.2, json_mode=True)
    if not reply:
        return None

    data = agent._parse_json_response(reply)
    if not isinstance(data, dict):
        return None

    project = data.get('project') if isinstance(data.get('project'), dict) else data
    name = str(project.get('name') or '').strip()[:40]
    description = str(project.get('description') or '').strip()[:200]
    contribution = project.get('contribution')
    if isinstance(contribution, list):
        contribution = '\n'.join(str(item) for item in contribution)
    contribution = str(contribution or '').strip()[:400]

    evidences = []
    for item in data.get('evidences') or []:
        if isinstance(item, dict) and item.get('text'):
            evidences.append({
                'text': str(item['text'])[:120],
                'skills': skill_utils.find_skills(str(item['text'])),
            })

    tech = skill_utils.normalize_skill_list(data.get('tech') or [], limit=20)

    return {
        'project': {'name': name, 'description': description, 'contribution': contribution},
        'tech': tech,
        'evidences': evidences,
    }


def _ground_and_clean(llm_result, text, filename, found, fallback):
    """事实校验：文件里没有的技术，相关句子整句丢掉"""
    warnings = []
    source = text.lower()
    found_lower = {name.lower() for name in found}

    project = dict(llm_result.get('project') or {})
    name = str(project.get('name') or '').strip()

    # 项目名：文件里找不到就用文件名，避免模型自己起名
    if name and name.lower() not in source and name != fallback['project']['name']:
        warnings.append(f'模型给出的项目名「{name}」在文件里找不到依据，已改用文件名')
        name = fallback['project']['name']
    project['name'] = name or fallback['project']['name']

    description, dropped = _filter_ungrounded(
        project.get('description', ''), found_lower, fallback['project']['description'])
    if dropped:
        warnings.append('项目简介里提到文件没写过的技能，已删除：' + '、'.join(sorted(set(dropped))))
    project['description'] = description

    kept_lines = []
    dropped_skills = []
    for line in str(project.get('contribution', '')).split('\n'):
        line = line.strip(' -—·•\t')
        if not line:
            continue
        mentioned = {item.lower() for item in skill_utils.find_skills(line)}
        ungrounded = mentioned - found_lower
        if ungrounded:
            dropped_skills.extend(ungrounded)
            continue
        kept_lines.append(line[:60])
        if len(kept_lines) >= MAX_CONTRIBUTION_LINES:
            break

    if dropped_skills:
        warnings.append('个人职责里提到文件没写过的技能，已删除相关条目：' + '、'.join(sorted(set(dropped_skills))))
    if not kept_lines:
        warnings.append('模型没有给出可靠的个人职责，已改用文件原文里的动作描述')

    project['contribution'] = '\n'.join(kept_lines) or fallback['project']['contribution']

    # 证据只保留原文里确实存在的句子
    evidences = []
    for item in llm_result.get('evidences') or []:
        snippet = str(item.get('text') or '').strip()
        normalized = re.sub(r'\s+', ' ', snippet).lower()
        if not snippet or normalized not in re.sub(r'\s+', ' ', source):
            continue
        evidences.append({'text': snippet[:120], 'skills': skill_utils.find_skills(snippet)})
    if not evidences:
        evidences = fallback['evidences']

    return {
        'project': project,
        'evidences': evidences,
    }, warnings


def _filter_ungrounded(text, found_lower, fallback_text):
    kept = []
    dropped = []
    for sentence in re.split(r'(?<=[。；;！？!?\n])', str(text)):
        sentence = sentence.strip()
        if not sentence:
            continue
        mentioned = {item.lower() for item in skill_utils.find_skills(sentence)}
        ungrounded = mentioned - found_lower
        if ungrounded:
            dropped.extend(ungrounded)
            continue
        kept.append(sentence)

    cleaned = ''.join(kept).strip()[:160]
    if not cleaned:
        return fallback_text, dropped
    return cleaned, dropped


def _dedupe(items):
    seen = set()
    result = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result
