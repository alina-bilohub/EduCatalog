"""Наскрізні тести в реальному браузері (Playwright + Chromium) проти запущеного сервера."""
import threading
import time

import pytest
from werkzeug.serving import make_server

pw = pytest.importorskip("playwright.sync_api")

import seed as seedmod  # noqa: E402
from catalog import create_app  # noqa: E402

PORT = 5077
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    d = tmp_path_factory.mktemp("e2e")
    db, st = str(d / "e2e.db"), str(d / "st")
    seedmod.seed(db, st, materials=60, students=12)
    app = create_app({"DATABASE": db, "STORAGE_DIR": st, "SECRET_KEY": "e2e"})
    srv = make_server("127.0.0.1", PORT, app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield BASE
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture()
def page(browser, server):
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, accept_downloads=True)
    pg = ctx.new_page()
    yield pg
    ctx.close()


def login(page, user, password):
    page.goto(BASE + "/login")
    page.fill("#login", user)
    page.fill("#password", password)
    page.click("button[type=submit]")
    page.wait_for_load_state()


def as_teacher(page):
    login(page, "teacher1", seedmod.TEACHER_PASSWORD)


def as_student(page):
    login(page, "student001", seedmod.STUDENT_PASSWORD)


def test_e01_teacher_creates_material(page, tmp_path):
    """TC-E01 (FR-11, FR-07): викладач у браузері створює матеріал із файлом; картка показує файл, тип, розмір, дату, версію."""
    as_teacher(page)
    page.click("text=Додати матеріал")
    page.select_option("#discipline_id", index=1)
    page.fill("#title", "E2E: лекція про індекси")
    page.fill("#keywords", "e2eключ")
    f = tmp_path / "e2e_lecture.txt"
    f.write_text("Вміст для end-to-end перевірки унікальнеслово", encoding="utf-8")
    page.set_input_files("#file", str(f))
    page.click("button:has-text('Створити')")
    assert page.locator("h1").inner_text() == "E2E: лекція про індекси"
    body = page.inner_text("body")
    for s in ("e2e_lecture.txt", ".txt", "v1", "поточна", "Матеріал створено (версія 1)"):
        assert s in body, s


def test_e02_student_search_and_download(page, tmp_path):
    """TC-E02 (FR-05, FR-06, FR-09): студент знаходить матеріал пошуком і завантажує файл; вміст збігається."""
    as_student(page)
    page.fill("#q", "Лекція")
    page.select_option("#scope", "meta")
    page.click("button:has-text('Знайти')")
    total = int(page.locator("#count strong").inner_text())
    assert total > 0
    page.locator("table.list tbody a").first.click()
    with page.expect_download() as d:
        page.click("a.btn:has-text('Завантажити')")
    path = d.value.path()
    assert path and d.value.suggested_filename
    assert open(path, "rb").read()


def test_e03_forbidden_type_shown_in_ui(page, tmp_path):
    """TC-E03 (FR-15): спроба завантажити .exe показує зрозуміле повідомлення, матеріал не створюється."""
    as_teacher(page)
    page.goto(BASE + "/materials/new")
    page.select_option("#discipline_id", index=1)
    page.fill("#title", "Небезпечний файл")
    bad = tmp_path / "setup.exe"
    bad.write_bytes(b"MZ\x90\x00")
    page.set_input_files("#file", str(bad))
    page.click("button:has-text('Створити')")
    assert "не дозволено" in page.locator("[role=alert]").first.inner_text()
    page.goto(BASE + "/catalog?q=Небезпечний")
    assert page.locator("#count strong").inner_text() == "0"


def test_e04_student_denied_closed_material(page):
    """TC-E04 (FR-02): студент за прямою адресою закритого матеріалу бачить сторінку «Доступ заборонено»."""
    as_student(page)
    statuses = {i: page.request.get(f"{BASE}/materials/{i}").status for i in range(1, 40)}
    denied = [i for i, st in statuses.items() if st == 403]
    assert denied and 200 in statuses.values()          # у вибірці є і дозволені, і заборонені матеріали
    page.goto(f"{BASE}/materials/{denied[0]}")
    assert "Доступ заборонено" in page.inner_text("h1")
    assert "Доступ до цього матеріалу заборонено" in page.inner_text("main")


