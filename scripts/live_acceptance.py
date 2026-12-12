"""Browser checks for the live parts of SOLSCOPE: the top-bar SOL price, the collector status and the market pulse.

    python -m scripts.live_acceptance [--base http://127.0.0.1:8000] [--shots DIR]

Runs against a live server with Playwright + the installed Microsoft Edge.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time

from playwright.sync_api import sync_playwright

RESULTS: list[tuple[str, bool, str]] = []
PAGES = ("/", "/explorer", "/fingerprints", "/liquidity", "/anomalies", "/survival", "/methodology", "/watchlist")


def check(name: str, ok: bool, evidence: str = "") -> None:
    RESULTS.append((name, ok, evidence))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  — {evidence}" if evidence else ""), flush=True)


def num(text: str) -> float:
    return float(re.sub(r"[^0-9.]", "", text))


def wait_ticker(page) -> str:
    page.wait_for_function("() => /\\$\\d|unavailable/.test(document.querySelector('.topbar .sol-ticker .tk-price')?.textContent || '')",
                           timeout=15000)
    return page.locator(".topbar .sol-ticker").inner_text().replace("\n", " ")


def wait_collector(page) -> str:
    page.wait_for_function("() => !/Checking/.test(document.querySelector('.topbar .coll-pill')?.textContent || 'Checking')", timeout=15000)
    return page.locator(".topbar .coll-pill").inner_text().replace("\n", " ")


def run(base: str, shots: str | None) -> int:
    t0 = time.time()
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        page = b.new_page(viewport={"width": 1440, "height": 1000})
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        # ------------------------------------------------------------ top-bar SOL price on every page
        api_m = json.loads(page.request.get(base + "/api/sol/market").text())
        check("SOL price endpoint returns a CoinGecko price", isinstance(api_m.get("price"), (int, float)) and not api_m.get("stale"),
              f"{api_m.get('price')} as of {api_m.get('last_updated')}")
        for path in PAGES:
            page.goto(base + path)
            txt = wait_ticker(page)
            shown = page.locator(".topbar .sol-ticker .tk-price").inner_text()
            # the server refreshes its copy every 60 s: compare with the value served just before or just after this page load
            prev, api_m = api_m, json.loads(page.request.get(base + "/api/sol/market").text())
            check(f"top bar SOL price on {path} equals CoinGecko", min(abs(num(shown) - x["price"]) for x in (prev, api_m)) < 0.006,
                  f"{txt} vs {prev['price']} / {api_m['price']}")
        chg = page.locator(".topbar .sol-ticker .tk-chg").inner_text()
        check("top bar shows the 24h change", abs(num(chg) - abs(api_m["change_24h_pct"])) < 0.006, f"{chg} vs {api_m['change_24h_pct']:.2f}%")

        # ------------------------------------------------------------ the SOL section is gone from the overview
        page.goto(base + "/")
        page.locator(".statband").wait_for(timeout=20000)
        body = page.locator(".main").inner_text()
        check("overview has no SOL price section", page.locator(".solmarket, .solchart").count() == 0 and "SOL price and market" not in body)
        check("overview starts with token intelligence", page.locator(".sec-label").first.inner_text().upper().startswith("A · SOLSCOPE TOKEN INTELLIGENCE"),
              page.locator(".sec-label .sec-k").all_inner_texts().__str__())
        if shots:
            page.screenshot(path=f"{shots}/live_01_overview.png")

        # ------------------------------------------------------------ collector status
        cs = json.loads(page.request.get(base + "/api/collector/status").text())
        pill = wait_collector(page)
        cls = page.locator(".topbar .coll-pill").get_attribute("class") or ""
        check("collector status endpoint answers", cs["state"] in ("live", "delayed", "offline", "unknown"),
              f"{cs['state']}, last call {cs['last_call_at']}, {cs['calls_last_10m']} calls in 10 min")
        check("collector pill agrees with the backend", cs["state"] in cls, f"pill '{pill}' · backend {cs['state']}")
        check("collector is live", cs["state"] == "live", f"last call {cs['age_seconds']}s ago")
        old = (time.time() - 3 * 3600)
        fake_off = dict(cs, state="offline", last_call_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(old)), age_seconds=10800)
        page2 = b.new_page(viewport={"width": 1440, "height": 1000})
        page2.route("**/api/collector/status", lambda r: r.fulfill(status=200, body=json.dumps(fake_off), content_type="application/json"))
        page2.goto(base + "/explorer")
        off = wait_collector(page2)
        check("a stopped collector is shown as offline with its time", "Collector offline" in off and "since" in off and "UTC" in off, off)
        page2.close()

        # ------------------------------------------------------------ SOL price outage handling (top bar)
        page3 = b.new_page(viewport={"width": 1440, "height": 1000})
        page3.route("**/api/sol/market", lambda r: r.fulfill(status=503, body=json.dumps({"detail": "CoinGecko unavailable and no earlier SOL data cached (simulated)"}),
                                                             content_type="application/json"))
        page3.goto(base + "/explorer")
        t = wait_ticker(page3)
        check("outage with no cached price: no number is shown", "unavailable" in t and not re.search(r"\$\d", t), t)
        page3.close()
        page4 = b.new_page(viewport={"width": 1440, "height": 1000})
        stale = dict(api_m, stale=True, error="ConnectError: simulated outage")
        page4.route("**/api/sol/market", lambda r: r.fulfill(status=200, body=json.dumps(stale), content_type="application/json"))
        page4.goto(base + "/explorer")
        t = wait_ticker(page4)
        tip = page4.locator(".topbar .sol-ticker").get_attribute("title") or ""
        check("outage with cached price: last price shown, marked stale", "STALE" in t.upper() and "stale" in tip and "as of" in tip, f"{t} | {tip}")
        page4.close()

        # ------------------------------------------------------------ market pulse
        page.goto(base + "/")
        page.locator(".pulse-wrap canvas").first.wait_for(timeout=20000)
        cov = page.locator(".coverage").first.inner_text()
        check("pulse shows observation coverage", "intervals observed" in cov, cov)
        with page.expect_response(lambda r: "/api/pulse?metric=discovery_liquidity" in r.url, timeout=20000):
            page.locator(".seg button", has_text="Liquidity at discovery").click()
        page.wait_for_timeout(900)
        check("pulse metric switch updates the headline", "Median liquidity at discovery" in page.locator(".hero-chart-head h2").last.inner_text())
        with page.expect_response(lambda r: "tf=24h" in r.url and "/api/pulse" in r.url, timeout=20000):
            page.locator(".pulse-wrap").locator("xpath=..").locator(".seg button", has_text=re.compile("^24H$")).click()
        page.wait_for_timeout(1000)
        pulse = json.loads(page.request.get(base + "/api/pulse?metric=discovery_liquidity&tf=24h").text())
        gaps = [x for x in pulse["series"] if x["v"] is None and not x["partial"]]
        check("missing intervals stay null (never zero)", all(x["v"] is None for x in gaps), f"{len(gaps)} unobserved intervals of {len(pulse['series'])}")
        if pulse["offline"]:
            check("offline periods are labelled on the chart", "no observations" in page.locator(".pulse-wrap").locator("xpath=..").inner_text().lower())
        if shots:
            page.locator(".pulse-wrap").scroll_into_view_if_needed()
            page.screenshot(path=f"{shots}/live_02_pulse.png")

        # ------------------------------------------------------------ responsive
        for w in (900, 390):
            page.set_viewport_size({"width": w, "height": 900})
            page.goto(base + "/")
            page.locator(".statband").wait_for(timeout=20000)
            t = wait_ticker(page)
            sw = page.evaluate("document.documentElement.scrollWidth")
            tkb = page.locator(".topbar .sol-ticker").bounding_box()
            check(f"top bar SOL price fits at {w}px", sw <= w + 1 and tkb is not None and tkb["x"] + tkb["width"] <= w, f"{t} · page {sw}px")
            if shots and w == 390:
                page.screenshot(path=f"{shots}/live_03_mobile.png")

        real = [e for e in errors if "503" not in e and "Failed to load resource" not in e]
        check("no browser console errors", not real, "; ".join(real[:3]))
        b.close()
    passed = sum(ok for _, ok, _ in RESULTS)
    print(f"\n{passed}/{len(RESULTS)} checks passed\n({time.time() - t0:.0f}s)")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--shots")
    a = ap.parse_args()
    sys.exit(run(a.base, a.shots))
