"""SQLAlchemy schema (portable across SQLite and PostgreSQL).

Conventions
- All timestamps are timezone-naive UTC (stored as UTC; converted on ingest).
- Observations are append-only: never overwritten, every row carries `source` + `endpoint` + retrieval time.
- Missing values stay NULL; nothing is zero-filled.
- `source` distinguishes historical API data (e.g. OHLCV backfills) from SOLSCOPE's own scheduled snapshots.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

Addr = String(64)


class Base(DeclarativeBase):
    pass


class Token(Base):
    __tablename__ = "tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    network: Mapped[str] = mapped_column(String(32))
    address: Mapped[str] = mapped_column(Addr)
    name: Mapped[str | None] = mapped_column(String(256))
    symbol: Mapped[str | None] = mapped_column(String(64))
    decimals: Mapped[int | None] = mapped_column(Integer)
    image_url: Mapped[str | None] = mapped_column(Text)
    coingecko_coin_id: Mapped[str | None] = mapped_column(String(128))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(32))
    raw: Mapped[dict | None] = mapped_column(JSON)
    # Solana on-chain mint verification (filled by RPC enrichment)
    onchain_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    onchain_exists: Mapped[bool | None] = mapped_column(Boolean)
    token_program: Mapped[str | None] = mapped_column(Addr)
    supply_raw: Mapped[str | None] = mapped_column(String(64))
    mint_authority: Mapped[str | None] = mapped_column(Addr)
    freeze_authority: Mapped[str | None] = mapped_column(Addr)
    __table_args__ = (UniqueConstraint("network", "address"),)


class Pool(Base):
    __tablename__ = "pools"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    network: Mapped[str] = mapped_column(String(32))
    address: Mapped[str] = mapped_column(Addr)
    name: Mapped[str | None] = mapped_column(String(256))
    dex_id: Mapped[str | None] = mapped_column(String(64))
    base_token_address: Mapped[str | None] = mapped_column(Addr, index=True)
    quote_token_address: Mapped[str | None] = mapped_column(Addr)
    # The token being studied: base token, unless base is a common quote asset (SOL/USDC/USDT).
    token_address: Mapped[str | None] = mapped_column(Addr, index=True)
    pool_created_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    discovered_at: Mapped[datetime] = mapped_column(DateTime)
    discovery_source: Mapped[str] = mapped_column(String(64))
    # Monitoring panel: "monitored" (sampled into panel), "unmonitored" (discovered only), "completed", "lost"
    monitor_status: Mapped[str] = mapped_column(String(16), default="unmonitored", index=True)
    selection_method: Mapped[str | None] = mapped_column(String(64))
    next_observation_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    last_observed_at: Mapped[datetime | None] = mapped_column(DateTime)
    observation_count: Mapped[int] = mapped_column(Integer, default=0)
    consecutive_misses: Mapped[int] = mapped_column(Integer, default=0)
    milestones_done: Mapped[dict | None] = mapped_column(JSON)
    __table_args__ = (UniqueConstraint("network", "address"),)


class MarketObservation(Base):
    """One snapshot of a pool's market state as returned by the API at `observed_at`."""
    __tablename__ = "market_observations"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    pool_id: Mapped[int] = mapped_column(ForeignKey("pools.id"))
    observed_at: Mapped[datetime] = mapped_column(DateTime)
    pool_age_seconds: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(32))
    endpoint: Mapped[str] = mapped_column(String(64))
    base_token_price_usd: Mapped[float | None] = mapped_column(Float)
    quote_token_price_usd: Mapped[float | None] = mapped_column(Float)
    reserve_usd: Mapped[float | None] = mapped_column(Float)
    fdv_usd: Mapped[float | None] = mapped_column(Float)
    market_cap_usd: Mapped[float | None] = mapped_column(Float)
    locked_liquidity_pct: Mapped[float | None] = mapped_column(Float)
    volume_m5: Mapped[float | None] = mapped_column(Float)
    volume_m15: Mapped[float | None] = mapped_column(Float)
    volume_m30: Mapped[float | None] = mapped_column(Float)
    volume_h1: Mapped[float | None] = mapped_column(Float)
    volume_h6: Mapped[float | None] = mapped_column(Float)
    volume_h24: Mapped[float | None] = mapped_column(Float)
    price_change_m5: Mapped[float | None] = mapped_column(Float)
    price_change_h1: Mapped[float | None] = mapped_column(Float)
    price_change_h6: Mapped[float | None] = mapped_column(Float)
    price_change_h24: Mapped[float | None] = mapped_column(Float)
    buys_m5: Mapped[int | None] = mapped_column(Integer)
    sells_m5: Mapped[int | None] = mapped_column(Integer)
    buyers_m5: Mapped[int | None] = mapped_column(Integer)
    sellers_m5: Mapped[int | None] = mapped_column(Integer)
    buys_h1: Mapped[int | None] = mapped_column(Integer)
    sells_h1: Mapped[int | None] = mapped_column(Integer)
    buyers_h1: Mapped[int | None] = mapped_column(Integer)
    sellers_h1: Mapped[int | None] = mapped_column(Integer)
    buys_h24: Mapped[int | None] = mapped_column(Integer)
    sells_h24: Mapped[int | None] = mapped_column(Integer)
    buyers_h24: Mapped[int | None] = mapped_column(Integer)
    sellers_h24: Mapped[int | None] = mapped_column(Integer)
    raw: Mapped[dict | None] = mapped_column(JSON)
    __table_args__ = (Index("ix_obs_pool_time", "pool_id", "observed_at"),)


