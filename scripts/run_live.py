"""Keep SOLSCOPE live: run the collector and the API server, and restart either one if it exits.

  python -m scripts.run_live              # collector + API on :8000
  python -m scripts.run_live --no-api     # collector only

While this runs, Windows is asked not to idle-sleep (no power settings are changed; it ends with this process).
A closed laptop lid, a manual sleep or a shutdown still stops collection, and the site shows that as a gap.
Stop with Ctrl+C (or by ending this process); children are stopped with it.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import datetime

from backend.config import ROOT
from backend.services.collector import keep_awake

LOGS = ROOT / "logs"


def say(msg: str) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} supervisor: {msg}"
    print(line, flush=True)
    with open(LOGS / "supervisor.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def start(name: str, args: list[str]) -> subprocess.Popen:
    out = open(LOGS / f"{name}_live.log", "a", encoding="utf-8")
    p = subprocess.Popen([sys.executable, *args], cwd=ROOT, stdout=out, stderr=subprocess.STDOUT)
    say(f"started {name} (pid {p.pid})")
    return p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-api", action="store_true")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()
    LOGS.mkdir(exist_ok=True)
    keep_awake()
    jobs = {"collector": ["-m", "scripts.collect"]}
    if not a.no_api:
        jobs["api"] = ["-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(a.port)]
    procs = {n: start(n, cmd) for n, cmd in jobs.items()}
    restarts = {n: [] for n in jobs}
    (LOGS / "supervisor.pid").write_text(str(__import__("os").getpid()))
    try:
        while True:
            time.sleep(5)
            for n, p in procs.items():
                code = p.poll()
                if code is None:
                    continue
                now = time.time()
                restarts[n] = [t for t in restarts[n] if now - t < 600] + [now]
                wait = min(60, 5 * len(restarts[n]))  # back off if it keeps failing
                say(f"{n} exited with code {code}; restarting in {wait}s")
                time.sleep(wait)
                procs[n] = start(n, jobs[n])
    except KeyboardInterrupt:
        say("stopping")
    finally:
        for p in procs.values():
            if p.poll() is None:
                p.terminate()


if __name__ == "__main__":
    main()
