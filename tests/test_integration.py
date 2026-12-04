"""Інтеграційні тести: HTTP-рівень + БД + сховище файлів."""
import re
import threading
from pathlib import Path

import pytest

from catalog import files, repo
from conftest import PW, fs, upload


def count(resp):
    return int(re.search(r"Знайдено матеріалів: <strong>(\d+)", resp.get_data(as_text=True)).group(1))


def titles(resp):
    return re.findall(r'<a href="/materials/\d+">([^<]+)</a>', resp.get_data(as_text=True))


# ---------------- автентифікація -------------------------------------------------
def test_i01_login_logout(env):
    """TC-I01 (FR-01): успішний вхід, доступ до каталогу, вихід, повторний доступ заборонений."""
    c = env.app.test_client()
    assert c.get("/catalog").status_code == 302                       # без входу — на /login
    assert env.login(c, "stud1").status_code == 302
    assert c.get("/catalog").status_code == 200
    assert env.post(c, "/logout").status_code == 302
    assert c.get("/catalog").status_code == 302


def test_i02_login_wrong_password_and_unknown_user(env):
    """TC-I02 (FR-01): невірний пароль/невідомий логін — однакове повідомлення, 401."""
    c = env.app.test_client()
    r1 = env.login(c, "stud1", "wrong-password-123456")
    r2 = env.login(c, "nouser", "wrong-password-123456")
    assert r1.status_code == r2.status_code == 401
    assert "Невірний логін або пароль" in r1.get_data(as_text=True)
    assert "Невірний логін або пароль" in r2.get_data(as_text=True)


def test_i03_login_lockout(env):
    """TC-I03 (NFR-02): після 5 невдалих спроб вхід блокується, навіть з правильним паролем."""
    c = env.app.test_client()
    for _ in range(5):
        assert env.login(c, "stud1", "wrong-password-123456").status_code == 401
    assert env.login(c, "stud1", PW).status_code == 429


def test_i04_csrf_required(env):
    """TC-I04 (NFR-02): POST без CSRF-токена відхиляється (400) і не змінює стан."""
    c = env.client("teach1")
    r = c.post(f"/materials/{env.ids['m_public']}/archive", data={})
    assert r.status_code == 400
    db = env.db()
    assert db.execute("SELECT status FROM materials WHERE id=?", (env.ids["m_public"],)).fetchone()[0] == "active"
    r = c.post("/login", data={"login": "teach1", "password": PW})
    assert r.status_code == 400


def test_i05_deactivated_user_loses_access(env):
    """TC-I05 (FR-18): деактивований користувач втрачає доступ у вже відкритій сесії."""
    s = env.client("stud1")
    assert s.get("/catalog").status_code == 200
    a = env.client("admin")
    assert env.post(a, f"/admin/users/{env.ids['stud1']}/active", {"active": "0"}, page="/admin/users").status_code == 303
    assert s.get("/catalog").status_code == 302
    assert env.login(env.app.test_client(), "stud1").status_code == 401


def test_i06_session_cookie_flags(env):
    """TC-I06 (NFR-02): cookie сесії має HttpOnly та SameSite=Lax; заголовки безпеки присутні."""
    c = env.app.test_client()
    r = env.login(c, "stud1")
    cookie = r.headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    h = c.get("/catalog").headers
    assert h["X-Content-Type-Options"] == "nosniff" and "frame-ancestors 'none'" in h["Content-Security-Policy"]
    assert h["X-Frame-Options"] == "DENY"


# ---------------- перегляд, пошук, фільтри -------------------------------------
def test_i07_student_sees_only_permitted(env):
    """TC-I07 (FR-02, FR-03): студент групи бачить public+course; не бачить staff/private; чужий студент — лише public."""
    s1 = env.client("stud1")
    t = titles(s1.get("/catalog"))
    assert "Матеріал public" in t and "Матеріал course" in t
    assert "Матеріал staff" not in t and "Матеріал private" not in t
    t2 = titles(env.client("stud2").get("/catalog"))
    assert "Матеріал public" in t2 and "Матеріал course" not in t2


def test_i08_search_filters(env):
    """TC-I08 (FR-04, FR-05): пошук за ключовим словом, фільтри за дисципліною/типом/категорією, комбінація."""
    t1 = env.client("teach1")
    assert count(t1.get("/catalog")) == 5                      # 4 свої + public D2 (чужі staff/course/private — ні)
    assert titles(t1.get("/catalog?q=ключstaff")) == ["Матеріал staff"]
    assert count(t1.get(f"/catalog?discipline={env.ids['D2']}")) == 1
    assert count(t1.get("/catalog?category=private")) == 1
    assert count(t1.get("/catalog?ext=txt")) == 5 and count(t1.get("/catalog?ext=pdf")) == 0
    assert count(t1.get(f"/catalog?discipline={env.ids['D1']}&category=course&q=course")) == 1


