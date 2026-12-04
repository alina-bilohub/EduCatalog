"""Вплив обсягу даних: 100 / 1 000 / 10 000 / 50 000 матеріалів (записи без файлів, масове додавання).
Час вимірюється на рівні застосунку (тест-клієнт Flask: маршрут + SQL + рендеринг шаблону), 20 повторів, медіана та p95."""
import json
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "seed"))
import seed as seedmod  # noqa: E402
from catalog import create_app  # noqa: E402
from catalog.db import connect  # noqa: E402

REPS = 20


def timeit(fn):
    vals = []
    for _ in range(REPS):
        t = time.perf_counter()
        fn()
        vals.append((time.perf_counter() - t) * 1000)
    vals.sort()
    return {"median": round(statistics.median(vals), 3), "p95": round(vals[int(0.95 * (REPS - 1))], 3)}


def login(app, name, pw):
    c = app.test_client()
    tok = re.search(r'name="csrf_token" value="([^"]+)"', c.get("/login").get_data(as_text=True)).group(1)
    assert c.post("/login", data={"login": name, "password": pw, "csrf_token": tok}).status_code == 302
    return c


def main(sizes=(100, 1000, 10000, 50000)):
    out = {}
    for n in sizes:
        tmp = tempfile.mkdtemp()
        db, st = f"{tmp}/v.db", f"{tmp}/st"
        seedmod.seed(db, st, materials=0, students=40)
        t = time.perf_counter()
        seedmod.bulk_materials(db, n)
        load_s = time.perf_counter() - t
        app = create_app({"DATABASE": db, "STORAGE_DIR": st, "SECRET_KEY": "v"})
        stud = login(app, "student001", seedmod.STUDENT_PASSWORD)
        adm = login(app, "admin", seedmod.ADMIN_PASSWORD)
        last_page = max(1, (n + 9) // 10)
        row = {
            "db_mb": round(Path(db).stat().st_size / 1e6, 2),
            "bulk_load_s": round(load_s, 1),
            "catalog_student": timeit(lambda: stud.get("/catalog")),
            "catalog_admin": timeit(lambda: adm.get("/catalog")),
            "catalog_admin_last_page": timeit(lambda: adm.get(f"/catalog?page={last_page}")),
            "search_title_word_student": timeit(lambda: stud.get("/catalog?q=графи&scope=meta")),
            "search_fulltext_student": timeit(lambda: stud.get("/catalog?q=текст+графи")),
            "filter_combo_student": timeit(lambda: stud.get("/catalog?category=public&ext=pdf&sort=title")),
            "sort_size_admin": timeit(lambda: adm.get("/catalog?sort=size")),
        }
        # порівняння алгоритмів пошуку: LIKE '%слово%' (повний перегляд) проти FTS5
        conn = connect(db)
        like = timeit(lambda: conn.execute("SELECT COUNT(*) FROM materials WHERE title LIKE ? OR keywords LIKE ? OR description LIKE ?",
                                           ("%графи%",) * 3).fetchone())
        fts = timeit(lambda: conn.execute("SELECT COUNT(*) FROM materials WHERE id IN (SELECT rowid FROM materials_fts WHERE materials_fts MATCH ?)",
                                          ('"графи"*',)).fetchone())
        row["sql_like_scan"], row["sql_fts5"] = like, fts
        row["fts_hits"] = conn.execute("SELECT COUNT(*) FROM materials WHERE id IN (SELECT rowid FROM materials_fts WHERE materials_fts MATCH '\"графи\"*')").fetchone()[0]
        row["materials"] = conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0]
        conn.close()
        out[str(n)] = row
        print(n, json.dumps({k: (v if not isinstance(v, dict) else v["median"]) for k, v in row.items()}, ensure_ascii=False), flush=True)
    (ROOT / "evidence" / "volume_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
