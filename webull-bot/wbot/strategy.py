"""กลยุทธ์หลัก (ใช้โค้ดชุดเดียวกันทั้ง backtest และบอทจริง เพื่อให้ผลตรงกัน)

ขั้นตอนเข้า (TF Day):
  1) RSI Oversold  : RSI(14) < rsi_os เกิดขึ้นระหว่างช่วงขาลง (หลังจุดยอด P1) และไม่เกิน os_lookback แท่ง
  2) Trendline ขาลง : ลากเส้นผ่าน swing high 2 จุด (P1 สูงกว่า P2) ที่ราคาปิดยังไม่เคยทะลุ
  3) Breakout      : ราคาปิดทะลุเส้นเทรนด์ขึ้นไป > breakout_buf
  4) Fall back     : ภายใน max_wait แท่ง ราคาย่อกลับมาทดสอบระดับที่ทะลุ (low <= level * (1+retest_tol))
                     ถ้าปิดต่ำกว่า level * (1-retest_fail) = breakout หลอก -> ยกเลิก
  5) ยืนยันกลับตัว  : ราคาปิด > high แท่งก่อนหน้า และ > level และ RSI ยังไม่ Overbought
     -> ส่งซื้อ "ราคาเปิดวันถัดไป" (บอทใช้ limit กันราคา gap ขึ้นแรง)

การถือ/ออก:
  - Stop เริ่มต้น  = low ต่ำสุดตั้งแต่ breakout - stop_atr_buf * ATR
  - ยก stop ขึ้นอย่างเดียว (ไม่ลดลง) ตาม
      * swing low ล่าสุดที่ยืนยันแล้ว (higher low ระดับ trail_pivot_k) - pivot_buf_atr * ATR
      * Chandelier: high สูงสุดตั้งแต่เข้า - trail_atr * ATR (ตัวกันเหนียวเวลาวิ่งแรง)
      * (ทางเลือก) RSI >= rsi_ob ใช้ trail_atr_ob ที่แคบกว่า / breakeven_r ยก stop มาทุน
  - (ทางเลือก เพิ่ม win rate) take_partial_r: ปิดถึงกำไร X R -> ขาย partial_fraction ที่ราคาเปิดวันถัดไป แล้ว stop ส่วนที่เหลือ = ทุน
  - ออกเมื่อ "หลุดเทรนด์": ราคาแตะ stop (stop order ทำงานระหว่างวัน)
      (ทางเลือก) ราคาปิดหลุดเส้นแนวโน้มขาขึ้นที่ลากผ่าน higher low 2 จุด -> ขายราคาเปิดวันถัดไป
  - RSI Overbought ใช้เป็นตัวกัน "ไล่ราคา": ไม่เข้าซื้อถ้า RSI >= rsi_ob
"""
from __future__ import annotations

from dataclasses import dataclass, asdict, fields

import numpy as np
import pandas as pd

from .indicators import rsi, atr, sma, pivots, reversal_at, PATTERNS


@dataclass
class Params:
    rsi_len: int = 14
    rsi_os: float = 30.0
    rsi_ob: float = 70.0
    os_lookback: int = 60
    pivot_k: int = 5
    tl_max_span: int = 150
    tl_min_span: int = 10
    breakout_buf: float = 0.005
    retest_tol: float = 0.03
    retest_fail: float = 0.03
    max_wait: int = 20
    atr_len: int = 14
    stop_atr_buf: float = 1.0
    max_init_risk: float = 0.15
    trail_atr: float = 8.0       # Chandelier stop (กันเหนียว) = high สูงสุด - 8 ATR
    trail_atr_ob: float = 8.0    # ใช้เมื่อ RSI >= rsi_ob (ตั้งให้น้อยกว่า trail_atr = รัด stop ตอน overbought; ทดสอบแล้วทำให้แย่ลง)
    pivot_trail: bool = True
    trail_pivot_k: int = 15      # ความใหญ่ของ swing low ที่ใช้ยก stop (higher low ระดับ 15 แท่งซ้าย-ขวา)
    pivot_buf_atr: float = 1.0   # stop วางต่ำกว่า swing low กี่ ATR
    uptrend_line_exit: bool = False  # ขายเมื่อปิดหลุดเส้นแนวโน้มขาขึ้น (ผ่าน higher low 2 จุด) - ทดสอบแล้วออกเร็วไป
    breakeven_r: float = 0.0         # >0 = กำไรถึงกี่ R แล้วยก stop มาทุน (0 = ปิด)
    sma_filter: int = 200            # ต้องปิดเหนือ SMA200 ตอนเข้า = ย่อในขาขึ้นใหญ่ (0 = ไม่ใช้)
    # แท่งกลับตัว: "none" | "any" | ชื่อคั่นด้วยจุลภาค เช่น "engulfing,hammer" (engulfing / hammer / morning_star / piercing)
    reversal_candle: str = "none"
    reversal_mode: str = "and"       # and = ต้องผ่านเงื่อนไขเดิม (ปิด > high เมื่อวาน) และเจอแท่งกลับตัว | replace = ใช้แท่งกลับตัวแทน
    reversal_lookback: int = 1       # แท่งกลับตัวเกิดภายในกี่แท่งล่าสุด (1 = ต้องเป็นแท่งวันสัญญาณ)
    take_partial_r: float = 0.0      # >0 = ราคาปิดถึงกำไรกี่ R แล้วขายบางส่วนที่ราคาเปิดวันถัดไป + ย้าย stop มาที่ทุน (0 = ปิด)
    partial_fraction: float = 0.5    # สัดส่วนที่ขาย (0.5 = ครึ่งหนึ่ง)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Params":
        d = d or {}
        names = {f.name for f in fields(cls)}
        unknown = set(d) - names
        if unknown:
            raise ValueError(f"พารามิเตอร์กลยุทธ์ไม่รู้จัก: {sorted(unknown)}")
        return cls(**d)

    def to_dict(self):
        return asdict(self)


