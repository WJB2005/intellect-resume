"""
============================================================
文件名：db.py
功能：SQLite 数据访问层（用户、登录令牌、简历）

本文件职责：
  1. 建表（首次运行自动创建）
  2. 用户：注册、登录校验、资料读写、删除
  3. 令牌：签发登记、校验、吊销、过期清理
  4. 简历：新增、更新、列表、详情、删除

要点：
  - 连接统一开启外键约束，删除用户时级联清理令牌与简历
  - 开启 WAL 模式，读写互不阻塞
  - 令牌只保存 SHA-256 摘要，数据库泄露也拿不到可用 token
  - 列表接口不返回证件照 base64，避免列表响应过大
============================================================
"""

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timedelta

from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# 可通过环境变量指定数据库位置（测试时指向临时文件）
DB_PATH = os.getenv('RESUME_DB_PATH') or os.path.join(BASE_DIR, 'resume_system.db')

TOKEN_TTL_DAYS = 7


# ============================================================
# 连接与建表
# ============================================================
def init_db():
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            phone TEXT DEFAULT '',
            bio TEXT DEFAULT '',
            education TEXT DEFAULT '',
            job_title TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            token TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS resumes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            job_title TEXT DEFAULT '',
            data TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    ''')

    # 岗位画像缓存：避免同一岗位反复联网搜索、反复消耗大模型额度
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS job_profiles (
            job_title TEXT PRIMARY KEY,
            data TEXT NOT NULL,
            mode TEXT DEFAULT '',
            updated_at TEXT NOT NULL
        )
    ''')

    cursor.execute('CREATE INDEX IF NOT EXISTS idx_resumes_user ON resumes(user_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_tokens_user ON tokens(user_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_tokens_expires ON tokens(expires_at)')

    conn.commit()
    conn.close()


def get_connection():
    """统一入口：开启外键约束与 WAL，避免静默丢数据/写阻塞"""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute('PRAGMA foreign_keys = ON')
    conn.execute('PRAGMA journal_mode = WAL')
    conn.row_factory = sqlite3.Row
    return conn


def _now():
    return datetime.now().isoformat()


# ============================================================
# 用户
# ============================================================
def create_user(name, email, password):
    password_hash = generate_password_hash(password)

    conn = get_connection()
    try:
        conn.execute(
            'INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)',
            (name, email, password_hash, _now())
        )
        conn.commit()
        return True, None
    except sqlite3.IntegrityError:
        return False, '邮箱已被注册'
    except Exception as e:
        return False, str(e)
    finally:
        conn.close()


def authenticate_user(email, password):
    conn = get_connection()
    try:
        row = conn.execute(
            'SELECT id, name, email, password_hash, phone, bio, education, job_title, created_at '
            'FROM users WHERE email = ?', (email,)
        ).fetchone()
    finally:
        conn.close()

    if row and check_password_hash(row['password_hash'], password):
        return {
            'id': row['id'],
            'name': row['name'],
            'email': row['email'],
            'phone': row['phone'] or '',
            'bio': row['bio'] or '',
            'education': row['education'] or '',
            'job_title': row['job_title'] or '',
            'created_at': row['created_at'],
        }
    return None


