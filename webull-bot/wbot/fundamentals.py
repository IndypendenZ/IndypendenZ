"""คัดหุ้น "พื้นฐานดี มีอนาคต" จากงบล่าสุด (Yahoo Finance quoteSummary)

หมายเหตุ: ข้อมูลงบเป็น "ค่าปัจจุบัน" เท่านั้น ใช้กรองตอนเทรดจริงได้ แต่ย้อนใช้ใน backtest ไม่ได้
(backtest จึงใช้รายชื่อหุ้นใน watchlist ที่คุณคัดเอง)
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .data import _yahoo_session

DEFAULT_RULES = {
    "min_market_cap_b": 10,         # มาร์เก็ตแคป >= 10,000 ล้านดอลลาร์
    "min_revenue_growth": 0.05,     # รายได้โต >= 5% (yoy)
    "min_gross_margin": 0.30,       # อัตรากำไรขั้นต้น >= 30%
    "min_operating_margin": 0.10,   # อัตรากำไรจากการดำเนินงาน >= 10%
    "min_roe": 0.12,                # ROE >= 12%
    "max_debt_to_equity": 200,      # D/E (หน่วย %) <= 200
    "require_positive_fcf": True,   # กระแสเงินสดอิสระเป็นบวก
}


def _raw(x):
    if isinstance(x, dict):
        return x.get("raw")
    return x


def fetch(symbol: str) -> dict:
    s, crumb = _yahoo_session()
    params = {"modules": "financialData,defaultKeyStatistics,summaryDetail,price"}
    if crumb:
        params["crumb"] = crumb
    for attempt in range(3):
        r = s.get(f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{symbol}", params=params, timeout=20)
        if r.status_code in (401, 429) or r.status_code >= 500:
            s, crumb = _yahoo_session(force=True)
            if crumb:
                params["crumb"] = crumb
            time.sleep(2 * (attempt + 1))
            continue
        r.raise_for_status()
        res = r.json()["quoteSummary"]["result"][0]
        fd, ks, sd, pr = (res.get(k, {}) for k in ("financialData", "defaultKeyStatistics", "summaryDetail", "price"))
        return {
            "symbol": symbol,
            "name": pr.get("shortName"),
            "market_cap_b": (_raw(pr.get("marketCap")) or _raw(sd.get("marketCap")) or 0) / 1e9,
            "revenue_growth": _raw(fd.get("revenueGrowth")),
            "gross_margin": _raw(fd.get("grossMargins")),
            "operating_margin": _raw(fd.get("operatingMargins")),
            "roe": _raw(fd.get("returnOnEquity")),
            "debt_to_equity": _raw(fd.get("debtToEquity")),
            "fcf": _raw(fd.get("freeCashflow")),
            "forward_pe": _raw(ks.get("forwardPE")) or _raw(sd.get("forwardPE")),
        }
    raise RuntimeError(f"ดึงงบ {symbol} ไม่สำเร็จ")


def evaluate(f: dict, rules: dict | None = None) -> tuple[bool, list[str]]:
    r = {**DEFAULT_RULES, **(rules or {})}
    fails = []

    def chk(cond, msg):
        if cond is False:
            fails.append(msg)
    v = f.get
    chk(v("market_cap_b", 0) >= r["min_market_cap_b"], f"มาร์เก็ตแคป {v('market_cap_b', 0):.0f}B < {r['min_market_cap_b']}B")
    if v("revenue_growth") is not None:
        chk(v("revenue_growth") >= r["min_revenue_growth"], f"รายได้โต {v('revenue_growth'):.1%}")
    if v("gross_margin") is not None and v("gross_margin") > 0:      # ธนาคารไม่มี gross margin
        chk(v("gross_margin") >= r["min_gross_margin"], f"GM {v('gross_margin'):.1%}")
    if v("operating_margin") is not None:
        chk(v("operating_margin") >= r["min_operating_margin"], f"OPM {v('operating_margin'):.1%}")
    if v("roe") is not None:
        chk(v("roe") >= r["min_roe"], f"ROE {v('roe'):.1%}")
    if v("debt_to_equity") is not None:
        chk(v("debt_to_equity") <= r["max_debt_to_equity"], f"D/E {v('debt_to_equity'):.0f}%")
    if r["require_positive_fcf"] and v("fcf") is not None:
        chk(v("fcf") > 0, "FCF ติดลบ")
    return (not fails), fails


def check_cached(symbol: str, rules: dict | None, cache_file="data_cache/fundamentals.json", max_age_days=7):
    p = Path(cache_file)
    cache = json.loads(p.read_text()) if p.exists() else {}
    hit = cache.get(symbol)
    if not hit or time.time() - hit.get("ts", 0) > max_age_days * 86400:
        f = fetch(symbol)
        hit = {"ts": time.time(), "data": f}
        cache[symbol] = hit
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(cache, indent=1))
    ok, why = evaluate(hit["data"], rules)
    return ok, why, hit["data"]
