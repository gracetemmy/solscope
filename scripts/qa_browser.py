"""Browser checks for the QA workbook's functional, chart and SOL tests not covered by ui_acceptance/live_acceptance.

    python -m scripts.qa_browser [--base http://127.0.0.1:8000] [--demo-port 8001] [--shots DIR]

Uses Playwright with the installed Microsoft Edge against a running server. With --demo-port it also starts a second
server on the snapshot database (data/solscope_demo.db) to check that demo data is labelled, then stops it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time

import httpx
import pandas as pd
from playwright.sync_api import sync_playwright

from backend.config import ROOT

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, evidence: str = "") -> None:
    RESULTS.append((name, ok, evidence))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  — {evidence}" if evidence else ""), flush=True)


def num(t: str) -> float:
    m = re.search(r"-?[\d,]*\.?\d+(?:e-?\d+)?", t.replace("$", ""))
    return float(m.group(0).replace(",", "")) if m else float("nan")


def run(base: str, demo_port: int | None, shots: str | None) -> int:
    t0 = time.time()
    api = httpx.Client(base_url=base, timeout=60)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        page = b.new_page(viewport={"width": 1440, "height": 1000})
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        snap = (lambda n: page.screenshot(path=f"{shots}/{n}.png")) if shots else (lambda n: None)

        # ------------------------------------------------------------------ SOL market context (top bar)
        m = api.get("/api/sol/market").json()
        page.goto(base + "/")
        page.locator(".topbar .sol-ticker").click()
        dd = page.locator(".sol-dd")
        dd.wait_for(timeout=10000)
        txt = dd.inner_text()
        vals = dict(zip(dd.locator(".sol-kv > div:nth-child(odd)").all_inner_texts(), dd.locator(".sol-kv > div:nth-child(even)").all_inner_texts()))
        check("SOL price in USD visible on Market Overview", "Price" in vals and abs(num(vals["Price"]) - m["price"]) < 0.006, f"{vals.get('Price')} vs CoinGecko {m['price']}")
        check("SOL 24h change sourced from the provider", abs(num(vals.get("24h change", "nan")) - m["change_24h_pct"]) < 0.006, f"{vals.get('24h change')} vs {m['change_24h_pct']:.4f}")
        check("SOL volume, market cap, high and low from the provider",
              all(k in vals for k in ("24h volume", "Market cap", "24h high", "24h low"))
              and abs(num(vals["24h high"]) - m["high_24h"]) < 0.006 and abs(num(vals["24h low"]) - m["low_24h"]) < 0.006,
              f"{vals.get('24h volume')} / {vals.get('Market cap')} / high {vals.get('24h high')} / low {vals.get('24h low')} vs "
              f"vol {m['volume_24h']:.3e}, mcap {m['market_cap']:.3e}, {m['high_24h']}/{m['low_24h']}")
        check("SOL context distinct from token analytics", "not part of the token analysis" in txt.lower() and page.locator(".main .solmarket").count() == 0,
              "SOL lives in the top bar with its own source line; the overview sections analyse new tokens only")
        check("SOL source and freshness shown", "CoinGecko" in txt and "price as of" in txt, txt.split("Source:")[-1].strip().replace("\n", " ")[:110])
        snap("qa_01_sol_context")
        page.keyboard.press("Escape"); page.mouse.click(700, 600)

        # ------------------------------------------------------------------ token profile: values match API, source/time shown
        addr = api.get("/api/launches", params={"limit": 1}).json()
        addr = (addr.get("rows") or addr.get("items") or addr)[0]
        addr = addr.get("token_address") or addr.get("address")
        mk = api.get(f"/api/token/{addr}/market").json()
        page.goto(f"{base}/token/{addr}")
        page.locator(".thead-price .src").wait_for(timeout=30000)
        page.wait_for_timeout(1800)  # price counts up to its value
        shown = page.locator(".thead-price .big").inner_text()
        src = page.locator(".thead-price .src").inner_text()
        pv = mk.get("price_usd")
        check("Token profile price matches the API and shows source/time",
              pv is not None and abs(num(shown) - pv) <= 0.011 * abs(pv) and "UTC" in src,
              f"UI {shown} vs API {pv} ({mk.get('source')}, as of {mk.get('as_of')}); label '{src}'")

        # ------------------------------------------------------------------ chart animation, reduced motion, resize (token chart)
        # a launch that traded recently: the reveal needs a series with more than a few candles
        rows = api.get("/api/market", params={"sort": "volume_h24", "size": 25}).json()["rows"]
        addr = next(r["token_address"] for r in rows
                    if len(api.get(f"/api/token/{r['token_address']}/chart", params={"tf": "7d"}).json()["candles"]) >= 50)
        page.goto(f"{base}/token/{addr}?tab=chart")
        page.locator(".pchart canvas").first.wait_for(timeout=30000)
        page.wait_for_timeout(120)
        a = page.locator(".pchart").first.screenshot()
        page.wait_for_timeout(1400)
        z = page.locator(".pchart").first.screenshot()
        check("Initial line draw animates (frames differ during reveal)", a != z)
        page.wait_for_timeout(600)
        z2 = page.locator(".pchart").first.screenshot()
        check("Chart settles: no continuous animation without new data", z == z2, "two frames 600 ms apart after the reveal are identical")
        w1 = page.locator(".pchart").first.bounding_box()["width"]
        page.set_viewport_size({"width": 900, "height": 1000}); page.wait_for_timeout(700)
        w2 = page.locator(".pchart").first.bounding_box()["width"]
        cw = page.locator(".pchart canvas").first.bounding_box()["width"]
        sw = page.evaluate("document.documentElement.scrollWidth")
        check("Chart responsive when the browser is resized", w2 < w1 and cw <= w2 + 1 and sw <= 901, f"chart {w1:.0f}px → {w2:.0f}px, canvas {cw:.0f}px, page {sw}px")
        page.set_viewport_size({"width": 1440, "height": 1000})
        rm = b.new_page(viewport={"width": 1440, "height": 1000}, reduced_motion="reduce")
        rm.goto(f"{base}/token/{addr}?tab=chart")
        rm.locator(".pchart canvas").first.wait_for(timeout=30000)
        rm.wait_for_timeout(150)
        ra = rm.locator(".pchart").first.screenshot()
        rm.wait_for_timeout(1400)
        rz = rm.locator(".pchart").first.screenshot()
        dur = rm.evaluate("getComputedStyle(document.querySelector('.pulse') || document.body).animationDuration")
        check("Reduced-motion preference respected", ra == rz and rm.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches"),
              f"chart drawn at once (frames identical); CSS animation duration under reduce: {dur}")
        rm.close()

        # ------------------------------------------------------------------ Survival lab: cohort filter updates curve and counts
        page.goto(base + "/survival")
        kp = page.locator(".cohort-surv .kpis")
        kp.wait_for(timeout=30000)
        before = kp.inner_text()
        api_all = api.get("/api/cohort").json()
        dex = page.locator(".surv-filter select").first
        opts = [o for o in dex.locator("option").all_inner_texts() if o != "All"]
        pick = "pumpswap" if "pumpswap" in opts else opts[0]
        with page.expect_response(lambda r: "/api/cohort?" in r.url and "dex=" in r.url, timeout=30000):
            dex.select_option(pick)
        page.wait_for_timeout(900)
        after = kp.inner_text()
        api_f = api.get("/api/cohort", params={"dex": pick}).json()
        check("Survival lab: cohort filter updates curve and counts",
              before != after and f"{api_f['km_n']:,}" in after and f"{api_f['km_events']:,}" in after and api_f["km_n"] < api_all["km_n"],
              f"All: {before.replace(chr(10), ' ')} → {pick}: {after.replace(chr(10), ' ')} (API n={api_f['km_n']}, events={api_f['km_events']})")
        lsec = page.get_by_text("Time until liquidity falls below half its initial level")
        lsec.scroll_into_view_if_needed()
        page.wait_for_timeout(800)
        L = api.get("/api/liquidity/sustainability").json()
        g = L["km"]["groups"][0]
        body = page.locator(".main").inner_text()
        check("Survival lab: liquidity event shown as a separate outcome", f"n={g['n']}" in body and f"{g['events']} events" in body,
              f"liquidity KM n={g['n']}, events={g['events']}; trading-dormancy KM shown separately above")
        snap("qa_02_survival")

        # ------------------------------------------------------------------ Liquidity analytics: sustainability + window changes
        page.goto(base + "/liquidity")
        sec = page.locator(".sustain")
        sec.locator(".ret-tile").first.wait_for(timeout=30000)
        t_now = sec.locator(".ret-tile").first.inner_text()
        check("Liquidity: retention shown with sample size", f"n={L['retention']['now']['n']}" in t_now and f"{L['retention']['now']['median']:.1f}%" in t_now,
              t_now.replace("\n", " | "))
        ev_sel = sec.locator(".filterbar select").first
        with page.expect_response(lambda r: "/api/liquidity/sustainability?event=0.25" in r.url, timeout=30000):
            ev_sel.select_option("0.25")
        page.wait_for_timeout(800)
        L25 = api.get("/api/liquidity/sustainability", params={"event": 0.25}).json()
        tiles = sec.locator(".grid.g4").inner_text()
        check("Liquidity: changing the event threshold recalculates", str(L25["n_events"]) in tiles and L25["n_events"] <= L["n_events"],
              f"events at 50%: {L['n_events']} → at 25%: {L25['n_events']}")
        with page.expect_response(lambda r: "/api/liquidity?" in r.url and "within_h=6" in r.url, timeout=30000) as ri:
            page.locator(".filterbar").first.locator(".seg button", has_text="6h").click()
        page.wait_for_timeout(700)
        all_ev, ev6 = api.get("/api/liquidity").json()["events"], ri.value.json()["events"]
        latest = api.get("/api/pulse").json()["last_observation_at"]
        cut = str(pd.Timestamp(latest) - pd.Timedelta(hours=6, minutes=10))
        check("Liquidity: changing the time window narrows the data", len(ev6) <= len(all_ev) and all(e["ts"] >= cut for e in ev6)
              and any(e["ts"] < cut for e in all_ev), f"deterioration events: all time {len(all_ev)} → last 6h {len(ev6)}, none older than {cut[:16]}")
        snap("qa_03_liquidity")

        # ------------------------------------------------------------------ Anomaly centre: sensitivity + review visible
        sen = json.loads((ROOT / "data" / "processed" / "anomaly_sensitivity.json").read_text(encoding="utf-8"))
        page.goto(base + "/anomalies")
        card = page.locator(".sensitivity")
        card.wait_for(timeout=30000)
        shipped = card.locator("td.shipped").all_inner_texts()
        exp = [str(x["events"]) for x in sen["rule_sensitivity"]["volume_spike"] if x["shipped"]] + \
              [str(x["events"]) for x in sen["rule_sensitivity"]["price_drop"] if x["shipped"]]
        check("Anomaly centre: threshold sensitivity and false-positive review visible", shipped == exp and "false-positive rate" in card.inner_text().lower(),
              f"shipped-threshold counts {shipped} = review file {exp}")

        # ------------------------------------------------------------------ Behavioural intelligence: cluster ↔ model output
        fps = api.get("/api/fingerprints").json()
        page.goto(base + "/fingerprints")
        page.wait_for_timeout(2500)
        body = page.locator(".main").inner_text()
        labels = [c["label"] for c in fps["clusters"].values()] if isinstance(fps.get("clusters"), dict) else []
        check("Behavioural intelligence shows the fitted model's clusters", labels and all(lab in body for lab in labels),
              f"model_version {fps.get('model_version', '?')}, k={fps.get('selected_k')}: {labels}")

        real = [e for e in errors if "Failed to load resource" not in e]
        check("No browser console errors", not real, "; ".join(real[:3]))

        # ------------------------------------------------------------------ demo data labelled (second server on the snapshot DB)
        if demo_port:
            demo_db = ROOT / "data" / "solscope_demo.db"
            env = dict(os.environ, DATABASE_URL=f"sqlite:///{demo_db.as_posix()}")
            proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app", "--port", str(demo_port)], cwd=ROOT, env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                dbase = f"http://127.0.0.1:{demo_port}"
                for _ in range(60):
                    try:
                        if httpx.get(dbase + "/api/health", timeout=2).status_code == 200:
                            break
                    except Exception:
                        time.sleep(1)
                h = httpx.get(dbase + "/api/health").json()
                d = b.new_page(viewport={"width": 1440, "height": 1000})
                d.goto(dbase + "/")
                d.locator(".snapshot-banner").wait_for(timeout=30000)
                d.wait_for_function("() => /Snapshot data/.test(document.querySelector('.topbar .coll-pill')?.textContent || '')", timeout=20000)
                check("Demo (snapshot) data clearly labelled", h["dataset"]["mode"] == "snapshot",
                      f"{h['dataset']} · banner: {d.locator('.snapshot-banner').inner_text()[:120]} · pill: {d.locator('.topbar .coll-pill').inner_text()}")
                if shots:
                    d.screenshot(path=f"{shots}/qa_04_snapshot.png")
                d.close()
                live = httpx.get(base + "/api/health").json()
                lp = b.new_page(); lp.goto(base + "/"); lp.wait_for_timeout(2500)
                check("Live data is not labelled as demo", live["dataset"]["mode"] == "live" and lp.locator(".snapshot-banner").count() == 0, str(live["dataset"]))
                lp.close()
            finally:
                proc.terminate()
        b.close()
    passed = sum(ok for _, ok, _ in RESULTS)
    print(f"\n{passed}/{len(RESULTS)} checks passed\n({time.time() - t0:.0f}s)")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--demo-port", type=int, default=8001)
    ap.add_argument("--shots")
    a = ap.parse_args()
    sys.exit(run(a.base, a.demo_port or None, a.shots))
