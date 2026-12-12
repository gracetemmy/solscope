"""Vercel entry point: the same FastAPI app, reading a frozen export of SOLSCOPE's database.

Serverless functions have a read-only filesystem and cannot run the continuous collector, so the compressed snapshot
(scripts/export_demo_db.py) is unpacked to /tmp on cold start. "demo" in the filename makes /api/health report
dataset mode "snapshot", which the UI shows as a banner on every page.
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.snapshot import restore  # noqa: E402

BASE = ROOT / "data" / "solscope_demo.base.db.gz"
DB = Path(tempfile.gettempdir()) / "solscope_demo.db"

if not DB.exists():
    if not BASE.exists():
        raise RuntimeError("the data snapshot is missing: run `python -m scripts.export_demo_db` before `vercel deploy`")
    restore(BASE, ROOT / "data" / "solscope_demo.delta.db.gz", DB)

os.environ["DATABASE_URL"] = f"sqlite:///{DB.as_posix()}"

from backend.main import app  # noqa: E402,F401
