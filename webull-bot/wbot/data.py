"""ดึงราคาย้อนหลังรายวัน (ปรับ split/ปันผลแล้ว) ให้ได้ไกลที่สุด

แหล่ง:
  1) โฟลเดอร์ CSV ของคุณเอง (data_dir) - คอลัมน์ Date,Open,High,Low,Close (หรือ Date,Close อย่างเดียวก็ได้)
  2) Yahoo Finance range=max (ย้อนถึงวัน IPO) + แคชเป็นไฟล์ใน data_cache/
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pandas as pd
import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
_session: requests.Session | None = None
_crumb: str | None = None


def _yahoo_session(force=False):
    global _session, _crumb
    if _session is None or force:
        _session = requests.Session()
        _session.headers.update({"User-Agent": UA, "Accept": "*/*"})
        _crumb = None
        try:
            _session.get("https://fc.yahoo.com", timeout=10)
            r = _session.get("https://query1.finance.yahoo.com/v1/test/getcrumb", timeout=10)
            if r.ok and r.text and "<" not in r.text:
                _crumb = r.text.strip()
        except requests.RequestException:
            pass
    return _session, _crumb


def yahoo_daily(symbol: str, retries: int = 4) -> pd.DataFrame:
    last_err = None
    for attempt in range(retries):
        s, crumb = _yahoo_session(force=attempt > 0)
        # ใช้ period1/period2 แทน range=max: Yahoo เปลี่ยนให้ range=max คืนแท่งรายไตรมาส แม้ขอ interval=1d
        params = {"period1": "-2208988800", "period2": str(int(time.time()) + 86400), "interval": "1d",
                  "events": "div,splits", "includeAdjustedClose": "true"}
        if crumb:
            params["crumb"] = crumb
        host = "query2" if attempt % 2 else "query1"
        try:
            r = s.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}", params=params, timeout=30)
            if r.status_code == 429 or r.status_code >= 500 or r.status_code == 401:
                last_err = f"HTTP {r.status_code}"
                time.sleep(3 * (attempt + 1))
                continue
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            df = pd.DataFrame({
                "Open": q["open"], "High": q["high"], "Low": q["low"], "Close": q["close"], "Volume": q["volume"],
            }, index=pd.to_datetime(res["timestamp"], unit="s", utc=True)
                .tz_convert(res["meta"].get("exchangeTimezoneName", "America/New_York")).tz_localize(None).normalize())
            adj = res["indicators"].get("adjclose", [{}])[0].get("adjclose")
            df = df.dropna(subset=["Open", "High", "Low", "Close"])
            if adj is not None:
                a = pd.Series(adj, index=pd.to_datetime(res["timestamp"], unit="s", utc=True)
                              .tz_convert(res["meta"].get("exchangeTimezoneName", "America/New_York"))
                              .tz_localize(None).normalize())
                a = a[~a.index.duplicated(keep="last")].reindex(df.index)
                f = (a / df["Close"]).fillna(1.0)
                for col in ("Open", "High", "Low", "Close"):
                    df[col] = df[col] * f
            df = df[~df.index.duplicated(keep="last")]
            df.index.name = "Date"
            gap = df.index.to_series().diff().dt.days.median()
            if len(df) > 30 and gap > 4:
                raise ValueError(f"Yahoo ส่งแท่งที่ไม่ใช่รายวัน (ห่างกัน ~{gap:.0f} วัน)")
            return df
        except (requests.RequestException, KeyError, IndexError, TypeError, ValueError) as e:
            last_err = str(e)
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"ดึงข้อมูล {symbol} จาก Yahoo ไม่สำเร็จ: {last_err}")


def read_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    df.columns = [c.strip().capitalize() for c in df.columns]
    if "Adj close" in df.columns and "Close" in df.columns:      # ใช้ราคาปรับแล้ว
        f = df["Adj close"] / df["Close"]
        for col in ("Open", "High", "Low"):
            if col in df.columns:
                df[col] = df[col] * f
        df["Close"] = df["Adj close"]
    df["Date"] = pd.to_datetime(df["Date"])
    df = df.set_index("Date").sort_index()
    for col in ("Open", "High", "Low"):
        if col not in df.columns:      # ไฟล์มีแต่ราคาปิด -> ใช้ราคาปิดแทน (สัญญาณจะอิงราคาปิดล้วน)
            df[col] = df["Close"]
    df = df[["Open", "High", "Low", "Close"]].apply(pd.to_numeric, errors="coerce").dropna()
    df = df[df["Close"] > 0]
    return df[~df.index.duplicated(keep="last")]


def _is_daily(df: pd.DataFrame) -> bool:
    """แคชเก่าที่ได้แท่งรายไตรมาส (จาก range=max) ห้ามใช้"""
    return len(df) < 30 or df.index.to_series().diff().dt.days.median() <= 4


def load(symbol: str, data_dir: str | None = None, cache_dir: str = "data_cache",
         max_age_hours: float = 12.0, refresh: bool = False) -> pd.DataFrame:
    if data_dir:
        for name in (symbol, symbol.replace("-", "."), symbol.replace(".", "-")):
            p = Path(data_dir) / f"{name}.csv"
            if p.exists():
                return read_csv(p)
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    p = cache / f"{symbol}.csv"
    if p.exists() and not refresh and (time.time() - p.stat().st_mtime) < max_age_hours * 3600:
        df = read_csv(p)
        if _is_daily(df):
            return df
    try:
        df = yahoo_daily(symbol)
    except RuntimeError:
        if p.exists() and _is_daily(read_csv(p)):
            print(f"[warn] ใช้ข้อมูลแคชเก่าของ {symbol}")
            return read_csv(p)
        raise
    df.to_csv(p)
    return read_csv(p)


def load_many(symbols, data_dir=None, cache_dir="data_cache", refresh=False, min_bars=300, verbose=True):
    out = {}
    for s in symbols:
        try:
            df = load(s, data_dir, cache_dir, refresh=refresh)
            if len(df) < min_bars:
                if verbose:
                    print(f"[skip] {s}: ข้อมูลน้อยเกินไป ({len(df)} แท่ง)")
                continue
            out[s] = df
            if verbose:
                print(f"[data] {s:6s} {df.index[0].date()} -> {df.index[-1].date()} ({len(df):,} แท่ง)")
        except Exception as e:  # noqa: BLE001
            print(f"[error] {s}: {e}")
        if not data_dir:
            time.sleep(0.3)
    return out
