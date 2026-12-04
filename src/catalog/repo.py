"""Доменна логіка каталогу: пошук, створення, версії, видимість, архів, адміністрування."""
from __future__ import annotations

import math
import re
import sqlite3

from . import access, files
from .db import tx
from .security import audit, hash_password, validate_password


class DomainError(Exception):
    """Базова помилка бізнес-правил. status — відповідний HTTP-код."""
    status = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class Forbidden(DomainError):
    status = 403


class NotFound(DomainError):
    status = 404


class Conflict(DomainError):
    status = 409


class Invalid(DomainError):
    status = 400


SORTS = {
    "new": "m.updated_at DESC, m.id DESC",
    "old": "m.updated_at ASC, m.id ASC",
    "title": "m.title COLLATE NOCASE ASC, m.id ASC",
    "size": "v.size_bytes DESC, m.id ASC",
}
PAGE_SIZE = 10


# ---------------------------------------------------------------- пошук ----

def fts_query(q: str, scope: str = "all") -> str | None:
    """Безпечно перетворює введений рядок на запит FTS5 (лише слова, префіксний пошук, AND)."""
    tokens = re.findall(r"\w+", q or "", flags=re.UNICODE)[:8]
    if not tokens:
        return None
    expr = " AND ".join(f'"{t}"*' for t in tokens)
    if scope == "meta":
        return "{title description keywords} : (" + expr + ")"
    return expr


def search_materials(db, user, *, q="", discipline_id=None, category=None, ext=None,
                     archived=False, sort="new", page=1, scope="all", page_size=PAGE_SIZE):
    view_sql, params = access.view_clause(user)
    where = [view_sql]
    if archived:
        where.append("m.status = 'archived'")
    else:
        where.append("m.status = 'active'")
    if discipline_id:
        where.append("m.discipline_id = :disc")
        params["disc"] = discipline_id
    if category:
        where.append("c.code = :cat")
        params["cat"] = category
    if ext:
        where.append("v.ext = :ext")
        params["ext"] = ext
    q = (q or "").strip()
    if q:
        fq = fts_query(q, scope)
        if fq is None:
            return [], 0, 1, 1
        where.append("m.id IN (SELECT rowid FROM materials_fts WHERE materials_fts MATCH :fq)")
        params["fq"] = fq
    frm = (
        " FROM materials m JOIN disciplines d ON d.id = m.discipline_id"
        " JOIN access_categories c ON c.id = m.category_id"
        " JOIN users u ON u.id = m.author_id"
        " LEFT JOIN material_versions v ON v.id = m.current_version_id"
        " WHERE " + " AND ".join(where)
    )
    total = db.execute("SELECT COUNT(*)" + frm, params).fetchone()[0]
    pages = max(1, math.ceil(total / page_size))
    page = min(max(1, page), pages)
    order = SORTS.get(sort, SORTS["new"])
    rows = db.execute(
        "SELECT m.id, m.title, m.description, m.keywords, m.status, m.updated_at,"
        " d.code AS dcode, d.title AS dtitle, c.code AS ccode, c.title AS ctitle, u.display_name AS author,"
        " v.version_no, v.original_name, v.ext, v.size_bytes, v.uploaded_at, v.text_status"
        + frm + f" ORDER BY {order} LIMIT :lim OFFSET :off",
        {**params, "lim": page_size, "off": (page - 1) * page_size},
    ).fetchall()
    return rows, total, page, pages


# ------------------------------------------------------------ читання ----

def get_material(db, user, material_id: int):
    """Повертає матеріал, якщо він існує і доступний; інакше NotFound / Forbidden."""
    row = db.execute(
        "SELECT m.*, d.code AS dcode, d.title AS dtitle, c.code AS ccode, c.title AS ctitle,"
        " u.display_name AS author FROM materials m JOIN disciplines d ON d.id = m.discipline_id"
        " JOIN access_categories c ON c.id = m.category_id JOIN users u ON u.id = m.author_id"
        " WHERE m.id = ?", (material_id,)).fetchone()
    if row is None:
        raise NotFound("Матеріал не знайдено.")
    if not access.can_view(db, user, material_id):
        audit(db, user["id"], "access_denied", "material", material_id)
        raise Forbidden("Доступ до цього матеріалу заборонено.")
    return row


def list_versions(db, material_id: int):
    return db.execute(
        "SELECT v.*, u.display_name AS uploader, (SELECT COUNT(*) FROM download_records r WHERE r.version_id = v.id) AS downloads"
        " FROM material_versions v JOIN users u ON u.id = v.uploaded_by"
        " WHERE v.material_id = ? ORDER BY v.version_no DESC", (material_id,)).fetchall()