def test_i09_fulltext_and_meta_scope(env):
    """TC-I09 (FR-06): слово з вмісту файла знаходить матеріал у режимі «all», але не в «meta»."""
    t1 = env.client("teach1")
    assert count(t1.get("/catalog?q=індексація")) == 4
    assert count(t1.get("/catalog?q=індексація&scope=meta")) == 0
    assert count(t1.get("/catalog?q=індекс")) == 4             # префіксний пошук


def test_i10_search_does_not_leak(env):
    """TC-I10 (FR-02): пошук за вмістом не показує недоступні студентові матеріали."""
    s2 = env.client("stud2")
    assert count(s2.get("/catalog?q=private")) == 0
    assert count(s2.get("/catalog?q=ключprivate")) == 0
    assert count(env.client("admin").get("/catalog?q=ключprivate")) == 1


def test_i11_empty_and_bad_queries(env):
    """TC-I11 (FR-05): порожня вибірка, запит лише зі спецсимволів, SQL-/FTS-ін'єкція не ламають сторінку."""
    s = env.client("stud1")
    for q in ["неіснуючеслово", "***", "' OR 1=1 --", '"', "a AND", "NEAR(", "col:x", "%", "_"]:
        r = s.get("/catalog", query_string={"q": q})
        assert r.status_code == 200, q
        assert count(r) == 0, q
    assert "Нічого не знайдено" in s.get("/catalog?q=неіснуючеслово").get_data(as_text=True)


def test_i12_pagination_boundaries(env):
    """TC-I12 (FR-03): пагінація: сторінка поза межами повертається до крайньої; некоректні параметри не ламають."""
    db = env.db()
    for i in range(26):
        db.execute("INSERT INTO materials(discipline_id,title,category_id,author_id) VALUES (?,?,1,?)",
                   (env.ids["D2"], f"Масовий {i:02d}", env.ids["teach2"]))
    a = env.client("admin")
    r = a.get("/catalog?sort=title")
    assert count(r) == 31 and len(titles(r)) == 10
    assert len(titles(a.get("/catalog?sort=title&page=4"))) == 1
    assert len(titles(a.get("/catalog?sort=title&page=999"))) == 1     # обрізається до останньої
    for bad in ["0", "-3", "abc", ""]:
        assert a.get("/catalog", query_string={"page": bad}).status_code == 200
    assert a.get("/catalog?sort=DROP TABLE").status_code == 200       # невідоме сортування ігнорується


def test_i13_xss_escaped(env):
    """TC-I13 (NFR-02): HTML у назві/описі екранується у списку й картці."""
    t = env.client("teach1")
    evil = "<script>alert(1)</script>"
    r = env.post(t, "/materials/new", {"discipline_id": env.ids["D1"], "title": evil, "description": evil,
                                       "keywords": "x", "category_id": 1, "file": fs("a.txt", b"hello")},
                 page="/materials/new", content_type="multipart/form-data")
    assert r.status_code == 302
    page = t.get(r.location).get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page
    assert "<script>alert(1)</script>" not in t.get("/catalog").get_data(as_text=True)


# ---------------- завантаження та права ---------------------------------------
def current_vid(env, mid):
    db = env.db()
    return db.execute("SELECT current_version_id FROM materials WHERE id=?", (mid,)).fetchone()[0]


def test_i14_download_allowed(env):
    """TC-I14 (FR-09, FR-10): дозволений матеріал завантажується з правильним ім'ям, вмістом; запис у журналі."""
    s = env.client("stud1")
    vid = current_vid(env, env.ids["m_public"])
    r = s.get(f"/versions/{vid}/download")
    assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"]
    assert "public.txt" in r.headers["Content-Disposition"] and b"public" in r.data
    db = env.db()
    assert db.execute("SELECT COUNT(*) FROM download_records WHERE version_id=?", (vid,)).fetchone()[0] == 1


def test_i15_direct_download_denied(env):
    """TC-I15 (FR-09, FR-02): студент без права не може завантажити закритий файл за прямою адресою."""
    for cat in ("staff", "private"):
        vid = current_vid(env, env.ids["m_" + cat])
        assert env.client("stud1").get(f"/versions/{vid}/download").status_code == 403
        assert env.client("stud1").get(f"/versions/{vid}/view").status_code == 403
        assert env.client("stud1").get(f"/materials/{env.ids['m_' + cat]}").status_code == 403
    vid = current_vid(env, env.ids["m_course"])
    assert env.client("stud2").get(f"/versions/{vid}/download").status_code == 403   # не записаний на дисципліну
    db = env.db()
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action='download_denied'").fetchone()[0] == 5
    assert db.execute("SELECT COUNT(*) FROM download_records").fetchone()[0] == 0
    assert env.app.test_client().get(f"/versions/{vid}/download").status_code == 302   # без входу


