"""简历存档接口测试：增删改查、照片隔离、越权、排序、异常输入。"""

import unittest

from tests import cases, support


class ResumeApiTestCase(unittest.TestCase):
    def setUp(self):
        self.client = support.new_client()
        self.headers, self.email, _ = support.auth_headers(self.client)

    def _create(self, data=None):
        response = self.client.post('/api/user/resumes', json=data or cases.resume(), headers=self.headers)
        self.assertEqual(response.status_code, 200, response.get_json())
        return response.get_json()['data']['id']

    # ---------- 鉴权 ----------
    def test_all_resume_endpoints_require_auth(self):
        calls = [
            ('get', '/api/user/resumes'),
            ('post', '/api/user/resumes'),
            ('get', '/api/resumes/1'),
            ('put', '/api/resumes/1'),
            ('delete', '/api/resumes/1'),
        ]
        for method, path in calls:
            with self.subTest(method=method, path=path):
                response = getattr(self.client, method)(path, json=cases.resume())
                self.assertEqual(response.status_code, 401)

    # ---------- 创建 / 读取 ----------
    def test_create_and_read(self):
        resume_id = self._create(cases.with_photo())
        self.assertIsInstance(resume_id, int)

        listed = self.client.get('/api/user/resumes', headers=self.headers).get_json()['data']
        item = next(r for r in listed if r['id'] == resume_id)
        self.assertNotIn('photo', item['data'])
        self.assertTrue(item['has_photo'])
        self.assertEqual(item['job_title'], cases.RESUME_FULL['targetJob'])

        detail = self.client.get(f'/api/resumes/{resume_id}', headers=self.headers).get_json()['data']
        self.assertTrue(detail['data']['photo'].startswith('data:image/png'))
        self.assertEqual(detail['data']['name'], cases.RESUME_FULL['name'])

    def test_create_without_body(self):
        response = self.client.post('/api/user/resumes', headers=self.headers,
                                    data='not json', content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def test_list_empty_for_new_user(self):
        listed = self.client.get('/api/user/resumes', headers=self.headers).get_json()['data']
        self.assertEqual(listed, [])

    # ---------- 更新 ----------
    def test_put_updates_in_place(self):
        resume_id = self._create()
        updated = cases.resume(targetJob='Go开发工程师')
        response = self.client.put(f'/api/resumes/{resume_id}', json=updated, headers=self.headers)
        self.assertEqual(response.status_code, 200)

        listed = self.client.get('/api/user/resumes', headers=self.headers).get_json()['data']
        matches = [r for r in listed if r['id'] == resume_id]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['job_title'], 'Go开发工程师')

    def test_post_with_resume_id_updates(self):
        resume_id = self._create()
        payload = cases.resume(targetJob='Python开发工程师', resumeId=resume_id)
        body = self.client.post('/api/user/resumes', json=payload, headers=self.headers).get_json()
        self.assertTrue(body['data']['updated'])
        self.assertEqual(body['data']['id'], resume_id)
        self.assertEqual(len(self.client.get('/api/user/resumes', headers=self.headers).get_json()['data']), 1)

    def test_post_with_invalid_resume_id(self):
        payload = cases.resume(resumeId='not-a-number')
        response = self.client.post('/api/user/resumes', json=payload, headers=self.headers)
        self.assertEqual(response.status_code, 400)

    def test_update_missing_resume(self):
        response = self.client.put('/api/resumes/99999999', json=cases.resume(), headers=self.headers)
        self.assertEqual(response.status_code, 404)

    # ---------- 排序 ----------
    def test_list_sorted_by_updated_at(self):
        first = self._create(cases.resume(name='第一份'))
        second = self._create(cases.resume(name='第二份'))
        self.client.put(f'/api/resumes/{first}', json=cases.resume(name='第一份更新'), headers=self.headers)

        listed = self.client.get('/api/user/resumes', headers=self.headers).get_json()['data']
        self.assertEqual(listed[0]['id'], first)
        self.assertEqual(listed[1]['id'], second)

    # ---------- 删除 ----------
    def test_delete(self):
        resume_id = self._create()
        self.assertEqual(self.client.delete(f'/api/resumes/{resume_id}', headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get(f'/api/resumes/{resume_id}', headers=self.headers).status_code, 404)

    def test_delete_missing(self):
        self.assertEqual(self.client.delete('/api/resumes/99999999', headers=self.headers).status_code, 404)

    # ---------- 越权 ----------
    def test_other_user_cannot_touch_resume(self):
        resume_id = self._create()
        other_client = support.new_client()
        other_headers, _, _ = support.auth_headers(other_client)

        self.assertEqual(other_client.get(f'/api/resumes/{resume_id}', headers=other_headers).status_code, 404)
        self.assertEqual(other_client.put(f'/api/resumes/{resume_id}', json=cases.resume(),
                                         headers=other_headers).status_code, 404)
        self.assertEqual(other_client.delete(f'/api/resumes/{resume_id}',
                                            headers=other_headers).status_code, 404)

    def test_forged_resume_id_cannot_create_duplicate(self):
        resume_id = self._create()
        other_client = support.new_client()
        other_headers, _, _ = support.auth_headers(other_client)

        forged = cases.resume(targetJob='劫持', resumeId=resume_id)
        response = other_client.post('/api/user/resumes', json=forged, headers=other_headers)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(other_client.get('/api/user/resumes', headers=other_headers).get_json()['data'], [])

    # ---------- 内容与编码 ----------
    def test_xss_payload_stored_as_plain_json(self):
        resume_id = self._create(cases.RESUME_XSS)
        response = self.client.get(f'/api/resumes/{resume_id}', headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers['Content-Type'].startswith('application/json'))
        # 服务端不做 HTML 转义（由前端负责），这里确认原样保存、没有报错
        self.assertIn('<script>', response.get_json()['data']['data']['name'])

    def test_multilingual_resume(self):
        resume_id = self._create(cases.RESUME_MULTILINGUAL)
        detail = self.client.get(f'/api/resumes/{resume_id}', headers=self.headers).get_json()['data']
        self.assertEqual(detail['data']['name'], cases.RESUME_MULTILINGUAL['name'])
        self.assertIn('🚀', detail['data']['selfEval'])

    def test_long_resume(self):
        resume_id = self._create(cases.RESUME_LONG)
        detail = self.client.get(f'/api/resumes/{resume_id}', headers=self.headers).get_json()['data']
        self.assertEqual(len(detail['data']['experiences']), 14)


if __name__ == '__main__':
    unittest.main()
