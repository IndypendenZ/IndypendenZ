"""บอทเทรดอัตโนมัติรายวัน (ใช้กฎเดียวกับ backtest ทุกบรรทัด)

แนะนำให้รัน 2 รอบต่อวันทำการ (เวลา New York):
  09:15 ET  ก่อนตลาดเปิด : ยก stop / ขายหุ้นที่หลุดเทรนด์ / ส่ง limit ซื้อหุ้นที่มีสัญญาณ (ได้ราคาเปิด)
  10:00 ET  หลังเปิด     : ตรวจว่าซื้อได้แล้ว -> วาง STOP LOSS (GTC) ทันที
(เวลาไทย: 20:15 และ 21:00 ช่วง daylight saving ของ US / 21:15 และ 22:00 ช่วงหน้าหนาว)
บอทออกแบบให้รันซ้ำได้ (idempotent) รันเกินก็ไม่ส่งซ้ำ
"""
from __future__ import annotations

import json
import os
from datetime import datetime, time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from . import data as D
from .strategy import Params, Prepared, generate_signals, replay_position
from .sizing import round_qty, fmt_qty, same_qty

ET = ZoneInfo("America/New_York")
STATE = Path("state.json")
LOG_DIR = Path("logs")


def log(msg: str):
    line = f"{datetime.now(ET):%Y-%m-%d %H:%M:%S} ET | {msg}"
    print(line)
    LOG_DIR.mkdir(exist_ok=True)
    with open(LOG_DIR / f"{datetime.now(ET):%Y-%m}.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def _safe(what, fn, *args):
    """ส่งคำสั่งไปโบรกเกอร์ ถ้าพังให้บันทึก log แล้วทำตัวอื่นต่อ (คืน None)"""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001
        log(f"[error] {what} ไม่สำเร็จ: {e}")
        return None


def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"positions": {}, "history": []}


def save_state(st):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=2, ensure_ascii=False))
    tmp.replace(STATE)


def broker_symbol(sym: str) -> str:
    return sym.replace("-", ".")      # BRK-B (Yahoo) -> BRK.B (Webull)


def completed_bars(df: pd.DataFrame) -> pd.DataFrame:
    """ตัดแท่งของวันนี้ทิ้งถ้าตลาดยังไม่ปิด (ใช้เฉพาะแท่งที่ปิดแล้ว เหมือน backtest)"""
    now = datetime.now(ET)
    if len(df) and df.index[-1].date() >= now.date() and now.time() < dtime(16, 5):
        return df.iloc[:-1]
    return df


def _idx_after(pr: Prepared, date_str: str) -> int | None:
    i = int(pr.dates.searchsorted(pd.Timestamp(date_str), side="right"))
    return i if i < pr.n else None


def _fundamental_gate(cfg, sym, price, log) -> bool:
    """คัดพื้นฐานก่อนเข้า: 1) หลัก Todd Combs จากงบ 10 ปี (SEC)  2) ถ้าใช้ไม่ได้ (เช่นหุ้นต่างประเทศ) ใช้งบล่าสุดจาก Yahoo"""
    qcfg = cfg.get("quality") or {}
    fcfg = cfg.get("fundamentals") or {}
    if qcfg.get("enabled"):
        try:
            from .quality import check_cached
            ok, why, r = check_cached(sym, qcfg.get("rules"), price=price)
            tag = f"Combs: ธุรกิจ {r['business']} ผบห. {r['management']} ราคา {r['price']}"
            if not ok:
                log(f"{sym}: มีสัญญาณแต่ไม่ผ่าน {tag} ({'; '.join(why)}) -> ข้าม")
                return False
            log(f"{sym}: ผ่าน {tag}" + (f" · เตือน: {'; '.join(why)}" if why else ""))
            return True
        except Exception as e:  # noqa: BLE001
            if not fcfg.get("enabled"):
                if qcfg.get("on_error", "allow") == "block":
                    log(f"{sym}: เช็กงบ SEC ไม่ได้ ({e}) -> ข้าม")
                    return False
                log(f"[warn] {sym}: เช็กงบ SEC ไม่ได้ ({e}) -> ให้ผ่าน")
                return True
            log(f"[info] {sym}: เช็กงบ SEC ไม่ได้ ({e}) -> ใช้เกณฑ์ Yahoo แทน")
    if fcfg.get("enabled"):
        try:
            from .fundamentals import check_cached as fc
            ok, why, _ = fc(sym, fcfg.get("rules"))
            if not ok:
                log(f"{sym}: มีสัญญาณแต่ไม่ผ่านพื้นฐาน ({', '.join(why)}) -> ข้าม")
                return False
        except Exception as e:  # noqa: BLE001
            if fcfg.get("on_error", "allow") == "block":
                log(f"{sym}: เช็กพื้นฐานไม่ได้ ({e}) -> ข้าม")
                return False
            log(f"[warn] {sym}: เช็กพื้นฐานไม่ได้ ({e}) -> ให้ผ่าน")
    return True