def test_i16_nonexistent_and_missing_file(env):
    """TC-I16 (FR-09): неіснуючі об'єкти — 404; відсутній у сховищі файл — 404, не 500."""
    s = env.client("admin")
    assert s.get("/versions/99999/download").status_code == 404
    assert s.get("/materials/99999").status_code == 404
    vid = current_vid(env, env.ids["m_public"])
    db = env.db()
    stored = db.execute("SELECT stored_name FROM material_versions WHERE id=?", (vid,)).fetchone()[0]
    (env.app.config["STORAGE_DIR"] and __import__("catalog.files", fromlist=["x"]).path_for(env.storage, stored)).unlink()
    r = s.get(f"/versions/{vid}/download")
    assert r.status_code == 404 and "відсутній" in r.get_data(as_text=True)


# ---------------- створення, версії, видимість -----------------------------------
def create(env, c, **over):
    data = {"discipline_id": env.ids["D1"], "title": "Нова лекція", "description": "d", "keywords": "k",
            "category_id": 1, "file": fs("lec.txt", "Вміст нової лекції".encode())}
    data.update(over)
    return env.post(c, "/materials/new", data, page="/materials/new", content_type="multipart/form-data")


def test_i17_create_material(env):
    """TC-I17 (FR-11): викладач створює матеріал — версія 1, файл у сховищі, метадані в картці."""
    t = env.client("teach1")
    r = create(env, t)
    assert r.status_code == 302
    page = t.get(r.location).get_data(as_text=True)
    for s in ("Нова лекція", "lec.txt", ".txt", "v1", "поточна"):
        assert s in page
    db = env.db()
    v = db.execute("SELECT * FROM material_versions ORDER BY id DESC LIMIT 1").fetchone()
    assert v["version_no"] == 1 and v["size_bytes"] == len("Вміст нової лекції".encode()) and len(v["sha256"]) == 64


def test_i18_student_cannot_create(env):
    """TC-I18 (FR-02): студент не бачить форми створення (403) і не може створити матеріал напряму; чужа дисципліна — 403."""
    s = env.client("stud1")
    assert s.get("/materials/new").status_code == 403
    r = env.post(s, "/materials/new", {"discipline_id": env.ids["D1"], "title": "Хакерство", "category_id": 1,
                                       "file": fs("a.txt", b"x")}, content_type="multipart/form-data")
    assert r.status_code == 403
    t = env.client("teach1")
    assert create(env, t, discipline_id=env.ids["D2"]).status_code == 403
    db = env.db()
    assert db.execute("SELECT COUNT(*) FROM materials WHERE title IN ('Хакерство','Нова лекція')").fetchone()[0] == 0


def test_i19_upload_validation_http(env):
    """TC-I19 (FR-15..17): заборонений тип, підміна розширення, порожній, відсутній файл → помилка, нічого не збережено."""
    t = env.client("teach1")
    db = env.db()
    before = db.execute("SELECT COUNT(*) FROM materials").fetchone()[0]
    cases = [("virus.exe", b"MZ\x90\x00"), ("fake.pdf", b"MZ\x90\x00"), ("empty.txt", b"")]
    for name, data in cases:
        r = create(env, t, file=fs(name, data))
        assert r.status_code == 400, name
        assert "alert" in r.get_data(as_text=True)
    r = env.post(t, "/materials/new", {"discipline_id": env.ids["D1"], "title": "Без файла", "category_id": 1},
                 page="/materials/new", content_type="multipart/form-data")
    assert r.status_code == 400 and "Файл не вибрано" in r.get_data(as_text=True)
    assert db.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == before
    import os
    assert sum(len(f) for _, _, f in os.walk(env.storage)) == before                  # осиротілих файлів немає


def test_i20_size_limit(env):
    """TC-I20 (FR-16): файл більший за ліміт відхиляється (413), на межі — приймається."""
    env.app.config["MAX_UPLOAD_BYTES"] = 2048
    env.app.config["MAX_CONTENT_LENGTH"] = 2048 + 64 * 1024
    t = env.client("teach1")
    assert create(env, t, file=fs("ok.txt", b"a" * 2048)).status_code == 302
    r = create(env, t, file=fs("big.txt", b"a" * 2049))
    assert r.status_code == 413 and "перевищує" in r.get_data(as_text=True)
    r = create(env, t, file=fs("huge.txt", b"a" * (2048 + 70 * 1024)))                 # відсікається ще до розбору форми
    assert r.status_code == 413


def test_i21_new_version_keeps_previous(env):
    """TC-I21 (FR-12): нова версія додається, а не замінює: v1 лишається; поточна — v2; студент бачить лише поточну."""
    mid = env.ids["m_public"]
    t = env.client("teach1")
    v1 = current_vid(env, mid)
    r = env.post(t, f"/materials/{mid}/versions", {"base_version_no": 1, "comment": "правки", "file": fs("public_v2.txt", b"VERSION TWO")},
                 page=f"/materials/{mid}", content_type="multipart/form-data")
    assert r.status_code == 303
    v2 = current_vid(env, mid)
    assert v2 != v1
    assert b"public" in t.get(f"/versions/{v1}/download").data and b"VERSION TWO" in t.get(f"/versions/{v2}/download").data
    page = t.get(f"/materials/{mid}").get_data(as_text=True)
    assert "v2" in page and "v1" in page and "правки" in page
    s = env.client("stud1")
    assert s.get(f"/versions/{v2}/download").status_code == 200
    assert s.get(f"/versions/{v1}/download").status_code == 403                         # стара версія недоступна студентові
    assert "VERSION TWO" in s.get(f"/materials/{mid}").get_data(as_text=True)
    assert env.client("admin").get(f"/versions/{v1}/download").status_code == 200


