"""新增功能的接口测试：岗位研究、项目文件分析、实习描述润色。"""

import json
import unittest

from tests import cases, support


class JobResearchApiTestCase(unittest.TestCase):
    def setUp(self):
        self.client = support.new_client()
        self.ip = {'X-Forwarded-For': support.unique_ip()}

    def test_research_returns_profile_and_hints(self):
        response = self.client.post('/api/job-research',
                                    json={'jobTitle': cases.JOB_TITLE},
                                    headers=self.ip)
        body = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(body['success'])
        self.assertEqual(body['mode'], 'local')
        self.assertTrue(body['data']['skills'])
        self.assertTrue(body['hints'])
        self.assertIn('modeText', body['data'])

    def test_empty_title_rejected(self):
        response = self.client.post('/api/job-research', json={'jobTitle': '  '}, headers=self.ip)
        self.assertEqual(response.status_code, 400)

    def test_force_refresh(self):
        payload = {'jobTitle': '数据分析师', 'force': True}
        first = self.client.post('/api/job-research', json=payload, headers=self.ip).get_json()
        second = self.client.post('/api/job-research', json=payload, headers=self.ip).get_json()
        self.assertTrue(first['success'])
        self.assertTrue(second['success'])
        self.assertEqual(first['data']['jobTitle'], second['data']['jobTitle'])


class ProjectAnalyzeApiTestCase(unittest.TestCase):
    def setUp(self):
        self.client = support.new_client()

    def test_upload_text_file(self):
        response = support.upload_project(
            self.client, '项目说明.txt', cases.PROJECT_TEXT.encode('utf-8'),
            job_title=cases.JOB_TITLE, job_skills=cases.JOB_SKILLS)
        body = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(body['success'])
        self.assertEqual(body['mode'], 'rules')
        project = body['data']['project']
        self.assertEqual(project['name'], '校园二手交易平台')
        self.assertIn('Spring Boot', body['data']['matchedSkills'])
        self.assertIn('Docker', body['data']['missingSkills'])
        self.assertGreater(body['meta']['chars'], 0)

    def test_missing_file(self):
        response = self.client.post('/api/project/analyze', data={},
                                    content_type='multipart/form-data')
        self.assertEqual(response.status_code, 400)

    def test_unsupported_file_type(self):
        response = support.upload_project(self.client, 'tool.exe', b'MZ\x90\x00')
        self.assertEqual(response.status_code, 400)
        self.assertIn('不支持', response.get_json()['error'])

    def test_empty_file(self):
        response = support.upload_project(self.client, 'empty.txt', b'')
        self.assertEqual(response.status_code, 400)

    def test_job_skills_can_be_comma_string(self):
        response = self.client.post(
            '/api/project/analyze',
            data={
                'file': (__import__('io').BytesIO(cases.PROJECT_TEXT.encode('utf-8')), '说明.md'),
                'jobTitle': cases.JOB_TITLE,
                'jobSkills': 'Java, Spring Boot, Redis',
            },
            content_type='multipart/form-data')
        body = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertIn('Spring Boot', body['data']['matchedSkills'])


class ExperiencePolishApiTestCase(unittest.TestCase):
    def setUp(self):
        self.client = support.new_client()
        self.ip = {'X-Forwarded-For': support.unique_ip()}

    def test_polish_rules_mode_keeps_original(self):
        original = '我负责订单模块接口开发，用了 Spring Boot。'
        response = self.client.post('/api/experience/polish', json={
            'text': original,
            'jobTitle': cases.JOB_TITLE,
            'skills': ['Java', 'Spring Boot'],
        }, headers=self.ip)
        body = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body['mode'], 'rules')
        self.assertEqual(body['data']['text'], original)
        self.assertIn('notice', body['data'])

    def test_empty_text_rejected(self):
        response = self.client.post('/api/experience/polish', json={'text': ''}, headers=self.ip)
        self.assertEqual(response.status_code, 400)


if __name__ == '__main__':
    unittest.main()
