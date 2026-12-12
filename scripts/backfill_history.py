"""Build the historical launch cohort from CoinGecko OHLCV history.

  python -m scripts.backfill_history --launches 2000
  python -m scripts.backfill_history --launches 50 --seed 7     # quick test
"""
from __future__ import annotations

import argparse
import logging
import sys

from backend.config import ROOT


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--launches", type=int, default=2000)
    ap.add_argument("--min-age-h", type=int, default=24)
    ap.add_argument("--max-age-h", type=int, default=168)
    ap.add_argument("--rpm", type=int, default=300)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    (ROOT / "logs").mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout),
                                  logging.FileHandler(ROOT / "logs" / "backfill.log", encoding="utf-8")])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    from backend.services.backfill import Backfill
    stats = Backfill(rpm=a.rpm, workers=a.workers, seed=a.seed).run(a.launches, a.min_age_h, a.max_age_h)
    logging.info("DONE %s", stats)


if __name__ == "__main__":
    main()
