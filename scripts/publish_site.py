"""Refresh the hosted snapshot: export the current database, deploy it to Vercel, and check the public site serves it.

  python -m scripts.publish_site        # needs VERCEL_TOKEN in .env and the Vercel CLI
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

import httpx
from dotenv import dotenv_values

from backend.config import ROOT
from scripts.export_demo_db import main as export

SITE = "https://solscope-phi.vercel.app"


def main() -> int:
    token = dotenv_values(ROOT / ".env").get("VERCEL_TOKEN")
    vercel, node = shutil.which("vercel"), shutil.which("node")
    if not token or not vercel or not node:
        sys.exit("Needs VERCEL_TOKEN in .env, plus Node and the Vercel CLI (npm i -g vercel)")
    export()
    fwd = subprocess.Popen([node, str(ROOT / "scripts" / "vercel_forward.mjs")])
    try:
        time.sleep(2)
        print("Uploading to Vercel (a few minutes)...", flush=True)
        r = subprocess.run([vercel, "deploy", "--prod", "--yes", "--no-color", "--api", "http://127.0.0.1:8099"], cwd=ROOT,
                           env=dict(os.environ, VERCEL_TOKEN=token), stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
    finally:
        fwd.terminate()
    if r.returncode:
        print((r.stdout + r.stderr)[-1500:])
        print("\nDeploy FAILED. The previous version of the site is still up. If the token expired, create a new one.")
        return 1
    time.sleep(5)
    st = httpx.get(SITE + "/api/collector/status", timeout=90)
    st.raise_for_status()
    print(f"Done: {SITE} now shows data up to {st.json()['last_call_at']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
