"""คัดหุ้นตาม 3 หลักของ Todd Combs (บทนำ Security Analysis ฉบับที่ 7)

  1) ธุรกิจที่ดี   - ทำกำไรต่อทุนสูงสม่ำเสมอ (ROE/ROIC, DuPont), ใช้เงินลงทุนต่ำ, กำไรเป็นเงินสดจริง
                     (owner earnings ไม่ใช่ EBITDA), หนี้ไม่ได้โตเร็วกว่ากำไร, ดูย้อน 10 ปี
  2) ผู้บริหารที่ดี - จัดสรรทุนดี: ไม่ออกหุ้นเพิ่มจนเจือจาง, ซื้อหุ้นคืน/ลงทุนแล้วได้ผลตอบแทนส่วนเพิ่มคุ้ม,
                     ค่าตอบแทนเป็นหุ้น (SBC) ไม่เกินพอดี
  3) ราคาที่ถูกต้อง - ผลตอบแทนจาก owner earnings เทียบราคา (P/E 15 = 6.7%) + DCF แบบง่ายหา margin of safety

"เหมือนสมการคูณ: ถ้าช่องไหนเป็นศูนย์ ผลลัพธ์ก็เป็นศูนย์" -> ต้องผ่านครบทั้ง 3 ข้อ (ตั้งเกณฑ์ขั้นต่ำต่อข้อ)

ข้อมูล: งบ 10-K จาก SEC EDGAR (data.sec.gov companyfacts, ฟรี, ย้อนได้ ~15 ปี)
ใช้ข้อมูลตาม "วันที่ยื่นงบ" ได้ (as_of) จึงย้อนทดสอบแบบไม่เห็นอนาคตได้

สิ่งที่โปรแกรมวัดไม่ได้ (ต้องทำเอง - scuttlebutt): คูเมืองจริงแข็งแค่ไหน, นิสัย/การใช้เวลาของ CEO,
วัฒนธรรมองค์กร, ความเปราะบาง/anti-fragile, บัญชีเชิงรุก - ตัวเลขที่นี่เป็นแค่ "ด่านแรก"
"""
from __future__ import annotations

import json
import math
import os
import time
from datetime import date, datetime
from pathlib import Path

import requests

SEC_UA_DEFAULT = "wbot-screener contact@example.com"   # SEC ขอให้ใส่ชื่อ+อีเมลติดต่อ ตั้งใน .env: SEC_USER_AGENT

DEFAULT_RULES = {
    "years": 10,                    # ดูย้อนหลังกี่ปี (Combs: 10 ปี)
    "min_years": 5,                 # ข้อมูลน้อยกว่านี้ -> ไม่ประเมิน
    # --- 1) ธุรกิจ ---
    "min_roic_median": 0.12,        # ROIC มัธยฐาน 10 ปี
    "min_roe_median": 0.12,         # ROE มัธยฐาน (ข้ามปีที่ส่วนผู้ถือหุ้นติดลบ)
    "max_equity_multiplier": 5.0,   # DuPont: ถ้า ROE มาจากหนี้ (สินทรัพย์/ทุน สูงมาก) ถือว่าไม่ดีจริง
    "max_opm_cv": 0.5,              # ความผันผวนอัตรากำไร (std/mean) ยิ่งต่ำยิ่งเสถียร
    "min_fcf_conversion": 0.7,      # FCF รวม / กำไรสุทธิรวม (กำไรเป็นเงินสดจริงไหม)
    "max_capex_to_cfo": 0.6,        # ใช้เงินลงทุนหนักแค่ไหน (เบา = ดี)
    "max_debt_growth_vs_profit": 0.7,   # หนี้ที่เพิ่ม / กำไรสะสม 10 ปี
    "max_net_debt_to_fcf": 4.0,
    "min_profitable_years": 0.8,    # สัดส่วนปีที่มีกำไร
    # --- 2) ผู้บริหาร ---
    "max_share_cagr": 0.02,         # จำนวนหุ้นโตไม่เกิน 2%/ปี (ไม่เจือจาง)
    "max_sbc_to_revenue": 0.12,
    "min_incremental_roic": 0.08,   # กำไรที่เพิ่ม / ทุนที่ลงเพิ่ม
    # --- 3) ราคา ---
    "discount_rate": 0.10,
    "terminal_growth": 0.03,
    "max_growth": 0.15,             # เพดานการเติบโตที่ใส่ใน DCF
    "growth_haircut": 0.7,          # ตัดการเติบโตในอดีตลงเผื่อผิดพลาด
    "min_margin_of_safety": -0.30,  # ยอมจ่ายแพงกว่ามูลค่าประเมินได้ไม่เกิน 30% (หุ้นคุณภาพแทบไม่เคยต่ำกว่ามูลค่า)
    "min_owner_yield": 0.025,       # FCF/มาร์เก็ตแคป ขั้นต่ำ
    # --- คะแนน ---
    "min_business_score": 70,       # คะแนนแต่ละข้อ 0-100 (ข้อไหนศูนย์ = ไม่ผ่าน เหมือนสมการคูณ)
    "min_management_score": 50,
    "min_price_score": 50,
    "price_mode": "warn",           # warn = ราคาแพงแค่เตือน (ค่าเริ่มต้น เพราะ backtest แย่ลงมาก), block = ห้ามเข้า
}