def get_version_for_access(db, user, version_id: int):
    """Перевірка прав для прямого звернення до версії (завантаження/перегляд)."""
    v = db.execute("SELECT v.*, m.current_version_id FROM material_versions v JOIN materials m ON m.id = v.material_id"
                   " WHERE v.id = ?", (version_id,)).fetchone()
    if v is None:
        raise NotFound("Версію не знайдено.")
    if not access.can_view(db, user, v["material_id"]):
        audit(db, user["id"], "download_denied", "version", version_id)
        raise Forbidden("Доступ до цього файла заборонено.")
    if v["id"] != v["current_version_id"] and not access.can_manage(db, user, v["material_id"]):
        audit(db, user["id"], "download_denied", "version", version_id, "стара версія")
        raise Forbidden("Попередні версії доступні лише викладачам дисципліни та адміністратору.")
    return v


def record_download(db, user, version_id: int) -> None:
    db.execute("INSERT INTO download_records(version_id, user_id) VALUES (?,?)", (version_id, user["id"]))


def disciplines_for(db, user):
    if user["role"] == "admin":
        return db.execute("SELECT * FROM disciplines ORDER BY title").fetchall()
    if user["role"] == "teacher":
        return db.execute("SELECT d.* FROM disciplines d JOIN discipline_teachers t ON t.discipline_id = d.id"
                          " WHERE t.user_id = ? ORDER BY d.title", (user["id"],)).fetchall()
    return db.execute("SELECT d.* FROM disciplines d JOIN enrollments e ON e.discipline_id = d.id"
                      " WHERE e.user_id = ? ORDER BY d.title", (user["id"],)).fetchall()


def all_disciplines(db):
    return db.execute("SELECT * FROM disciplines ORDER BY title").fetchall()


def categories(db):
    return db.execute("SELECT * FROM access_categories ORDER BY id").fetchall()


# ------------------------------------------------------ валідація полів ----

def _clean_meta(title: str, description: str, keywords: str) -> tuple[str, str, str]:
    title, description, keywords = (title or "").strip(), (description or "").strip(), (keywords or "").strip()
    if not 3 <= len(title) <= 200:
        raise Invalid("Назва має містити від 3 до 200 символів.")
    if len(description) > 2000:
        raise Invalid("Опис має бути не довшим за 2000 символів.")
    if len(keywords) > 300:
        raise Invalid("Ключові слова мають бути не довшими за 300 символів.")
    return title, description, keywords


def _category_id(db, category_id) -> int:
    try:
        cid = int(category_id)
    except (TypeError, ValueError):
        raise Invalid("Оберіть категорію доступу.") from None
    if db.execute("SELECT 1 FROM access_categories WHERE id=?", (cid,)).fetchone() is None:
        raise Invalid("Невідома категорія доступу.")
    return cid


def _reindex(db, material_id: int, body: str | None = None) -> None:
    """Оновлює рядок FTS. body=None — залишити наявний текст вмісту."""
    m = db.execute("SELECT title, description, keywords FROM materials WHERE id=?", (material_id,)).fetchone()
    if body is None:
        old = db.execute("SELECT body FROM materials_fts WHERE rowid=?", (material_id,)).fetchone()
        body = old[0] if old else ""
    db.execute("DELETE FROM materials_fts WHERE rowid=?", (material_id,))
    db.execute("INSERT INTO materials_fts(rowid, title, description, keywords, body) VALUES (?,?,?,?,?)",
               (material_id, m["title"], m["description"], m["keywords"], body))


def _insert_version(db, material_id, version_no, up: files.Upload, stored, status, comment, user_id):
    cur = db.execute(
        "INSERT INTO material_versions(material_id, version_no, original_name, stored_name, ext, mime_type,"
        " size_bytes, sha256, comment, text_status, uploaded_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (material_id, version_no, up.original_name, stored, up.ext, up.mime, up.size, up.sha256,
         (comment or "").strip()[:500], status, user_id))
    return cur.lastrowid


# --------------------------------------------------------------- команди ----

def _audit_denied(db, user, action: str, material_id: int) -> None:
    """Запис про відмову робиться поза транзакцією зміни, яка щойно відкотилась."""
    audit(db, user["id"], action, "material", material_id)


def check_can_create(db, user, discipline_id) -> int:
    """Перевіряє дисципліну й право додавати до неї матеріали. Викликається ДО читання файла."""
    try:
        discipline_id = int(discipline_id)
    except (TypeError, ValueError):
        raise Invalid("Оберіть дисципліну.") from None
    if db.execute("SELECT 1 FROM disciplines WHERE id=?", (discipline_id,)).fetchone() is None:
        raise Invalid("Невідома дисципліна.")
    if not access.can_create_in(db, user, discipline_id):
        audit(db, user["id"], "create_denied", "discipline", discipline_id)
        raise Forbidden("Ви не можете додавати матеріали до цієї дисципліни.")
    return discipline_id