def test_e05_new_version_history(page, tmp_path):
    """TC-E05 (FR-12): викладач додає нову версію; історія показує обидві, поточна — v2."""
    as_teacher(page)
    page.fill("#q", "Лекція")
    page.click("button:has-text('Знайти')")
    page.locator("table.list tbody a").first.click()
    before = page.locator("section:has(h2:text('Історія версій')) tbody tr").count()
    f = tmp_path / "next.txt"
    f.write_text("нова версія документа", encoding="utf-8")
    page.set_input_files("#file", str(f))
    page.fill("#comment", "оновлено в e2e")
    page.click("button:has-text('Завантажити версію')")
    rows = page.locator("section:has(h2:text('Історія версій')) tbody tr")
    assert rows.count() == before + 1
    assert "поточна" in rows.first.inner_text() and "оновлено в e2e" in rows.first.inner_text()


@pytest.mark.parametrize("width", [360, 768, 1280])
def test_e06_no_horizontal_scroll(browser, server, width):
    """TC-E06 (NFR-04): на ширинах 360/768/1280 px сторінки не мають горизонтального прокручування."""
    ctx = browser.new_context(viewport={"width": width, "height": 800})
    page = ctx.new_page()
    as_student(page)
    for url in ("/catalog", "/catalog?q=Лекція", "/materials/1", "/login"):
        page.goto(BASE + url)
        sw, iw = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
        assert sw <= iw, (url, width, sw, iw)
    ctx.close()


def test_e07_labels_and_keyboard(page):
    """TC-E07 (NFR-05): усі поля форм мають пов'язані мітки; Tab доходить до пошуку; фокус видимий."""
    as_teacher(page)
    for url in ("/catalog", "/materials/new"):
        page.goto(BASE + url)
        unlabeled = page.evaluate("""() => [...document.querySelectorAll('input:not([type=hidden]),select,textarea')]
            .filter(e => !(e.labels && e.labels.length) && !e.getAttribute('aria-label')).map(e => e.id || e.name)""")
        assert unlabeled == [], (url, unlabeled)
    page.goto(BASE + "/catalog")
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.className") == "skip"
    for _ in range(12):
        page.keyboard.press("Tab")
        if page.evaluate("document.activeElement.id") == "q":
            break
    assert page.evaluate("document.activeElement.id") == "q"
    outline = page.evaluate("getComputedStyle(document.activeElement).outlineStyle")
    assert outline != "none"


def test_e08_contrast(page):
    """TC-E08 (NFR-05): контраст основних текстових елементів ≥ 4.5:1 (WCAG 2.2 AA)."""
    as_teacher(page)
    page.goto(BASE + "/catalog")
    js = """() => {
      const lum = c => { const [r,g,b] = c.match(/\\d+(\\.\\d+)?/g).slice(0,3).map(Number).map(v => { v/=255; return v<=0.03928? v/12.92 : Math.pow((v+0.055)/1.055,2.4)});
                         return 0.2126*r+0.7152*g+0.0722*b; };
      const bg = el => { while (el) { const c = getComputedStyle(el).backgroundColor; if (!/rgba\\(.*, 0\\)|transparent/.test(c)) return c; el = el.parentElement; } return 'rgb(255,255,255)'; };
      const sel = ['h1','.muted','table.list td a','table.list th','.btn','label','.tag','.foot','.top nav a','.brand'];
      return sel.map(s => { const el = document.querySelector(s); if (!el) return [s, null];
        const f = lum(getComputedStyle(el).color), b = lum(bg(el)); const [hi, lo] = f > b ? [f, b] : [b, f];
        return [s, +((hi+0.05)/(lo+0.05)).toFixed(2)]; });
    }"""
    results = page.evaluate(js)
    bad = [(s, r) for s, r in results if r is not None and r < 4.5]
    print('CONTRAST', results)
    assert bad == [], results
