import sqlite3
import secrets
import hashlib

DB_NAME = "api_keys.db"


def init_db():
    conn = sqlite3.connect(DB_NAME)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS api_keys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner TEXT NOT NULL,
            key_prefix TEXT NOT NULL,
            key_hash TEXT UNIQUE NOT NULL,
            requests_used INTEGER DEFAULT 0,
            max_requests INTEGER DEFAULT 100,
            tokens_used INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1
        )
    """)
    # Safely upgrade an existing api_keys.db if columns are missing
    for col_sql in [
        "ALTER TABLE api_keys ADD COLUMN max_requests INTEGER DEFAULT 100",
        "ALTER TABLE api_keys ADD COLUMN tokens_used INTEGER DEFAULT 0",
    ]:
        try:
            conn.execute(col_sql)
        except sqlite3.OperationalError:
            pass

    conn.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            owner TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()


def hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode()).hexdigest()


def create_key(owner: str, max_requests: int = 100) -> str:
    raw_key = f"ai_sk_{secrets.token_urlsafe(32)}"
    prefix = raw_key[:12]
    hashed = hash_key(raw_key)

    conn = sqlite3.connect(DB_NAME)
    conn.execute(
        "INSERT INTO api_keys (owner, key_prefix, key_hash, max_requests) VALUES (?, ?, ?, ?)",
        (owner, prefix, hashed, max_requests)
    )
    conn.commit()
    conn.close()
    return raw_key


def verify_key(raw_key: str):
    hashed = hash_key(raw_key)
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.execute(
        "SELECT id, owner, is_active, requests_used, max_requests FROM api_keys WHERE key_hash = ?",
        (hashed,)
    )
    row = cursor.fetchone()

    if not row or row[2] != 1:
        conn.close()
        return None  # Invalid or revoked

    key_id, owner, _, requests_used, max_requests = row

    if requests_used >= max_requests:
        conn.close()
        return {"status": "limit_exceeded", "owner": owner, "max_requests": max_requests}

    conn.execute(
        "UPDATE api_keys SET requests_used = requests_used + 1 WHERE id = ?",
        (key_id,)
    )
    conn.commit()
    conn.close()
    return {
        "status": "ok",
        "id": key_id,
        "owner": owner,
        "requests_used": requests_used + 1,
        "max_requests": max_requests
    }


def add_tokens(key_id: int, tokens: int):
    if tokens <= 0:
        return
    conn = sqlite3.connect(DB_NAME)
    conn.execute(
        "UPDATE api_keys SET tokens_used = tokens_used + ? WHERE id = ?",
        (tokens, key_id)
    )
    conn.commit()
    conn.close()


def list_keys():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.execute(
        "SELECT id, owner, key_prefix, requests_used, max_requests, tokens_used, is_active FROM api_keys"
    )
    rows = cursor.fetchall()
    conn.close()
    return [
        {
            "id": r[0],
            "owner": r[1],
            "key_prefix": r[2],
            "requests_used": r[3],
            "max_requests": r[4],
            "tokens_used": r[5],
            "is_active": bool(r[6])
        }
        for r in rows
    ]


def revoke_key(key_prefix: str) -> bool:
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.execute(
        "UPDATE api_keys SET is_active = 0 WHERE key_prefix = ?",
        (key_prefix,)
    )
    conn.commit()
    updated = cursor.rowcount > 0
    conn.close()
    return updated


def save_message(session_id: str, owner: str, role: str, content: str):
    conn = sqlite3.connect(DB_NAME)
    conn.execute(
        "INSERT INTO messages (session_id, owner, role, content) VALUES (?, ?, ?, ?)",
        (session_id, owner, role, content)
    )
    conn.commit()
    conn.close()


def get_history(session_id: str, owner: str, limit: int = 20):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.execute(
        """
        SELECT role, content FROM (
            SELECT id, role, content FROM messages
            WHERE session_id = ? AND owner = ?
            ORDER BY id DESC
            LIMIT ?
        ) ORDER BY id ASC
        """,
        (session_id, owner, limit)
    )
    rows = cursor.fetchall()
    conn.close()
    return [{"role": row[0], "content": row[1]} for row in rows]


def clear_history(session_id: str, owner: str):
    conn = sqlite3.connect(DB_NAME)
    conn.execute(
        "DELETE FROM messages WHERE session_id = ? AND owner = ?",
        (session_id, owner)
    )
    conn.commit()
    conn.close()