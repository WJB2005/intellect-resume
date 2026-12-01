"""认证与账号接口测试：注册、登录、令牌、改密、注销、删除、限流。"""

import unittest
import uuid

from tests import support


class AuthFlowTestCase(unittest.TestCase):
    def setUp(self):
        self.client = support.new_client()

    # ---------- 注册 ----------
    def test_register_success(self):
        email = support.unique_email()
        response = self.client.post('/api/register',
                                    json={'name': '张三', 'email': email, 'password': 'secret123'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()['success'])

    def test_register_validation(self):
        bad_requests = [
            ({}, '缺少字段'),
            ({'name': 'A', 'email': 'not-an-email', 'password': 'secret123'}, '邮箱格式'),
            ({'name': 'A', 'email': 'a@example.com', 'password': '123'}, '密码太短'),
            ({'name': 'A', 'email': 'a@example.com', 'password': 'x' * 200}, '密码太长'),
        ]
        for payload, label in bad_requests:
            with self.subTest(label=label):
                response = self.client.post('/api/register', json=payload)
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.get_json()['success'])

    def test_register_duplicate_email(self):
        email = support.unique_email()
        first = self.client.post('/api/register',
                                 json={'name': 'A', 'email': email, 'password': 'secret123'})
        self.assertEqual(first.status_code, 200)
        second = self.client.post('/api/register',
                                  json={'name': 'B', 'email': email, 'password': 'secret123'})
        self.assertEqual(second.status_code, 400)
        self.assertIn('已被注册', second.get_json()['error'])

    # ---------- 登录 ----------
    def test_login_success_and_hides_password(self):
        email, password, _ = support.register(self.client)
        response = support.login(self.client, email, password)
        body = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(body['success'])
        self.assertTrue(body['token'])
        self.assertNotIn('password_hash', body['user'])
        self.assertEqual(body['user']['email'], email)

    def test_login_wrong_password(self):
        email, _, _ = support.register(self.client)
        response = support.login(self.client, email, 'wrong-password')
        self.assertEqual(response.status_code, 401)
        self.assertFalse(response.get_json()['success'])

    def test_login_missing_fields(self):
        response = self.client.post('/api/login', json={'email': 'a@example.com'})
        self.assertEqual(response.status_code, 400)

    def test_login_email_is_case_insensitive(self):
        email, password, _ = support.register(self.client)
        response = support.login(self.client, email.upper(), password)
        self.assertEqual(response.status_code, 200)

    # ---------- 令牌 ----------
    def test_profile_requires_token(self):
        self.assertEqual(self.client.get('/api/user/profile').status_code, 401)

    def test_profile_with_invalid_tokens(self):
        for header in (
            'Bearer not-a-jwt',
            'Bearer a.b.c',
            'Token abc',
            'Bearer',
        ):
            with self.subTest(header=header):
                response = self.client.get('/api/user/profile', headers={'Authorization': header})
                self.assertEqual(response.status_code, 401)

    def test_profile_returns_user(self):
        headers, email, _ = support.auth_headers(self.client)
        response = self.client.get('/api/user/profile', headers=headers)
        body = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body['data']['email'], email)

    # ---------- 资料 ----------
    def test_update_profile(self):
        headers, _, _ = support.auth_headers(self.client)
        response = self.client.put('/api/user/profile', headers=headers,
                                   json={'name': '新名字', 'phone': '13900139000',
                                         'bio': '简介', 'education': '本科', 'job_title': '工程师'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()['data']['name'], '新名字')

    def test_update_profile_with_no_valid_field(self):
        headers, _, _ = support.auth_headers(self.client)
        response = self.client.put('/api/user/profile', headers=headers, json={'email': 'x@example.com'})
        self.assertEqual(response.status_code, 400)

    # ---------- 改密 ----------
    def test_change_password_flow(self):
        headers, email, _ = support.auth_headers(self.client)
        response = self.client.put('/api/user/password', headers=headers,
                                   json={'old_password': 'wrong', 'new_password': 'newsecret123'})
        self.assertEqual(response.status_code, 400)

        response = self.client.put('/api/user/password', headers=headers,
                                   json={'old_password': 'secret123', 'new_password': 'newsecret123'})
        self.assertEqual(response.status_code, 200)

        # 改密后旧令牌失效
        self.assertEqual(self.client.get('/api/user/profile', headers=headers).status_code, 401)
        self.assertEqual(support.login(self.client, email, 'secret123').status_code, 401)
        self.assertEqual(support.login(self.client, email, 'newsecret123').status_code, 200)

    # ---------- 注销 / 删除 ----------
    def test_logout_revokes_token(self):
        headers, _, _ = support.auth_headers(self.client)
        self.assertEqual(self.client.post('/api/logout', headers=headers).status_code, 200)
        self.assertEqual(self.client.get('/api/user/profile', headers=headers).status_code, 401)

    def test_logout_requires_token(self):
        self.assertEqual(self.client.post('/api/logout').status_code, 401)

    def test_delete_account(self):
        headers, email, _ = support.auth_headers(self.client)
        self.assertEqual(self.client.delete('/api/user', headers=headers).status_code, 200)
        self.assertEqual(self.client.get('/api/user/profile', headers=headers).status_code, 401)
        self.assertEqual(support.login(self.client, email, 'secret123').status_code, 401)

    # ---------- 限流 ----------
    def test_login_rate_limited_per_ip(self):
        ip = {'X-Forwarded-For': support.unique_ip()}
        codes = [self.client.post('/api/login',
                                  json={'email': 'nobody@example.com', 'password': 'nope'},
                                  headers=ip).status_code for _ in range(12)]
        self.assertIn(429, codes, f'登录接口应当限流，实际状态码：{codes}')

    def test_rate_limit_is_isolated_between_ips(self):
        ip_a = {'X-Forwarded-For': support.unique_ip()}
        ip_b = {'X-Forwarded-For': support.unique_ip()}
        for _ in range(11):
            self.client.post('/api/login', json={'email': 'x@example.com', 'password': 'nope'}, headers=ip_a)
        response = self.client.post('/api/login',
                                    json={'email': 'x@example.com', 'password': 'nope'}, headers=ip_b)
        self.assertNotEqual(response.status_code, 429)


class SecurityHeaderTestCase(unittest.TestCase):
    def setUp(self):
        self.client = support.new_client()

    def test_security_headers(self):
        response = self.client.get('/api/health')
        self.assertEqual(response.headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(response.headers.get('X-Frame-Options'), 'SAMEORIGIN')
        self.assertEqual(response.headers.get('Referrer-Policy'), 'no-referrer')

    def test_cors_whitelist(self):
        allowed = support.server_module.ALLOWED_ORIGINS[0]
        response = self.client.get('/api/health', headers={'Origin': allowed})
        self.assertEqual(response.headers.get('Access-Control-Allow-Origin'), allowed)

        response = self.client.get('/api/health', headers={'Origin': 'http://evil.example.com'})
        self.assertIsNone(response.headers.get('Access-Control-Allow-Origin'))

    def test_password_hash_never_returned(self):
        self.client = support.new_client()
        headers, _, _ = support.auth_headers(self.client)
        body = self.client.get('/api/user/profile', headers=headers).get_json()
        self.assertNotIn('password', str(body).lower())


if __name__ == '__main__':
    unittest.main()
