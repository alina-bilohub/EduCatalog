"""Безпека: паролі, CSRF, обмеження спроб входу, аудит."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from flask import abort, request, session
from werkzeug.security import check_password_hash, generate_password_hash

PASSWORD_MIN = 15   # NIST SP 800-63B-4: мінімум 15 символів для однофакторної автентифікації
PASSWORD_MAX = 64
_WEAK = {"passwordpassword", "123456789012345", "qwertyuiopasdfgh", "aaaaaaaaaaaaaaa"}
# Фіктивний хеш: вирівнює час відповіді для неіснуючого логіна
# scrypt є не в кожній збірці Python (напр. системний Python 3.9 на macOS без нього).
_METHOD = "scrypt" if hasattr(hashlib, "scrypt") else "pbkdf2:sha256:600000"
_DUMMY_HASH = generate_password_hash("dummy-password-for-timing-only", method=_METHOD)


def validate_password(password: str, login: str = "") -> str | None:
    """Повертає текст помилки або None, якщо пароль припустимий."""
    if len(password) < PASSWORD_MIN:
        return f"Пароль має містити щонайменше {PASSWORD_MIN} символів."
    if len(password) > PASSWORD_MAX:
        return f"Пароль має бути не довшим за {PASSWORD_MAX} символів."
    if password.lower() in _WEAK or (login and password.lower() == login.lower()):
        return "Цей пароль занадто простий."
    return None


def hash_password(password: str) -> str:
    return generate_password_hash(password, method=_METHOD)  # scrypt, якщо доступний


def verify_password(stored_hash: str | None, password: str) -> bool:
    return check_password_hash(stored_hash or _DUMMY_HASH, password) and stored_hash is not None


def csrf_token() -> str:
    token = session.get("_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf"] = token
    return token


def verify_csrf() -> None:
    sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
    expected = session.get("_csrf", "")
    if not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
        abort(400, description="Недійсний CSRF-токен. Оновіть сторінку та повторіть дію.")


# --- обмеження спроб входу --------------------------------------------------

def is_locked(db, login: str, max_failed: int, window: int) -> bool:
    since = int(time.time()) - window
    n = db.execute("SELECT COUNT(*) FROM login_attempts WHERE login=? AND at>?", (login, since)).fetchone()[0]
    return n >= max_failed


def register_failure(db, login: str) -> None:
    db.execute("INSERT INTO login_attempts(login, at) VALUES (?,?)", (login, int(time.time())))


def clear_failures(db, login: str) -> None:
    db.execute("DELETE FROM login_attempts WHERE login=?", (login,))


def audit(db, user_id, action: str, object_type: str = "", object_id=None, detail: str = "") -> None:
    db.execute(
        "INSERT INTO audit_log(user_id, action, object_type, object_id, detail) VALUES (?,?,?,?,?)",
        (user_id, action, object_type, object_id, detail[:500]),
    )
