"""Синтетичні демонстраційні дані (ПІБ і файли вигадані; персональних даних немає).

Запуск:  python seed/seed.py [--materials 120] [--students 40]
Вихідні дані детерміновані (фіксований seed генератора випадкових чисел).
"""
from __future__ import annotations

import argparse
import io
import random
import struct
import sys
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from catalog import files, repo  # noqa: E402
from catalog.db import connect, migrate  # noqa: E402
from catalog.security import hash_password  # noqa: E402

ADMIN_PASSWORD = "Admin-Demo-Pass-2026"
TEACHER_PASSWORD = "Teacher-Demo-Pass-2026"
STUDENT_PASSWORD = "Student-Demo-Pass-2026"

DISCIPLINES = [
    ("WEB", "Веб-технології та веб-дизайн", ["HTML", "CSS", "JavaScript", "адаптивність", "доступність", "HTTP", "форми"]),
    ("DB", "Бази даних", ["SQL", "нормалізація", "індекси", "транзакції", "ER-модель", "SQLite"]),
    ("ALG", "Алгоритми та структури даних", ["сортування", "пошук", "складність", "графи", "дерева", "хешування"]),
    ("OS", "Операційні системи", ["процеси", "потоки", "планування", "пам'ять", "файлові системи"]),
    ("NET", "Комп'ютерні мережі", ["TCP", "маршрутизація", "DNS", "TLS", "модель OSI"]),
    ("SE", "Програмна інженерія", ["вимоги", "UML", "тестування", "Git", "архітектура"]),
    ("AI", "Основи штучного інтелекту", ["класифікація", "регресія", "нейромережі", "оцінювання моделей"]),
    ("MATH", "Дискретна математика", ["множини", "логіка", "комбінаторика", "графи", "відношення"]),
]
KINDS = [  # (назва, розширення, вага)
    ("Лекція", "pdf", 4), ("Лекція", "docx", 2), ("Презентація", "pptx", 2), ("Практична робота", "docx", 3),
    ("Практична робота", "md", 2), ("Конспект", "txt", 3), ("Набір даних", "csv", 2), ("Схема", "png", 1),
    ("Архів прикладів", "zip", 1), ("Методичні вказівки", "pdf", 2), ("Таблиця оцінювання", "xlsx", 1),
]
FIRST = ["Олена", "Андрій", "Марія", "Іван", "Софія", "Дмитро", "Анна", "Максим", "Юлія", "Богдан", "Катерина", "Тарас"]
LAST = ["Шевченко", "Коваленко", "Бондаренко", "Ткаченко", "Кравченко", "Олійник", "Мельник", "Лисенко", "Руденко", "Мороз"]


# --- генератори вмісту файлів -------------------------------------------------

def _text(rng: random.Random, topic: str, discipline: str, n: int) -> str:
    base = [
        f"У цьому матеріалі розглянуто тему «{topic}» з дисципліни «{discipline}».",
        f"Ключове поняття: {topic}. Наведено визначення, приклади та типові помилки.",
        "Для самоперевірки виконайте вправи в кінці розділу та порівняйте результати з еталонними.",
        "Додаткова література наведена у списку джерел, а приклади коду — у каталозі прикладів.",
        f"Практичне застосування теми {topic} демонструється на навчальному проєкті.",
    ]
    return "\n".join(rng.choice(base) for _ in range(n)) + "\n"


