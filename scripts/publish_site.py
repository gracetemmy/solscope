"""Refresh the hosted snapshot: export the current database, deploy it to Vercel, and check the public site serves it.

  python -m scripts.publish_site          # publish now (update_site.bat)
  python -m scripts.publish_site --auto   # what the hourly scheduled task runs: quiet, logs to logs/publish.log,
                                          # and skips when there is nothing new or the site code has uncommitted edits

Needs VERCEL_TOKEN in .env and the Vercel CLI.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime

import httpx
from dotenv import dotenv_values
from sqlalchemy import text

from backend.config import ROOT, get_settings
from backend.database.session import get_engine

SITE = "https://solscope-phi.vercel.app"
LOGS = ROOT / "logs"
STATE = LOGS / "last_published.txt"
LOCK = LOGS / "publish.lock"
SITE_CODE = ["api", "backend", "frontend/dist", "models", "data/processed", "vercel.json", "requirements.txt", ".vercelignore"]
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console window pops up from the scheduled task


def last_collected() -> str | None:
    with get_engine().connect() as c:
        return c.execute(text("SELECT MAX(ts) FROM api_calls WHERE provider = :p"), {"p": get_settings().source_label}).scalar()


def skip_reason(collected: str | None) -> str | None:
    """Why an automatic run should do nothing, or None."""
    if STATE.exists() and STATE.read_text().strip() == str(collected):
        return "nothing collected since the last publish"
    r = subprocess.run(["git", "status", "--porcelain", "--", *SITE_CODE], cwd=ROOT, capture_output=True, text=True,
                       creationflags=HIDDEN)
    if r.returncode == 0 and r.stdout.strip():
        return "the site's code has uncommitted changes; commit them or run update_site.bat"
    return None


def publish() -> int:
    from backend.analytics.pipeline import refresh_panel_anomalies
    from scripts.export_demo_db import main as export
    token = dotenv_values(ROOT / ".env").get("VERCEL_TOKEN")
    vercel, node = shutil.which("vercel"), shutil.which("node")
    if not token or not vercel or not node:
        print("Needs VERCEL_TOKEN in .env, plus Node and the Vercel CLI (npm i -g vercel)")
        return 1
    collected = last_collected()
    print(f"new liquidity-drop anomalies: {refresh_panel_anomalies()}")
    export()
    fwd = subprocess.Popen([node, str(ROOT / "scripts" / "vercel_forward.mjs")], creationflags=HIDDEN)
    try:
        time.sleep(2)
        print("Uploading to Vercel (a few minutes)...", flush=True)
        r = subprocess.run([vercel, "deploy", "--prod", "--yes", "--no-color", "--api", "http://127.0.0.1:8099"], cwd=ROOT,
                           env=dict(os.environ, VERCEL_TOKEN=token), stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=1500, creationflags=HIDDEN)
    except subprocess.TimeoutExpired:
        print("Deploy timed out. The previous version of the site is still up.")
        return 1
    finally:
        fwd.terminate()
    out = (r.stdout + r.stderr).replace(token, "[token]")
    if r.returncode:
        print(out[-1500:])
        print("\nDeploy FAILED. The previous version of the site is still up. If the token expired, create a new one.")
        return 1
    sizes = re.findall(r"Uploading \[=*\] \(([^)]+)\)", out)
    if sizes:
        print("uploaded", sizes[-1])
    STATE.write_text(str(collected))
    time.sleep(5)
    try:
        st = httpx.get(SITE + "/api/collector/status", timeout=90)
        st.raise_for_status()
        print(f"Done: {SITE} now shows data up to {st.json()['last_call_at']}")
    except httpx.HTTPError as e:  # some networks block vercel.app addresses; the deployment itself succeeded
        print(f"Published, but this network could not open {SITE} to check it ({type(e).__name__}).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--auto", action="store_true")
    a = ap.parse_args()
    LOGS.mkdir(exist_ok=True)
    if a.auto:  # runs under pythonw, which has no console
        sys.stdout = sys.stderr = open(LOGS / "publish.log", "a", encoding="utf-8", buffering=1)
        print(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] automatic publish")
    if LOCK.exists() and time.time() - LOCK.stat().st_mtime < 2400:
        print("Another publish is already running.")
        return 0
    if a.auto:
        why = skip_reason(last_collected())
        if why:
            print(f"skipped: {why}")
            return 0
    LOCK.write_text(str(os.getpid()))
    try:
        return publish()
    except Exception as e:
        print(f"Publish failed ({type(e).__name__}: {e}). The previous version of the site is still up.")
        return 1
    finally:
        LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