# แนวคิด XBRL ที่ใช้ (เรียงตามลำดับความสำคัญ ใช้ตัวแรกที่มีค่าในปีนั้น)
CONCEPTS = {
    "revenue": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueGoodsNet",
                "RevenuesNetOfInterestExpense"],
    "op_income": ["OperatingIncomeLoss"],
    "pretax": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
               "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
    "net_income": ["NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"],
    "cfo": ["NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets",
              "PaymentsForCapitalImprovements"],
    "sbc": ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"],
    "buyback": ["PaymentsForRepurchaseOfCommonStock"],
    "shares": ["WeightedAverageNumberOfDilutedSharesOutstanding",
               "WeightedAverageNumberOfShareOutstandingBasicAndDiluted"],
    # ค่า ณ วันสิ้นปี
    "equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "assets": ["Assets"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsAndShortTermInvestments", "Cash"],
    "debt_lt": ["LongTermDebtNoncurrent", "LongTermDebt"],
    "debt_cur": ["LongTermDebtCurrent", "DebtCurrent", "ShortTermBorrowings", "CommercialPaper"],
    "debt_total": ["DebtLongtermAndShorttermCombinedAmount"],
}
INSTANT = {"equity", "assets", "cash", "debt_lt", "debt_cur", "debt_total"}


# ----------------------------------------------------------------------------- ดึงข้อมูล
def _ua():
    return os.environ.get("SEC_USER_AGENT") or SEC_UA_DEFAULT


def _get_json(url, cache: Path, max_age_days: float):
    if cache.exists() and time.time() - cache.stat().st_mtime < max_age_days * 86400:
        return json.loads(cache.read_text())
    last = None
    for attempt in range(3):
        try:
            r = requests.get(url, headers={"User-Agent": _ua(), "Accept-Encoding": "gzip, deflate"}, timeout=30)
            if r.status_code == 429 or r.status_code >= 500:
                last = f"HTTP {r.status_code}"
                time.sleep(2 * (attempt + 1))
                continue
            r.raise_for_status()
            js = r.json()
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(js))
            time.sleep(0.15)                        # SEC จำกัด 10 ครั้ง/วินาที
            return js
        except requests.RequestException as e:
            last = e
            time.sleep(2 * (attempt + 1))
    if cache.exists():                              # เน็ตมีปัญหา ใช้แคชเก่าไปก่อน
        return json.loads(cache.read_text())
    raise RuntimeError(f"ดึง {url} ไม่สำเร็จ: {last}")


