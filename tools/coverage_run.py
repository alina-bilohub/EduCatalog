"""Власний вимірювач покриття рядків на sys.monitoring (Python 3.12+). Не замінює coverage.py:
рахує лише покриття ОПЕРАТОРІВ/РЯДКІВ (без гілок). Запуск: python tools/coverage_run.py [аргументи pytest]."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = str((ROOT / "src" / "catalog").resolve())
mon = sys.monitoring
TOOL = mon.COVERAGE_ID
executed: dict[str, set[int]] = {}


def on_line(code, line):
    if code.co_filename.startswith(SRC):
        executed.setdefault(code.co_filename, set()).add(line)
    return mon.DISABLE  # кожен рядок достатньо зареєструвати один раз


def executable_lines(path: Path) -> set[int]:
    lines: set[int] = set()
    stack = [compile(path.read_text(encoding="utf-8"), str(path), "exec")]
    while stack:
        code = stack.pop()
        for _s, _e, ln in code.co_lines():
            if ln is not None and ln > 0:
                lines.add(ln)
        stack.extend(c for c in code.co_consts if hasattr(c, "co_lines"))
    return lines


def main():
    import pytest
    mon.use_tool_id(TOOL, "linecov")
    mon.register_callback(TOOL, mon.events.LINE, on_line)
    mon.set_events(TOOL, mon.events.LINE)
    rc = pytest.main(["-q", "-p", "no:cacheprovider", *(sys.argv[1:] or [str(ROOT / "tests")])])
    mon.set_events(TOOL, 0)
    report, tot_e, tot_x = {}, 0, 0
    for p in sorted(Path(SRC).rglob("*.py")):
        ex = executable_lines(p)
        hit = executed.get(str(p.resolve()), set()) & ex
        rel = str(p.relative_to(ROOT))
        report[rel] = {"statements": len(ex), "covered": len(hit), "percent": round(100 * len(hit) / len(ex), 1) if ex else 100.0,
                       "missing": sorted(ex - hit)}
        tot_e += len(ex)
        tot_x += len(hit)
    total = round(100 * tot_x / tot_e, 1)
    out = {"tool": "sys.monitoring line coverage (власний скрипт)", "total_percent": total, "statements": tot_e, "covered": tot_x, "files": report}
    (ROOT / "evidence" / "coverage.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{'Файл':40} {'Опер.':>6} {'Покр.':>6} {'%':>6}")
    for f, r in report.items():
        print(f"{f:40} {r['statements']:6} {r['covered']:6} {r['percent']:6}")
    print(f"{'РАЗОМ':40} {tot_e:6} {tot_x:6} {total:6}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
