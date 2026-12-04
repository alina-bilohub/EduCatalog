"""Скриншоти інтерфейсу та метрики завантаження сторінок (Chromium через Playwright)."""
import json
import re
import statistics
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "seed"))
import seed as seedmod  # noqa: E402
from catalog import create_app  # noqa: E402
from catalog.db import connect  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

OUT = ROOT / "docs" / "screens"
PORT = 5088
BASE = f"http://127.0.0.1:{PORT}"


def login(page, user, pw):
    page.goto(BASE + "/login")
    page.fill("#login", user)
    page.fill("#password", pw)
    page.click("button[type=submit]")
    page.wait_for_load_state()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.mkdtemp()
    db, st = f"{tmp}/s.db", f"{tmp}/st"
    seedmod.seed(db, st, materials=120, students=40)
    srv = make_server("127.0.0.1", PORT, create_app({"DATABASE": db, "STORAGE_DIR": st, "SECRET_KEY": "s"}), threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    conn = connect(db)
    multi = None
    for need in (3, 2):
        row = conn.execute("SELECT m.id FROM materials m JOIN material_versions v ON v.material_id=m.id JOIN users u ON u.id=m.author_id "
                           "WHERE u.login='teacher1' AND m.status='active' AND m.category_id=1 AND m.current_version_id IN "
                           "(SELECT id FROM material_versions WHERE ext IN ('md','txt')) GROUP BY m.id HAVING COUNT(*)>=? LIMIT 1", (need,)).fetchone()
        if row:
            multi = row[0]
            break
    assert multi, "немає підхожого матеріалу для скриншотів"
    pptx = conn.execute("SELECT material_id FROM material_versions WHERE ext='pptx' LIMIT 1").fetchone()[0]
    private_other = conn.execute("SELECT m.id FROM materials m JOIN users u ON u.id=m.author_id WHERE m.category_id=4 AND m.status='active' AND u.login!='teacher1' LIMIT 1").fetchone()[0]
    archived = conn.execute("SELECT id FROM materials WHERE status='archived' LIMIT 1").fetchone()
    shots = {}
    perf = {}
    with sync_playwright() as p:
        b = p.chromium.launch()

        def ctx(w=1280, h=800):
            return b.new_context(viewport={"width": w, "height": h}, device_scale_factor=2, accept_downloads=True)

        c = ctx(); pg = c.new_page()
        pg.goto(BASE + "/login"); pg.screenshot(path=OUT / "01_login.png")
        pg.fill("#login", "student001"); pg.fill("#password", "wrong-password-12345"); pg.click("button[type=submit]")
        pg.screenshot(path=OUT / "02_login_error.png")
        login(pg, "student001", seedmod.STUDENT_PASSWORD)
        pg.screenshot(path=OUT / "03_catalog_student.png")
        pg.fill("#q", "графи"); pg.click("button:has-text('Знайти')"); pg.screenshot(path=OUT / "04_search_results.png")
        pg.goto(BASE + "/catalog?q=qwertyzzz"); pg.screenshot(path=OUT / "05_empty_result.png")
        pg.goto(BASE + f"/materials/{multi}"); pg.screenshot(path=OUT / "06_card_student.png", full_page=True)
        pg.goto(BASE + f"/materials/{private_other}"); pg.screenshot(path=OUT / "07_denied_403.png")
        pg.goto(BASE + f"/materials/{pptx}"); pg.screenshot(path=OUT / "08_card_unsupported.png", full_page=True)
        c.close()

        c = ctx(); pg = c.new_page()
        login(pg, "teacher1", seedmod.TEACHER_PASSWORD)
        pg.goto(BASE + f"/materials/{multi}"); pg.screenshot(path=OUT / "09_card_teacher_versions.png", full_page=True)
        pg.goto(BASE + "/materials/new"); pg.screenshot(path=OUT / "10_create_form.png", full_page=True)
        pg.select_option("#discipline_id", index=1); pg.fill("#title", "Тестова лекція"); 
        bad = Path(tmp) / "setup.exe"; bad.write_bytes(b"MZ\x90\x00")
        pg.set_input_files("#file", str(bad)); pg.click("button:has-text('Створити')"); pg.screenshot(path=OUT / "11_forbidden_type.png")
        pg.goto(BASE + f"/materials/{multi}/edit"); pg.screenshot(path=OUT / "12_edit_visibility.png", full_page=True)
        pg.goto(BASE + "/archive"); pg.screenshot(path=OUT / "13_archive.png")
        c.close()

        c = ctx(); pg = c.new_page()
        login(pg, "admin", seedmod.ADMIN_PASSWORD)
        pg.goto(BASE + "/admin/users"); pg.screenshot(path=OUT / "14_admin_users.png")
        pg.goto(BASE + "/admin/disciplines"); pg.screenshot(path=OUT / "15_admin_disciplines.png")
        pg.goto(BASE + "/admin/audit"); pg.screenshot(path=OUT / "16_admin_audit.png")
        c.close()

        for w, name in ((360, "17_mobile_360.png"), (768, "18_tablet_768.png")):
            c = ctx(w, 800); pg = c.new_page()
            login(pg, "student001", seedmod.STUDENT_PASSWORD)
            pg.goto(BASE + "/catalog"); pg.screenshot(path=OUT / name)
            c.close()

        # метрики завантаження (без тротлінгу, холодний контекст, 7 повторів)
        js = """() => new Promise(res => {
          let lcp = 0, cls = 0;
          new PerformanceObserver(l => { for (const e of l.getEntries()) lcp = e.startTime; }).observe({type:'largest-contentful-paint', buffered:true});
          new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) cls += e.value; }).observe({type:'layout-shift', buffered:true});
          setTimeout(() => { const n = performance.getEntriesByType('navigation')[0];
            res({ttfb:n.responseStart, dcl:n.domContentLoadedEventEnd, load:n.loadEventEnd, lcp, cls, bytes:n.transferSize}); }, 700); })"""
        for name, path in (("catalog", "/catalog"), ("search", "/catalog?q=графи"), ("card", f"/materials/{multi}")):
            vals = []
            for _ in range(7):
                c = ctx(); pg = c.new_page()
                login(pg, "student001", seedmod.STUDENT_PASSWORD)
                pg.goto(BASE + path)
                vals.append(pg.evaluate(js))
                c.close()
            perf[name] = {k: round(statistics.median(v[k] for v in vals), 3 if k == "cls" else 1) for k in vals[0]}
        b.close()
    srv.shutdown()
    (ROOT / "evidence" / "ui_perf.json").write_text(json.dumps(perf, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(perf, ensure_ascii=False), sorted(x.name for x in OUT.glob("*.png")))


main()