def make_docx(text: str) -> bytes:
    paras = "".join(f"<w:p><w:r><w:t>{_esc(line)}</w:t></w:r></w:p>" for line in text.splitlines())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="xml" ContentType="application/xml"/></Types>')
        z.writestr("word/document.xml", '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   f"<w:body>{paras}</w:body></w:document>")
    return buf.getvalue()


def make_zip_like(label: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("readme.txt", label)
    return buf.getvalue()


def make_pdf(text_ascii: str) -> bytes:
    """Мінімальний PDF зі стандартним шрифтом Helvetica (лише ASCII-текст)."""
    lines = [l.replace("(", "[").replace(")", "]").replace("\\", "/") for l in text_ascii.splitlines()][:40]
    stream = "BT /F1 12 Tf 50 780 Td 16 TL " + " ".join(f"({l}) Tj T*" for l in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def make_png() -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"\x00" + b"\x1d\x4e\xd8"  # піксель 1x1, колір #1d4ed8
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def make_file(rng: random.Random, ext: str, title: str, topic: str, disc: str, version: int) -> files.Upload:
    text = _text(rng, topic, disc, 6 + version) + f"Версія документа: {version}.\n"
    if ext in ("txt", "md"):
        body = (f"# {title}\n\n" if ext == "md" else "") + text
        data = body.encode("utf-8")
    elif ext == "csv":
        rows = ["id;value;label"] + [f"{i};{rng.randint(1, 999)};{topic}" for i in range(1, 25 + version)]
        data = ("\n".join(rows) + "\n").encode("utf-8")
    elif ext == "docx":
        data = make_docx(f"{title}\n{text}")
    elif ext == "pdf":
        data = make_pdf(f"Material {title.encode('ascii', 'ignore').decode() or 'document'}\nVersion {version}\nTopic overview and exercises\nIndex search example keyword lecture")
    elif ext == "png":
        data = make_png()
    else:  # pptx, xlsx, zip
        data = make_zip_like(title)
    name = files.clean_filename("_".join(title.replace(".", " ").replace(":", "").split())[:60] + f"_v{version}.{ext}")
    import hashlib
    return files.Upload(name, ext, files.MIME[ext], data, hashlib.sha256(data).hexdigest())


# --- наповнення ---------------------------------------------------------------

def seed(db_path: str, storage_dir: str, *, materials: int = 120, students: int = 40, rng_seed: int = 42) -> dict:
    rng = random.Random(rng_seed)
    db = connect(db_path)
    migrate(db, ROOT / "migrations")
    if db.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        raise SystemExit("База вже містить дані. Видаліть файл БД або використайте іншу.")
    Path(storage_dir).mkdir(parents=True, exist_ok=True)
    h_admin, h_teacher, h_student = (hash_password(p) for p in (ADMIN_PASSWORD, TEACHER_PASSWORD, STUDENT_PASSWORD))

    db.execute("BEGIN")
    db.execute("INSERT INTO users(login, display_name, role, password_hash) VALUES ('admin','Адміністратор Системи','admin',?)", (h_admin,))
    teacher_ids = []
    for i, name in enumerate(["Петренко О. І.", "Гончар В. М.", "Савчук Н. П.", "Мазур Д. Р."], 1):
        teacher_ids.append(db.execute("INSERT INTO users(login, display_name, role, password_hash) VALUES (?,?,?,?)",
                                      (f"teacher{i}", name, "teacher", h_teacher)).lastrowid)
    student_ids = []
    for i in range(1, students + 1):
        name = f"{rng.choice(LAST)} {rng.choice(FIRST)}"
        student_ids.append(db.execute("INSERT INTO users(login, display_name, role, password_hash) VALUES (?,?,?,?)",
                                      (f"student{i:03d}", name, "student", h_student)).lastrowid)
    disc_ids = []
    for code, title, _ in DISCIPLINES:
        disc_ids.append(db.execute("INSERT INTO disciplines(code, title) VALUES (?,?)", (code, title)).lastrowid)
    teaches: dict[int, list[int]] = {t: [] for t in teacher_ids}
    for idx, did in enumerate(disc_ids):
        for t in {teacher_ids[idx % 4], teacher_ids[(idx + 1) % 4]} if idx % 3 == 0 else {teacher_ids[idx % 4]}:
            db.execute("INSERT INTO discipline_teachers VALUES (?,?)", (did, t))
            teaches[t].append(did)
    for sid in student_ids:
        for did in rng.sample(disc_ids, rng.randint(3, 5)):
            db.execute("INSERT INTO enrollments VALUES (?,?)", (did, sid))
    db.execute("COMMIT")

    users = {r["id"]: r for r in db.execute("SELECT * FROM users")}
    kinds = [k for k in KINDS for _ in range(k[2])]
    cats = [1] * 10 + [2] * 5 + [3] * 3 + [4] * 2
    made = 0
    for n in range(materials):
        t = rng.choice(teacher_ids)
        did = rng.choice(teaches[t])
        dcode, dtitle, topics = DISCIPLINES[disc_ids.index(did)]
        topic = rng.choice(topics)
        kind, ext, _ = rng.choice(kinds)
        title = f"{kind}: {topic} ({n + 1})"
        up = make_file(rng, ext, title, topic, dtitle, 1)
        mid = repo.create_material(db, users[t], storage_dir, discipline_id=did, title=title,
                                   description=f"{kind} з теми «{topic}» для дисципліни «{dtitle}».",
                                   keywords=f"{topic}, {dcode.lower()}, {kind.lower()}", category_id=rng.choice(cats), upload=up)
        for v in range(2, rng.choice([1, 1, 2, 3, 4]) + 1):
            repo.add_version(db, users[t], storage_dir, mid, make_file(rng, ext, title, topic, dtitle, v),
                             rng.choice(["Виправлено помилки", "Оновлено приклади", "Додано розділ", ""]), v - 1)
        if rng.random() < 0.06:
            repo.set_archived(db, users[t], mid, True)
        made += 1
    # розподіл дат створення (останні 2 роки) для реалістичного сортування
    for r in db.execute("SELECT id FROM materials").fetchall():
        days = rng.randint(1, 700)
        db.execute("UPDATE materials SET created_at=strftime('%Y-%m-%dT%H:%M:%SZ','now',?), updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now',?) WHERE id=?",
                   (f"-{days} days", f"-{rng.randint(0, days)} days", r["id"]))
    db.close()
    return {"materials": made, "students": students, "teachers": 4, "disciplines": len(DISCIPLINES)}


def bulk_materials(db_path: str, n: int, rng_seed: int = 7) -> None:
    """Швидке масове додавання записів БЕЗ файлів (лише для вимірювань обсягу даних)."""
    rng = random.Random(rng_seed)
    db = connect(db_path)
    teachers = [r[0] for r in db.execute("SELECT id FROM users WHERE role='teacher'")]
    discs = [r[0] for r in db.execute("SELECT id FROM disciplines")]
    words = [w for d in DISCIPLINES for w in d[2]]
    start = db.execute("SELECT COALESCE(MAX(id),0) FROM materials").fetchone()[0]
    db.execute("BEGIN")
    for i in range(1, n + 1):
        mid = start + i
        topic = rng.choice(words)
        title = f"Матеріал {mid}: {topic}"
        db.execute("INSERT INTO materials(id, discipline_id, title, description, keywords, category_id, author_id, status)"
                   " VALUES (?,?,?,?,?,?,?,?)", (mid, rng.choice(discs), title, f"Опис матеріалу про {topic}", topic,
                                                  rng.choice([1, 1, 1, 2, 2, 3, 4]), rng.choice(teachers), "active"))
        ext = rng.choice(["pdf", "docx", "txt", "csv", "pptx"])
        vid = db.execute("INSERT INTO material_versions(material_id, version_no, original_name, stored_name, ext, mime_type,"
                         " size_bytes, sha256, text_status, uploaded_by) VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (mid, 1, f"file{mid}.{ext}", f"{mid:032x}", ext, files.MIME[ext], rng.randint(1000, 5_000_000),
                          "0" * 64, "indexed", 1)).lastrowid
        db.execute("UPDATE materials SET current_version_id=? WHERE id=?", (vid, mid))
        db.execute("INSERT INTO materials_fts(rowid, title, description, keywords, body) VALUES (?,?,?,?,?)",
                   (mid, title, f"Опис матеріалу про {topic}", topic, f"текст про {topic} " * 20))
    db.execute("COMMIT")
    db.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "instance" / "catalog.db"))
    ap.add_argument("--storage", default=str(ROOT / "instance" / "storage"))
    ap.add_argument("--materials", type=int, default=120)
    ap.add_argument("--students", type=int, default=40)
    a = ap.parse_args()
    print(seed(a.db, a.storage, materials=a.materials, students=a.students))
    print("Користувачі: admin / teacher1..4 / student001..  Паролі див. seed/seed.py (демонстраційні).")
