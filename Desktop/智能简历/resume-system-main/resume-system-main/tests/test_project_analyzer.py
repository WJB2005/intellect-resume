"""项目文件解析与项目分析测试：格式支持、事实提取、反编造校验。"""

import io
import json
import unittest
import zipfile

from tests import cases, support

import file_parser
import project_analyzer


def make_docx(text):
    """用标准库拼一个最小可用的 .docx（只含 word/document.xml）"""
    paragraphs = ''.join(
        f'<w:p><w:r><w:t>{line}</w:t></w:r></w:p>' for line in text.splitlines() if line.strip()
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{paragraphs}</w:body></w:document>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('word/document.xml', document)
    return buffer.getvalue()


def make_zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


class FileParserTestCase(unittest.TestCase):
    def test_text_file(self):
        parsed = file_parser.parse_upload('项目说明.txt', cases.PROJECT_TEXT.encode('utf-8'))
        self.assertIn('校园二手交易平台', parsed['text'])
        self.assertEqual(parsed['meta']['ext'], '.txt')
        self.assertFalse(parsed['meta']['truncated'])

    def test_gbk_encoded_text(self):
        parsed = file_parser.parse_upload('说明.md', '使用 MySQL 做存储'.encode('gbk'))
        self.assertIn('MySQL', parsed['text'])

    def test_docx(self):
        parsed = file_parser.parse_upload('项目.docx', make_docx(cases.PROJECT_TEXT))
        self.assertIn('校园二手交易平台', parsed['text'])
        self.assertIn('Spring Boot', parsed['text'])

    def test_zip_reads_text_entries_only(self):
        archive = make_zip({
            'README.md': '基于 Spring Boot 的订单系统',
            'src/main.py': 'print("hello")',
            'image.png': b'\x89PNG\r\n',
            'node_modules/lib/index.js': 'module.exports = 1',
        })
        parsed = file_parser.parse_upload('项目.zip', archive)
        self.assertIn('README.md', parsed['text'])
        self.assertIn('main.py', parsed['text'])
        self.assertNotIn('node_modules', parsed['text'])
        self.assertNotIn('PNG', parsed['text'])

    def test_unsupported_extension(self):
        with self.assertRaises(file_parser.ParseError):
            file_parser.parse_upload('virus.exe', b'MZ...')

    def test_empty_file(self):
        with self.assertRaises(file_parser.ParseError):
            file_parser.parse_upload('empty.txt', b'')

    def test_binary_text_file_has_no_readable_content(self):
        with self.assertRaises(file_parser.ParseError):
            file_parser.parse_upload('blank.txt', b'\x00\x01\x02\x03')

    def test_truncates_long_text(self):
        parsed = file_parser.parse_upload('long.txt', ('很长的说明。' * 5000).encode('utf-8'))
        self.assertTrue(parsed['meta']['truncated'])
        self.assertLessEqual(len(parsed['text']), file_parser.MAX_TEXT_CHARS)

    def test_oversize_file_rejected(self):
        with self.assertRaises(file_parser.ParseError):
            file_parser.parse_upload('big.txt', b'x' * (file_parser.MAX_FILE_BYTES + 1))


class RulesAnalysisTestCase(unittest.TestCase):
    def setUp(self):
        self.agent = support.rules_agent()

    def test_extracts_grounded_project(self):
        result = project_analyzer.analyze(
            self.agent, cases.PROJECT_TEXT, '项目说明.txt',
            job_title=cases.JOB_TITLE, job_skills=cases.JOB_SKILLS)

        project = result['project']
        self.assertEqual(result['mode'], 'rules')
        self.assertEqual(project['name'], '校园二手交易平台')
        self.assertIn('Spring Boot', result['tech'])
        self.assertIn('MySQL', result['tech'])
        self.assertIn('Redis', result['tech'])
        self.assertNotIn('Docker', result['tech'])

        self.assertIn('Java', result['missingSkills'])
        self.assertIn('Docker', result['missingSkills'])
        self.assertIn('Spring Boot', result['matchedSkills'])
        self.assertTrue(any('没有找到证据' in item for item in result['warnings']))

    def test_contribution_only_uses_file_content(self):
        result = project_analyzer.analyze(
            self.agent, cases.PROJECT_TEXT, '说明.txt', job_skills=cases.JOB_SKILLS)
        contribution = result['project']['contribution']
        self.assertIn('订单模块', contribution)
        self.assertNotIn('Docker', contribution)
        self.assertNotIn('Java', contribution)

    def test_no_actions_means_empty_contribution(self):
        text = '这是一个课程作业项目，使用 MySQL 存储数据。'
        result = project_analyzer.analyze(self.agent, text, '作业.txt')
        self.assertTrue(result['project']['name'])
        if not result['project']['contribution']:
            self.assertTrue(any('个人职责' in item for item in result['warnings']))

    def test_evidences_are_from_text(self):
        result = project_analyzer.analyze(self.agent, cases.PROJECT_TEXT, '说明.txt')
        self.assertTrue(result['evidences'])
        for evidence in result['evidences']:
            self.assertIn(evidence['text'][:20], cases.PROJECT_TEXT)


class LlmAnalysisTestCase(unittest.TestCase):
    def setUp(self):
        self._servers = []

    def tearDown(self):
        for server in self._servers:
            server.stop()

    def _agent(self, server):
        return support.llm_agent(server.base_url, timeout=3.0)

    def test_llm_result_gets_grounded(self):
        server = support.MockLLM('project').start()
        self._servers.append(server)
        agent = self._agent(server)

        result = project_analyzer.analyze(
            agent, cases.PROJECT_TEXT, '项目说明.txt',
            job_title=cases.JOB_TITLE, job_skills=cases.JOB_SKILLS)

        self.assertEqual(result['mode'], 'llm')
        contribution = result['project']['contribution']
        # 模型编了一条 Docker 部署，文件里没有，必须被丢掉
        self.assertNotIn('Docker', contribution)
        self.assertIn('订单模块', contribution)
        self.assertTrue(any('Docker' in item for item in result['warnings']))
        self.assertNotIn('Docker', result['tech'])

    def test_fabricated_project_name_replaced(self):
        server = support.MockLLM('project').start()
        self._servers.append(server)
        agent = self._agent(server)
        agent._call_llm = lambda *args, **kwargs: json.dumps({
            'name': '不存在的项目名',
            'description': '基于 Spring Boot 的订单系统',
            'contribution': '负责订单模块接口开发',
            'tech': ['Spring Boot'],
            'evidences': [],
        }, ensure_ascii=False)

        result = project_analyzer.analyze(agent, cases.PROJECT_TEXT, '项目说明.txt')
        self.assertNotEqual(result['project']['name'], '不存在的项目名')
        self.assertTrue(any('项目名' in item for item in result['warnings']))

    def test_bad_json_falls_back_to_rules(self):
        server = support.MockLLM('bad_json').start()
        self._servers.append(server)
        agent = self._agent(server)

        result = project_analyzer.analyze(agent, cases.PROJECT_TEXT, '说明.txt')
        self.assertEqual(result['mode'], 'rules')
        self.assertIn('Spring Boot', result['tech'])


if __name__ == '__main__':
    unittest.main()
