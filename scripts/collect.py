"""Run the SOLSCOPE collector.

  python -m scripts.collect              # run continuously (Ctrl+C to stop)
  python -m scripts.collect --once       # single tick, for testing
  python -m scripts.collect --minutes 30 # run for a fixed time
  python -m scripts.collect --status     # print panel + data coverage summary
"""
from __future__ import annotations

import argparse
import logging
import sys

from sqlalchemy import func, select

from backend.config import ROOT, get_settings


def setup_logging() -> None:
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    logging.basicConfig(level=logging.INFO, format=fmt, handlers=[
        logging.StreamHandler(sys.stdout), logging.FileHandler(ROOT / "logs" / "collector.log", encoding="utf-8")])
    logging.getLogger("httpx").setLevel(logging.WARNING)


def status() -> None:
    from backend.database.models import (ApiCall, MarketObservation, OhlcvCandle, Pool, Token, TokenInfoSnapshot,
                                         TokenObservation, TradeObservation)
    from backend.database.session import init_db, session
    init_db()
    with session() as s:
        print("pools by status:", dict(s.execute(select(Pool.monitor_status, func.count()).group_by(Pool.monitor_status)).all()))
        print("monitored pools by dex:", dict(s.execute(select(Pool.dex_id, func.count())
              .where(Pool.monitor_status != "unmonitored").group_by(Pool.dex_id)).all()))
        for m in (Token, MarketObservation, TokenObservation, TokenInfoSnapshot, OhlcvCandle, TradeObservation):
            print(f"{m.__tablename__:24s}", s.scalar(select(func.count()).select_from(m)))
        print("first/last observation:", s.execute(select(func.min(MarketObservation.observed_at),
                                                          func.max(MarketObservation.observed_at))).one())
        print("api calls by provider/status:", s.execute(select(ApiCall.provider, ApiCall.status, func.count())
              .group_by(ApiCall.provider, ApiCall.status)).all())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--minutes", type=float)
    ap.add_argument("--tick", type=int, default=20)
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    if a.status:
        return status()
    setup_logging()
    from backend.services.collector import Collector
    s = get_settings()
    logging.info("SOLSCOPE collector | tier=%s rpm=%s budget/day=%s sample/h=%s db=%s", s.coingecko_api_tier,
                 s.cg_rpm, s.coingecko_daily_call_budget, s.monitor_new_pools_per_hour, s.database_url.split("@")[-1])
    c = Collector()
    if a.once:
        logging.info("tick %s", c.tick())
    else:
        c.run_forever(a.tick, a.minutes)


if __name__ == "__main__":
    main()