IDLE, BROKEN = 0, 1


class Prepared:
    """อาร์เรย์ที่คำนวณไว้ล่วงหน้าของหุ้น 1 ตัว"""

    def __init__(self, df: pd.DataFrame, p: Params):
        self.df = df
        self.p = p
        self.dates = df.index
        self.o = df["Open"].to_numpy(float)
        self.h = df["High"].to_numpy(float)
        self.l = df["Low"].to_numpy(float)
        self.c = df["Close"].to_numpy(float)
        self.rsi = rsi(df["Close"], p.rsi_len).to_numpy(float)
        self.atr = atr(df, p.atr_len).to_numpy(float)
        self.sma = sma(df["Close"], p.sma_filter).to_numpy(float) if p.sma_filter > 0 else None
        self.ph, self.pl = pivots(self.h, self.l, p.pivot_k)
        self.tk = p.trail_pivot_k or p.pivot_k
        self.tpl = self.pl if self.tk == p.pivot_k else pivots(self.h, self.l, self.tk)[1]
        self.n = len(df)


def generate_signals(pr: Prepared):
    """คืน (signal[bool], stop0[float], info[dict idx->รายละเอียด]) ; signal[t]=True หมายถึงซื้อที่ open ของแท่ง t+1"""
    p = pr.p
    n, h, l, c, r, a = pr.n, pr.h, pr.l, pr.c, pr.rsi, pr.atr
    k = p.pivot_k
    sig = np.zeros(n, bool)
    stop0 = np.full(n, np.nan)
    info: dict[int, dict] = {}

    rc = (p.reversal_candle or "none").strip().lower()
    kinds = [] if rc in ("", "none") else (list(PATTERNS) if rc == "any" else [k.strip() for k in rc.split(",") if k.strip()])
    bad = [k for k in kinds if k not in PATTERNS]
    if bad:
        raise ValueError(f"reversal_candle ไม่รู้จัก: {bad} (ใช้ได้: none, any, {', '.join(PATTERNS)})")
    if p.reversal_mode not in ("and", "replace"):
        raise ValueError("reversal_mode ต้องเป็น and หรือ replace")

    ph_idx: list[int] = []
    last_os = -10 ** 9
    state = IDLE
    level = bo_idx = 0
    retested = False
    low_since = np.inf
    line_used = None

    for t in range(1, n):
        i = t - k
        if i >= 0 and pr.ph[i]:
            ph_idx.append(i)
        if r[t] < p.rsi_os:
            last_os = t
        if np.isnan(a[t]) or np.isnan(r[t]):
            continue

        if state == BROKEN:
            low_since = min(low_since, l[t])
            if c[t] < level * (1 - p.retest_fail) or t - bo_idx > p.max_wait:
                state = IDLE
            else:
                if not retested and l[t] <= level * (1 + p.retest_tol):
                    retested = True
                candle = None
                if kinds and retested:
                    for j in range(t, max(bo_idx, t - p.reversal_lookback), -1):
                        candle = reversal_at(pr.o, h, l, c, j, kinds)
                        if candle:
                            break
                if not kinds:
                    trig = c[t] > h[t - 1]
                elif p.reversal_mode == "replace":
                    trig = candle is not None
                else:
                    trig = c[t] > h[t - 1] and candle is not None
                if (retested and trig and c[t] > level and r[t] < p.rsi_ob
                        and (pr.sma is None or (not np.isnan(pr.sma[t]) and c[t] > pr.sma[t]))):
                    st = low_since - p.stop_atr_buf * a[t]
                    risk = (c[t] - st) / c[t]
                    if 0 < risk <= p.max_init_risk:
                        sig[t] = True
                        stop0[t] = st
                        info[t] = {"level": level, "breakout_idx": bo_idx, "line": line_used, "risk_pct": risk,
                                   "candle": candle}
                    state = IDLE
                continue

        # ---- IDLE: หาเส้นเทรนด์ขาลง แล้วรอ breakout ----
        if t - last_os > p.os_lookback or len(ph_idx) < 2:
            continue
        i2 = ph_idx[-1]
        p2 = h[i2]
        best = None
        cands = [j for j in ph_idx[:-1] if t - j <= p.tl_max_span and i2 - j >= p.tl_min_span and h[j] > p2]
        cands.sort(key=lambda j: -h[j])
        for i1 in cands:
            if last_os < i1:            # oversold ต้องเกิดหลังยอด P1 (อยู่ในช่วงขาลง)
                continue
            slope = (p2 - h[i1]) / (i2 - i1)
            js = np.arange(i1 + 1, t)
            line_js = h[i1] + slope * (js - i1)
            if js.size and np.any(c[js] > line_js * (1 + p.breakout_buf)):
                continue                # เส้นนี้เคยถูกทะลุไปแล้ว ไม่ใช่เส้นที่ยังมีผล
            best = (i1, slope)
            break
        if best is None:
            continue
        i1, slope = best
        lv = h[i1] + slope * (t - i1)
        if c[t] > lv * (1 + p.breakout_buf):
            state = BROKEN
            level = lv
            bo_idx = t
            retested = False
            low_since = np.inf
            line_used = (int(i1), float(h[i1]), int(i2), float(p2))
    # สถานะล่าสุด (ไว้แสดงใน scan)
    pr.last_state = {"state": "BROKEN" if state == BROKEN else "IDLE", "level": float(level) if state == BROKEN else None,
                     "breakout_date": str(pr.dates[bo_idx].date()) if state == BROKEN else None,
                     "retested": bool(retested) if state == BROKEN else None,
                     "last_oversold": str(pr.dates[last_os].date()) if last_os >= 0 else None,
                     "line": line_used if state == BROKEN else None}
    return sig, stop0, info


