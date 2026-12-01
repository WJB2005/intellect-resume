"""AI 接口测试（规则模式）：返回结构、降级标记、异常输入、体积限制。"""

import json
import unittest

from tests import cases, support


class AiEndpointTestCase(unittest.TestCase):
    def setUp(self):
        self.client = support.new_client()
        self.ip = {'X-Forwarded-For': support.unique_ip()}

    def post(self, path, payload):
        return self.client.post(path, json=payload, headers=self.ip)

    # ---------- 正向 ----------
    def test_score(self):
        response = self.post('/api/score', cases.resume())
        body = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(body['success'])
        self.assertEqual(body['mode'], 'rules')
        for key in ('totalScore', 'contentScore', 'matchScore', 'expressionScore',
                    'suggestions', 'highlights'):
            self.assertIn(key, body['data'])

    def test_optimize(self):
        response = self.post('/api/optimize', cases.resume())
        body = response.get_json()
        self.assertEqual(body['mode'], 'rules')
        self.assertEqual(body['data']['name'], cases.RESUME_FULL['name'])
        self.assertIn('：', body['data']['skills'])
        self.assertTrue(body['data']['projects'][0]['contribution'])

    def test_generate(self):
        body = self.post('/api/generate', {'name': '李四', 'targetJob': '前端开发工程师',
                                           'degree': '本科'}).get_json()
        self.assertEqual(body['mode'], 'rules')
        # 需求：没有实习/项目/技能时不允许编造
        self.assertEqual(body['data']['experiences'], [])
        self.assertEqual(body['data']['projects'], [])
        self.assertEqual(body['data']['skills'], '')
        self.assertTrue(body['data']['selfEval'])

    def test_competitiveness(self):
        body = self.post('/api/competitiveness', {'resume': cases.resume()}).get_json()
        self.assertEqual(body['mode'], 'rules')
        self.assertGreater(body['data']['totalRank'], 0)
        self.assertEqual(len(body['data']['dimensions']), 5)
        self.assertIn('percentile', body['data'])

    def test_match_jd(self):
        body = self.post('/api/match-jd', {'resume': cases.resume(), 'jd': cases.JD_JAVA}).get_json()
        self.assertEqual(body['mode'], 'rules')
        self.assertIn('Java', body['data']['matched'])
        self.assertTrue(body['data']['missing'])

    def test_interview_questions(self):
        body = self.post('/api/interview-questions',
                         {'resume': cases.resume(), 'jd': cases.JD_JAVA}).get_json()
        self.assertEqual(body['mode'], 'rules')
        self.assertLessEqual(len(body['data']['questions']), 10)
        self.assertTrue(body['data']['questions'])

    def test_interview_start(self):
        body = self.post('/api/interview/start', cases.resume()).get_json()
        self.assertEqual(body['mode'], 'rules')
        self.assertIn('张三', body['data']['message'])
        self.assertEqual(len(body['data']['history']), 1)

    def test_interview_chat(self):
        history = [{'role': 'assistant', 'content': '请做自我介绍'}]
        body = self.post('/api/interview/chat', {
            'message': '我叫张三，做过订单系统。',
            'history': history,
            'resume': cases.resume(),
        }).get_json()
        self.assertEqual(body['mode'], 'rules')
        self.assertTrue(body['data']['message'])
        self.assertEqual(len(body['data']['history']), 3)

    def test_interview_evaluate(self):
        body = self.post('/api/interview/evaluate', {
            'history': cases.interview(),
            'resume': cases.resume(),
        }).get_json()
        self.assertEqual(body['mode'], 'rules')
        self.assertEqual(body['data']['source'], 'rule_based')
        self.assertIn('note', body['data'])
        self.assertTrue(body['data']['questions'])

    # ---------- 异常输入 ----------
    def test_empty_payload_rejected(self):
        for path in ('/api/score', '/api/optimize', '/api/generate',
                     '/api/competitiveness', '/api/interview/start'):
            with self.subTest(path=path):
                response = self.post(path, {})
                self.assertEqual(response.status_code, 400)

    def test_missing_required_fields(self):
        cases_map = [
            ('/api/match-jd', {'resume': cases.resume()}),
            ('/api/interview/chat', {'history': []}),
            ('/api/interview/evaluate', {'history': []}),
        ]
        for path, payload in cases_map:
            with self.subTest(path=path):
                self.assertEqual(self.post(path, payload).status_code, 400)

    def test_malformed_json_returns_400_not_500(self):
        response = self.client.post('/api/score', data='{not json',
                                    content_type='application/json', headers=self.ip)
        self.assertEqual(response.status_code, 400)

    def test_non_dict_payload(self):
        response = self.post('/api/score', ['not', 'a', 'dict'])
        self.assertEqual(response.status_code, 400)

    def test_photo_payload_is_accepted(self):
        body = self.post('/api/competitiveness',
                         {'resume': cases.with_photo()}).get_json()
        self.assertTrue(body['success'])
        self.assertGreater(body['data']['totalRank'], 0)

    def test_xss_payload_returns_json(self):
        response = self.post('/api/score', cases.RESUME_XSS)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers['Content-Type'].startswith('application/json'))

    def test_oversized_body_rejected(self):
        huge = {'selfEval': 'x' * (2 * 1024 * 1024 + 1024)}
        response = self.client.post('/api/score', data=json.dumps(huge),
                                    content_type='application/json', headers=self.ip)
        self.assertEqual(response.status_code, 413)

    # ---------- 基础接口 ----------
    def test_health(self):
        body = self.client.get('/api/health').get_json()
        self.assertTrue(body['success'])
        self.assertFalse(body['llm'])          # 测试环境强制关闭大模型
        self.assertIn('llm_ready', body)
        self.assertIn('model', body)

    def test_test_ai_endpoint(self):
        body = self.client.get('/api/test-ai').get_json()
        self.assertTrue(body['success'])
        self.assertFalse(body['use_llm'])
        self.assertIn('本地规则模式', body['result'])

    def test_unknown_api_path_returns_404(self):
        self.assertEqual(self.client.get('/api/definitely-not-exists').status_code, 404)

    def test_unknown_page_returns_404(self):
        self.assertEqual(self.client.get('/no-such-page.html').status_code, 404)


