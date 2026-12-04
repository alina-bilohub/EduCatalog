"""Демонстрація зауваження «відсутній файл»: ховає або повертає файл поточної версії матеріалу.

Використання (з папки проєкту, сервер можна не зупиняти):
    python3 tools/demo_missing_file.py 5 hide      # файл матеріалу №5 зникає зі сховища
    python3 tools/demo_missing_file.py 5 restore   # файл повертається
Після hide картка http://127.0.0.1:5000/materials/5 відкривається з повідомленням (а не HTTP 500).
"""
import sqlite3
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "src"))
from catalog import files  # noqa: E402

if len(sys.argv) != 3 or sys.argv[2] not in ("hide", "restore"):
    sys.exit(__doc__)
mid, action = int(sys.argv[1]), sys.argv[2]
db = sqlite3.connect(root / "instance" / "catalog.db")
row = db.execute("SELECT v.stored_name FROM materials m JOIN material_versions v ON v.id=m.current_version_id"
                 " WHERE m.id=?", (mid,)).fetchone()
if row is None:
    sys.exit(f"Матеріал {mid} не знайдено")
path = files.path_for(root / "instance" / "storage", row[0])
hidden = path.with_name(path.name + ".hidden")
if action == "hide":
    path.rename(hidden)
    print("Файл сховано:", path.name)
else:
    hidden.rename(path)
    print("Файл повернуто:", path.name)