def require_manage(db, user, material_id: int) -> None:
    """Право зміни матеріалу. Викликається ДО читання, перевірки та збереження файла."""
    if db.execute("SELECT 1 FROM materials WHERE id=?", (material_id,)).fetchone() is None:
        raise NotFound("Матеріал не знайдено.")
    if not access.can_manage(db, user, material_id):
        _audit_denied(db, user, "version_denied", material_id)
        raise Forbidden("Ви не можете змінювати цей матеріал.")


def create_material(db, user, storage_dir, *, discipline_id, title, description, keywords, category_id, upload: files.Upload):
    title, description, keywords = _clean_meta(title, description, keywords)
    cid = _category_id(db, category_id)
    discipline_id = check_can_create(db, user, discipline_id)
    status, text = files.extract_text(upload.ext, upload.data)
    stored = files.store(storage_dir, upload)
    try:
        with tx(db):
            mid = db.execute(
                "INSERT INTO materials(discipline_id, title, description, keywords, category_id, author_id)"
                " VALUES (?,?,?,?,?,?)", (discipline_id, title, description, keywords, cid, user["id"])).lastrowid
            vid = _insert_version(db, mid, 1, upload, stored, status, "Початкова версія", user["id"])
            db.execute("UPDATE materials SET current_version_id=? WHERE id=?", (vid, mid))
            _reindex(db, mid, text)
            audit(db, user["id"], "material_created", "material", mid, title)
    except BaseException:
        files.remove(storage_dir, stored)
        raise
    return mid


def add_version(db, user, storage_dir, material_id: int, upload: files.Upload, comment: str, base_version_no):
    """Додає нову версію. Попередні версії залишаються незмінними й доступними викладачу."""
    require_manage(db, user, material_id)     # без права файл не обробляється і не записується на диск
    status, text = files.extract_text(upload.ext, upload.data)
    stored = files.store(storage_dir, upload)
    try:
        with tx(db):
            m = db.execute("SELECT id, status, current_version_id FROM materials WHERE id=?", (material_id,)).fetchone()
            if m is None:
                raise NotFound("Матеріал не знайдено.")
            if not access.can_manage(db, user, material_id):
                raise Forbidden("Ви не можете змінювати цей матеріал.")
            if m["status"] == "archived":
                raise Conflict("Матеріал в архіві. Спочатку відновіть його.")
            current = db.execute("SELECT MAX(version_no) FROM material_versions WHERE material_id=?", (material_id,)).fetchone()[0] or 0
            try:
                base = int(base_version_no)
            except (TypeError, ValueError):
                raise Invalid("Некоректний номер базової версії.") from None
            if base != current:
                raise Conflict(f"Матеріал уже оновлено до версії {current} (ви працювали з версією {base}). "
                               "Перегляньте актуальну версію та повторіть завантаження.")
            vid = _insert_version(db, material_id, current + 1, upload, stored, status, comment, user["id"])
            db.execute("UPDATE materials SET current_version_id=?, updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
                       (vid, material_id))
            _reindex(db, material_id, text)
            audit(db, user["id"], "version_added", "material", material_id, f"v{current + 1}")
    except Forbidden:
        files.remove(storage_dir, stored)
        _audit_denied(db, user, "version_denied", material_id)   # після ROLLBACK, інакше запис було б скасовано
        raise
    except BaseException:
        files.remove(storage_dir, stored)
        raise
    return current + 1


def update_material(db, user, material_id: int, *, title, description, keywords, category_id):
    title, description, keywords = _clean_meta(title, description, keywords)
    cid = _category_id(db, category_id)
    try:
        with tx(db):
            m = db.execute("SELECT category_id FROM materials WHERE id=?", (material_id,)).fetchone()
            if m is None:
                raise NotFound("Матеріал не знайдено.")
            if not access.can_manage(db, user, material_id):
                raise Forbidden("Ви не можете змінювати цей матеріал.")
            db.execute("UPDATE materials SET title=?, description=?, keywords=?, category_id=?,"
                       " updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
                       (title, description, keywords, cid, material_id))
            _reindex(db, material_id)
            if cid != m["category_id"]:
                audit(db, user["id"], "visibility_changed", "material", material_id, f"{m['category_id']}->{cid}")
            audit(db, user["id"], "material_updated", "material", material_id)
    except Forbidden:
        _audit_denied(db, user, "edit_denied", material_id)
        raise