class TradeManager:
    """จัดการ trailing stop ของ 1 โพซิชัน (เรียก on_close หลังแท่งปิดทุกวัน)"""

    def __init__(self, pr: Prepared, entry_idx: int, entry_price: float, stop0: float):
        self.pr = pr
        self.entry_idx = entry_idx
        self.entry = entry_price
        self.stop = float(stop0)
        self.R = max(entry_price - stop0, 1e-9)
        self.hh = entry_price
        self.lows: list[int] = []     # swing low ที่ยืนยันแล้วหลังเข้า
        self.exit_next_open = False
        self.reason = ""
        self.partial_next_open = False   # คิวขายบางส่วนที่ราคาเปิดแท่งถัดไป
        self.partial_done = False
        self.partial_idx = None

    def open_partial(self, t: int):
        """เรียกตอนเปิดแท่ง t (หลังเช็ก gap ใต้ stop แล้ว): ถ้ามีคิวขายบางส่วน -> คืนราคาเปิดที่ขายได้"""
        if self.partial_next_open and not self.partial_done:
            self.partial_next_open = False
            self.partial_done = True
            self.partial_idx = t
            self.stop = max(self.stop, self.entry)     # ส่วนที่เหลือ stop มาที่ทุน
            return float(self.pr.o[t])
        return None

    def on_close(self, t: int):
        pr, p = self.pr, self.pr.p
        h, l, c, a, r = pr.h, pr.l, pr.c, pr.atr, pr.rsi
        self.hh = max(self.hh, h[t])
        new = self.stop
        mult = p.trail_atr_ob if r[t] >= p.rsi_ob else p.trail_atr
        if not np.isnan(a[t]):
            new = max(new, self.hh - mult * a[t])
        i = t - pr.tk
        if i >= self.entry_idx - pr.tk and i >= 0 and pr.tpl[i]:
            self.lows.append(i)
            if p.pivot_trail:
                new = max(new, l[i] - p.pivot_buf_atr * a[t])
        if p.breakeven_r > 0 and self.hh >= self.entry + p.breakeven_r * self.R:
            new = max(new, self.entry)
        if self.partial_done:
            new = max(new, self.entry)
        elif (p.take_partial_r > 0 and not self.partial_next_open
              and c[t] >= self.entry + p.take_partial_r * self.R):
            self.partial_next_open = True
        if new > self.stop:
            self.stop = new
        if p.uptrend_line_exit and len(self.lows) >= 2:
            j1, j2 = self.lows[-2], self.lows[-1]
            if l[j2] > l[j1]:          # higher low -> มีเส้นแนวโน้มขาขึ้น
                slope = (l[j2] - l[j1]) / (j2 - j1)
                line = l[j1] + slope * (t - j1)
                if c[t] < line:
                    self.exit_next_open = True
                    self.reason = "close below uptrend line"
        return self.stop, self.exit_next_open


def replay_position(pr: Prepared, entry_idx: int, entry_price: float, stop0: float, last_idx: int | None = None):
    """เล่นย้อนตั้งแต่วันเข้าจนแท่งล่าสุด (บอทใช้คำนวณ stop ปัจจุบันให้ตรงกับ backtest)"""
    tm = TradeManager(pr, entry_idx, entry_price, stop0)
    last_idx = pr.n - 1 if last_idx is None else last_idx
    hit = None
    for t in range(entry_idx, last_idx + 1):
        if t > entry_idx and pr.o[t] <= tm.stop:
            hit = t
            break
        if t > entry_idx:
            tm.open_partial(t)
        if pr.l[t] <= tm.stop:
            hit = t
            break
        tm.on_close(t)
        if tm.exit_next_open:
            break
    return tm, hit
