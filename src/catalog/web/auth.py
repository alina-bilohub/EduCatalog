from __future__ import annotations

from urllib.parse import urlparse

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for

from .. import security
from ..db import get_db
from . import csrf_protected, login_required

bp = Blueprint("auth", __name__)


def _safe_next(target: str | None) -> str:
    """Дозволяє лише внутрішні відносні адреси (захист від open redirect)."""
    if (target and target.startswith("/") and not target.startswith("//") and "\\" not in target
            and not urlparse(target).netloc):
        return target
    return url_for("catalog.index")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html", next=request.args.get("next", ""))
    security.verify_csrf()
    db = get_db()
    login_name = (request.form.get("login") or "").strip()[:64]
    password = request.form.get("password") or ""
    cfg = current_app.config
    if security.is_locked(db, login_name, cfg["MAX_FAILED_LOGINS"], cfg["LOCKOUT_SECONDS"]):
        security.audit(db, None, "login_locked", "user", None, login_name)
        return render_template("login.html", next=request.form.get("next", ""),
                               error="Забагато невдалих спроб. Спробуйте через 10 хвилин."), 429
    row = db.execute("SELECT * FROM users WHERE login=?", (login_name,)).fetchone()
    ok = security.verify_password(row["password_hash"] if row else None, password) and row["is_active"]
    if not ok:
        security.register_failure(db, login_name)
        security.audit(db, row["id"] if row else None, "login_fail", "user", None, login_name)
        return render_template("login.html", next=request.form.get("next", ""),
                               error="Невірний логін або пароль."), 401
    security.clear_failures(db, login_name)
    session.clear()                 # нова сесія після входу (проти фіксації сесії)
    session["uid"] = row["id"]
    session.permanent = True
    security.audit(db, row["id"], "login_ok", "user", row["id"])
    return redirect(_safe_next(request.form.get("next")))


@bp.route("/logout", methods=["POST"])
@login_required
@csrf_protected
def logout():
    session.clear()
    flash("Ви вийшли з системи.", "ok")
    return redirect(url_for("auth.login"))
