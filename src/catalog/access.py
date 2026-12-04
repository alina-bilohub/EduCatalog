"""Правила доступу до матеріалів — єдине місце, де вони описані.

Правила (m — матеріал, u — користувач):
  manage(u, m): admin, або викладач цієї дисципліни (якщо матеріал «Закритий» — лише його автор).
  view(u, m):   manage(u, m), або (матеріал активний і виконується правило його категорії):
                public — будь-який авторизований; course — студент, записаний на дисципліну;
                staff — будь-який викладач; private — лише manage.
Ті самі предикати використовуються і для списків/пошуку, і для прямих запитів
(перегляд, завантаження), тому прихований у списку матеріал не можна відкрити за URL.
"""
from __future__ import annotations

# Псевдоніми у запитах: m — materials, c — access_categories


def manage_clause(user) -> tuple[str, dict]:
    if user["role"] == "admin":
        return "1=1", {}
    if user["role"] != "teacher":
        return "0=1", {}
    sql = (
        "(EXISTS (SELECT 1 FROM discipline_teachers dt WHERE dt.discipline_id = m.discipline_id AND dt.user_id = :uid)"
        " AND (c.code <> 'private' OR m.author_id = :uid))"
    )
    return sql, {"uid": user["id"]}


def view_clause(user) -> tuple[str, dict]:
    if user["role"] == "admin":
        return "1=1", {}
    manage_sql, params = manage_clause(user)
    sql = (
        f"({manage_sql} OR (m.status = 'active' AND ("
        " c.code = 'public'"
        " OR (c.code = 'course' AND :role = 'student' AND EXISTS ("
        "     SELECT 1 FROM enrollments e WHERE e.discipline_id = m.discipline_id AND e.user_id = :uid))"
        " OR (c.code = 'staff' AND :role = 'teacher')"
        ")))"
    )
    return sql, {**params, "uid": user["id"], "role": user["role"]}


_BASE = "SELECT 1 FROM materials m JOIN access_categories c ON c.id = m.category_id WHERE m.id = :mid AND "


def can_view(db, user, material_id: int) -> bool:
    sql, params = view_clause(user)
    return db.execute(_BASE + sql, {**params, "mid": material_id}).fetchone() is not None


def can_manage(db, user, material_id: int) -> bool:
    sql, params = manage_clause(user)
    return db.execute(_BASE + sql, {**params, "mid": material_id}).fetchone() is not None


def can_create_in(db, user, discipline_id: int) -> bool:
    if user["role"] == "admin":
        return True
    if user["role"] != "teacher":
        return False
    return db.execute(
        "SELECT 1 FROM discipline_teachers WHERE discipline_id=? AND user_id=?", (discipline_id, user["id"])
    ).fetchone() is not None
