"""Vercel entry point: the same FastAPI app, reading a frozen export of SOLSCOPE's database.

Serverless functions have a read-only filesystem and cannot run the continuous collector, so the compressed snapshot
(scripts/export_demo_db.py) is unpacked to /tmp on cold start. "demo" in the filename makes /api/health report
dataset mode "snapshot", which the UI shows as a banner on every page.
"""
import gzip
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PACKED = ROOT / "data" / "solscope_demo.db.gz"
DB = Path(tempfile.gettempdir()) / "solscope_demo.db"

if not DB.exists():
    if not PACKED.exists():
        raise RuntimeError("data/solscope_demo.db.gz is missing: run `python -m scripts.export_demo_db` before `vercel deploy`")
    part = DB.with_suffix(f".{os.getpid()}.part")
    with gzip.open(PACKED, "rb") as src, open(part, "wb") as dst:
        shutil.copyfileobj(src, dst, 1 << 20)
    part.replace(DB)  # atomic: a half-written file is never opened

os.environ["DATABASE_URL"] = f"sqlite:///{DB.as_posix()}"

from backend.main import app  # noqa: E402,F401