def test_i22_version_conflict_stale_base(env):
    """TC-I22 (FR-12): якщо матеріал оновили, поки відкрита стара форма, нова версія не створюється (конфлікт)."""
    mid = env.ids["m_public"]
    t = env.client("teach1")
    up = lambda base, data: env.post(t, f"/materials/{mid}/versions", {"base_version_no": base, "file": fs("a.txt", data)},
                                     page=f"/materials/{mid}", content_type="multipart/form-data")
    assert up(1, b"two").status_code == 303
    r = up(1, b"stale")
    assert r.status_code == 303
    assert "уже оновлено до версії 2" in t.get(f"/materials/{mid}").get_data(as_text=True)
    db = env.db()
    assert db.execute("SELECT MAX(version_no), COUNT(*) FROM material_versions WHERE material_id=?", (mid,)).fetchone()[:] == (2, 2)
    import os
    assert sum(len(f) for _, _, f in os.walk(env.storage)) == 6                          # файл невдалої спроби прибрано (5 з фікстури + v2)


def test_i23_concurrent_versions(env):
    """TC-I23 (NFR-06): 8 одночасних завантажень з однієї базової версії → рівно одна успішна, v2 без дублікатів."""
    mid = env.ids["m_public"]
    n, results = 8, []
    barrier = threading.Barrier(n)
    clients = [env.client("teach1") for _ in range(n)]
    tokens = [env.token(c, f"/materials/{mid}") for c in clients]

    def work(i):
        barrier.wait()
        r = clients[i].post(f"/materials/{mid}/versions", content_type="multipart/form-data",
                            data={"csrf_token": tokens[i], "base_version_no": 1, "file": fs(f"c{i}.txt", f"concurrent {i}".encode())})
        results.append(r.status_code)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [303] * n                                                  # усі отримали redirect
    db = env.db()
    rows = db.execute("SELECT version_no FROM material_versions WHERE material_id=? ORDER BY version_no", (mid,)).fetchall()
    assert [r[0] for r in rows] == [1, 2]                                                # лише одна нова версія
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action='version_added'").fetchone()[0] == 1
    import os
    assert sum(len(f) for _, _, f in os.walk(env.storage)) == 6                          # програші прибрали свої файли


def test_i24_sequential_versions_numbering(env):
    """TC-I24 (FR-12): послідовні версії нумеруються 1..5 без пропусків."""
    mid, t = env.ids["m_public"], env.client("teach1")
    for base in range(1, 5):
        r = env.post(t, f"/materials/{mid}/versions", {"base_version_no": base, "file": fs("a.txt", f"v{base + 1}".encode())},
                     page=f"/materials/{mid}", content_type="multipart/form-data")
        assert r.status_code == 303
    db = env.db()
    assert [r[0] for r in db.execute("SELECT version_no FROM material_versions WHERE material_id=? ORDER BY 1", (mid,))] == [1, 2, 3, 4, 5]


def test_i25_version_permissions(env):
    """TC-I25 (FR-02, FR-12): студент і викладач іншої дисципліни не можуть додати версію."""
    mid = env.ids["m_public"]
    for login in ("stud1", "teach2"):
        c = env.client(login)
        r = env.post(c, f"/materials/{mid}/versions", {"base_version_no": 1, "file": fs("a.txt", b"hack")},
                     page="/catalog", content_type="multipart/form-data")
        assert r.status_code == 403, login
    db = env.db()
    assert db.execute("SELECT COUNT(*) FROM material_versions WHERE material_id=?", (mid,)).fetchone()[0] == 1


def test_i26_version_validation_failure_keeps_state(env):
    """TC-I26 (FR-15, FR-12): некоректний файл нової версії не змінює поточну версію."""
    mid, t = env.ids["m_public"], env.client("teach1")
    before = current_vid(env, mid)
    r = env.post(t, f"/materials/{mid}/versions", {"base_version_no": 1, "file": fs("x.exe", b"MZ")},
                 page=f"/materials/{mid}", content_type="multipart/form-data")
    assert r.status_code == 303
    assert "не дозволено" in t.get(f"/materials/{mid}").get_data(as_text=True)
    assert current_vid(env, mid) == before


def test_i27_visibility_change(env):
    """TC-I27 (FR-13): зміна категорії на «Закритий» миттєво ховає матеріал від студента; зворотна зміна — відкриває."""
    mid, t, s = env.ids["m_public"], env.client("teach1"), env.client("stud1")
    assert s.get(f"/materials/{mid}").status_code == 200
    data = {"title": "Матеріал public", "description": "", "keywords": "", "category_id": 4}
    assert env.post(t, f"/materials/{mid}/edit", data, page=f"/materials/{mid}/edit").status_code == 303
    assert s.get(f"/materials/{mid}").status_code == 403
    assert "Матеріал public" not in titles(s.get("/catalog"))
    data["category_id"] = 1
    env.post(t, f"/materials/{mid}/edit", data, page=f"/materials/{mid}/edit")
    assert s.get(f"/materials/{mid}").status_code == 200
    db = env.db()
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action='visibility_changed'").fetchone()[0] == 2


