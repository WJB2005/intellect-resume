"""
前端静态检查（纯 Python，不需要浏览器/Node）。

这些测试不追求"像素级"验证，而是守住几条容易回归的底线：
  - 后端地址必须同源，不能写死 127.0.0.1
  - 所有用户/AI 内容渲染前必须转义
  - 证件照不能进入 AI 请求
  - 打印样式必须控制分页
  - 页面上引用的 id / 内联事件函数必须真实存在
  - 配置文件中不能出现真实密钥
"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests import support

FRONTEND = support.FRONTEND_DIR
PAGES = ('index.html', 'profile.html', 'login.html', 'register.html', 'home.html')
DYNAMIC_IDS = {'typingIndicator', 'userInfo', 'photoPreview'}


def read_page(name):
    with open(os.path.join(FRONTEND, name), encoding='utf-8') as handle:
        return handle.read()


class ApiBaseUrlTestCase(unittest.TestCase):
    def test_pages_use_same_origin(self):
        for page in ('index.html', 'profile.html', 'login.html', 'register.html'):
            with self.subTest(page=page):
                html = read_page(page)
                self.assertIn('location.origin', html, f'{page} 应使用同源地址')
                self.assertIn("location.protocol === 'file:'", html, f'{page} 应保留 file:// 回退')

    def test_no_hardcoded_localhost_api(self):
        for page in PAGES:
            with self.subTest(page=page):
                occurrences = [line for line in read_page(page).splitlines()
                               if '127.0.0.1:5001' in line]
                self.assertLessEqual(len(occurrences), 1, f'{page} 仍然写死了后端地址')
                for line in occurrences:
                    self.assertIn('location.protocol', line)


class EscapingTestCase(unittest.TestCase):
    def test_escape_helpers_defined(self):
        for page in ('index.html', 'profile.html'):
            with self.subTest(page=page):
                html = read_page(page)
                self.assertIn('const esc =', html)
                self.assertIn('const escLines =', html)
                self.assertIn('const safePhoto =', html)

    def test_resume_renderers_escape_fields(self):
        html = read_page('index.html')
        for func in ('renderClassic', 'renderModern', 'renderMinimal'):
            with self.subTest(func=func):
                start = html.index(f'function {func}(d)')
                end = html.index('function ', start + 10)
                body = html[start:end]
                self.assertIn('esc(d.name', body)
                self.assertIn('safePhoto(d.photo)', body)
                self.assertIn('escLines(e.description', body)
                self.assertIn('escLines(p.description', body)

    def test_ai_result_modals_escape(self):
        html = read_page('index.html')
        for snippet in ('esc(s)', 'esc(q.type', 'escLines(q.question',
                        'esc(dim.name)', 'esc(data.overall_comment',
                        'escLines(p.description'):
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, html)

    def test_interview_bubble_escaped(self):
        html = read_page('index.html')
        start = html.index('function appendBubble')
        body = html[start:start + 500]
        self.assertIn('escLines(text)', body)

    def test_profile_preview_escaped_and_field_names_fixed(self):
        html = read_page('profile.html')
        self.assertIn('esc(data.name', html)
        self.assertIn('esc(exp.role', html)
        self.assertIn('esc(exp.start', html)
        self.assertIn('escLines(proj.description', html)
        self.assertNotIn('exp.position', html)
        self.assertNotIn('exp.startDate', html)
        self.assertNotIn('exp.endDate', html)

    def test_no_dangerous_js_patterns(self):
        for page in PAGES:
            with self.subTest(page=page):
                html = read_page(page)
                self.assertNotIn('document.write(', html)
                self.assertIsNone(re.search(r'\beval\s*\(', html), f'{page} 使用了 eval')


class PrivacyTestCase(unittest.TestCase):
    def test_ai_calls_strip_photo(self):
        html = read_page('index.html')
        self.assertIn('function stripPhotoData', html)
        for path in ('/api/optimize', '/api/score', '/api/competitiveness',
                     '/api/interview-questions', '/api/match-jd'):
            with self.subTest(path=path):
                index = html.index(path)
                snippet = html[index:index + 260]
                self.assertIn('stripPhotoData', snippet, f'{path} 调用前未剥离照片')

    def test_interview_resume_stripped(self):
        html = read_page('index.html')
        self.assertIn('interviewResume = stripPhotoData(resume)', html)


class PrintAndUxTestCase(unittest.TestCase):
    def test_print_page_break_rules(self):
        html = read_page('index.html')
        self.assertIn('@media print', html)
        start = html.index('@media print')
        body = html[start:start + 4000]
        self.assertIn('break-inside: avoid', body)
        self.assertIn('page-break-inside: avoid', body)
        self.assertIn('width: 680px', body)

    def test_length_limits(self):
        html = read_page('index.html')
        for element in ('selfEval', 'jdText', 'interviewInput'):
            with self.subTest(element=element):
                match = re.search(r'id="%s"[^>]*maxlength="(\d+)"' % element, html)
                self.assertIsNotNone(match, f'{element} 缺少 maxlength')
                self.assertGreater(int(match.group(1)), 0)

    def test_draft_autosave_present(self):
        html = read_page('index.html')
        self.assertIn('resumeDraft', html)
        self.assertIn('saveDraftDebounced', html)
        self.assertIn('function restoreDraftIfAny', html)

    def test_debounce_preview(self):
        html = read_page('index.html')
        self.assertIn('const refreshPreview = debounce(', html)


class DomReferenceTestCase(unittest.TestCase):
    def test_all_referenced_ids_exist(self):
        for page in PAGES:
            html = read_page(page)
            ids = set(re.findall(r'id="([^"]+)"', html))
            refs = set(re.findall(r"getElementById\(['\"]([^'\"]+)['\"]\)", html))
            missing = sorted(refs - ids - DYNAMIC_IDS)
            with self.subTest(page=page):
                self.assertEqual(missing, [], f'{page} 引用了不存在的元素')

    def test_no_duplicate_ids(self):
        for page in PAGES:
            html = read_page(page)
            all_ids = re.findall(r'id="([^"]+)"', html)
            duplicates = sorted({item for item in all_ids if all_ids.count(item) > 1})
            with self.subTest(page=page):
                self.assertEqual(duplicates, [], f'{page} 存在重复 id')

    def test_inline_handlers_are_defined(self):
        builtin = {'window', 'event', 'alert', 'confirm', 'prompt', 'this', 'document', 'location'}
        for page in PAGES:
            html = read_page(page)
            funcs = set(re.findall(r'function\s+([A-Za-z_$][\w$]*)\s*\(', html))
            handlers = set(re.findall(
                r'on(?:click|change|input|blur|submit|keydown|keypress)="([A-Za-z_$][\w$]*)\(', html))
            undefined = sorted(h for h in handlers if h not in funcs and h not in builtin
                               and not h.startswith('if'))
            with self.subTest(page=page):
                self.assertEqual(undefined, [], f'{page} 内联事件调用了未定义的函数')


class NewFeatureUiTestCase(unittest.TestCase):
    """目标岗位自由输入、岗位面板、实习提示、项目上传"""

    def test_target_job_is_free_input(self):
        html = read_page('index.html')
        self.assertNotIn('jobSuggestions', html, '不应再限制为固定岗位下拉')
        self.assertNotIn('<datalist', html)
        self.assertIn('id="targetJob"', html)
        self.assertIn('maybeResearchJob()', html)
        self.assertIn('researchJob(', html)

    def test_job_profile_panel(self):
        html = read_page('index.html')
        for element_id in ('jobProfilePanel', 'jobProfileSummary', 'jobSkillChips',
                           'jobDuties', 'jobSources', 'btnResearchJob'):
            with self.subTest(id=element_id):
                self.assertIn(f'id="{element_id}"', html)
        self.assertIn('/api/job-research', html)
        self.assertIn('addSkillToResume', html)

    def test_experience_helpers(self):
        html = read_page('index.html')
        self.assertIn('insertSkillHint', html)
        self.assertIn('polishExperience', html)
        self.assertIn('/api/experience/polish', html)
        self.assertIn('expSkillHints', html)

    def test_project_upload_panel(self):
        html = read_page('index.html')
        for element_id in ('projFile', 'projFileStatus', 'projAnalyzeResult'):
            with self.subTest(id=element_id):
                self.assertIn(f'id="{element_id}"', html)
        self.assertIn('/api/project/analyze', html)
        self.assertIn('analyzeProjectFile', html)
        self.assertIn('.pdf', html)
        self.assertIn('.docx', html)

    def test_ui_says_no_fabrication(self):
        html = read_page('index.html')
        self.assertIn('不会替你编造', html)
        self.assertIn('文件里', html)
        self.assertIn('真实', html)


class ConfigSafetyTestCase(unittest.TestCase):
    def test_gitignore_covers_secrets(self):
        with open(os.path.join(support.PROJECT_ROOT, '.gitignore'), encoding='utf-8') as handle:
            ignored = handle.read()
        for pattern in ('.env', '*.db', '.jwt_secret'):
            self.assertIn(pattern, ignored)

    def test_env_example_has_no_real_key(self):
        with open(os.path.join(support.BACKEND_DIR, '.env.example'), encoding='utf-8') as handle:
            example = handle.read()
        self.assertIn('LLM_API_KEY=', example)
        key_lines = [line for line in example.splitlines()
                     if line.startswith('LLM_API_KEY=')]
        self.assertTrue(key_lines)
        for line in key_lines:
            value = line.split('=', 1)[1].strip()
            self.assertIn(value, ('your-api-key-here', 'your_api_key_here', ''))

    def test_readme_documents_correct_port(self):
        with open(os.path.join(support.PROJECT_ROOT, 'README.md'), encoding='utf-8') as handle:
            readme = handle.read()
        self.assertIn('5001', readme)
        self.assertNotIn('127.0.0.1:5000', readme)


class JavaScriptSyntaxTestCase(unittest.TestCase):
    """有 Node 时顺带做一次语法检查；没有就跳过"""

    def test_inline_scripts_parse(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('未安装 Node.js，跳过 JS 语法检查')

        for page in PAGES:
            html = read_page(page)
            for index, match in enumerate(re.finditer(r'(?s)<script>(.*?)</script>', html), start=1):
                with self.subTest(page=page, script=index):
                    handle, path = tempfile.mkstemp(suffix='.js')
                    try:
                        with os.fdopen(handle, 'w', encoding='utf-8') as file:
                            file.write(match.group(1))
                        result = subprocess.run([node, '--check', path],
                                                capture_output=True, text=True, timeout=30)
                        self.assertEqual(result.returncode, 0, result.stderr)
                    finally:
                        os.remove(path)


if __name__ == '__main__':
    unittest.main()
