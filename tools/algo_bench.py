"""Мікровимірювання конвеєра валідації/індексації файлів залежно від розміру (медіана з 7 повторів)."""
import io
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "seed"))
import seed as seedmod  # noqa: E402
from catalog import files  # noqa: E402
from werkzeug.datastructures import FileStorage  # noqa: E402


def med(fn, reps=7):
    vals = []
    for _ in range(reps):
        t = time.perf_counter()
        fn()
        vals.append((time.perf_counter() - t) * 1000)
    return round(statistics.median(vals), 2)


def main():
    out = {}
    unit = ("слово " * 1000)
    for kb in (1, 100, 1024, 10 * 1024):
        data = (unit * (kb * 1024 // len(unit.encode()) + 1)).encode()[: kb * 1024]
        data = data.decode("utf-8", "ignore").encode()
        fs = lambda d=data: FileStorage(stream=io.BytesIO(d), filename="a.txt")
        v = med(lambda: files.read_upload(fs(), {"txt"}, 20 * 1024 * 1024))
        e = med(lambda: files.extract_text("txt", data))
        out[f"txt_{kb}KB"] = {"validate_ms": v, "extract_ms": e, "size": len(data)}
    docx = seedmod.make_docx("\n".join(["рядок тексту для перевірки"] * 20000))
    out["docx"] = {"size": len(docx), "validate_ms": med(lambda: files.read_upload(FileStorage(stream=io.BytesIO(docx), filename="a.docx"), {"docx"}, 20 << 20)),
                   "extract_ms": med(lambda: files.extract_text("docx", docx))}
    pdf = seedmod.make_pdf("\n".join(["Line of text for pdf extraction test"] * 40))
    out["pdf_1page"] = {"size": len(pdf), "validate_ms": med(lambda: files.read_upload(FileStorage(stream=io.BytesIO(pdf), filename="a.pdf"), {"pdf"}, 20 << 20)),
                        "extract_ms": med(lambda: files.extract_text("pdf", pdf))}
    (ROOT / "evidence" / "algo_bench.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for k, v in out.items():
        print(k, v)


main()