def cik_of(symbol: str, cache_dir="data_cache/sec") -> int:
    js = _get_json("https://www.sec.gov/files/company_tickers.json", Path(cache_dir) / "tickers.json", 30)
    want = {symbol.upper(), symbol.upper().replace("-", "."), symbol.upper().replace(".", "-")}
    for row in js.values():
        if row["ticker"].upper() in want:
            return int(row["cik_str"])
    raise KeyError(f"ไม่พบ {symbol} ใน SEC (หุ้นต่างประเทศที่ยื่น 20-F/40-F เช่น TSM, ASML ยังไม่รองรับ)")


def company_facts(symbol: str, cache_dir="data_cache/sec", max_age_days=7) -> dict:
    cik = cik_of(symbol, cache_dir)
    return _get_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json",
                     Path(cache_dir) / f"{symbol.upper()}.json", max_age_days)


# ----------------------------------------------------------------------------- จัดเป็นรายปี
def _d(s):
    return datetime.strptime(s, "%Y-%m-%d").date()


def _annual_rows(facts: dict, concept: str, instant: bool, as_of: date | None):
    node = facts.get("facts", {}).get("us-gaap", {}).get(concept)
    if not node:
        return {}
    out = {}                                        # end -> (filed, val)
    for unit, rows in node.get("units", {}).items():
        if unit not in ("USD", "shares"):
            continue
        for r in rows:
            if r.get("form") not in ("10-K", "10-K/A", "10-KT"):
                continue
            filed = _d(r["filed"])
            if as_of and filed > as_of:
                continue
            end = _d(r["end"])
            if not instant:
                if "start" not in r:
                    continue
                days = (end - _d(r["start"])).days
                if not 340 <= days <= 380:
                    continue
            prev = out.get(end)
            if prev is None or filed > prev[0]:     # ใช้ตัวเลขฉบับล่าสุด (ที่ปรับปรุงแล้ว) ที่ยื่นก่อน as_of
                out[end] = (filed, float(r["val"]))
    return out


def annual_table(facts: dict, as_of: date | None = None, years: int = 10) -> list[dict]:
    """คืนรายการปีงบ (เก่า -> ใหม่) แต่ละปีเป็น dict ของตัวเลขหลัก"""
    series = {}
    for key, names in CONCEPTS.items():
        merged = {}
        for n in reversed(names):                   # ตัวแรกในลิสต์มีสิทธิ์สูงสุด -> ใส่ทีหลังทับ
            for end, (_, v) in _annual_rows(facts, n, key in INSTANT, as_of).items():
                merged[end] = v
        series[key] = merged
    ends = sorted(set(series["net_income"]) | set(series["revenue"]))
    # ปีงบที่ซ้อนกัน (เช่น ปีที่เปลี่ยนรอบบัญชี) - เว้นระยะอย่างน้อย ~300 วัน
    fy = []
    for e in ends:
        if not fy or (e - fy[-1]).days > 300:
            fy.append(e)
        else:
            fy[-1] = e
    fy = fy[-years:]

    def near(m, e, tol=20):
        if e in m:
            return m[e]
        best = min(m, key=lambda k: abs((k - e).days), default=None)
        return m[best] if best is not None and abs((best - e).days) <= tol else None

    rows = []
    for e in fy:
        rows.append({"end": e, **{k: near(series[k], e) for k in CONCEPTS}})
    _fix_splits(rows)
    return rows


def _fix_splits(rows):
    """งบเก่าไม่ได้ปรับจำนวนหุ้นตาม split -> ปรับย้อนหลังเมื่อเจอการกระโดดเป็นตัวคูณกลมๆ"""
    ratios = (2, 3, 4, 5, 7, 8, 10, 15, 20, 1 / 2, 1 / 3, 1 / 4, 1 / 5, 1 / 10)
    for i in range(len(rows) - 1, 0, -1):
        a, b = rows[i - 1].get("shares"), rows[i].get("shares")
        if not a or not b:
            continue
        x = b / a
        for r in ratios:
            if abs(x / r - 1) < 0.08 and (r >= 2 or r <= 0.5):
                for j in range(i):
                    if rows[j].get("shares"):
                        rows[j]["shares"] *= r
                break


