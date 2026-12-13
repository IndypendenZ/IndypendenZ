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
