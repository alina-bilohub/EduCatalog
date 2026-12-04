from __future__ import annotations

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_file, url_for)

from .. import access, files, repo
from ..security import audit, verify_csrf
from ..db import get_db
from ..files import UploadError
from . import csrf_protected, login_required, roles_required

bp = Blueprint("catalog", __name__)
PREVIEW_CHARS = 20000


def _int(name, default=None):
    try:
        return int(request.args.get(name, ""))
    except ValueError:
        return default


def _upload_status(err: UploadError) -> int:
    return 413 if err.code == "too_large" else 400


@bp.route("/")
def index():
    if g.user is None:
        return redirect(url_for("auth.login"))
    return redirect(url_for("catalog.catalog"))


def _listing(archived: bool):
    db = get_db()
    args = request.args
    ext = args.get("ext", "").lower()
    cat = args.get("category", "")
    sort = args.get("sort", "new")
    scope = args.get("scope", "all")
    rows, total, page, pages = repo.search_materials(
        db, g.user, q=args.get("q", ""), discipline_id=_int("discipline"),
        category=cat if cat in ("public", "course", "staff", "private") else None,
        ext=ext if ext in files.MIME else None, archived=archived,
        sort=sort if sort in repo.SORTS else "new", page=_int("page", 1) or 1,
        scope="meta" if scope == "meta" else "all")
    query_args = {k: v for k, v in args.items() if k != "page" and v != ""}
    return render_template(
        "catalog.html", rows=rows, total=total, page=page, pages=pages, archived=archived,
        disciplines=repo.all_disciplines(db), categories=repo.categories(db),
        exts=sorted(set(files.MIME) - {"jpeg"}), args=args, query_args=query_args)


@bp.route("/catalog")
@login_required
def catalog():
    return _listing(False)


@bp.route("/archive")
@roles_required("teacher", "admin")
def archive():
    return _listing(True)


@bp.route("/materials/<int:mid>")
@login_required
def detail(mid):
    db = get_db()
    m = repo.get_material(db, g.user, mid)
    manage = access.can_manage(db, g.user, mid)
    versions = repo.list_versions(db, mid)
    cur = next((v for v in versions if v["id"] == m["current_version_id"]), None)
    missing, preview = _file_state(current_app.config["STORAGE_DIR"], versions, cur)
    file_missing = cur is not None and cur["id"] in missing
    if missing:
        current_app.logger.warning("Матеріал %s: відсутні файли версій %s", mid, sorted(missing))
    return render_template("material.html", m=m, versions=versions, cur=cur, manage=manage, preview=preview,
                           categories=repo.categories(db), max_mb=current_app.config["MAX_UPLOAD_BYTES"] // (1024 * 1024),
                           can_view_inline=cur is not None and cur["ext"] in files.INLINE_VIEW and not file_missing,
                           file_missing=file_missing, missing=missing,
                           exts=sorted(current_app.config["ALLOWED_EXTENSIONS"]))


def _file_state(storage, versions, cur):
    """Повертає (id версій без файла, текст попереднього перегляду або None). Не кидає виняток через відсутній файл."""
    missing = {v["id"] for v in versions if not _file_exists(storage, v)}
    preview = None
    if cur is not None and cur["id"] not in missing and cur["ext"] in files.TEXT:
        try:
            data = files.path_for(storage, cur["stored_name"]).read_bytes()[: PREVIEW_CHARS * 4]
            preview = data.decode("utf-8-sig", errors="replace")[:PREVIEW_CHARS]
        except OSError:                      # файл зник між перевіркою і читанням
            missing.add(cur["id"])
    return missing, preview


def _file_exists(storage, version) -> bool:
    try:
        return files.path_for(storage, version["stored_name"]).is_file()
    except ValueError:                       # некоректне ім'я у БД = файла немає
        return False


def _form_values():
    f = request.form
    return {k: f.get(k, "") for k in ("title", "description", "keywords", "category_id", "discipline_id", "comment")}


