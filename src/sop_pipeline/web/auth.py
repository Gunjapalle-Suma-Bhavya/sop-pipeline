"""Local SQLite + PBKDF2 authentication store for AegisCampus accounts & sessions."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


class AuthConflictError(ValueError):
    """Raised when signing up with an already-registered email."""


class AuthInvalidError(ValueError):
    """Raised when login credentials are invalid."""


class LocalAuthStore:
    """Thread-safe SQLite user & session manager using PBKDF2-HMAC-SHA256."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    institution TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL DEFAULT 'Safety Coordinator',
                    password_hash TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
                )
                """
            )
            conn.commit()

    @staticmethod
    def _hash_password(password: str, salt: str) -> str:
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return digest.hex()

    @staticmethod
    def _user_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "full_name": str(row["full_name"]),
            "email": str(row["email"]),
            "institution": str(row["institution"]),
            "role": str(row["role"]),
            "created_at": str(row["created_at"]),
        }

    def signup(
        self,
        *,
        full_name: str,
        email: str,
        password: str,
        institution: str = "",
        role: str = "Campus Counsellor",
    ) -> tuple[dict[str, Any], str]:
        norm_email = email.strip().lower()
        salt = secrets.token_hex(16)
        pw_hash = self._hash_password(password, salt)
        now = datetime.now(timezone.utc)
        created_at = now.isoformat()

        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT id FROM users WHERE email = ?", (norm_email,)).fetchone()
            if existing is not None:
                raise AuthConflictError("An account with this email already exists.")
            cur = conn.execute(
                """
                INSERT INTO users (full_name, email, institution, role, password_hash, salt, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (full_name.strip(), norm_email, institution.strip(), role.strip() or "Campus Counsellor", pw_hash, salt, created_at),
            )
            user_id = int(cur.lastrowid)
            token = secrets.token_urlsafe(32)
            expires_at = (now + timedelta(days=7)).isoformat()
            conn.execute(
                "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token, user_id, created_at, expires_at),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            assert row is not None
            return self._user_dict(row), token

    def login(self, *, email: str, password: str) -> tuple[dict[str, Any], str]:
        norm_email = email.strip().lower()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row is None:
                raise AuthInvalidError("Invalid email or password.")
            expected = str(row["password_hash"])
            actual = self._hash_password(password, str(row["salt"]))
            if not hmac.compare_digest(expected, actual):
                raise AuthInvalidError("Invalid email or password.")

            now = datetime.now(timezone.utc)
            token = secrets.token_urlsafe(32)
            expires_at = (now + timedelta(days=7)).isoformat()
            conn.execute(
                "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token, int(row["id"]), now.isoformat(), expires_at),
            )
            conn.commit()
            return self._user_dict(row), token

    def get_user_by_token(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT u.*, s.expires_at
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token = ?
                """,
                (token,),
            ).fetchone()
            if row is None:
                return None
            try:
                exp = datetime.fromisoformat(str(row["expires_at"]))
                if exp < datetime.now(timezone.utc):
                    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                    conn.commit()
                    return None
            except ValueError:
                return None
            return self._user_dict(row)

    def logout(self, token: str | None) -> None:
        if not token:
            return
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
