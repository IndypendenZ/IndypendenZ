"""อินดิเคเตอร์พื้นฐาน (คำนวณจากแท่งที่ปิดแล้วเท่านั้น)"""
import numpy as np
import pandas as pd


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """RSI แบบ Wilder (เหมือนที่ Webull/TradingView ใช้)"""
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    out = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    out[(dn == 0) & up.notna()] = 100.0
    return out


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["Close"].shift()
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - pc).abs(), (df["Low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def pivots(high: np.ndarray, low: np.ndarray, k: int):
    """จุดกลับตัว (swing high / swing low) แบบ k แท่งซ้าย-ขวา
    จุดที่ index i จะ "รู้" ได้จริงที่แท่ง i+k เท่านั้น (ตัวเรียกต้องรอ k แท่งเอง กัน look-ahead)"""
    n = len(high)
    ph = np.zeros(n, bool)
    pl = np.zeros(n, bool)
    for i in range(k, n - k):
        hw = high[i - k:i + k + 1]
        if high[i] == hw.max() and high[i] > high[i - k:i].max():
            ph[i] = True
        lw = low[i - k:i + k + 1]
        if low[i] == lw.min() and low[i] < low[i - k:i].min():
            pl[i] = True
    return ph, pl


# ---------------- แท่งเทียนกลับตัวขาขึ้น (ดูเฉพาะแท่ง t และก่อนหน้า ไม่มี look-ahead) ----------------
def _body(o, c, i):
    return abs(c[i] - o[i])


def bullish_engulfing(o, h, l, c, t):
    """แท่งเขียวกลืนแท่งแดงก่อนหน้าทั้งตัว"""
    return t >= 1 and c[t - 1] < o[t - 1] and c[t] > o[t] and o[t] <= c[t - 1] and c[t] >= o[t - 1]


def hammer(o, h, l, c, t):
    """Hammer / Pin bar: ไส้ล่างยาว >= 2 เท่าตัวแท่ง และ >= ครึ่งหนึ่งของความยาวแท่ง ปิดในช่วงบน 1/3"""
    rng = h[t] - l[t]
    if rng <= 0:
        return False
    lower = min(o[t], c[t]) - l[t]
    return lower >= 2 * _body(o, c, t) and lower >= 0.5 * rng and (c[t] - l[t]) >= 0.66 * rng


def morning_star(o, h, l, c, t):
    """แดงยาว -> แท่งตัวเล็ก -> เขียวปิดเกินครึ่งตัวแท่งแดง"""
    if t < 2:
        return False
    b2 = _body(o, c, t - 2)
    rng2 = h[t - 2] - l[t - 2]
    return (c[t - 2] < o[t - 2] and rng2 > 0 and b2 >= 0.5 * rng2 and _body(o, c, t - 1) <= 0.5 * b2
            and c[t] > o[t] and c[t] >= (o[t - 2] + c[t - 2]) / 2)


def piercing(o, h, l, c, t):
    """แดง -> เขียวเปิดต่ำกว่าปิดเมื่อวาน แล้วปิดเกินครึ่งตัวแท่งแดง"""
    return (t >= 1 and c[t - 1] < o[t - 1] and c[t] > o[t] and o[t] < c[t - 1]
            and (o[t - 1] + c[t - 1]) / 2 < c[t] < o[t - 1])


PATTERNS = {"engulfing": bullish_engulfing, "hammer": hammer, "morning_star": morning_star, "piercing": piercing}


def reversal_at(o, h, l, c, t, kinds) -> str | None:
    """คืนชื่อแท่งกลับตัวที่เจอที่แท่ง t (ตามรายการ kinds) หรือ None"""
    for k in kinds:
        if PATTERNS[k](o, h, l, c, t):
            return k
    return None
