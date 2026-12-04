"""Навантажувальне тестування: N віртуальних користувачів (потоки + requests) проти окремого процесу сервера.
Сценарій читання: список → пошук → картка → (кожна 5-та ітерація) завантаження файла; пауза 0,2 с між кроками.
Сценарій запису: 4 викладачі завантажують нові версії (100 КБ) до власних матеріалів."""
import argparse
import json
import os
import random
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "seed"))
import seed as seedmod  # noqa: E402

PORT = 5099
BASE = f"http://127.0.0.1:{PORT}"
THINK = 0.2
TERMS = ["лекція", "SQL", "графи", "тестування", "алгоритм", "TCP", "дані", "приклади", "Практична", "індекси"]


def pct(vals, p):
    vals = sorted(vals)
    return vals[min(len(vals) - 1, int(round(p / 100 * (len(vals) - 1))))]


def login(login_name, password):
    s = requests.Session()
    html = s.get(BASE + "/login").text
    tok = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    r = s.post(BASE + "/login", data={"login": login_name, "password": password, "csrf_token": tok}, allow_redirects=False)
    assert r.status_code == 302, r.status_code
    return s, tok


def proc_stats(pid):
    with open(f"/proc/{pid}/stat") as f:
        parts = f.read().split()
    ticks = int(parts[13]) + int(parts[14])
    rss = 0
    with open(f"/proc/{pid}/status") as f:
        for line in f:
            if line.startswith("VmRSS"):
                rss = int(line.split()[1]) // 1024
    return ticks / os.sysconf("SC_CLK_TCK"), rss


def read_scenario(vus, duration, ids):
    lat, errors, stop = {}, {"total": 0}, time.time() + duration
    lock = threading.Lock()
    sessions = [login(f"student{(i % 40) + 1:03d}", seedmod.STUDENT_PASSWORD)[0] for i in range(vus)]

    def rec(name, dt, ok):
        with lock:
            lat.setdefault(name, []).append(dt)
            if not ok:
                errors["total"] += 1
                errors[name] = errors.get(name, 0) + 1

    def worker(s, rnd):
        n = 0
        while time.time() < stop:
            steps = [("catalog", "/catalog"), ("search", f"/catalog?q={rnd.choice(TERMS)}"),
                     ("card", f"/materials/{rnd.choice(ids)}")]
            n += 1
            for name, path in steps:
                t = time.perf_counter()
                try:
                    r = s.get(BASE + path, timeout=30)
                    ok = r.status_code in (200, 403)     # 403 — допустима відмова за правами
                except requests.RequestException:
                    ok = False
                rec(name, (time.perf_counter() - t) * 1000, ok)
                time.sleep(THINK)
            if n % 5 == 0:
                vid = rnd.choice(ids)
                t = time.perf_counter()
                try:
                    r = s.get(BASE + f"/versions/{vid}/download", timeout=30)
                    ok = r.status_code in (200, 403)
                except requests.RequestException:
                    ok = False
                rec("download", (time.perf_counter() - t) * 1000, ok)

    threads = [threading.Thread(target=worker, args=(s, random.Random(i))) for i, s in enumerate(sessions)]
    t0 = time.time()
    [t.start() for t in threads]
    [t.join() for t in threads]
    return lat, errors, time.time() - t0


def summarize(lat, errors, elapsed):
    allv = [v for vs in lat.values() for v in vs]
    row = {"requests": len(allv), "rps": round(len(allv) / elapsed, 1), "errors": errors["total"],
           "error_rate_pct": round(100 * errors["total"] / len(allv), 2), "p50": round(pct(allv, 50), 1),
           "p95": round(pct(allv, 95), 1), "p99": round(pct(allv, 99), 1), "max": round(max(allv), 1), "by_step": {}}
    for k, v in lat.items():
        row["by_step"][k] = {"n": len(v), "p50": round(pct(v, 50), 1), "p95": round(pct(v, 95), 1), "p99": round(pct(v, 99), 1)}
    return row


def write_scenario(per_vu=25):
    sessions = [login(f"teacher{i}", seedmod.TEACHER_PASSWORD) for i in range(1, 5)]
    lat, errs, lock = [], [0], threading.Lock()
    payload = b"A" * (100 * 1024)

    def worker(idx, sess, tok):
        # власний матеріал викладача: шукаємо в API першу доступну для керування (категорія private — лише свої)
        r = sess.get(BASE + "/catalog?category=private").text
        ids = [int(x) for x in re.findall(r'/materials/(\d+)"', r)]
        mid = None
        for cand in ids:
            page = sess.get(BASE + f"/materials/{cand}").text
            if "Додати нову версію" in page:
                mid = cand
                break
        assert mid, "немає матеріалу для запису"
        for _ in range(per_vu):
            page = sess.get(BASE + f"/materials/{mid}").text
            base = re.search(r'name="base_version_no" value="(\d+)"', page).group(1)
            tok = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)   # токен оновлюється після входу
            t = time.perf_counter()
            r = sess.post(BASE + f"/materials/{mid}/versions", data={"csrf_token": tok, "base_version_no": base},
                          files={"file": ("load.txt", payload, "text/plain")}, allow_redirects=False)
            dt = (time.perf_counter() - t) * 1000
            with lock:
                lat.append(dt)
                if r.status_code != 303:
                    errs[0] += 1

    ths = [threading.Thread(target=worker, args=(i, s, t)) for i, (s, t) in enumerate(sessions)]
    t0 = time.time()
    [t.start() for t in ths]
    [t.join() for t in ths]
    el = time.time() - t0
    return {"vus": 4, "uploads": len(lat), "errors": errs[0], "p50": round(pct(lat, 50), 1), "p95": round(pct(lat, 95), 1),
            "p99": round(pct(lat, 99), 1), "uploads_per_s": round(len(lat) / el, 1), "payload_kb": 100}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--levels", type=int, nargs="+", default=[5, 10, 25])
    ap.add_argument("--duration", type=int, default=30)
    ap.add_argument("--think", type=float, default=0.2)
    ap.add_argument("--out", default="load_results.json")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    global THINK
    THINK = a.think
    tmp = tempfile.mkdtemp()
    db, st = f"{tmp}/load.db", f"{tmp}/st"
    seedmod.seed(db, st, materials=120, students=40)
    srv = subprocess.Popen([sys.executable, str(ROOT / "tools" / "serve.py"), "--db", db, "--storage", st, "--port", str(PORT)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                requests.get(BASE + "/health", timeout=1)
                break
            except requests.RequestException:
                time.sleep(0.2)
        ids = list(range(1, 121))
        results = {"env": {"cpu_cores": os.cpu_count(), "python": sys.version.split()[0], "server": "werkzeug threaded (1 процес)",
                           "dataset": "seed: 120 матеріалів, 40 студентів", "duration_s": a.duration, "think_time_s": a.think,
                           "note": "генератор навантаження та сервер на одній машині"}, "levels": {}}
        for vus in a.levels:
            c0, _ = proc_stats(srv.pid)
            lat, errors, el = read_scenario(vus, a.duration, ids)
            c1, rss = proc_stats(srv.pid)
            row = summarize(lat, errors, el)
            row["server_cpu_pct_of_one_core"] = round(100 * (c1 - c0) / el, 1)
            row["server_rss_mb"] = rss
            results["levels"][str(vus)] = row
            print(vus, "VU:", {k: v for k, v in row.items() if k != "by_step"}, flush=True)
        if not a.no_write:
            results["write"] = write_scenario()
            print("write:", results["write"])
    finally:
        srv.terminate()
    (ROOT / "evidence" / a.out).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
