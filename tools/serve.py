"""Багатопотоковий WSGI-сервер Werkzeug для вимірювань (той самий, що використовує `flask run`)."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from werkzeug.serving import make_server  # noqa: E402

from catalog import create_app  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--db", required=True)
ap.add_argument("--storage", required=True)
ap.add_argument("--port", type=int, default=5099)
a = ap.parse_args()
app = create_app({"DATABASE": a.db, "STORAGE_DIR": a.storage, "SECRET_KEY": "load-test"})
make_server("127.0.0.1", a.port, app, threaded=True).serve_forever()
