"""数据层测试：用户、令牌、简历、外键级联、越权保护。"""

import unittest
import uuid
from datetime import datetime, timedelta

from tests import cases, support

db = support.db_module


def make_user(name='数据层用户'):
    email = support.unique_email('db')
    ok, error = db.create_user(name, email, 'secret123')
    assert ok, error
    user = db.authenticate_user(email, 'secret123')
    assert user
    return user


class UserCrudTestCase(unittest.TestCase):
    def test_create_and_authenticate(self):
        email = support.unique_email('db')
        ok, error = db.create_user('张三', email, 'secret123')
        self.assertTrue(ok, error)

        user = db.authenticate_user(email, 'secret123')
        self.assertIsNotNone(user)
        self.assertEqual(user['name'], '张三')
        self.assertNotIn('password_hash', user)

        self.assertIsNone(db.authenticate_user(email, 'wrong-password'))
        self.assertIsNone(db.authenticate_user('not-exist@example.com', 'secret123'))

    def test_duplicate_email_rejected(self):
        email = support.unique_email('db')
        self.assertTrue(db.create_user('A', email, 'secret123')[0])
        ok, error = db.create_user('B', email, 'secret123')
        self.assertFalse(ok)
        self.assertIn('已被注册', error)

    def test_update_profile_only_whitelisted_fields(self):
        user = make_user()
        ok, error = db.update_user_profile(user['id'], {
            'name': '李四', 'phone': '13900139000', 'email': 'hacked@example.com',
        })
        self.assertTrue(ok, error)
        updated = db.get_user_by_id(user['id'])
        self.assertEqual(updated['name'], '李四')
        self.assertEqual(updated['phone'], '13900139000')
        self.assertEqual(updated['email'], user['email'])  # 邮箱不允许直接改

    def test_update_profile_without_fields(self):
        user = make_user()
        ok, error = db.update_user_profile(user['id'], {})
        self.assertFalse(ok)
        self.assertIn('没有要更新', error)

    def test_change_password_revokes_all_tokens(self):
        user = make_user()
        db.create_token(user['id'], 'token-a')
        db.create_token(user['id'], 'token-b')
        self.assertEqual(db.validate_token('token-a'), user['id'])

        ok, error = db.update_user_password(user['id'], 'secret123', 'newsecret123')
        self.assertTrue(ok, error)
        self.assertIsNone(db.validate_token('token-a'))
        self.assertIsNone(db.validate_token('token-b'))
        self.assertIsNotNone(db.authenticate_user(user['email'], 'newsecret123'))

    def test_change_password_wrong_old_password(self):
        user = make_user()
        ok, error = db.update_user_password(user['id'], 'wrong', 'newsecret123')
        self.assertFalse(ok)
        self.assertIn('原密码不正确', error)


class TokenTestCase(unittest.TestCase):
    def test_token_is_stored_as_sha256(self):
        user = make_user()
        raw = f'raw-token-{uuid.uuid4().hex}'
        db.create_token(user['id'], raw)

        conn = db.get_connection()
        try:
            row = conn.execute('SELECT token FROM tokens WHERE user_id = ?', (user['id'],)).fetchone()
        finally:
            conn.close()

        self.assertIsNotNone(row)
        self.assertNotEqual(row['token'], raw)
        self.assertEqual(row['token'], support.sha256(raw))
        self.assertEqual(db.validate_token(raw), user['id'])

    def test_expired_token_is_rejected_and_removed(self):
        user = make_user()
        raw = f'expired-{uuid.uuid4().hex}'
        now = datetime.now()

        conn = db.get_connection()
        try:
            conn.execute(
                'INSERT INTO tokens (user_id, token, created_at, expires_at) VALUES (?, ?, ?, ?)',
                (user['id'], support.sha256(raw),
                 (now - timedelta(days=10)).isoformat(),
                 (now - timedelta(days=3)).isoformat()),
            )
            conn.commit()
        finally:
            conn.close()

        self.assertIsNone(db.validate_token(raw))
        conn = db.get_connection()
        try:
            left = conn.execute('SELECT COUNT(*) AS c FROM tokens WHERE token = ?',
                                (support.sha256(raw),)).fetchone()['c']
        finally:
            conn.close()
        self.assertEqual(left, 0)

    def test_revoke_token(self):
        user = make_user()
        raw = f'revoke-{uuid.uuid4().hex}'
        db.create_token(user['id'], raw)
        db.revoke_token(raw)
        self.assertIsNone(db.validate_token(raw))

    def test_unknown_token(self):
        self.assertIsNone(db.validate_token('never-issued'))

    def test_foreign_keys_enabled(self):
        conn = db.get_connection()
        try:
            self.assertEqual(conn.execute('PRAGMA foreign_keys').fetchone()[0], 1)
            self.assertEqual(conn.execute('PRAGMA journal_mode').fetchone()[0].lower(), 'wal')
        finally:
            conn.close()


