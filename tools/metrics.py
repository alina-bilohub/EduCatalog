"""Метрики коду: LOC, функції, цикломатична складність (за AST), дублювання (вікно 6 рядків)."""
import ast
import hashlib
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def complexity(fn: ast.AST) -> int:
    c = 1
    for n in ast.walk(fn):
        if isinstance(n, (ast.If, ast.For, ast.While, ast.ExceptHandler, ast.IfExp, ast.Assert)):
            c += 1
        elif isinstance(n, ast.BoolOp):
            c += len(n.values) - 1
        elif isinstance(n, ast.comprehension):
            c += 1 + len(n.ifs)
    return c


def loc(path: Path):
    total = code = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        total += 1
        s = line.strip()
        if s and not s.startswith("#"):
            code += 1
    return total, code


def main():
    groups = {"src (Python)": sorted((ROOT / "src").rglob("*.py")), "tests": sorted((ROOT / "tests").glob("*.py")),
              "seed+tools": sorted((ROOT / "seed").glob("*.py")) + sorted((ROOT / "tools").glob("*.py")) + [ROOT / "run.py"]}
    out = {"groups": {}, "modules": {}, "functions": [], "templates": {}, "sql": {}}
    for g, paths in groups.items():
        t = c = 0
        for p in paths:
            a, b = loc(p)
            t, c = t + a, c + b
        out["groups"][g] = {"files": len(paths), "lines": t, "code_lines": c}
    for p in groups["src (Python)"]:
        tree = ast.parse(p.read_text(encoding="utf-8"))
        a, b = loc(p)
        fns = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        out["modules"][str(p.relative_to(ROOT))] = {"lines": a, "code_lines": b, "functions": len(fns)}
        for f in fns:
            out["functions"].append({"module": p.name, "name": f.name, "cc": complexity(f), "loc": f.end_lineno - f.lineno + 1})
    ccs = [f["cc"] for f in out["functions"]]
    out["cc_summary"] = {"functions": len(ccs), "mean": round(sum(ccs) / len(ccs), 2), "max": max(ccs),
                         "over10": sorted([f for f in out["functions"] if f["cc"] > 10], key=lambda f: -f["cc"]),
                         "top5": sorted(out["functions"], key=lambda f: -f["cc"])[:5]}
    for p in sorted((ROOT / "src/catalog/templates").glob("*.html")):
        out["templates"][p.name] = loc(p)[1]
    for p in sorted((ROOT / "migrations").glob("*.sql")):
        out["sql"][p.name] = loc(p)[1]
    out["css_lines"] = loc(ROOT / "src/catalog/static/style.css")[1]
    # дублювання: однакові вікна з 6 суцільних значущих рядків у різних місцях
    seen, dup_lines = defaultdict(list), set()
    for p in groups["src (Python)"]:
        lines = [(i, l.strip()) for i, l in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
                 if l.strip() and not l.strip().startswith(("#", '"""', "import ", "from "))]
        for k in range(len(lines) - 5):
            h = hashlib.md5("\n".join(l for _, l in lines[k:k + 6]).encode()).hexdigest()
            seen[h].append((p.name, [i for i, _ in lines[k:k + 6]]))
    for places in seen.values():
        if len(places) > 1:
            for name, idx in places:
                dup_lines.update((name, i) for i in idx)
    total_code = out["groups"]["src (Python)"]["code_lines"]
    out["duplication"] = {"duplicated_lines": len(dup_lines), "percent": round(100 * len(dup_lines) / total_code, 2)}
    (ROOT / "evidence" / "metrics.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("groups", "cc_summary", "duplication", "css_lines", "templates", "sql")}, ensure_ascii=False, indent=1)[:3500])


if __name__ == "__main__":
    main()