def test_i28_edit_validation(env):
    """TC-I28 (FR-13): некоректні метадані (коротка назва, невідома категорія) відхиляються без змін."""
    mid, t = env.ids["m_public"], env.client("teach1")
    for data in ({"title": "ab", "category_id": 1}, {"title": "Нормальна назва", "category_id": 99},
                 {"title": "x" * 201, "category_id": 1}, {"title": "Нормальна назва", "category_id": "abc"}):
        r = env.post(t, f"/materials/{mid}/edit", data, page=f"/materials/{mid}/edit")
        assert r.status_code == 400, data
    db = env.db()
    assert db.execute("SELECT title FROM materials WHERE id=?", (mid,)).fetchone()[0] == "Матеріал public"


def test_i29_archive_restore(env):
    """TC-I29 (FR-14): архівація ховає матеріал із каталогу й від студента; відновлення повертає все, включно з пошуком і версіями."""
    mid, t, s = env.ids["m_public"], env.client("teach1"), env.client("stud1")
    assert env.post(t, f"/materials/{mid}/archive").status_code == 303
    assert "Матеріал public" not in titles(t.get("/catalog"))
    assert "Матеріал public" in titles(t.get("/archive"))
    assert s.get(f"/materials/{mid}").status_code == 403
    assert s.get("/archive").status_code == 403
    assert count(s.get("/catalog?q=public")) == 0
    # у архівному матеріалі не можна додати версію
    r = env.post(t, f"/materials/{mid}/versions", {"base_version_no": 1, "file": fs("a.txt", b"x")}, page=f"/materials/{mid}", content_type="multipart/form-data")
    assert r.status_code == 303 and "в архіві" in t.get(f"/materials/{mid}").get_data(as_text=True)
    # відновлення
    assert env.post(t, f"/materials/{mid}/restore", page=f"/materials/{mid}").status_code == 303
    assert s.get(f"/materials/{mid}").status_code == 200
    assert "Матеріал public" in titles(t.get("/catalog"))
    assert count(s.get("/catalog?q=public")) >= 1


def test_i30_archive_conflicts_and_rights(env):
    """TC-I30 (FR-14): подвійна архівація/відновлення активного — 409; студент та чужий викладач — 403; адмін відновлює чужий."""
    mid, t = env.ids["m_public"], env.client("teach1")
    assert env.post(t, f"/materials/{mid}/restore").status_code == 409                    # ще не в архіві
    assert env.post(t, f"/materials/{mid}/archive").status_code == 303
    assert env.post(t, f"/materials/{mid}/archive", page=f"/archive").status_code == 409
    assert env.post(env.client("teach2"), f"/materials/{mid}/restore").status_code == 403
    assert env.post(env.client("stud1"), f"/materials/{mid}/restore").status_code == 403
    assert env.post(env.client("admin"), f"/materials/{mid}/restore").status_code == 303


# ---------------- перегляд форматів ------------------------------------------------
def test_i31_preview_supported_and_unsupported(env):
    """TC-I31 (FR-08): txt показується в картці; pdf/png — inline; pptx — повідомлення «перегляд недоступний», завантаження працює."""
    from seed import make_pdf, make_png, make_zip_like
    t = env.client("teach1")
    ids = {}
    for name, data in [("doc.pdf", make_pdf("hello pdf")), ("pic.png", make_png()), ("deck.pptx", make_zip_like("x"))]:
        r = create(env, t, title=f"Файл {name}", file=fs(name, data))
        assert r.status_code == 302, name
        ids[name] = int(r.location.rsplit("/", 1)[1])
    page = t.get(f"/materials/{env.ids['m_public']}").get_data(as_text=True)
    assert "Попередній перегляд" in page and "public" in page
    v = {n: current_vid(env, m) for n, m in ids.items()}
    r = t.get(f"/versions/{v['doc.pdf']}/view")
    assert r.status_code == 200 and "inline" in r.headers.get("Content-Disposition", "inline") and r.mimetype == "application/pdf"
    assert t.get(f"/versions/{v['pic.png']}/view").mimetype == "image/png"
    r = t.get(f"/versions/{v['deck.pptx']}/view")
    assert r.status_code == 415 and "Попередній перегляд недоступний" in r.get_data(as_text=True)
    assert t.get(f"/versions/{v['deck.pptx']}/download").status_code == 200
    card = t.get(f"/materials/{ids['deck.pptx']}").get_data(as_text=True)
    assert "перегляд у браузері та пошук за вмістом недоступні" in card
    assert count(t.get("/catalog?q=Файл")) == 3                                         # за назвою знаходиться