def set_archived(db, user, material_id: int, archived: bool) -> None:
    try:
        _set_archived(db, user, material_id, archived)
    except Forbidden:
        _audit_denied(db, user, "archive_denied", material_id)
        raise


def _set_archived(db, user, material_id: int, archived: bool) -> None:
    with tx(db):
        m = db.execute("SELECT status FROM materials WHERE id=?", (material_id,)).fetchone()
        if m is None:
            raise NotFound("Матеріал не знайдено.")
        if not access.can_manage(db, user, material_id):
            raise Forbidden("Ви не можете змінювати цей матеріал.")
        target = "archived" if archived else "active"
        if m["status"] == target:
            raise Conflict("Матеріал уже в архіві." if archived else "Матеріал не перебуває в архіві.")
        if archived:
            db.execute("UPDATE materials SET status='archived', archived_at=strftime('%Y-%m-%dT%H:%M:%SZ','now'),"
                       " archived_by=? WHERE id=?", (user["id"], material_id))
        else:
            db.execute("UPDATE materials SET status='active', archived_at=NULL, archived_by=NULL,"
                       " updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?", (material_id,))
        audit(db, user["id"], "archived" if archived else "restored", "material", material_id)


# ------------------------------------------------------ адміністрування ----

def _require_admin(user):
    if user["role"] != "admin":
        raise Forbidden("Потрібні права адміністратора.")


def create_user(db, admin, login: str, display_name: str, role: str, password: str) -> int:
    _require_admin(admin)
    login, display_name = (login or "").strip(), (display_name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", login):
        raise Invalid("Логін: 3–32 символи (латиниця, цифри, _ . -).")
    if not 2 <= len(display_name) <= 100:
        raise Invalid("Ім'я має містити від 2 до 100 символів.")
    if role not in ("student", "teacher", "admin"):
        raise Invalid("Невідома роль.")
    err = validate_password(password or "", login)
    if err:
        raise Invalid(err)
    try:
        with tx(db):
            uid = db.execute("INSERT INTO users(login, display_name, role, password_hash) VALUES (?,?,?,?)",
                             (login, display_name, role, hash_password(password))).lastrowid
            audit(db, admin["id"], "user_created", "user", uid, f"{login}/{role}")
    except sqlite3.IntegrityError:
        raise Conflict("Користувач з таким логіном уже існує.") from None
    return uid


def set_user_active(db, admin, user_id: int, active: bool) -> None:
    _require_admin(admin)
    if user_id == admin["id"] and not active:
        raise Conflict("Не можна деактивувати власний обліковий запис.")
    with tx(db):
        if db.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone() is None:
            raise NotFound("Користувача не знайдено.")
        db.execute("UPDATE users SET is_active=? WHERE id=?", (1 if active else 0, user_id))
        audit(db, admin["id"], "user_activated" if active else "user_deactivated", "user", user_id)


def create_discipline(db, admin, code: str, title: str, description: str = "") -> int:
    _require_admin(admin)
    code, title = (code or "").strip(), (title or "").strip()
    if not 2 <= len(code) <= 20:
        raise Invalid("Код дисципліни: 2–20 символів.")
    if not 3 <= len(title) <= 150:
        raise Invalid("Назва дисципліни: 3–150 символів.")
    try:
        with tx(db):
            did = db.execute("INSERT INTO disciplines(code, title, description) VALUES (?,?,?)",
                             (code, title, (description or "").strip())).lastrowid
            audit(db, admin["id"], "discipline_created", "discipline", did, code)
    except sqlite3.IntegrityError:
        raise Conflict("Дисципліна з таким кодом уже існує.") from None
    return did


def assign_member(db, admin, discipline_id: int, user_id: int) -> None:
    """Призначає викладача або записує студента на дисципліну залежно від ролі користувача."""
    _require_admin(admin)
    with tx(db):
        u = db.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
        if u is None or db.execute("SELECT 1 FROM disciplines WHERE id=?", (discipline_id,)).fetchone() is None:
            raise NotFound("Користувача або дисципліну не знайдено.")
        if u["role"] == "teacher":
            table = "discipline_teachers"
        elif u["role"] == "student":
            table = "enrollments"
        else:
            raise Invalid("Адміністратора не прив'язують до дисципліни.")
        cur = db.execute(f"INSERT OR IGNORE INTO {table}(discipline_id, user_id) VALUES (?,?)", (discipline_id, user_id))
        if cur.rowcount == 0:
            raise Conflict("Користувач уже прив'язаний до цієї дисципліни.")
        audit(db, admin["id"], "member_assigned", "discipline", discipline_id, f"user {user_id}")