class SanitizeTestCase(unittest.TestCase):
    """直接测试 server.py 里的输入裁剪函数"""

    def setUp(self):
        self.sanitize = support.server_module.sanitize_resume
        self.sanitize_history = support.server_module.sanitize_history

    def test_drops_photo(self):
        cleaned = self.sanitize(cases.with_photo())
        self.assertNotIn('photo', cleaned)

    def test_truncates_fields(self):
        cleaned = self.sanitize({'name': 'x' * 100, 'selfEval': 'y' * 1000,
                                 'jd': 'z' * 30000, 'unknown_field': 'w' * 5000})
        self.assertEqual(len(cleaned['name']), 40)
        self.assertEqual(len(cleaned['selfEval']), 600)
        self.assertEqual(len(cleaned['unknown_field']), 2000)

    def test_limits_lists(self):
        cleaned = self.sanitize(cases.RESUME_LONG)
        self.assertEqual(len(cleaned['experiences']), 10)
        self.assertEqual(len(cleaned['projects']), 10)
        for item in cleaned['experiences']:
            self.assertLessEqual(len(item['description']), 600)

    def test_non_dict(self):
        self.assertEqual(self.sanitize(None), {})
        self.assertEqual(self.sanitize('abc'), {})

    def test_history_sanitize(self):
        history = [{'role': 'user', 'content': 'x' * 5000} for _ in range(40)]
        history.append({'role': 'system', 'content': 'should be dropped'})
        history.append('garbage')
        cleaned = self.sanitize_history(history)
        # 只保留最近 20 条，且非法角色/非法类型会被丢弃
        self.assertLessEqual(len(cleaned), 20)
        self.assertGreaterEqual(len(cleaned), 18)
        self.assertTrue(all(item['role'] == 'user' for item in cleaned))
        self.assertTrue(all(len(item['content']) <= 2000 for item in cleaned))


if __name__ == '__main__':
    unittest.main()