def test_i32_unsupported_not_found_by_content_but_by_title(env):
    """TC-I32 (FR-06, FR-08): вміст pptx не індексується, а назва/ключові слова — так; pdf індексується."""
    from seed import make_pdf, make_zip_like
    t = env.client("teach1")
    create(env, t, title="Презентація алгоритмів", keywords="слайди", file=fs("deck.pptx", make_zip_like("secretword")))
    create(env, t, title="PDF лекція", file=fs("l.pdf", make_pdf("Quantum entanglement pdfcontent")))
    assert count(t.get("/catalog?q=слайди")) == 1
    assert count(t.get("/catalog?q=pdfcontent")) == 1
    assert count(t.get("/catalog?q=secretword")) == 0


# ---------------- адміністрування -----------------------------------------------------
def test_i33_admin_area_rbac(env):
    """TC-I33 (FR-02, FR-18..20): розділи адміністратора недоступні студенту й викладачу, доступні адміну."""
    for url in ("/admin/users", "/admin/disciplines", "/admin/audit"):
        assert env.client("stud1").get(url).status_code == 403
        assert env.client("teach1").get(url).status_code == 403
        assert env.client("admin").get(url).status_code == 200
        assert env.app.test_client().get(url).status_code == 302
    assert env.post(env.client("teach1"), "/admin/users", {"login": "x" * 5}, page="/catalog").status_code == 403


def test_i34_admin_create_user_rules(env):
    """TC-I34 (FR-18, NFR-01): створення користувача: коректний пароль потрібен; дубль логіна — 409; новий користувач може увійти."""
    a = env.client("admin")
    base = {"login": "newstud", "display_name": "Новий Студент", "role": "student", "password": "Another-Strong-Pass-1"}
    bad = [{**base, "password": "short"}, {**base, "login": "a b"}, {**base, "role": "root"}, {**base, "display_name": "Н"}]
    for data in bad:
        assert env.post(a, "/admin/users", data, page="/admin/users").status_code == 400, data
    assert env.post(a, "/admin/users", base, page="/admin/users").status_code == 303
    assert env.post(a, "/admin/users", base, page="/admin/users").status_code == 409
    assert env.login(env.app.test_client(), "newstud", "Another-Strong-Pass-1").status_code == 302
    db = env.db()
    assert db.execute("SELECT password_hash FROM users WHERE login='newstud'").fetchone()[0].startswith("scrypt:")


def test_i35_admin_disciplines_and_members(env):
    """TC-I35 (FR-19): створення дисципліни, призначення викладача та запис студента; доступ до course-матеріалу з'являється."""
    a = env.client("admin")
    assert env.post(a, "/admin/disciplines", {"code": "NEW", "title": "Нова дисципліна"}, page="/admin/disciplines").status_code == 303
    assert env.post(a, "/admin/disciplines", {"code": "NEW", "title": "Дубль"}, page="/admin/disciplines").status_code == 409
    assert env.post(a, "/admin/disciplines", {"code": "N", "title": "x"}, page="/admin/disciplines").status_code == 400
    s2 = env.client("stud2")
    cvid = current_vid(env, env.ids["m_course"])
    assert s2.get(f"/versions/{cvid}/download").status_code == 403
    assert env.post(a, f"/admin/disciplines/{env.ids['D1']}/members", {"user_id": env.ids["stud2"]}, page="/admin/disciplines").status_code == 303
    assert s2.get(f"/versions/{cvid}/download").status_code == 200
    assert env.post(a, f"/admin/disciplines/{env.ids['D1']}/members", {"user_id": env.ids["stud2"]}, page="/admin/disciplines").status_code == 409
    assert env.post(a, f"/admin/disciplines/{env.ids['D1']}/members", {"user_id": env.ids["admin"]}, page="/admin/disciplines").status_code == 400


def test_i36_admin_cannot_deactivate_self(env):
    """TC-I36 (FR-18): адміністратор не може деактивувати власний акаунт."""
    a = env.client("admin")
    assert env.post(a, f"/admin/users/{env.ids['admin']}/active", {"active": "0"}, page="/admin/users").status_code == 409
    assert a.get("/admin/users").status_code == 200


def test_i37_audit_log_contents(env):
    """TC-I37 (FR-20): журнал фіксує вхід, невдалий вхід, відмови та завантаження; сторінка журналу відображається."""
    c = env.app.test_client()
    env.login(c, "stud1", "wrong-password-123456")
    env.login(c, "stud1")
    c.get(f"/versions/{current_vid(env, env.ids['m_private'])}/download")
    c.get(f"/versions/{current_vid(env, env.ids['m_public'])}/download")
    db = env.db()
    actions = [r[0] for r in db.execute("SELECT action FROM audit_log")]
    for a in ("login_fail", "login_ok", "download_denied"):
        assert a in actions
    page = env.client("admin").get("/admin/audit").get_data(as_text=True)
    assert "download_denied" in page and "Найпопулярніші" in page and "Матеріал public" in page


