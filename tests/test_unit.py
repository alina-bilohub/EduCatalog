"""Модульні тести: правила доступу, файли, пошуковий запит, паролі."""
import io
import itertools
import zipfile

import pytest
from werkzeug.datastructures import FileStorage

from catalog import access, files, repo, security
from catalog.web.auth import _safe_next
from conftest import PW


# ---------- TC-U01: правила доступу проти незалежного еталона ----------------
def oracle_view(role, uid, m, teaches, enrolled):
    manage = role == "admin" or (role == "teacher" and teaches and (m["cat"] != "private" or m["author"] == uid))
    if role == "admin" or manage:
        return True
    if m["status"] != "active":
        return False
    if m["cat"] == "public":
        return True
    if m["cat"] == "course":
        return role == "student" and enrolled
    if m["cat"] == "staff":
        return role == "teacher"
    return False


def test_u01_access_clause_matches_oracle(env):
    """TC-U01 (FR-02, NFR-06): SQL-предикат доступу збігається з еталоном для всіх комбінацій."""
    db = env.db()
    checked = 0
    cats = {"public": 1, "course": 2, "staff": 3, "private": 4}
    for (login, role), cat, status, own, teaches_it in itertools.product(
            [("stud1", "student"), ("stud2", "student"), ("teach1", "teacher"), ("teach2", "teacher"), ("admin", "admin")],
            cats, ("active", "archived"), (True, False), (True, False)):
        # окремий матеріал на кожну комбінацію (автор t1 або t2)
        author = env.ids["teach1"] if own else env.ids["teach2"]
        disc = env.ids["D1"] if teaches_it else env.ids["D2"]
        mid = db.execute("INSERT INTO materials(discipline_id,title,category_id,author_id,status) VALUES (?,?,?,?,?)",
                         (disc, "Тест доступу", cats[cat], author, status)).lastrowid
        user = db.execute("SELECT * FROM users WHERE login=?", (login,)).fetchone()
        teaches = db.execute("SELECT 1 FROM discipline_teachers WHERE discipline_id=? AND user_id=?", (disc, user["id"])).fetchone() is not None
        enrolled = db.execute("SELECT 1 FROM enrollments WHERE discipline_id=? AND user_id=?", (disc, user["id"])).fetchone() is not None
        expected = oracle_view(role, user["id"], {"cat": cat, "status": status, "author": author}, teaches, enrolled)
        assert access.can_view(db, user, mid) == expected, (login, cat, status, own, teaches_it)
        checked += 1
    assert checked == 5 * 4 * 2 * 2 * 2


def test_u02_manage_rules(env):
    """TC-U02 (FR-13): керувати може адмін або викладач дисципліни; чужий «Закритий» — лише автор."""
    db = env.db()
    t1, t2, s1, admin = (env.user(x) for x in ("teach1", "teach2", "stud1", "admin"))
    assert access.can_manage(db, t1, env.ids["m_public"])
    assert not access.can_manage(db, t2, env.ids["m_public"])
    assert not access.can_manage(db, s1, env.ids["m_public"])
    assert access.can_manage(db, admin, env.ids["m_private"])
    assert access.can_create_in(db, t1, env.ids["D1"]) and not access.can_create_in(db, t1, env.ids["D2"])
    assert not access.can_create_in(db, s1, env.ids["D1"])


# ---------- файли --------------------------------------------------------------
def fstore(name, data):
    return FileStorage(stream=io.BytesIO(data), filename=name)


def docx_bytes(with_ct=True):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if with_ct:
            z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document><w:t>Привіт &amp; світ</w:t></w:document>")
    return buf.getvalue()


@pytest.mark.parametrize("name,expected", [
    ("../../etc/passwd", "passwd"), ("C:\\temp\\звіт.pdf", "звіт.pdf"), ("a:b*c?.txt", "a_b_c_.txt"),
    ("  .hidden.txt ", "hidden.txt"), ("tab\tname\n.md", "tabname.md"),
])
def test_u03_clean_filename(name, expected):
    """TC-U03 (FR-15): очищення імені файла (шляхи, керівні символи, заборонені знаки)."""
    assert files.clean_filename(name) == expected


def test_u04_clean_filename_length():
    """TC-U04 (FR-15): довге ім'я скорочується зі збереженням розширення."""
    n = files.clean_filename("а" * 400 + ".pdf")
    assert len(n) <= 150 and n.endswith(".pdf")


