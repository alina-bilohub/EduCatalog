from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import repo
from ..db import get_db
from . import csrf_protected, roles_required

bp = Blueprint("admin", __name__, url_prefix="/admin")


def _uid(name):
    try:
        return int(request.form.get(name, ""))
    except ValueError:
        raise repo.Invalid("Некоректний ідентифікатор.") from None


@bp.route("/users", methods=["GET", "POST"])
@roles_required("admin")
def users():
    db = get_db()
    error, status = None, 200
    values = {}
    if request.method == "POST":
        from ..security import verify_csrf
        verify_csrf()
        values = {k: request.form.get(k, "") for k in ("login", "display_name", "role")}
        try:
            repo.create_user(db, g.user, values["login"], values["display_name"], values["role"],
                             request.form.get("password", ""))
            flash("Користувача створено.", "ok")
            return redirect(url_for("admin.users"), 303)
        except (repo.Invalid, repo.Conflict) as e:
            error, status = e.message, e.status
    rows = db.execute("SELECT id, login, display_name, role, is_active, created_at FROM users ORDER BY role, login").fetchall()
    return render_template("admin_users.html", rows=rows, error=error, values=values), status


@bp.route("/users/<int:uid>/active", methods=["POST"])
@roles_required("admin")
@csrf_protected
def user_active(uid):
    repo.set_user_active(get_db(), g.user, uid, request.form.get("active") == "1")
    flash("Статус користувача змінено.", "ok")
    return redirect(url_for("admin.users"), 303)


@bp.route("/disciplines", methods=["GET", "POST"])
@roles_required("admin")
def disciplines():
    db = get_db()
    error, status = None, 200
    if request.method == "POST":
        from ..security import verify_csrf
        verify_csrf()
        try:
            repo.create_discipline(db, g.user, request.form.get("code"), request.form.get("title"),
                                   request.form.get("description", ""))
            flash("Дисципліну створено.", "ok")
            return redirect(url_for("admin.disciplines"), 303)
        except (repo.Invalid, repo.Conflict) as e:
            error, status = e.message, e.status
    rows = db.execute(
        "SELECT d.*, (SELECT COUNT(*) FROM materials m WHERE m.discipline_id=d.id) AS materials,"
        " (SELECT COUNT(*) FROM enrollments e WHERE e.discipline_id=d.id) AS students,"
        " (SELECT group_concat(u.display_name, ', ') FROM discipline_teachers t JOIN users u ON u.id=t.user_id"
        "  WHERE t.discipline_id=d.id) AS teachers FROM disciplines d ORDER BY d.title").fetchall()
    members = db.execute("SELECT id, display_name, login, role FROM users WHERE role IN ('teacher','student') AND is_active=1"
                         " ORDER BY role DESC, display_name").fetchall()
    return render_template("admin_disciplines.html", rows=rows, members=members, error=error), status


@bp.route("/disciplines/<int:did>/members", methods=["POST"])
@roles_required("admin")
@csrf_protected
def add_member(did):
    repo.assign_member(get_db(), g.user, did, _uid("user_id"))
    flash("Користувача прив'язано до дисципліни.", "ok")
    return redirect(url_for("admin.disciplines"), 303)


@bp.route("/audit")
@roles_required("admin")
def audit():
    db = get_db()
    rows = db.execute(
        "SELECT a.*, u.login FROM audit_log a LEFT JOIN users u ON u.id = a.user_id ORDER BY a.id DESC LIMIT 200").fetchall()
    stats = db.execute(
        "SELECT m.title, v.version_no, COUNT(r.id) AS n FROM download_records r JOIN material_versions v ON v.id=r.version_id"
        " JOIN materials m ON m.id=v.material_id GROUP BY v.id ORDER BY n DESC LIMIT 10").fetchall()
    return render_template("admin_audit.html", rows=rows, stats=stats)