# ----------------------------------------------------------------------------- คำนวณ
def _median(xs):
    xs = sorted(x for x in xs if x is not None and math.isfinite(x))
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def _cagr(a, b, n):
    if a is None or b is None or a <= 0 or b <= 0 or n <= 0:
        return None
    return (b / a) ** (1 / n) - 1


def _debt(r):
    if r.get("debt_total") is not None:
        return r["debt_total"]
    if r.get("debt_lt") is None and r.get("debt_cur") is None:
        return None
    return (r.get("debt_lt") or 0) + (r.get("debt_cur") or 0)


def dcf_value(owner_earnings: float, growth: float, r: float, g_term: float, years: int = 10) -> float:
    """มูลค่าปัจจุบันของ owner earnings: โต growth 10 ปี แล้วโต g_term ตลอดไป คิดลดที่ r"""
    v, cf = 0.0, owner_earnings
    for t in range(1, years + 1):
        cf *= 1 + growth
        v += cf / (1 + r) ** t
    v += cf * (1 + g_term) / (r - g_term) / (1 + r) ** years
    return v


def metrics(rows: list[dict], market_cap: float | None = None, rules: dict | None = None) -> dict:
    R = {**DEFAULT_RULES, **(rules or {})}
    m: dict = {"years": len(rows), "first_fy": str(rows[0]["end"]) if rows else None,
               "last_fy": str(rows[-1]["end"]) if rows else None}
    if not rows:
        return m
    ni = [r.get("net_income") for r in rows]
    rev = [r.get("revenue") for r in rows]
    tax = 0.21
    roe, roic, opm, em, nm, at = [], [], [], [], [], []
    for i, r in enumerate(rows):
        eq, assets = r.get("equity"), r.get("assets")
        # ใช้ทุนต้นปี+ปลายปีเฉลี่ยถ้ามี
        peq = rows[i - 1].get("equity") if i else None
        aeq = (eq + peq) / 2 if eq is not None and peq is not None else eq
        if r.get("net_income") is not None and aeq and aeq > 0:
            roe.append(r["net_income"] / aeq)
        op = r.get("op_income") if r.get("op_income") is not None else r.get("pretax")
        debt = _debt(r) or 0
        ic = (eq or 0) + debt - (r.get("cash") or 0)
        if op is not None and eq is not None and ic > 0:
            roic.append(op * (1 - tax) / ic)
        if op is not None and r.get("revenue"):
            opm.append(op / r["revenue"])
        if r.get("net_income") is not None and r.get("revenue"):
            nm.append(r["net_income"] / r["revenue"])
        if r.get("revenue") and assets:
            at.append(r["revenue"] / assets)
        if assets and eq and eq > 0:
            em.append(assets / eq)
    m["roe_median"] = _median(roe)
    m["roic_median"] = _median(roic)
    m["roic_last3"] = _median(roic[-3:]) if roic else None
    # DuPont (ROE = อัตรากำไรสุทธิ x การหมุนของสินทรัพย์ x ตัวคูณทุน)
    m["dupont_margin"] = _median(nm)
    m["dupont_turnover"] = _median(at)
    m["equity_multiplier"] = em[-1] if em else None
    m["opm_median"] = _median(opm)
    if len(opm) >= 3:
        mean = sum(opm) / len(opm)
        sd = (sum((x - mean) ** 2 for x in opm) / (len(opm) - 1)) ** 0.5
        m["opm_cv"] = sd / abs(mean) if mean else None
    else:
        m["opm_cv"] = None
    n = len(rows) - 1
    m["revenue_cagr"] = _cagr(rev[0], rev[-1], n)
    m["revenue_up_years"] = (sum(1 for a, b in zip(rev, rev[1:]) if a and b and b > a) / n) if n else None
    m["profitable_years"] = sum(1 for x in ni if x is not None and x > 0) / len(rows)
    # owner earnings ~ CFO - capex (ไม่ใช้ EBITDA ตามที่ Combs เตือน)
    fcf = [(r["cfo"] - (r.get("capex") or 0)) if r.get("cfo") is not None else None for r in rows]
    sum_fcf = sum(x for x in fcf if x is not None)
    sum_ni = sum(x for x, f in zip(ni, fcf) if x is not None and f is not None)
    m["fcf_conversion"] = sum_fcf / sum_ni if sum_ni > 0 else None
    cfo_sum = sum(r["cfo"] for r in rows if r.get("cfo"))
    cap_sum = sum(r["capex"] for r in rows if r.get("capex") and r.get("cfo"))
    m["capex_to_cfo"] = cap_sum / cfo_sum if cfo_sum > 0 else None
    # หนี้ที่เพิ่มขึ้นเทียบกับกำไรสะสม (Combs: กำไรสะสม 10 ปี vs หนี้ที่เพิ่ม)
    d0, d1 = _debt(rows[0]), _debt(rows[-1])
    tot_ni = sum(x for x in ni[1:] if x is not None)
    m["debt_growth_vs_profit"] = ((d1 - d0) / tot_ni) if d0 is not None and d1 is not None and tot_ni > 0 else None
    fcf3 = [x for x in fcf[-3:] if x is not None]
    owner = sum(fcf3) / len(fcf3) if fcf3 else None
    m["owner_earnings"] = owner
    net_debt = (d1 or 0) - (rows[-1].get("cash") or 0)
    m["net_debt_to_fcf"] = (net_debt / owner) if owner and owner > 0 else (None if owner is None else float("inf"))
    # ผู้บริหาร: จำนวนหุ้น, SBC, ผลตอบแทนส่วนเพิ่ม
    sh = [r.get("shares") for r in rows]
    shi = [i for i, x in enumerate(sh) if x]
    m["share_cagr"] = _cagr(sh[shi[0]], sh[shi[-1]], shi[-1] - shi[0]) if len(shi) >= 2 else None
    sbc = [(r["sbc"] / r["revenue"]) for r in rows[-3:] if r.get("sbc") and r.get("revenue")]
    m["sbc_to_revenue"] = sum(sbc) / len(sbc) if sbc else 0.0
    m["buyback_total"] = sum(r.get("buyback") or 0 for r in rows)

    def ic_of(r):
        return (r.get("equity") or 0) + (_debt(r) or 0) - (r.get("cash") or 0)

    def nopat(r):
        op = r.get("op_income") if r.get("op_income") is not None else r.get("pretax")
        return None if op is None else op * (1 - tax)
    a, b = rows[0], rows[-1]
    if nopat(a) is not None and nopat(b) is not None and a.get("equity") is not None and b.get("equity") is not None:
        dic = ic_of(b) - ic_of(a)
        dn = nopat(b) - nopat(a)
        # ทุนแทบไม่เพิ่มแต่กำไรโต = ยอดเยี่ยม (ใช้ทุนน้อย)
        m["incremental_roic"] = (dn / dic) if dic > 0 else (1.0 if dn > 0 else -1.0)
    else:
        m["incremental_roic"] = None
    # ราคา
    g_hist = None
    fcf_i = [i for i, x in enumerate(fcf) if x is not None and x > 0]
    if len(fcf_i) >= 2:
        # ใช้ค่าเฉลี่ย 3 ปีหัวท้ายลดผลของปีพิเศษ
        h = [x for x in fcf[:3] if x is not None]
        t = [x for x in fcf[-3:] if x is not None]
        g_hist = _cagr(sum(h) / len(h), sum(t) / len(t), max(1, len(rows) - 3))
    g_rev = m["revenue_cagr"]
    cands = [x for x in (g_hist, g_rev) if x is not None]
    g = max(0.0, min(min(cands) if cands else 0.0, R["max_growth"])) * R["growth_haircut"]
    m["dcf_growth"] = g
    if owner and owner > 0:
        val = dcf_value(owner, g, R["discount_rate"], R["terminal_growth"]) - net_debt   # มูลค่าส่วนผู้ถือหุ้น = มูลค่ากิจการ - หนี้สุทธิ
        m["intrinsic_value"] = val
    else:
        m["intrinsic_value"] = None
    m["market_cap"] = market_cap
    if market_cap and owner:
        m["owner_yield"] = owner / market_cap
        m["pe_owner"] = market_cap / owner if owner > 0 else None
    else:
        m["owner_yield"] = m["pe_owner"] = None
    if market_cap and m["intrinsic_value"]:
        m["margin_of_safety"] = 1 - market_cap / m["intrinsic_value"]
    else:
        m["margin_of_safety"] = None
    return m


