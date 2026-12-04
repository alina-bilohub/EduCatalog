import io
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "seed"))

from catalog import create_app, files, repo  # noqa: E402
from catalog.db import connect  # noqa: E402
from catalog.security import hash_password  # noqa: E402
from werkzeug.datastructures import FileStorage  # noqa: E402

PW = "Test-Password-12345"
_HASH = hash_password(PW)


def upload(name: str, data: bytes) -> files.Upload:
    return files.read_upload(FileStorage(stream=io.BytesIO(data), filename=name), set(files.MIME), 10 * 1024 * 1024)


def fs(name: str, data: bytes):
    """Файл для multipart-запиту тест-клієнта."""
    return (io.BytesIO(data), name)


class Env:
    def __init__(self, app, ids):
        self.app, self.ids = app, ids
        self.storage = app.config["STORAGE_DIR"]

    def db(self):
        return connect(self.app.config["DATABASE"])

    def client(self, login=None):
        c = self.app.test_client()
        if login:
            assert self.login(c, login).status_code == 302
        return c

    def login(self, c, login, password=PW):
        token = self.token(c, "/login")
        return c.post("/login", data={"login": login, "password": password, "csrf_token": token})

    @staticmethod
    def token(c, path):
        html = c.get(path).get_data(as_text=True)
        return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)

    def post(self, c, url, data=None, page="/catalog", **kw):
        data = dict(data or {})
        data["csrf_token"] = self.token(c, page)
        return c.post(url, data=data, **kw)

    def user(self, login):
        db = self.db()
        row = db.execute("SELECT * FROM users WHERE login=?", (login,)).fetchone()
        db.close()
        return row


@pytest.fixture()
def env(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "t.db"), "STORAGE_DIR": str(tmp_path / "st"),
                      "SECRET_KEY": "test-secret", "TESTING": False})
    db = connect(app.config["DATABASE"])
    ids = {}
    for login, role in [("admin", "admin"), ("teach1", "teacher"), ("teach2", "teacher"), ("stud1", "student"), ("stud2", "student")]:
        ids[login] = db.execute("INSERT INTO users(login, display_name, role, password_hash) VALUES (?,?,?,?)",
                                (login, f"User {login}", role, _HASH)).lastrowid
    ids["D1"] = db.execute("INSERT INTO disciplines(code, title) VALUES ('D1','Дисципліна один')").lastrowid
    ids["D2"] = db.execute("INSERT INTO disciplines(code, title) VALUES ('D2','Дисципліна два')").lastrowid
    db.execute("INSERT INTO discipline_teachers VALUES (?,?)", (ids["D1"], ids["teach1"]))
    db.execute("INSERT INTO discipline_teachers VALUES (?,?)", (ids["D2"], ids["teach2"]))
    db.execute("INSERT INTO enrollments VALUES (?,?)", (ids["D1"], ids["stud1"]))
    users = {r["login"]: r for r in db.execute("SELECT * FROM users")}
    # матеріали t1/D1 у всіх чотирьох категоріях
    for cat_id, code in [(1, "public"), (2, "course"), (3, "staff"), (4, "private")]:
        ids["m_" + code] = repo.create_material(
            db, users["teach1"], app.config["STORAGE_DIR"], discipline_id=ids["D1"], title=f"Матеріал {code}",
            description=f"Опис {code}", keywords=f"ключ{code}", category_id=cat_id,
            upload=upload(f"{code}.txt", f"Текст про {code} індексація алгоритм\n".encode()))
    ids["m_d2"] = repo.create_material(
        db, users["teach2"], app.config["STORAGE_DIR"], discipline_id=ids["D2"], title="Матеріал другої дисципліни",
        description="", keywords="", category_id=1, upload=upload("d2.txt", b"d2"))
    db.close()
    return Env(app, ids)
