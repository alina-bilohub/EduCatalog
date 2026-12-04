"""Електронний каталог навчальних матеріалів (Flask + SQLite)."""
from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from flask import Flask, g, jsonify, render_template, request, session
from werkzeug.exceptions import HTTPException

from . import db as dbmod
from .repo import DomainError
from .security import csrf_token

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_EXT = {"pdf", "docx", "pptx", "xlsx", "txt", "md", "csv", "png", "jpg", "jpeg", "zip"}


def _secret(path: Path) -> str:
    env = os.environ.get("CATALOG_SECRET_KEY")
    if env:
        return env
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return path.read_text().strip()


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__)
    inst = ROOT / "instance"
    max_mb = int(os.environ.get("CATALOG_MAX_UPLOAD_MB", "10"))
    app.config.update(
        DATABASE=os.environ.get("CATALOG_DATABASE", str(inst / "catalog.db")),
        STORAGE_DIR=os.environ.get("CATALOG_STORAGE_DIR", str(inst / "storage")),
        MAX_UPLOAD_BYTES=max_mb * 1024 * 1024,
        ALLOWED_EXTENSIONS=set(DEFAULT_EXT),
        MIGRATIONS_DIR=str(ROOT / "migrations"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("CATALOG_COOKIE_SECURE", "0") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        MAX_FAILED_LOGINS=5,
        LOCKOUT_SECONDS=600,
    )
    if overrides:
        app.config.update(overrides)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = _secret(inst / "secret_key")
    # запас на службові поля multipart; точну перевірку розміру робить files.read_upload
    app.config["MAX_CONTENT_LENGTH"] = app.config["MAX_UPLOAD_BYTES"] + 64 * 1024

    Path(app.config["STORAGE_DIR"]).mkdir(parents=True, exist_ok=True)
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    conn = dbmod.connect(app.config["DATABASE"])
    dbmod.migrate(conn, app.config["MIGRATIONS_DIR"])
    conn.close()
    app.teardown_appcontext(dbmod.close_db)

    from .web import admin, api, auth, catalog

    for bp in (auth.bp, catalog.bp, admin.bp, api.bp):
        app.register_blueprint(bp)

    @app.before_request
    def load_user():
        g.user = None
        uid = session.get("uid")
        if uid:
            row = dbmod.get_db().execute("SELECT * FROM users WHERE id=? AND is_active=1", (uid,)).fetchone()
            if row is None:
                session.clear()
            g.user = row

    @app.after_request
    def headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; form-action 'self'")
        if g.get("user") is not None:
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    @app.context_processor
    def ctx():
        return {"csrf_token": csrf_token, "current_user": g.get("user"), "ROLE": ROLE_LABELS}

    @app.template_filter("filesize")
    def filesize(n):
        if n is None:
            return "—"
        if n < 1024:
            return f"{n} Б"
        if n < 1024 * 1024:
            return f"{n / 1024:.1f} КБ"
        return f"{n / 1024 / 1024:.1f} МБ"

    @app.template_filter("dt")
    def fmt_dt(s):
        if not s:
            return "—"
        try:
            return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").strftime("%d.%m.%Y %H:%M")
        except ValueError:
            return s

    def wants_json():
        return request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json"

    def problem(status: int, title: str, detail: str):
        body = {"type": "about:blank", "title": title, "status": status, "detail": detail}
        resp = jsonify(body)
        resp.status_code = status
        resp.mimetype = "application/problem+json"
        return resp

    TITLES = {400: "Некоректний запит", 401: "Потрібна автентифікація", 403: "Доступ заборонено",
              404: "Не знайдено", 405: "Метод не дозволено", 409: "Конфлікт стану",
              413: "Файл завеликий", 500: "Внутрішня помилка"}

    def render_error(status: int, detail: str):
        title = TITLES.get(status, "Помилка")
        if wants_json():
            return problem(status, title, detail)
        return render_template("error.html", status=status, title=title, detail=detail), status

    @app.errorhandler(DomainError)
    def domain_error(e):
        return render_error(e.status, e.message)

    @app.errorhandler(HTTPException)
    def http_error(e):
        detail = e.description
        if e.code == 413:
            detail = f"Запит перевищує допустимий розмір ({app.config['MAX_UPLOAD_BYTES'] // (1024 * 1024)} МБ)."
        return render_error(e.code or 500, detail)

    @app.errorhandler(Exception)
    def unexpected(e):
        app.logger.exception("Необроблена помилка")
        return render_error(500, "Сталася внутрішня помилка. Спробуйте пізніше.")

    return app


ROLE_LABELS = {"student": "Студент", "teacher": "Викладач", "admin": "Адміністратор"}