# ----------------------------------------------------------------------------- ให้คะแนน 3 ข้อ
def _score(checks):
    """checks = [(ผ่าน?/None, น้ำหนัก, ข้อความ)] -> (คะแนน 0-100, ข้อที่ไม่ผ่าน)"""
    tot = sum(w for ok, w, _ in checks if ok is not None)
    got = sum(w for ok, w, _ in checks if ok)
    return (round(100 * got / tot) if tot else None), [msg for ok, _, msg in checks if ok is False]


def evaluate(m: dict, rules: dict | None = None) -> dict:
    R = {**DEFAULT_RULES, **(rules or {})}

    def le(x, lim):
        return None if x is None else x <= lim

    def ge(x, lim):
        return None if x is None else x >= lim
    f = lambda x, p=True: "-" if x is None else (f"{x:.0%}" if p else f"{x:.1f}")  # noqa: E731
    biz = [
        (ge(m.get("roic_median"), R["min_roic_median"]), 3, f"ROIC มัธยฐาน {f(m.get('roic_median'))}"),
        (ge(m.get("roe_median"), R["min_roe_median"]), 2, f"ROE มัธยฐาน {f(m.get('roe_median'))}"),
        (le(m.get("equity_multiplier"), R["max_equity_multiplier"]), 1,
         f"ROE มาจากหนี้ (สินทรัพย์/ทุน {f(m.get('equity_multiplier'), False)} เท่า)"),
        (le(m.get("opm_cv"), R["max_opm_cv"]), 1, f"อัตรากำไรผันผวน (CV {f(m.get('opm_cv'), False)})"),
        (ge(m.get("fcf_conversion"), R["min_fcf_conversion"]), 2, f"กำไรเป็นเงินสดแค่ {f(m.get('fcf_conversion'))}"),
        (le(m.get("capex_to_cfo"), R["max_capex_to_cfo"]), 1, f"ใช้เงินลงทุนหนัก (capex {f(m.get('capex_to_cfo'))} ของ CFO)"),
        (le(m.get("debt_growth_vs_profit"), R["max_debt_growth_vs_profit"]), 1,
         f"หนี้เพิ่ม {f(m.get('debt_growth_vs_profit'))} ของกำไรสะสม"),
        (le(m.get("net_debt_to_fcf"), R["max_net_debt_to_fcf"]), 1,
         f"หนี้สุทธิ/FCF {f(m.get('net_debt_to_fcf'), False)} เท่า"),
        (ge(m.get("profitable_years"), R["min_profitable_years"]), 2, f"มีกำไรแค่ {f(m.get('profitable_years'))} ของปี"),
        (ge(m.get("revenue_cagr"), 0.0), 1, f"รายได้หด (CAGR {f(m.get('revenue_cagr'))})"),
    ]
    mgmt = [
        (le(m.get("share_cagr"), R["max_share_cagr"]), 2, f"ออกหุ้นเพิ่ม {f(m.get('share_cagr'))}/ปี"),
        (le(m.get("sbc_to_revenue"), R["max_sbc_to_revenue"]), 1, f"SBC {f(m.get('sbc_to_revenue'))} ของรายได้"),
        (ge(m.get("incremental_roic"), R["min_incremental_roic"]), 2,
         f"ลงทุนเพิ่มได้ผลตอบแทนแค่ {f(m.get('incremental_roic'))}"),
        (None if m.get("roic_last3") is None or m.get("roic_median") is None
         else m["roic_last3"] >= 0.7 * m["roic_median"], 1, "ROIC 3 ปีหลังแย่ลงมาก"),
    ]
    price = [
        (ge(m.get("margin_of_safety"), R["min_margin_of_safety"]), 2,
         f"แพงกว่ามูลค่าประเมิน (MoS {f(m.get('margin_of_safety'))})"),
        (ge(m.get("owner_yield"), R["min_owner_yield"]), 1, f"owner earnings yield {f(m.get('owner_yield'))}"),
    ]
    sb, wb = _score(biz)
    sm, wm = _score(mgmt)
    sp, wp = _score(price)
    enough = m.get("years", 0) >= R["min_years"]
    ok_b = enough and sb is not None and sb >= R["min_business_score"]
    ok_m = enough and (sm is None or sm >= R["min_management_score"])
    ok_p = sp is None or sp >= R["min_price_score"]
    if R.get("price_mode") == "warn":
        ok = ok_b and ok_m
    else:
        ok = ok_b and ok_m and ok_p
    why = ([] if enough else [f"ข้อมูลแค่ {m.get('years', 0)} ปี"]) + wb + wm + wp
    # คะแนนรวมแบบ "คูณกัน" ตาม Combs (ข้อไหนศูนย์ รวมเป็นศูนย์)
    parts = [x for x in (sb, sm, sp) if x is not None]
    total = round(100 * math.prod(x / 100 for x in parts) ** (1 / len(parts))) if parts else None
    return {"pass": ok, "business": sb, "management": sm, "price": sp, "total": total,
            "business_ok": ok_b, "management_ok": ok_m, "price_ok": ok_p, "why": why}