# ---------------- інтерфейс: помилки та API ------------------------------------------
def test_i38_problem_json_errors(env):
    """TC-I38 (NFR-02): API повертає application/problem+json з полями type/title/status/detail."""
    c = env.app.test_client()
    r = c.get("/api/materials")
    assert r.status_code == 401 and r.mimetype == "application/problem+json"
    assert set(r.get_json()) >= {"type", "title", "status", "detail"}
    s = env.client("stud1")
    r = s.get("/api/materials")
    assert r.status_code == 200 and r.get_json()["total"] == 3
    assert s.get("/api/unknown").mimetype == "application/problem+json"
    r = s.get(f"/materials/{env.ids['m_private']}", headers={"Accept": "application/json"})
    assert r.status_code == 403 and r.get_json()["title"] == "Доступ заборонено"
    assert s.get("/materials/99999").status_code == 404 and "text/html" in s.get("/materials/99999").content_type


def test_i39_health(env):
    """TC-I39 (NFR-07): /health відповідає без автентифікації."""
    r = env.app.test_client().get("/health")
    assert r.status_code == 200 and r.get_json() == {"status": "ok"}


def test_i40_method_not_allowed_and_get_state_change(env):
    """TC-I40 (NFR-02): зміна стану через GET неможлива (405)."""
    t = env.client("teach1")
    assert t.get(f"/materials/{env.ids['m_public']}/archive").status_code == 405
    assert t.get("/logout").status_code == 405


def test_i41_open_redirect_login(env):
    """TC-I41 (NFR-02): параметр next не дозволяє перейти на зовнішній сайт."""
    c = env.app.test_client()
    for nxt, expect in [("//evil.com", "/"), ("https://evil.com", "/"), ("/\\evil.com", "/"), ("/catalog?page=2", "/catalog?page=2")]:
        token = env.token(c, "/login")
        r = c.post("/login", data={"login": "stud1", "password": PW, "csrf_token": token, "next": nxt})
        assert r.status_code == 302 and r.location == expect, nxt
        c.get("/catalog")
        env.post(c, "/logout")


def test_i42_filename_with_unicode_and_special_chars(env):
    """TC-I42 (FR-07, FR-09): ім'я файла з кирилицею та спецсимволами зберігається очищеним, завантаження віддає RFC 5987-ім'я."""
    t = env.client("teach1")
    r = create(env, t, title="Кирилиця", file=fs('Лекція №1: Вступ?*.txt', "текст".encode()))
    assert r.status_code == 302
    mid = int(r.location.rsplit("/", 1)[1])
    r = t.get(f"/versions/{current_vid(env, mid)}/download")
    cd = r.headers["Content-Disposition"]
    assert "filename*=UTF-8''" in cd and "%D0%9B%D0%B5%D0%BA%D1%86%D1%96%D1%8F" in cd and "%3A" not in cd.split("filename*")[1] and "%3F" not in cd.split("filename*")[1]


def test_i43_denied_changes_are_audited(env):
    """TC-I43 (FR-02, FR-20): відмови у новій версії, редагуванні й архівації фіксуються в журналі (запис не губиться при відкаті)."""
    mid = env.ids["m_public"]
    c = env.client("teach2")                                   # викладач іншої дисципліни
    assert env.post(c, f"/materials/{mid}/versions", {"base_version_no": 1, "file": fs("a.txt", b"x")},
                    content_type="multipart/form-data").status_code == 403
    assert env.post(c, f"/materials/{mid}/edit", {"title": "Нова назва", "category_id": 1}).status_code == 403
    assert env.post(c, f"/materials/{mid}/archive").status_code == 403
    db = env.db()
    got = {r[0] for r in db.execute("SELECT action FROM audit_log WHERE object_id=?", (mid,))}
    assert {"version_denied", "edit_denied", "archive_denied"} <= got
    assert db.execute("SELECT title, status FROM materials WHERE id=?", (mid,)).fetchone()[:] == ("Матеріал public", "active")


# ---------------- зауваження викладача: відсутній файл і порядок перевірок ------
def _unlink_stored(env, mid):
    """Видаляє зі сховища файли всіх версій матеріалу, імітуючи втрату файла."""
    db = env.db()
    names = [r[0] for r in db.execute("SELECT stored_name FROM material_versions WHERE material_id=?", (mid,))]
    db.close()
    for n in names:
        files.path_for(env.storage, n).unlink()


def test_i44_missing_file_on_material_card(env):
    """TC-I44 (FR-09): відсутній у сховищі файл на картці матеріалу - сторінка 200 з повідомленням, не HTTP 500."""
    mid = env.ids["m_public"]                              # txt: картка читає файл для попереднього перегляду
    _unlink_stored(env, mid)
    for login in ("admin", "teach1", "stud1"):
        r = env.client(login).get(f"/materials/{mid}")
        html = r.get_data(as_text=True)
        assert r.status_code == 200, login
        assert "відсутній у сховищі" in html, login
        assert "Попередній перегляд" not in html, login
        assert "/download" not in html or login == "stud1", login   # кнопки завантаження для поточної версії немає
    vid = current_vid(env, mid)
    r = env.client("admin").get(f"/versions/{vid}/download")
    assert r.status_code == 404 and "відсутній" in r.get_data(as_text=True)
    assert env.client("admin").get(f"/versions/{vid}/view").status_code in (404, 415)
    # викладач бачить у історії версій позначку замість посилання
    assert "файл відсутній" in env.client("teach1").get(f"/materials/{mid}").get_data(as_text=True)