def test_u05_validation_errors():
    """TC-U05 (FR-15..17): кожна помилка валідації має власний код."""
    allowed = {"pdf", "txt", "docx"}
    cases = [
        (None, "missing"), (fstore("", b"x"), "missing"), (fstore("noext", b"x"), "bad_name"),
        (fstore("virus.exe", b"MZ"), "forbidden_type"), (fstore("a.txt", b""), "empty"),
        (fstore("big.txt", b"x" * 5001), "too_large"), (fstore("fake.pdf", b"MZ\x90\x00"), "content_mismatch"),
        (fstore("bin.txt", b"abc\x00def"), "content_mismatch"), (fstore("cp1251.txt", "тест".encode("cp1251")), "not_utf8"),
        (fstore("x.docx", docx_bytes(False)), "content_mismatch"), (fstore("y.docx", b"PK-not-zip"), "content_mismatch"),
    ]
    for storage, code in cases:
        with pytest.raises(files.UploadError) as e:
            files.read_upload(storage, allowed, 5000)
        assert e.value.code == code, code


def test_u06_boundary_size():
    """TC-U06 (FR-16): файл рівно на межі дозволений, на 1 байт більше — ні."""
    assert files.read_upload(fstore("ok.txt", b"a" * 100), {"txt"}, 100).size == 100
    with pytest.raises(files.UploadError):
        files.read_upload(fstore("no.txt", b"a" * 101), {"txt"}, 100)


def test_u07_extension_case_and_double_ext():
    """TC-U07 (FR-15): розширення нечутливе до регістру; подвійне розширення береться останнє."""
    assert files.read_upload(fstore("Lecture.PDF", b"%PDF-1.4 x"), {"pdf"}, 100).ext == "pdf"
    with pytest.raises(files.UploadError):
        files.read_upload(fstore("shell.php.exe", b"MZ"), {"pdf"}, 100)


def test_u08_extract_text_formats():
    """TC-U08 (FR-06, FR-08): витяг тексту: txt, docx, непідтримуваний, порожній, пошкоджений pdf."""
    assert files.extract_text("txt", "привіт".encode()) == ("indexed", "привіт")
    st, text = files.extract_text("docx", docx_bytes())
    assert st == "indexed" and "Привіт & світ" in text
    assert files.extract_text("pptx", b"PK")[0] == "unsupported"
    assert files.extract_text("png", b"x")[0] == "unsupported"
    assert files.extract_text("txt", b"   \n")[0] == "empty"
    assert files.extract_text("pdf", b"%PDF-broken")[0] == "failed"


def test_u09_stored_name_safe(tmp_path):
    """TC-U09 (NFR-02): шлях у сховищі будується лише з 32 hex-символів (без path traversal)."""
    with pytest.raises(ValueError):
        files.path_for(tmp_path, "../../etc/passwd")
    up = files.read_upload(fstore("a.txt", b"hello"), {"txt"}, 100)
    name = files.store(tmp_path, up)
    assert files.path_for(tmp_path, name).read_bytes() == b"hello"


# ---------- пошуковий запит, паролі, redirect -----------------------------------
@pytest.mark.parametrize("q,expected", [
    ("алгоритм", '"алгоритм"*'), ("a b", '"a"* AND "b"*'), ('" OR 1=1 --', '"OR"* AND "1"* AND "1"*'),
    ("***", None), ("", None), ("NEAR(a b) col:x", '"NEAR"* AND "a"* AND "b"* AND "col"* AND "x"*'),
])
def test_u10_fts_query_sanitized(q, expected):
    """TC-U10 (FR-05, NFR-02): користувацький рядок не може змінити синтаксис FTS5."""
    assert repo.fts_query(q) == expected


def test_u11_fts_scope_meta():
    """TC-U11 (FR-05): режим «лише метадані» обмежує колонки індексу."""
    assert repo.fts_query("лекція", "meta").startswith("{title description keywords} :")


def test_u12_password_policy():
    """TC-U12 (NFR-01): довжина 15–64, відхилення слабких і збігу з логіном."""
    assert security.validate_password("short") is not None
    assert security.validate_password("x" * 65) is not None
    assert security.validate_password("passwordpassword") is not None
    assert security.validate_password("Admin-Login-12345", "admin-login-12345") is not None
    assert security.validate_password("x" * 15) is None and security.validate_password("x" * 64) is None
    assert security.validate_password("п" * 15) is None   # довжина в символах Unicode


def test_u13_password_hash_scrypt():
    """TC-U13 (NFR-01): пароль зберігається як солоний scrypt-хеш, перевірка працює."""
    h = security.hash_password(PW)
    assert h.startswith("scrypt:") and PW not in h
    assert security.hash_password(PW) != h
    assert security.verify_password(h, PW) and not security.verify_password(h, PW + "x")
    assert not security.verify_password(None, PW)


@pytest.mark.parametrize("target,ok", [("/catalog?page=2", True), ("//evil.com", False), ("https://evil.com", False),
                                       ("", False), (None, False), ("/\\evil.com", False)])
def test_u14_safe_next(env, target, ok):
    """TC-U14 (NFR-02): перенаправлення після входу лише на внутрішні адреси."""
    with env.app.test_request_context():
        result = _safe_next(target)
    assert result == (target if ok else "/")