def run(cfg: dict, live: bool = False, broker=None):
    p = Params.from_dict(cfg.get("strategy"))
    pf = cfg.get("portfolio", {})
    frac = bool(pf.get("fractional", False))
    min_order = float(pf.get("min_order_usd", 5.0 if frac else 0.0))
    st = load_state()
    mode = "LIVE" if live else "DRY-RUN"
    log(f"===== เริ่มรอบ ({mode}) =====")

    watch = [s.upper() for s in cfg.get("watchlist", [])]
    syms = sorted(set(watch) | set(st["positions"]))
    data = {}
    for s in syms:
        try:
            data[s] = completed_bars(D.load(s, cfg.get("data_dir"), refresh=True))
        except Exception as e:  # noqa: BLE001
            log(f"[error] โหลดข้อมูล {s} ไม่ได้: {e}")
    prep = {s: Prepared(df, p) for s, df in data.items() if len(df) > 250}
    sigs = {s: generate_signals(pr) for s, pr in prep.items()}
    stale = True
    if prep:
        last_bar = max(pr.dates[-1] for pr in prep.values())
        age = (datetime.now(ET).date() - last_bar.date()).days
        stale = age > int(cfg.get("max_data_age_days", 4))
        log(f"แท่งล่าสุดที่ปิดแล้ว: {last_bar.date()}" + (f"  [warn] ข้อมูลเก่า {age} วัน -> ไม่เปิดไม้ใหม่" if stale else ""))

    held = None
    if broker is not None:
        try:
            held = broker.positions()
            log(f"โพซิชันใน Webull: {held or 'ไม่มี'}")
        except Exception as e:  # noqa: BLE001
            log(f"[error] อ่านโพซิชันจาก Webull ไม่ได้: {e} -> หยุดรอบนี้เพื่อความปลอดภัย")
            return

    # ---------- 1) กระทบยอดกับโบรกเกอร์ ----------
    for sym, pos in list(st["positions"].items()):
        q = (held or {}).get(broker_symbol(sym), 0) if held is not None else None
        pr = prep.get(sym)
        if pos["status"] == "pending_entry":
            if q:
                pos.update(status="open", qty=float(q))
                if pr is not None:
                    ei = _idx_after(pr, pos["signal_date"])
                    if ei is not None:
                        pos["entry_date"] = str(pr.dates[ei].date())
                        pos["entry_price"] = float(pr.o[ei])
                pos.setdefault("entry_date", None)
                pos["entry_price"] = pos.get("entry_price") or pos["limit"]
                log(f"{sym}: ซื้อได้แล้ว {fmt_qty(q)} หุ้น")
            elif held is not None:
                status = broker.order_status(pos["entry_order_id"]) if broker else "UNKNOWN"
                passed = pr is not None and _idx_after(pr, pos["signal_date"]) is not None
                if any(k in status for k in ("CANCEL", "EXPIRED", "REJECT", "FAIL")) or passed:
                    log(f"{sym}: limit ซื้อไม่ได้ของ (status={status}) -> ยกเลิกสัญญาณ")
                    st["positions"].pop(sym)
        elif pos["status"] in ("open", "closing"):
            if held is not None and not q:
                log(f"{sym}: ไม่มีหุ้นในพอร์ตแล้ว (stop ทำงาน/ขายแล้ว) -> ปิดสถานะ")
                st["history"].append({**pos, "symbol": sym, "closed_at": str(datetime.now(ET).date())})
                st["positions"].pop(sym)
            elif q and not same_qty(q, pos.get("qty")) and not (pos.get("partial_done") and q > pos["qty"]):
                pos["qty"] = float(q)               # (ถ้าเพิ่งสั่งขายบางส่วนแต่ยังไม่ได้ของ ไม่เพิ่มจำนวนกลับ)
            if q and pos["status"] == "closing":
                ost = broker.order_status(pos["sell_order_id"]) if broker and pos.get("sell_order_id") else "UNKNOWN"
                if any(k in ost for k in ("CANCEL", "EXPIRED", "REJECT", "FAIL")):
                    log(f"{sym}: คำสั่งขายไม่สำเร็จ ({ost}) -> ประเมินใหม่")
                    pos["status"] = "open"        # ถ้ายังหลุดเทรนด์จะส่งขายอีกครั้ง
                    if pos.get("stop_cancelled"):
                        pos["stop_order_id"] = None
                else:
                    log(f"{sym}: รอคำสั่งขายทำงาน (status={ost})")

    # ---------- 2) ดูแลโพซิชันที่ถืออยู่: ยก stop / ขายเมื่อหลุดเทรนด์ ----------
    for sym, pos in st["positions"].items():
        if pos["status"] != "open":
            continue
        pr = prep.get(sym)
        new_stop = pos["stop"]
        exit_now, why = False, ""
        tm = None
        if pos.get("partial_done") and pos.get("entry_price"):
            new_stop = max(new_stop, pos["entry_price"])      # ขายบางส่วนแล้ว -> ส่วนที่เหลือ stop ไม่ต่ำกว่าทุน
        if pr is not None and not pos.get("entry_date"):
            ei = _idx_after(pr, pos["signal_date"])      # แท่งวันที่ซื้อเพิ่งปิด -> บันทึกวันเข้า/ราคาเปิด
            if ei is not None:
                pos["entry_date"] = str(pr.dates[ei].date())
                pos["entry_price"] = float(pr.o[ei])
        if pr is not None and pos.get("entry_date"):
            ei = int(pr.dates.searchsorted(pd.Timestamp(pos["entry_date"])))
            if ei < pr.n:
                tm, hit = replay_position(pr, ei, pos["entry_price"], pos["stop0"])
                new_stop = max(new_stop, tm.stop)
                if hit is not None:
                    exit_now, why = True, f"ราคาหลุด stop ไปแล้วเมื่อ {pr.dates[hit].date()}"
                elif tm.exit_next_open:
                    exit_now, why = True, tm.reason
        if pr is not None and pr.c[-1] <= new_stop:
            exit_now, why = True, f"ราคาปิด {pr.c[-1]:.2f} <= stop {new_stop:.2f}"
        if exit_now:
            log(f"{sym}: ขาย ({why})")
            if broker:
                if pos.get("stop_order_id"):
                    if _safe(f"ยกเลิก stop {sym}", lambda: broker.cancel(pos["stop_order_id"]) or True):
                        pos["stop_cancelled"] = True
                pos["sell_order_id"] = _safe(f"ขาย {sym}", broker.sell_market, broker_symbol(sym), pos["qty"])
                if pos["sell_order_id"] is None:
                    continue                      # ส่งขายไม่ได้ -> รอบหน้าลองใหม่
            pos["status"] = "closing"
            continue
        # ---- ขายบางส่วนเมื่อกำไรถึง take_partial_r (ถ้าเปิดใช้) ----
        if (p.take_partial_r > 0 and tm is not None and not pos.get("partial_done")
                and (tm.partial_next_open or tm.partial_done)):
            sell = round_qty(pos["qty"] * p.partial_fraction, frac)
            if 0 < sell < pos["qty"]:
                remain = round(pos["qty"] - sell, 4)
                new_stop = max(new_stop, pos["entry_price"])
                log(f"{sym}: กำไรถึง {p.take_partial_r}R -> ขาย {sell} หุ้น, เหลือ {remain} หุ้น stop ที่ทุน {new_stop:.2f}")
                if broker:
                    if pos.get("stop_order_id"):          # ลดจำนวนหุ้นใน stop ก่อน กันหุ้นถูกจองซ้ำ
                        if _safe(f"ปรับ stop {sym}", lambda: broker.replace_stop(pos["stop_order_id"], remain, new_stop) or True) is None:
                            continue
                    if _safe(f"ขายบางส่วน {sym}", broker.sell_market, broker_symbol(sym), sell) is None:
                        continue
                pos.update(partial_done=True, qty=remain, stop=round(float(new_stop), 2))
                continue
            pos["partial_done"] = True                # ถือน้อยเกินกว่าจะแบ่งขาย
        if broker and pos.get("stop_order_id"):
            ost = broker.order_status(pos["stop_order_id"])
            if any(k in ost for k in ("CANCEL", "EXPIRED", "REJECT", "FAIL")):
                log(f"{sym}: stop เดิมไม่ทำงานแล้ว ({ost}) -> วางใหม่")   # เช่น stop แบบ DAY หมดอายุ
                pos["stop_order_id"] = None
        if broker:
            if not pos.get("stop_order_id"):
                pos["stop_order_id"] = _safe(f"วาง stop {sym}", broker.place_stop, broker_symbol(sym), pos["qty"], new_stop)
                if pos["stop_order_id"]:
                    log(f"{sym}: วาง STOP {new_stop:.2f}")
            elif new_stop > pos["stop"] + 0.005:
                if _safe(f"ยก stop {sym}", lambda: broker.replace_stop(pos["stop_order_id"], pos["qty"], new_stop) or True) is None:
                    continue                      # ยกไม่สำเร็จ -> ไม่บันทึก stop ใหม่ รอบหน้าลองใหม่
                log(f"{sym}: ยก STOP {pos['stop']:.2f} -> {new_stop:.2f}")
        else:
            log(f"{sym}: stop ปัจจุบัน {new_stop:.2f}")
        pos["stop"] = round(float(new_stop), 2)

    # ---------- 3) หาจุดเข้าใหม่ ----------
    slots = int(pf.get("max_positions", 10)) - len(st["positions"])
    if stale:
        slots = 0
    now = datetime.now(ET)
    if cfg.get("entry_time_guard", True) and dtime(9, 30) <= now.time() < dtime(16, 5) and now.weekday() < 5:
        log("ตลาดเปิดอยู่ -> ไม่ส่งซื้อใหม่ (ส่งได้เฉพาะก่อนเปิดเพื่อให้ได้ราคาเปิดเหมือน backtest)")
        slots = 0
    done = set(st.setdefault("signals_done", []))
    cands = []
    for sym in watch:
        pr = prep.get(sym)
        if pr is None or sym in st["positions"]:
            continue
        sig, stop0, info = sigs[sym]
        t = pr.n - 1
        if sig[t] and f"{sym}:{pr.dates[t].date()}" not in done:
            mom = pr.c[t] / pr.c[max(0, t - 126)] - 1
            cands.append((mom, sym, t, float(stop0[t]), info.get(t, {})))
    cands.sort(reverse=True)
    if not cands:
        log("ไม่มีสัญญาณเข้าใหม่วันนี้")
    capital = float(pf.get("capital_usd", 10000))
    if pf.get("use_broker_equity") and broker:
        try:
            eq = broker.equity()
            if eq:
                capital = eq
        except Exception as e:  # noqa: BLE001
            log(f"[warn] อ่านมูลค่าพอร์ตไม่ได้ ใช้ capital_usd แทน: {e}")
    for mom, sym, t, stop0, inf in cands:
        if slots <= 0:
            log(f"{sym}: มีสัญญาณแต่พอร์ตเต็ม ({pf.get('max_positions')} ตัว)")
            continue
        if not _fundamental_gate(cfg, sym, prep[sym].c[t], log):
            continue
        pr = prep[sym]
        limit = round(pr.c[t] * (1 + float(pf.get("max_gap", 0.03))), 2)
        risk_ps = limit - stop0
        qty = round_qty(min(capital * float(pf.get("risk_per_trade", 0.02)) / risk_ps,
                            capital * float(pf.get("max_position_pct", 0.15)) / limit), frac)
        log(f"{sym}: สัญญาณซื้อ! ปิด {pr.c[t]:.2f} RSI {pr.rsi[t]:.1f} ระดับ breakout {inf.get('level', 0):.2f} "
            f"{('แท่งกลับตัว ' + inf['candle'] + ' ') if inf.get('candle') else ''}"
            f"stop แรก {stop0:.2f} ({(pr.c[t] - stop0) / pr.c[t]:.1%}) -> {fmt_qty(qty)} หุ้น (~${qty * limit:,.2f}) limit {limit}")
        if qty <= 0 or qty * limit < min_order:
            log(f"   ขนาดไม้เล็กเกินไป (ต่ำกว่า ${min_order:.0f} หรือซื้อไม่ได้แม้ 1 หุ้น) -> ข้าม"
                + ("" if frac else " · เปิด portfolio.fractional: true เพื่อซื้อเศษหุ้น"))
            continue
        oid = None
        if broker:
            oid = _safe(f"ส่งซื้อ {sym}", broker.buy_limit, broker_symbol(sym), qty, limit)
            if oid is None:
                continue
        st["signals_done"] = (st["signals_done"] + [f"{sym}:{pr.dates[t].date()}"])[-500:]
        st["positions"][sym] = {"status": "pending_entry", "qty": qty, "signal_date": str(pr.dates[t].date()),
                                "limit": limit, "stop0": round(stop0, 2), "stop": round(stop0, 2),
                                "entry_order_id": oid, "stop_order_id": None, "entry_date": None, "entry_price": None}
        slots -= 1

    if live:
        save_state(st)
        log("บันทึก state.json แล้ว")
    else:
        log("DRY-RUN: ไม่บันทึก state และไม่ได้ส่งออเดอร์จริง")
    return st