class TokenObservation(Base):
    """Token-level snapshot (aggregated across all pools). Robust to launchpad migrations, where liquidity
    leaves the bonding-curve pool for a new AMM pool: a pool-level drop there is NOT a liquidity collapse."""
    __tablename__ = "token_observations"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id"))
    observed_at: Mapped[datetime] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(32))
    endpoint: Mapped[str] = mapped_column(String(64))
    price_usd: Mapped[float | None] = mapped_column(Float)
    total_reserve_usd: Mapped[float | None] = mapped_column(Float)
    volume_h24: Mapped[float | None] = mapped_column(Float)
    fdv_usd: Mapped[float | None] = mapped_column(Float)
    market_cap_usd: Mapped[float | None] = mapped_column(Float)
    graduation_pct: Mapped[float | None] = mapped_column(Float)
    launchpad_completed: Mapped[bool | None] = mapped_column(Boolean)
    migrated_pool_address: Mapped[str | None] = mapped_column(Addr)
    raw: Mapped[dict | None] = mapped_column(JSON)
    __table_args__ = (Index("ix_tobs_token_time", "token_id", "observed_at"),)


class TokenInfoSnapshot(Base):
    """CoinGecko token info at a lifecycle milestone: holders distribution, GT score, authorities, dev holding."""
    __tablename__ = "token_info_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id"), index=True)
    milestone: Mapped[str] = mapped_column(String(16))
    observed_at: Mapped[datetime] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(32))
    holders_count: Mapped[int | None] = mapped_column(Integer)
    top10_holder_pct: Mapped[float | None] = mapped_column(Float)
    gt_score: Mapped[float | None] = mapped_column(Float)
    developer_holding_pct: Mapped[float | None] = mapped_column(Float)
    mint_authority: Mapped[str | None] = mapped_column(String(64))
    freeze_authority: Mapped[str | None] = mapped_column(String(64))
    is_honeypot: Mapped[str | None] = mapped_column(String(16))
    raw: Mapped[dict | None] = mapped_column(JSON)


class OhlcvCandle(Base):
    """Historical candles from the OHLCV endpoint (API history, not SOLSCOPE snapshots)."""
    __tablename__ = "ohlcv_data"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    pool_id: Mapped[int] = mapped_column(ForeignKey("pools.id"))
    timeframe: Mapped[str] = mapped_column(String(8))
    aggregate: Mapped[int] = mapped_column(Integer)
    ts: Mapped[datetime] = mapped_column(DateTime)
    open: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    low: Mapped[float | None] = mapped_column(Float)
    close: Mapped[float | None] = mapped_column(Float)
    volume_usd: Mapped[float | None] = mapped_column(Float)
    fetched_at: Mapped[datetime] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(32))
    __table_args__ = (UniqueConstraint("pool_id", "timeframe", "aggregate", "ts"),)


class TradeObservation(Base):
    """Trades from the trades endpoint (recent window only: not a complete trade history)."""
    __tablename__ = "trade_observations"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    pool_id: Mapped[int] = mapped_column(ForeignKey("pools.id"), index=True)
    trade_id: Mapped[str] = mapped_column(String(160))
    tx_hash: Mapped[str | None] = mapped_column(String(100))
    tx_from_address: Mapped[str | None] = mapped_column(Addr)
    block_timestamp: Mapped[datetime | None] = mapped_column(DateTime)
    kind: Mapped[str | None] = mapped_column(String(8))
    volume_usd: Mapped[float | None] = mapped_column(Float)
    price_usd: Mapped[float | None] = mapped_column(Float)
    from_token_amount: Mapped[float | None] = mapped_column(Float)
    to_token_amount: Mapped[float | None] = mapped_column(Float)
    fetched_at: Mapped[datetime] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(32))
    __table_args__ = (UniqueConstraint("pool_id", "trade_id"),)