@bp.route("/materials/new", methods=["GET", "POST"])
@roles_required("teacher", "admin")
def new():
    db = get_db()
    ctx = dict(disciplines=repo.disciplines_for(db, g.user), categories=repo.categories(db),
               max_mb=current_app.config["MAX_UPLOAD_BYTES"] // (1024 * 1024),
               exts=sorted(current_app.config["ALLOWED_EXTENSIONS"]))
    if request.method == "GET":
        return render_template("material_form.html", values={}, error=None, **ctx)
    verify_csrf()
    values = _form_values()
    try:
        repo.check_can_create(db, g.user, values["discipline_id"])      # право - до читання файла
        up = files.read_upload(request.files.get("file"), current_app.config["ALLOWED_EXTENSIONS"],
                               current_app.config["MAX_UPLOAD_BYTES"])
        mid = repo.create_material(db, g.user, current_app.config["STORAGE_DIR"], upload=up,
                                   discipline_id=values["discipline_id"], title=values["title"],
                                   description=values["description"], keywords=values["keywords"],
                                   category_id=values["category_id"])
    except UploadError as e:
        return render_template("material_form.html", values=values, error=e.message, **ctx), _upload_status(e)
    except repo.DomainError as e:
        if e.status == 403:
            raise
        return render_template("material_form.html", values=values, error=e.message, **ctx), e.status
    flash("Матеріал створено (версія 1).", "ok")
    return redirect(url_for("catalog.detail", mid=mid))


@bp.route("/materials/<int:mid>/versions", methods=["POST"])
@login_required
@csrf_protected
def add_version(mid):
    db = get_db()
    repo.get_material(db, g.user, mid)      # 404/403 (перегляд) до будь-яких дій із файлом
    repo.require_manage(db, g.user, mid)    # право зміни - до читання та перевірки файла
    try:
        up = files.read_upload(request.files.get("file"), current_app.config["ALLOWED_EXTENSIONS"],
                               current_app.config["MAX_UPLOAD_BYTES"])
        n = repo.add_version(db, g.user, current_app.config["STORAGE_DIR"], mid, up,
                             request.form.get("comment", ""), request.form.get("base_version_no"))
    except UploadError as e:
        flash(e.message, "error")
        return redirect(url_for("catalog.detail", mid=mid)), 303
    except repo.Conflict as e:
        flash(e.message, "error")
        return redirect(url_for("catalog.detail", mid=mid)), 303
    flash(f"Додано версію {n}. Попередні версії збережено.", "ok")
    return redirect(url_for("catalog.detail", mid=mid), 303)


@bp.route("/materials/<int:mid>/edit", methods=["GET", "POST"])
@roles_required("teacher", "admin")
def edit(mid):
    db = get_db()
    m = repo.get_material(db, g.user, mid)
    if not access.can_manage(db, g.user, mid):
        audit(db, g.user["id"], "edit_denied", "material", mid)
        abort(403, description="Ви не можете змінювати цей матеріал.")
    ctx = dict(m=m, categories=repo.categories(db))
    if request.method == "GET":
        return render_template("material_edit.html", values=dict(m), error=None, **ctx)
    verify_csrf()
    values = _form_values()
    try:
        repo.update_material(db, g.user, mid, title=values["title"], description=values["description"],
                             keywords=values["keywords"], category_id=values["category_id"])
    except repo.Invalid as e:
        return render_template("material_edit.html", values=values, error=e.message, **ctx), 400
    flash("Зміни збережено.", "ok")
    return redirect(url_for("catalog.detail", mid=mid), 303)


@bp.route("/materials/<int:mid>/archive", methods=["POST"])
@roles_required("teacher", "admin")
@csrf_protected
def archive_material(mid):
    repo.set_archived(get_db(), g.user, mid, True)
    flash("Матеріал переміщено в архів. Його можна відновити у розділі «Архів».", "ok")
    return redirect(url_for("catalog.catalog"), 303)


@bp.route("/materials/<int:mid>/restore", methods=["POST"])
@roles_required("teacher", "admin")
@csrf_protected
def restore_material(mid):
    repo.set_archived(get_db(), g.user, mid, False)
    flash("Матеріал відновлено з архіву.", "ok")
    return redirect(url_for("catalog.detail", mid=mid), 303)


def _send(version, as_attachment: bool):
    try:
        path = files.path_for(current_app.config["STORAGE_DIR"], version["stored_name"])
        return send_file(path, mimetype=version["mime_type"], as_attachment=as_attachment,
                         download_name=version["original_name"], conditional=False)
    except (FileNotFoundError, ValueError):
        abort(404, description="Файл відсутній у сховищі. Зверніться до адміністратора.")



@bp.route("/versions/<int:vid>/download")
@login_required
def download(vid):
    db = get_db()
    v = repo.get_version_for_access(db, g.user, vid)
    resp = _send(v, True)
    repo.record_download(db, g.user, vid)
    return resp


@bp.route("/versions/<int:vid>/view")
@login_required
def view(vid):
    db = get_db()
    v = repo.get_version_for_access(db, g.user, vid)
    if v["ext"] not in files.INLINE_VIEW:
        return render_template("preview_unsupported.html", v=v), 415
    return _send(v, False)