def test_i45_missing_file_pdf_and_corrupt_name(env):
    """TC-I45 (FR-09): те саме для pdf (перегляд у браузері) і для некоректного імені файла в БД."""
    c = env.client("teach1")
    pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    assert create(env, c, title="PDF-матеріал", file=fs("a.pdf", pdf)).status_code == 302
    db = env.db()
    mid = db.execute("SELECT id FROM materials WHERE title='PDF-матеріал'").fetchone()[0]
    db.close()
    _unlink_stored(env, mid)
    r = c.get(f"/materials/{mid}")
    assert r.status_code == 200 and "відсутній у сховищі" in r.get_data(as_text=True)
    assert "/view" not in r.get_data(as_text=True)
    vid = current_vid(env, mid)
    assert c.get(f"/versions/{vid}/view").status_code == 404
    db = env.db()
    db.execute("UPDATE material_versions SET stored_name='not-a-valid-name' WHERE id=?", (vid,))
    db.commit()
    db.close()
    assert c.get(f"/materials/{mid}").status_code == 200
    assert c.get(f"/versions/{vid}/download").status_code == 404


def _no_file_work(monkeypatch):
    """Будь-яке читання, перевірка або збереження файла в цьому тесті - помилка."""
    def boom(*a, **kw):
        raise AssertionError("файл оброблено до перевірки права")
    monkeypatch.setattr(files, "read_upload", boom)
    monkeypatch.setattr(files, "extract_text", boom)
    monkeypatch.setattr(files, "store", boom)


def _stored_count(env):
    return sum(1 for p in Path(env.storage).rglob("*") if p.is_file())


def test_i46_permission_checked_before_file_processing(env, monkeypatch):
    """TC-I46 (FR-02, FR-12): без права зміни файл не читається, не перевіряється і не пишеться на диск; відмова в журналі."""
    mid = env.ids["m_public"]
    before = _stored_count(env)
    _no_file_work(monkeypatch)
    for login in ("stud1", "teach2"):
        c = env.client(login)
        r = env.post(c, f"/materials/{mid}/versions", {"base_version_no": 1, "file": fs("a.txt", b"hack")},
                     page="/catalog", content_type="multipart/form-data")
        assert r.status_code == 403, login
    assert _stored_count(env) == before
    db = env.db()
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action='version_denied' AND object_id=?", (mid,)).fetchone()[0] == 2
    assert db.execute("SELECT COUNT(*) FROM material_versions WHERE material_id=?", (mid,)).fetchone()[0] == 1


def test_i47_create_permission_checked_before_file_processing(env, monkeypatch):
    """TC-I47 (FR-02): викладач без прив'язки до дисципліни не створює матеріал, файл не обробляється."""
    before = _stored_count(env)
    _no_file_work(monkeypatch)
    c = env.client("teach1")                               # прив'язаний лише до D1
    r = create(env, c, discipline_id=env.ids["D2"], file=fs("x.txt", b"data"))
    assert r.status_code == 403
    assert _stored_count(env) == before
    db = env.db()
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action='create_denied'").fetchone()[0] == 1


def test_i48_repo_add_version_denied_writes_nothing(env, monkeypatch):
    """TC-I48 (FR-02): репозиторій теж перевіряє право першим (захист у глибину, якщо маршрут змінять)."""
    db = env.db()
    stud = db.execute("SELECT * FROM users WHERE login='stud1'").fetchone()
    up = upload("n.txt", b"content")                         # завантаження готуємо до блокування
    _no_file_work(monkeypatch)
    before = _stored_count(env)
    with pytest.raises(repo.Forbidden):
        repo.add_version(db, stud, env.storage, env.ids["m_public"], up, "", 1)
    assert _stored_count(env) == before


def test_i49_file_vanishes_during_preview_and_unknown_material(env, monkeypatch):
    """TC-I49 (FR-09): файл зникає між перевіркою наявності та читанням - картка все одно відкривається; невідомий матеріал - 404."""
    mid = env.ids["m_public"]
    def vanish(self, *a, **kw):
        raise FileNotFoundError("зник під час читання")
    monkeypatch.setattr(Path, "read_bytes", vanish)
    r = env.client("teach1").get(f"/materials/{mid}")
    assert r.status_code == 200 and "відсутній у сховищі" in r.get_data(as_text=True)
    monkeypatch.undo()
    db = env.db()
    teacher = db.execute("SELECT * FROM users WHERE login='teach1'").fetchone()
    with pytest.raises(repo.NotFound):
        repo.require_manage(db, teacher, 99999)
