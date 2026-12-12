"""Export a compact, frozen copy of the database for the hosted snapshot (not committed to the public repository).

  python -m scripts.export_demo_db      # -> data/solscope_demo.db and data/solscope_demo.db.gz

Drops bulky raw-JSON payload columns and the UI/backfill API-usage logs; keeps every parsed observation, candle,
feature, model output and verification, plus the collector's own call times (the pulse chart needs them to tell
"collector offline" from "nothing happened"). Contains public on-chain market data only.
"""
from __future__ import annotations

import gzip
import shutil
import sqlite3
import sys

from backend.config import ROOT, get_settings

DEMO = ROOT / "data" / "solscope_demo.db"
RAW_COLUMNS = {"tokens": "raw", "market_observations": "raw", "token_observations": "raw", "token_info_snapshots": "raw"}


def main() -> None:
    url = get_settings().database_url
    if not url.startswith("sqlite:///"):
        sys.exit("export_demo_db only supports SQLite sources")
    src = url.removeprefix("sqlite:///")
    DEMO.unlink(missing_ok=True)
    con = sqlite3.connect(src)
    con.execute(f"VACUUM INTO '{DEMO.as_posix()}'")  # consistent snapshot even while collectors write
    con.close()
    d = sqlite3.connect(DEMO)
    for table, col in RAW_COLUMNS.items():
        if table == "token_observations":
            # keep launchpad_details only (needed for graduation time); drop the rest of the payload
            d.execute("UPDATE token_observations SET raw = json_object('launchpad_details', json_extract(raw, '$.launchpad_details'))")
        else:
            d.execute(f"UPDATE {table} SET {col} = NULL")
    d.execute("DELETE FROM api_calls WHERE provider != ?", (get_settings().source_label,))
    d.execute("UPDATE api_calls SET error = NULL, endpoint = 'collector'")
    d.commit()
    d.execute("VACUUM")
    d.close()
    packed = DEMO.with_name(DEMO.name + ".gz")
    with open(DEMO, "rb") as a, gzip.open(packed, "wb", 6) as b:
        shutil.copyfileobj(a, b, 1 << 20)
    print(f"wrote {DEMO} ({DEMO.stat().st_size / 1e6:.1f} MB) and {packed.name} ({packed.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