def scan(cfg: dict):
    """สรุปสถานะทุกตัวใน watchlist ณ แท่งล่าสุด"""
    p = Params.from_dict(cfg.get("strategy"))
    rows = []
    for sym in cfg.get("watchlist", []):
        try:
            df = completed_bars(D.load(sym, cfg.get("data_dir")))
        except Exception as e:  # noqa: BLE001
            print(f"[error] {sym}: {e}")
            continue
        pr = Prepared(df, p)
        sig, stop0, info = generate_signals(pr)
        t = pr.n - 1
        ls = pr.last_state
        sma_txt = "-" if pr.sma is None or np.isnan(pr.sma[t]) else ("เหนือ" if pr.c[t] > pr.sma[t] else "ใต้")
        if sig[t]:
            status = f"*** ซื้อ (stop {stop0[t]:.2f}) ***"
        elif ls["state"] == "BROKEN":
            status = f"breakout แล้ว {ls['breakout_date']} รอ fall back/ยืนยัน (ระดับ {ls['level']:.2f}{', retest แล้ว' if ls['retested'] else ''})"
        elif pr.rsi[t] < p.rsi_os:
            status = "RSI oversold - รอเส้นเทรนด์ถูกทะลุ"
        elif pr.rsi[t] > p.rsi_ob:
            status = "RSI overbought - ไม่ไล่ราคา"
        else:
            status = "-"
        last_sig = pr.dates[np.flatnonzero(sig)[-1]].date() if sig.any() else "-"
        rows.append((sym, str(pr.dates[t].date()), f"{pr.c[t]:.2f}", f"{pr.rsi[t]:.1f}", sma_txt,
                     ls["last_oversold"] or "-", str(last_sig), status))
    hdr = ("หุ้น", "วันที่", "ปิด", "RSI", "SMA200", "oversold ล่าสุด", "สัญญาณล่าสุด", "สถานะ")
    w = [max(len(str(r[i])) for r in rows + [hdr]) for i in range(len(hdr) - 1)]
    print("  ".join(h.ljust(w[i]) for i, h in enumerate(hdr[:-1])) + "  " + hdr[-1])
    for r in rows:
        print("  ".join(str(v).ljust(w[i]) for i, v in enumerate(r[:-1])) + "  " + r[-1])