def analyze(symbol: str, market_cap: float | None = None, price: float | None = None, as_of: date | None = None,
            rules: dict | None = None, cache_dir="data_cache/sec") -> dict:
    """market_cap ถ้าไม่ให้ จะใช้ price x จำนวนหุ้น diluted ล่าสุด"""
    R = {**DEFAULT_RULES, **(rules or {})}
    facts = company_facts(symbol, cache_dir)
    rows = annual_table(facts, as_of, R["years"])
    if not rows:
        raise RuntimeError("ไม่มีงบ 10-K (หุ้นต่างประเทศยื่น 20-F หรือเพิ่งเปลี่ยนเลขทะเบียน SEC)")
    if market_cap is None and price and rows and rows[-1].get("shares"):
        market_cap = price * rows[-1]["shares"]
    m = metrics(rows, market_cap, R)
    ev = evaluate(m, R)
    return {"symbol": symbol, "name": facts.get("entityName"), "metrics": m, **ev}


def check_cached(symbol: str, rules: dict | None, market_cap=None, price=None,
                 cache_file="data_cache/quality.json", max_age_days=7):
    """สำหรับบอท: แคชผลวิเคราะห์ไว้ 7 วัน แต่คำนวณส่วนราคาใหม่ทุกครั้งตามราคาวันนี้"""
    p = Path(cache_file)
    cache = json.loads(p.read_text()) if p.exists() else {}
    hit = cache.get(symbol)
    R = {**DEFAULT_RULES, **(rules or {})}
    if not hit or time.time() - hit.get("ts", 0) > max_age_days * 86400:
        facts = company_facts(symbol)
        rows = annual_table(facts, None, R["years"])
        if not rows:
            raise RuntimeError("ไม่มีงบ 10-K (หุ้นต่างประเทศยื่น 20-F หรือเพิ่งเปลี่ยนเลขทะเบียน SEC)")
        hit = {"ts": time.time(), "rows": [{**r, "end": str(r["end"])} for r in rows]}
        cache[symbol] = hit
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(cache, indent=1))
    rows = [{**r, "end": _d(r["end"])} for r in hit["rows"]]
    if market_cap is None and price and rows and rows[-1].get("shares"):
        market_cap = price * rows[-1]["shares"]
    m = metrics(rows, market_cap, R)
    ev = evaluate(m, R)
    return ev["pass"], ev["why"], {"metrics": m, **ev}
