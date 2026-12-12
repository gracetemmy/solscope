"""Export a compact, frozen copy of the database for the hosted snapshot (not committed to the public repository).

  python -m scripts.export_demo_db      # -> data/solscope_demo.db, plus the two files that are uploaded:
                                        #    solscope_demo.base.db.gz (rarely changes) and solscope_demo.delta.db.gz

Drops bulky raw-JSON payload columns and the UI/backfill API-usage logs; keeps every parsed observation, candle,
feature, model output and verification, plus the collector's own call times (the pulse chart needs them to tell
"collector offline" from "nothing happened"). Contains public on-chain market data only.
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

from backend.config import ROOT, get_settings
from backend.snapshot import differences, gunzip, gzip_file, make_delta, restore

DEMO = ROOT / "data" / "solscope_demo.db"
BASE_GZ = DEMO.with_name("solscope_demo.base.db.gz")
DELTA_GZ = DEMO.with_name("solscope_demo.delta.db.gz")
REBASE_MB = 6.0  # start a new base once the changes file grows past this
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
    pack()


def pack() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        base, delta, check = (Path(tmp) / n for n in ("base.db", "delta.db", "check.db"))
        ok = False
        if BASE_GZ.exists():
            gunzip(BASE_GZ, base)
            if make_delta(base, DEMO, delta):
                gzip_file(delta, DELTA_GZ)
                ok = DELTA_GZ.stat().st_size <= REBASE_MB * 1e6
        if not ok:
            DELTA_GZ.unlink(missing_ok=True)
            gzip_file(DEMO, BASE_GZ)
        restore(BASE_GZ, DELTA_GZ, check)  # what the site will rebuild must equal the export, row for row
        diff = differences(DEMO, check)
        if diff:
            BASE_GZ.unlink()
            sys.exit(f"The packed snapshot does not match the export ({diff}); nothing was published. Run again.")
    d = DELTA_GZ.stat().st_size / 1e6 if DELTA_GZ.exists() else 0.0
    print(f"export {DEMO.stat().st_size / 1e6:.1f} MB -> base {BASE_GZ.stat().st_size / 1e6:.1f} MB "
          f"({'unchanged' if ok else 'new'}) + changes {d:.1f} MB, verified row for row")


if __name__ == "__main__":
    main()