class TokenFeature(Base):
    __tablename__ = "token_features"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pool_id: Mapped[int] = mapped_column(ForeignKey("pools.id"), index=True)
    feature_window: Mapped[str] = mapped_column(String(16))  # e.g. "1h", "24h"
    as_of: Mapped[datetime] = mapped_column(DateTime)  # latest data timestamp used (leakage guard)
    feature_version: Mapped[str] = mapped_column(String(32))
    features: Mapped[dict] = mapped_column(JSON)
    computed_at: Mapped[datetime] = mapped_column(DateTime)
    __table_args__ = (UniqueConstraint("pool_id", "feature_window", "feature_version"),)


class BehaviorCluster(Base):
    __tablename__ = "behavior_clusters"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pool_id: Mapped[int] = mapped_column(ForeignKey("pools.id"), index=True)
    model_version: Mapped[str] = mapped_column(String(64))
    feature_window: Mapped[str] = mapped_column(String(16))
    cluster_id: Mapped[int] = mapped_column(Integer)
    cluster_label: Mapped[str | None] = mapped_column(String(128))
    distance_to_centroid: Mapped[float | None] = mapped_column(Float)
    assigned_at: Mapped[datetime] = mapped_column(DateTime)


class AnomalyEvent(Base):
    __tablename__ = "anomaly_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pool_id: Mapped[int] = mapped_column(ForeignKey("pools.id"), index=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime)
    observation_ts: Mapped[datetime] = mapped_column(DateTime)
    metric: Mapped[str] = mapped_column(String(64))
    baseline_value: Mapped[float | None] = mapped_column(Float)
    observed_value: Mapped[float | None] = mapped_column(Float)
    score: Mapped[float | None] = mapped_column(Float)
    method: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    details: Mapped[dict | None] = mapped_column(JSON)


class SurvivalRecord(Base):
    __tablename__ = "survival_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pool_id: Mapped[int] = mapped_column(ForeignKey("pools.id"), index=True)
    event_definition: Mapped[str] = mapped_column(String(128))
    baseline_reserve_usd: Mapped[float | None] = mapped_column(Float)
    duration_hours: Mapped[float] = mapped_column(Float)
    event_observed: Mapped[bool] = mapped_column(Boolean)  # False = right-censored
    computed_at: Mapped[datetime] = mapped_column(DateTime)


class ModelPrediction(Base):
    __tablename__ = "model_predictions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pool_id: Mapped[int] = mapped_column(ForeignKey("pools.id"), index=True)
    model_name: Mapped[str] = mapped_column(String(64))
    model_version: Mapped[str] = mapped_column(String(64))
    feature_window: Mapped[str] = mapped_column(String(16))
    as_of: Mapped[datetime] = mapped_column(DateTime)
    prediction: Mapped[float] = mapped_column(Float)
    explanation: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class SolanaVerification(Base):
    __tablename__ = "solana_verifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    address: Mapped[str] = mapped_column(Addr, index=True)
    address_role: Mapped[str] = mapped_column(String(16))  # "mint" | "pool"
    checked_at: Mapped[datetime] = mapped_column(DateTime)
    rpc_method: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))  # verified | not_found | mismatch | error
    signature: Mapped[str | None] = mapped_column(String(100))
    slot: Mapped[int | None] = mapped_column(BigInteger)
    details: Mapped[dict | None] = mapped_column(JSON)


class LaunchCheck(Base):
    """Is the sampled pool the token's first pool? Secondary pools added later to older tokens are not launches."""
    __tablename__ = "launch_checks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pool_id: Mapped[int] = mapped_column(ForeignKey("pools.id"), unique=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime)
    is_first_pool: Mapped[bool | None] = mapped_column(Boolean)  # None = could not determine
    n_pools_seen: Mapped[int | None] = mapped_column(Integer)
    earliest_other_pool: Mapped[str | None] = mapped_column(Addr)
    earliest_other_created_at: Mapped[datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(Text)


class ApiCall(Base):
    __tablename__ = "api_calls"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)
    provider: Mapped[str] = mapped_column(String(32))
    endpoint: Mapped[str] = mapped_column(String(64))
    status: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[float] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(Text)
