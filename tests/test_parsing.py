from backend.services.collector import SNAPSHOT_SCHEDULE, snapshot_interval, subject_token
from backend.services.parsing import (is_solana_address, num, parse_observation, parse_ohlcv, parse_pool,
                                      parse_token_observation, strip_network)
from backend.services.solana_rpc import parse_mint_account

WSOL = "So11111111111111111111111111111111111111112"
MINT = "HF1Rh9euQTGeu3ufoMgB6kTaKfnVArTUrgpcuc2opump"

POOL_ITEM = {
    "id": "solana_6pCMDADF2qQea31q83XGdoHpBiGmYqWDLNpwxbYFGbZN",
    "attributes": {
        "address": "6pCMDADF2qQea31q83XGdoHpBiGmYqWDLNpwxbYFGbZN", "name": "$SMUG / SOL",
        "pool_created_at": "2026-12-10T19:22:59Z", "base_token_price_usd": "0.0000024", "fdv_usd": "3345.02",
        "market_cap_usd": None, "reserve_in_usd": None,
        "volume_usd": {"m5": "15.78", "h24": "15.78"},
        "price_change_percentage": {"m5": "0", "h1": "0"},
        "transactions": {"m5": {"buys": 1, "sells": 0, "buyers": 1, "sellers": 0}},
    },
    "relationships": {"base_token": {"data": {"id": f"solana_{MINT}"}},
                      "quote_token": {"data": {"id": f"solana_{WSOL}"}},
                      "dex": {"data": {"id": "pump-fun"}}},
}


def test_address_validation():
    assert is_solana_address(WSOL)
    assert is_solana_address(MINT)
    assert not is_solana_address("0x" + "a" * 40)
    assert not is_solana_address("O0Il" * 9)  # non-base58 chars
    assert not is_solana_address(None)


def test_num_never_zero_fills():
    assert num(None) is None and num("") is None and num("abc") is None and num("nan") is None
    assert num("0") == 0.0 and num("1.5") == 1.5


def test_parse_pool_and_observation_keep_nulls():
    p = parse_pool(POOL_ITEM)
    assert p["base_token_address"] == MINT and p["quote_token_address"] == WSOL and p["dex_id"] == "pump-fun"
    assert p["pool_created_at"].isoformat() == "2026-12-10T19:22:59"
    o = parse_observation(POOL_ITEM)
    assert o["reserve_usd"] is None and o["market_cap_usd"] is None  # missing stays missing
    assert o["volume_m5"] == 15.78 and o["volume_h1"] is None
    assert o["buys_m5"] == 1 and o["sells_m5"] == 0 and o["buys_h24"] is None


def test_subject_token_and_strip():
    assert strip_network(f"solana_{MINT}") == MINT
    assert subject_token(MINT, WSOL) == MINT
    assert subject_token(WSOL, MINT) == MINT


def test_snapshot_interval_decays():
    assert snapshot_interval(0) == 300
    assert snapshot_interval(2 * 3600) == 900
    assert snapshot_interval(10 * 86400) == SNAPSHOT_SCHEDULE[-1][1]


def test_ohlcv_and_token_obs():
    rows = parse_ohlcv({"data": {"attributes": {"ohlcv_list": [[1765394700, 1, 2, 0.5, 1.5, 100]]}}})
    assert rows[0]["close"] == 1.5 and rows[0]["ts"].year >= 2025
    t = parse_token_observation({"attributes": {"address": MINT, "total_reserve_in_usd": None,
                                                "launchpad_details": {"graduation_percentage": 0.76, "completed": False,
                                                                      "migrated_destination_pool_address": None}}})
    assert t["total_reserve_usd"] is None and t["graduation_pct"] == 0.76 and t["launchpad_completed"] is False


def test_mint_account_parse():
    acct = {"owner": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "data": {"parsed": {"type": "mint", "info": {
        "decimals": 6, "supply": "1000", "mintAuthority": None, "freezeAuthority": None, "isInitialized": True}}}}
    v = parse_mint_account(MINT, acct)
    assert v["is_spl_mint"] and v["decimals"] == 6 and v["mint_authority"] is None
    assert parse_mint_account(MINT, None) == {**parse_mint_account(MINT, None), "exists": False, "is_spl_mint": False}
