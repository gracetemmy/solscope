"""End-to-end interaction checks for the SOLSCOPE UI (the redesign acceptance criteria).

Drives the locally installed Microsoft Edge through Playwright against a running server:
    python -m uvicorn backend.main:app --port 8000      # in another terminal
    python -m scripts.ui_acceptance [--base http://127.0.0.1:8000] [--shots DIR]

Each check prints PASS/FAIL with the evidence it used. Exit code 1 if any check fails.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

LONG_LIVED = "AwkjRLtSeoJ3mjdxATSpkG2z9oW4JP9L9dheqTp2pump"   # traded for ~158h in the historical cohort
OTHER = "5KBh7kVDU66fTRBbhCWBb1fVuTqRa3X7Qqstv8xypump"

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, evidence: str = "") -> None:
    results.append((name, ok, evidence))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  — {evidence}" if evidence else ""), flush=True)


def shot_hash(page: Page, selector: str) -> str:
    return hashlib.md5(page.locator(selector).first.screenshot()).hexdigest()


def wait_api(page: Page, fragment: str, action, timeout=20000):
    with page.expect_response(lambda r: fragment in r.url and r.status == 200, timeout=timeout) as info:
        action()
    return info.value


def run(base: str, shots: Path | None) -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "favicon" not in m.text else None)

        def snap(name):
            if shots:
                page.screenshot(path=str(shots / f"{name}.png"), full_page=False)

        # ------------------------------------------------------------ 13. navigation across all pages
        for path, marker in [("/", "Understand the behaviour"), ("/explorer", "Token explorer"), ("/watchlist", "Watchlist"),
                             ("/compare", "Compare tokens"), ("/fingerprints", "Behavioural intelligence"),
                             ("/liquidity", "Liquidity analytics"), ("/anomalies", "Anomaly centre"), ("/survival", "Survival"),
                             ("/methodology", "Methodology")]:
            page.goto(base + path)
            try:
                page.get_by_text(marker, exact=False).first.wait_for(timeout=15000)
                check(f"navigation: {path}", True, f"found '{marker}'")
            except Exception as e:
                check(f"navigation: {path}", False, str(e)[:120])
        page.goto(base + "/")
        page.locator("nav a", has_text="Token explorer").click()
        check("sidebar link navigates", page.url.endswith("/explorer"), page.url)

        # ------------------------------------------------------------ 5. dashboard filters change displayed data
        page.goto(base + "/")
        page.locator(".ktile").first.wait_for()
        before = page.locator(".ktile .value").first.inner_text()
        sel = page.locator(".filterbar label", has_text="Behaviour group").locator("select")
        opt = sel.locator("option").nth(1).inner_text()
        r = wait_api(page, "/api/cohort?", lambda: sel.select_option(label=opt))
        page.wait_for_timeout(1500)  # tiles count up to the new value (AnimatedNumber, 0.9 s)
        after = page.locator(".ktile .value").first.inner_text()
        check("dashboard filter refetches with the filter", "cluster=" in r.url, r.url.split("/api/")[1][:90])
        check("dashboard filter changes the tiles", before != after, f"launches {before} -> {after} ({opt})")
        snap("01_overview_filtered")
        # ------------------------------------------------------------ 8. metric cards lead to analytical views
        page.locator(".ktile", has_text="Median liquidity").click()
        page.wait_for_url("**/explorer?**")
        check("metric card opens filtered explorer", "sort=reserve_usd" in page.url and "cluster=" in page.url, page.url.removeprefix(base))
        page.goto(base + "/")
        page.locator(".ktile", has_text="New pools").click()
        check("metric card opens detail drawer", page.locator(".drawer").is_visible(), "live discovery drawer")
        page.keyboard.press("Escape")

        # ------------------------------------------------------------ 6/7. explorer: search, sort, paginate, rows
        page.goto(base + "/explorer")
        page.locator(".mtable tbody tr").first.wait_for()
        r = wait_api(page, "/api/market?", lambda: page.locator("th.sortable", has_text="24h %").click())
        check("explorer sort by 24h change", "sort=price_change_h24" in r.url, r.url.split("?")[1][:80])
        r = wait_api(page, "/api/market?", lambda: page.locator("th.sortable", has_text="24h volume").click())
        check("explorer sort by volume", "sort=volume_h24" in r.url)
        r = wait_api(page, "/api/market?", lambda: page.locator("th.sortable", has_text="Price").first.click())
        check("explorer sort by price", "sort=price" in r.url)
        r = wait_api(page, "/api/market?", lambda: page.locator(".pager-btns button[aria-label='Next page']").click())
        check("explorer pagination", "page=2" in r.url)
        r = wait_api(page, "/api/market?", lambda: page.locator(".pager select").select_option("50"))
        page.wait_for_timeout(400)
        check("explorer rows per page", "size=50" in r.url and page.locator(".mtable tbody tr").count() == 50,
              f"{page.locator('.mtable tbody tr').count()} rows")
        check("sparklines rendered", page.locator(".mtable svg.spark").count() > 5, f"{page.locator('.mtable svg.spark').count()} sparklines")
        r = wait_api(page, "/api/market?", lambda: page.locator(".filters select[aria-label='Liquidity range']").select_option(label="$1K–10K"))
        check("explorer liquidity-range filter", "liq_min=1000" in r.url and "liq_max=10000" in r.url)
        r = wait_api(page, "/api/market?", lambda: page.locator(".filters select[aria-label='Token age']").select_option(label="3–7 days"))
        check("explorer token-age filter", "age_min_h=72" in r.url)
        page.goto(base + "/explorer")
        page.locator(".fsearch input").fill("luck")
        r = wait_api(page, "/api/market?", lambda: page.locator(".fsearch button").click())
        page.wait_for_timeout(400)
        txt = page.locator(".mtable tbody").inner_text().lower()
        check("explorer search returns relevant rows", "luck" in txt, f"{page.locator('.mtable tbody tr').count()} rows")
        page.locator(".mtable tbody tr").first.click()
        page.wait_for_url("**/token/**")
        check("token row opens its profile", "/token/" in page.url, page.url.removeprefix(base))

        # ------------------------------------------------------------ 6. global search dropdown
        page.goto(base + "/")
        page.locator(".topbar .search input").fill("TOT")
        page.locator(".search-dd .dd-row").first.wait_for(timeout=8000)
        n = page.locator(".search-dd .dd-row").count()
        check("global search dropdown shows matches", n > 0, f"{n} results for 'TOT'")
        page.keyboard.press("Enter")
        page.wait_for_url("**/token/**")
        check("search Enter opens the highlighted token", "/token/" in page.url)
        page.locator(".topbar .search input").fill(LONG_LIVED)
        try:
            page.locator(".search-dd .dd-row", has_text="AwkjRL").first.wait_for(timeout=8000)
            check("search by mint address", True, page.locator(".search-dd .dd-row").first.inner_text().replace("\n", " ")[:80])
        except Exception:
            check("search by mint address", False, page.locator(".search-dd").inner_text()[:120])

        # ------------------------------------------------------------ 1-4. token chart
        page.goto(base + f"/token/{LONG_LIVED}?tab=chart")
        page.locator(".pchart canvas").first.wait_for(timeout=30000)
        page.wait_for_timeout(1200)
        stats0 = page.locator(".mstats").inner_text()
        h0 = shot_hash(page, ".pchart")
        r = wait_api(page, "/chart?tf=24h", lambda: page.locator(".seg button", has_text="24H").click())
        page.wait_for_timeout(1200)
        stats1 = page.locator(".mstats").inner_text()
        n24 = len(r.json()["candles"])
        check("timeframe 24H fetches 24h data", "tf=24h" in r.url, f"{n24} candles, {r.json()['resolution_min']}-min, source {r.json()['source']}")
        check("timeframe updates the period stats", stats0 != stats1, "stats differ from 7D")
        check("timeframe updates the chart", shot_hash(page, ".pchart") != h0)
        r = wait_api(page, "/chart?tf=1h", lambda: page.locator(".seg button", has_text="1H").click())
        check("timeframe 1H fetches 1-min data", r.json()["resolution_min"] == 1, f"{len(r.json()['candles'])} candles")
        disabled = page.locator(".seg button[disabled]", has_text="30D").count()
        check("timeframes beyond the token's life are disabled with a reason", disabled == 1,
              page.locator(".seg button", has_text="30D").get_attribute("title") or "")
        page.locator(".seg button", has_text="7D").click()  # served from the client cache (fetched < 60 s ago)
        page.wait_for_timeout(1000)
        h_area = shot_hash(page, ".pchart")
        page.locator(".seg button", has_text="Candles").click(); page.wait_for_timeout(600)
        h_candle = shot_hash(page, ".pchart")
        page.locator(".seg button", has_text="Line").click(); page.wait_for_timeout(600)
        h_line = shot_hash(page, ".pchart")
        check("chart type changes the rendering", len({h_area, h_candle, h_line}) == 3, "area/candle/line renders all differ")
        snap("02_token_chart_line")
        page.locator(".seg button", has_text="Candles").click(); page.wait_for_timeout(500)
        box = page.locator(".pchart").first.bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.6, box["y"] + box["height"] * 0.35)
        page.wait_for_timeout(400)
        tip = page.locator(".pchart-tip")
        tip_text = tip.inner_text() if tip.count() else ""
        check("crosshair tooltip shows exact values", tip.count() == 1 and "Open" in tip_text and "Volume" in tip_text and "UTC" in tip_text,
              tip_text.replace("\n", " | ")[:140])
        snap("03_token_tooltip")
        hz = shot_hash(page, ".pchart")
        page.mouse.wheel(0, -600); page.wait_for_timeout(500)
        hz2 = shot_hash(page, ".pchart")
        check("mouse-wheel zoom", hz != hz2)
        page.mouse.down(); page.mouse.move(box["x"] + box["width"] * 0.3, box["y"] + box["height"] * 0.35, steps=8); page.mouse.up()
        page.wait_for_timeout(400)
        hz3 = shot_hash(page, ".pchart")
        check("click-and-drag pan", hz3 != hz2)
        page.mouse.move(box["x"] - 50, box["y"] - 50)
        page.locator("button", has_text="Reset").click(); page.wait_for_timeout(500)
        check("reset zoom", shot_hash(page, ".pchart") != hz3)
        for label in ["Volume", "FDV", "Market cap"]:
            b = page.locator(".seg button", has_text=label)
            if b.count() and b.first.is_enabled():
                hb = shot_hash(page, ".pchart"); b.first.click(); page.wait_for_timeout(700)
                check(f"metric switch: {label}", shot_hash(page, ".pchart") != hb)
        page.locator(".seg button", has_text="Liquidity").click(); page.wait_for_timeout(500)
        check("metric switch: Liquidity (chart or honest empty state)",
              page.locator(".pchart canvas").count() > 0 or page.get_by_text("No liquidity history").count() > 0)

        # ------------------------------------------------------------ token tabs
        for tab, marker in [("Overview", "Market chart"), ("Liquidity", "Liquidity by pool"), ("Trading activity", "Recent trades"),
                            ("Behavioural analysis", "Behaviour radar"), ("On-chain data", "Solana on-chain verification"), ("Chart", "Period high")]:
            page.locator(".tabs button", has_text=tab).click()
            try:
                page.get_by_text(marker).first.wait_for(timeout=15000)
                check(f"token tab: {tab}", True, f"'{marker}' shown without reload")
            except Exception as e:
                check(f"token tab: {tab}", False, str(e)[:100])
        page.locator(".tabs button", has_text="Trading activity").click()
        page.locator("table").last.wait_for()
        snap("04_token_trading")

        # ------------------------------------------------------------ 11. watchlist
        page.goto(base + f"/token/{LONG_LIVED}")
        page.locator("button.watch").wait_for()
        if "On watchlist" in page.locator("button.watch").inner_text():
            page.locator("button.watch").click()
        page.locator("button.watch").click()
        check("add to watchlist", "On watchlist" in page.locator("button.watch").inner_text())
        page.goto(base + "/watchlist")
        page.locator(".mtable tbody tr").first.wait_for(timeout=15000)
        check("watchlist overview lists the token", "Jordglob".lower() in page.locator(".mtable").inner_text().lower() or
              page.locator(".mtable tbody tr").count() >= 1, f"{page.locator('.mtable tbody tr').count()} rows")
        check("recently viewed is recorded", page.locator(".saved-row").count() > 0)
        page.locator(".mtable button.star.on").first.click()
        page.wait_for_timeout(800)
        check("remove from watchlist", page.get_by_text("Your watchlist is empty").count() == 1)

        # ------------------------------------------------------------ 12. comparison
        page.goto(base + f"/compare?ids={LONG_LIVED},{OTHER}")
        page.locator(".card", has_text="Indexed price since launch").locator("canvas").first.wait_for(timeout=20000)
        hc = shot_hash(page, ".card:has-text('Indexed price since launch')")
        page.locator(".seg button", has_text="First 7d").click(); page.wait_for_timeout(700)
        check("comparison window updates the charts", shot_hash(page, ".card:has-text('Indexed price since launch')") != hc)
        page.on("dialog", lambda d: d.accept("Test comparison"))
        page.locator("button", has_text="Save comparison").click(); page.wait_for_timeout(400)
        check("save comparison", page.locator(".saved-row", has_text="Test comparison").count() == 1)
        snap("05_compare")

        # ------------------------------------------------------------ 9. behaviour cluster map
        page.goto(base + "/fingerprints")
        chart = page.locator(".card", has_text="Behaviour cluster map").locator("canvas").first
        chart.wait_for(timeout=20000); page.wait_for_timeout(1500)
        cb = chart.bounding_box()
        hit = None
        for fx in [0.8, 0.82, 0.84, 0.86, 0.88, 0.5]:
            for fy in [0.2, 0.25, 0.3, 0.35, 0.4, 0.45]:
                page.mouse.move(cb["x"] + cb["width"] * fx, cb["y"] + cb["height"] * fy)
                page.wait_for_timeout(120)
                tt = page.locator("div", has_text="Click to open the profile").last
                if tt.count() and tt.is_visible():
                    hit = (fx, fy); break
            if hit:
                break
        check("cluster point hover tooltip", hit is not None, f"tooltip at {hit}")
        if hit:
            page.mouse.click(cb["x"] + cb["width"] * hit[0], cb["y"] + cb["height"] * hit[1])
            page.wait_for_timeout(1500)
            check("cluster point click opens the token", "/token/" in page.url, page.url.removeprefix(base)[:70])
        page.goto(base + "/fingerprints")
        page.locator("input[aria-label='Highlight a token']").fill("TOT")
        try:
            page.get_by_text("highlighted").first.wait_for(timeout=10000)
            check("cluster map search highlight", True, page.get_by_text("highlighted").first.inner_text())
        except Exception:
            check("cluster map search highlight", False, " | ".join(page.locator(".note").all_inner_texts()[:2]))
        r = wait_api(page, "/api/clusters/", lambda: page.locator(".card .tabs button").nth(1).click())
        check("cluster selection shows real statistics", r.json()["size"] > 0, f"cluster {r.json()['label']}: n={r.json()['size']}")
        snap("06_fingerprints")

        # ------------------------------------------------------------ 10. anomaly investigation
        page.goto(base + "/anomalies")
        page.locator("table tbody tr.clickable").first.wait_for(timeout=15000)
        total0 = page.locator(".pager > span.muted").inner_text()
        page.locator(".chip", has_text="Price collapse").click(); page.wait_for_timeout(800)
        check("anomaly type filter", page.locator(".pager > span.muted").inner_text() != total0, page.locator(".pager > span.muted").inner_text())
        page.locator(".chip", has_text="high").click(); page.wait_for_timeout(800)
        check("anomaly severity filter", "high" in page.url)
        page.locator("table tbody tr.clickable").first.click()
        page.locator(".drawer").get_by_text("Why it was flagged").wait_for(timeout=15000)
        page.wait_for_timeout(800)
        check("anomaly opens side panel with explanation and history",
              page.locator(".drawer canvas").count() > 0 or page.locator(".drawer").get_by_text("No stored candles").count() > 0)
        snap("07_anomaly_drawer")
        page.keyboard.press("Escape")

        # ------------------------------------------------------------ liquidity page
        page.goto(base + "/liquidity")
        page.locator(".card", has_text="Historical liquidity").locator("canvas").first.wait_for(timeout=20000)
        check("liquidity charts render", page.locator("canvas").count() >= 5, f"{page.locator('canvas').count()} canvases")
        r = wait_api(page, "/api/liquidity?", lambda: page.locator(".filterbar label", has_text="Deterioration").locator("select").select_option("0.25"))
        check("liquidity threshold filter refetches", "threshold=0.25" in r.url, f"{len(r.json()['events'])} events at ≥25%")
        snap("08_liquidity")

        # ------------------------------------------------------------ notifications & sidebar
        page.goto(base + "/")
        page.locator(".notif .iconbtn").click()
        check("notification panel opens", page.locator(".notif-dd").is_visible(), f"{page.locator('.notif-row').count()} items")
        page.locator(".collapse-btn").click(); page.wait_for_timeout(300)
        check("sidebar collapses", "collapsed" in (page.locator(".app").get_attribute("class") or ""))
        page.locator(".collapse-btn").click()

        # ------------------------------------------------------------ 15. loading & error states
        page.goto(base + "/token/not-a-real-address")
        page.get_by_text("Could not load this token").wait_for(timeout=15000)
        check("error state for an invalid address", True)

        # ------------------------------------------------------------ 14. responsive resizing
        for w in (1280, 900, 390):
            page.set_viewport_size({"width": w, "height": 900})
            page.goto(base + f"/token/{LONG_LIVED}?tab=chart")
            page.locator(".pchart canvas").first.wait_for(timeout=20000); page.wait_for_timeout(600)
            sw = page.evaluate("document.documentElement.scrollWidth")
            cw = page.locator(".pchart").first.bounding_box()["width"]
            check(f"chart resizes at {w}px", sw <= w + 1 and cw <= w, f"page {sw}px, chart {cw:.0f}px")
        snap("09_mobile_token")

        check("no uncaught page errors", not [e for e in errors if "Failed to load resource" not in e], "; ".join(errors[:3]))
        browser.close()
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--shots", type=Path)
    a = ap.parse_args()
    if a.shots:
        a.shots.mkdir(parents=True, exist_ok=True)
    t = time.time()
    code = run(a.base, a.shots)
    print(f"({time.time() - t:.0f}s)")
    sys.exit(code)