def get_user_by_id(user_id):
    conn = get_connection()
    try:
        row = conn.execute(
            'SELECT id, name, email, phone, bio, education, job_title, created_at '
            'FROM users WHERE id = ?', (user_id,)
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return None

    return {
        'id': row['id'],
        'name': row['name'],
        'email': row['email'],
        'phone': row['phone'] or '',
        'bio': row['bio'] or '',
        'education': row['education'] or '',
        'job_title': row['job_title'] or '',
        'created_at': row['created_at'],
    }


def update_user_profile(user_id, data):
    allowed = ('name', 'phone', 'bio', 'education', 'job_title')
    fields = [f'{key} = ?' for key in allowed if key in data]
    if not fields:
        return False, '没有要更新的字段'

    values = [data[key] for key in allowed if key in data]
    values.append(user_id)

    conn = get_connection()
    try:
        conn.execute(f'UPDATE users SET {", ".join(fields)} WHERE id = ?', values)
        conn.commit()
        return True, None
    except Exception as e:
        return False, str(e)
    finally:
        conn.close()


def update_user_password(user_id, old_password, new_password):
    conn = get_connection()
    try:
        row = conn.execute('SELECT password_hash FROM users WHERE id = ?', (user_id,)).fetchone()
        if not row:
            return False, '用户不存在'
        if not check_password_hash(row['password_hash'], old_password):
            return False, '原密码不正确'

        conn.execute(
            'UPDATE users SET password_hash = ? WHERE id = ?',
            (generate_password_hash(new_password), user_id)
        )
        # 改密后让所有旧登录失效
        conn.execute('DELETE FROM tokens WHERE user_id = ?', (user_id,))
        conn.commit()
        return True, None
    finally:
        conn.close()


def delete_user(user_id):
    conn = get_connection()
    try:
        cursor = conn.execute('DELETE FROM users WHERE id = ?', (user_id,))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


# ============================================================
# 登录令牌（只存 SHA-256 摘要）
# ============================================================
def hash_token(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def create_token(user_id, token):
    """token 传原文，函数内部换算成摘要后入库"""
    created_at = datetime.now()
    expires_at = created_at + timedelta(days=TOKEN_TTL_DAYS)

    conn = get_connection()
    try:
        # 顺手清理过期记录，避免表无限增长
        conn.execute('DELETE FROM tokens WHERE expires_at < ?', (created_at.isoformat(),))
        conn.execute(
            'INSERT OR REPLACE INTO tokens (user_id, token, created_at, expires_at) VALUES (?, ?, ?, ?)',
            (user_id, hash_token(token), created_at.isoformat(), expires_at.isoformat())
        )
        conn.commit()
    finally:
        conn.close()


def validate_token(token):
    """校验令牌原文，返回 user_id 或 None"""
    conn = get_connection()
    try:
        row = conn.execute(
            'SELECT user_id, expires_at FROM tokens WHERE token = ?', (hash_token(token),)
        ).fetchone()
        if not row:
            return None
        if datetime.now() > datetime.fromisoformat(row['expires_at']):
            conn.execute('DELETE FROM tokens WHERE token = ?', (hash_token(token),))
            conn.commit()
            return None
        return row['user_id']
    finally:
        conn.close()


def revoke_token(token):
    conn = get_connection()
    try:
        conn.execute('DELETE FROM tokens WHERE token = ?', (hash_token(token),))
        conn.commit()
    finally:
        conn.close()


# ============================================================
# 简历
# ============================================================
def save_resume(user_id, resume_data, resume_id=None):
    """新增或更新简历；resume_id 存在且归属当前用户时执行更新"""
    job_title = resume_data.get('targetJob', '') or resume_data.get('job_title', '')
    data_json = json.dumps(resume_data, ensure_ascii=False)
    now = _now()

    conn = get_connection()
    try:
        if resume_id:
            cursor = conn.execute(
                'UPDATE resumes SET job_title = ?, data = ?, updated_at = ? '
                'WHERE id = ? AND user_id = ?',
                (job_title, data_json, now, resume_id, user_id)
            )
            if cursor.rowcount > 0:
                conn.commit()
                return resume_id
            # 简历不属于当前用户：拒绝更新，且不要静默新增一条
            return None

        cursor = conn.execute(
            'INSERT INTO resumes (user_id, job_title, data, created_at, updated_at) VALUES (?, ?, ?, ?, ?)',
            (user_id, job_title, data_json, now, now)
        )
        conn.commit()
        return cursor.lastrowid
    finally:
        conn.close()


def update_resume(resume_id, user_id, resume_data):
    updated = save_resume(user_id, resume_data, resume_id=resume_id)
    return updated == resume_id


def get_user_resumes(user_id):
    """列表接口：不返回证件照 base64，只告诉前端有没有照片"""
    conn = get_connection()
    try:
        rows = conn.execute(
            'SELECT id, job_title, data, created_at, updated_at FROM resumes '
            'WHERE user_id = ? ORDER BY updated_at DESC',
            (user_id,)
        ).fetchall()
    finally:
        conn.close()

    result = []
    for row in rows:
        try:
            data = json.loads(row['data'])
        except (ValueError, TypeError):
            data = {}

        if isinstance(data, dict):
            has_photo = bool(data.pop('photo', ''))
        else:
            data, has_photo = {}, False

        result.append({
            'id': row['id'],
            'job_title': row['job_title'],
            'data': data,
            'has_photo': has_photo,
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
        })

    return result


def get_user_resume(resume_id, user_id):
    """详情接口：包含证件照，供预览/编辑使用"""
    conn = get_connection()
    try:
        row = conn.execute(
            'SELECT id, job_title, data, created_at, updated_at FROM resumes '
            'WHERE id = ? AND user_id = ?',
            (resume_id, user_id)
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return None

    try:
        data = json.loads(row['data'])
    except (ValueError, TypeError):
        data = {}

    return {
        'id': row['id'],
        'job_title': row['job_title'],
        'data': data,
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
    }


def delete_resume(resume_id, user_id):
    conn = get_connection()
    try:
        cursor = conn.execute('DELETE FROM resumes WHERE id = ? AND user_id = ?', (resume_id, user_id))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


# ============================================================
# 岗位画像缓存
# ============================================================
def save_job_profile(job_title, payload, mode=''):
    conn = get_connection()
    try:
        conn.execute(
            'INSERT OR REPLACE INTO job_profiles (job_title, data, mode, updated_at) VALUES (?, ?, ?, ?)',
            (str(job_title)[:60], json.dumps(payload, ensure_ascii=False), mode, _now())
        )
        conn.commit()
    finally:
        conn.close()


def get_job_profile(job_title, ttl_days=None):
    """读取岗位画像；超过 ttl_days 天视为过期，返回 None"""
    conn = get_connection()
    try:
        row = conn.execute(
            'SELECT data, updated_at FROM job_profiles WHERE job_title = ?', (str(job_title)[:60],)
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return None

    if ttl_days is not None:
        try:
            updated = datetime.fromisoformat(row['updated_at'])
        except (TypeError, ValueError):
            return None
        if datetime.now() - updated > timedelta(days=ttl_days):
            return None

    try:
        data = json.loads(row['data'])
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def delete_job_profile(job_title):
    conn = get_connection()
    try:
        conn.execute('DELETE FROM job_profiles WHERE job_title = ?', (str(job_title)[:60],))
        conn.commit()
    finally:
        conn.close()


init_db()