class ResumeTestCase(unittest.TestCase):
    def test_save_list_detail_and_delete(self):
        user = make_user()
        resume_id = db.save_resume(user['id'], cases.with_photo(name='张三'))

        listed = db.get_user_resumes(user['id'])
        item = next(r for r in listed if r['id'] == resume_id)
        self.assertNotIn('photo', item['data'])
        self.assertTrue(item['has_photo'])

        detail = db.get_user_resume(resume_id, user['id'])
        self.assertTrue(detail['data']['photo'].startswith('data:image/png'))

        self.assertTrue(db.delete_resume(resume_id, user['id']))
        self.assertIsNone(db.get_user_resume(resume_id, user['id']))

    def test_update_keeps_single_row(self):
        user = make_user()
        resume_id = db.save_resume(user['id'], cases.resume())
        updated = db.save_resume(user['id'], cases.resume(targetJob='Go开发'), resume_id=resume_id)

        self.assertEqual(updated, resume_id)
        listed = db.get_user_resumes(user['id'])
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]['job_title'], 'Go开发')

    def test_cannot_update_other_users_resume(self):
        owner = make_user('owner')
        attacker = make_user('attacker')
        resume_id = db.save_resume(owner['id'], cases.resume())

        self.assertIsNone(db.save_resume(attacker['id'], cases.resume(job_title='hack'), resume_id=resume_id))
        self.assertFalse(db.update_resume(resume_id, attacker['id'], cases.resume()))
        self.assertEqual(len(db.get_user_resumes(attacker['id'])), 0)
        self.assertEqual(db.get_user_resume(resume_id, owner['id'])['id'], resume_id)

    def test_list_sorted_by_updated_at_desc(self):
        user = make_user()
        first = db.save_resume(user['id'], cases.resume(name='第一份'))
        second = db.save_resume(user['id'], cases.resume(name='第二份'))
        db.save_resume(user['id'], cases.resume(name='第一份更新'), resume_id=first)

        listed = db.get_user_resumes(user['id'])
        self.assertEqual(listed[0]['id'], first)
        self.assertEqual(listed[1]['id'], second)

    def test_delete_other_users_resume(self):
        owner = make_user('owner')
        attacker = make_user('attacker')
        resume_id = db.save_resume(owner['id'], cases.resume())
        self.assertFalse(db.delete_resume(resume_id, attacker['id']))
        self.assertIsNotNone(db.get_user_resume(resume_id, owner['id']))

    def test_delete_user_cascades(self):
        user = make_user()
        resume_id = db.save_resume(user['id'], cases.resume())
        raw = f'cascade-{uuid.uuid4().hex}'
        db.create_token(user['id'], raw)

        self.assertTrue(db.delete_user(user['id']))
        self.assertIsNone(db.get_user_by_id(user['id']))
        self.assertIsNone(db.get_user_resume(resume_id, user['id']))
        self.assertIsNone(db.validate_token(raw))

        conn = db.get_connection()
        try:
            resumes = conn.execute('SELECT COUNT(*) AS c FROM resumes WHERE user_id = ?',
                                   (user['id'],)).fetchone()['c']
            tokens = conn.execute('SELECT COUNT(*) AS c FROM tokens WHERE user_id = ?',
                                  (user['id'],)).fetchone()['c']
        finally:
            conn.close()
        self.assertEqual(resumes, 0)
        self.assertEqual(tokens, 0)

    def test_long_resume_roundtrip(self):
        user = make_user()
        resume_id = db.save_resume(user['id'], cases.RESUME_LONG)
        detail = db.get_user_resume(resume_id, user['id'])
        self.assertEqual(len(detail['data']['experiences']), 14)


if __name__ == '__main__':
    unittest.main()
