"""Backtest แบบพอร์ตจริง: เงินก้อนเดียว หลายหุ้น จำกัดจำนวนโพซิชัน คิดค่าธรรมเนียม + slippage

กติกาการจับคู่ราคา (ไม่มี look-ahead):
  - สัญญาณเกิดตอนแท่งปิด -> ซื้อที่ราคาเปิดแท่งถัดไป ถ้าเปิด gap เกิน max_gap = ไม่ได้ของ (เหมือน limit order ของบอท)
  - stop loss ทำงานระหว่างวัน: เปิดต่ำกว่า stop = ขายราคาเปิด, ไม่งั้นถ้า low แตะ stop = ขายที่ราคา stop
  - หลุดเส้นแนวโน้ม (ราคาปิด) -> ขายราคาเปิดวันถัดไป
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .strategy import Params, Prepared, generate_signals, TradeManager
from .sizing import round_qty


@dataclass
class BTConfig:
    initial_capital: float = 100_000.0
    risk_per_trade: float = 0.02      # เสี่ยง 2% ของพอร์ตต่อไม้ (ระยะถึง stop)
    max_position_pct: float = 0.15    # ไม้หนึ่งใช้เงินไม่เกิน 15% ของพอร์ต
    max_positions: int = 10
    fee_pct: float = 0.001            # ค่าคอม+ค่าธรรมเนียมต่อข้าง
    slippage_pct: float = 0.0005
    max_gap: float = 0.03             # ราคาเปิดสูงกว่าราคาปิดวันสัญญาณเกินนี้ = ไม่เข้า
    start: str | None = None
    end: str | None = None
    fractional: bool = False          # ซื้อเศษหุ้นได้
    min_order_usd: float = 0.0        # มูลค่าออเดอร์ขั้นต่ำ (เศษหุ้นของ Webull มักขั้นต่ำ ~$5)


@dataclass
class Position:
    sym: str
    entry_idx: int
    entry_date: pd.Timestamp
    entry_price: float
    shares: int
    stop0: float
    tm: TradeManager
    cost: float
    shares0: int = 0
    realized: float = 0.0       # เงินที่ได้จากการขายบางส่วนแล้ว


@dataclass
class Result:
    equity: pd.Series
    trades: pd.DataFrame
    signal_trades: pd.DataFrame
    metrics: dict
    yearly: pd.DataFrame
    benchmark: pd.Series
    per_symbol: pd.DataFrame
    data_ranges: dict = field(default_factory=dict)


def prepare_all(data: dict[str, pd.DataFrame], p: Params):
    prep, sigs = {}, {}
    for s, df in data.items():
        pr = Prepared(df, p)
        prep[s] = pr
        sigs[s] = generate_signals(pr)
    return prep, sigs


def signal_level_trades(prep, sigs, bt: BTConfig) -> pd.DataFrame:
    """เทรดทุกสัญญาณแยกกัน (ไม่สนเงินทุน) = วัดคุณภาพของสัญญาณล้วนๆ"""
    rows = []
    for s, pr in prep.items():
        sig, stop0, info = sigs[s]
        t_idx = np.flatnonzero(sig)
        for t in t_idx:
            e = t + 1
            if e >= pr.n:
                continue
            if pr.o[e] > pr.c[t] * (1 + bt.max_gap) or pr.o[e] <= stop0[t]:
                continue
            entry = pr.o[e] * (1 + bt.slippage_pct)
            tm = TradeManager(pr, e, entry, stop0[t])
            exit_px, exit_i, why = None, None, ""
            pending_exit = False
            part_px = None
            for j in range(e, pr.n):
                if pending_exit and j > e:
                    exit_px, exit_i, why = pr.o[j], j, "trend line break"
                    break
                if j > e and pr.o[j] <= tm.stop:
                    exit_px, exit_i, why = pr.o[j], j, "stop (gap)"
                    break
                if j > e:
                    px = tm.open_partial(j)
                    if px is not None:
                        part_px = px * (1 - bt.slippage_pct)
                if pr.l[j] <= tm.stop:
                    exit_px, exit_i, why = tm.stop, j, "stop"
                    break
                tm.on_close(j)
                pending_exit = tm.exit_next_open
            if exit_px is None:
                exit_px, exit_i, why = pr.c[-1], pr.n - 1, "open"
            exit_px *= (1 - bt.slippage_pct)
            if part_px is not None:               # ราคาออกเฉลี่ยถ่วงน้ำหนัก (ขายบางส่วน + ส่วนที่เหลือ)
                f = pr.p.partial_fraction
                exit_px = f * part_px + (1 - f) * exit_px
                why = "partial + " + why
            ret = exit_px / entry * (1 - bt.fee_pct) ** 2 - 1
            rows.append({"symbol": s, "signal_date": pr.dates[t], "entry_date": pr.dates[e], "entry": entry,
                         "stop0": stop0[t], "exit_date": pr.dates[exit_i], "exit": exit_px, "reason": why,
                         "ret": ret, "R": (exit_px - entry) / (entry - stop0[t]), "days": int(exit_i - e)})
    df = pd.DataFrame(rows)
    if bt.start and len(df):
        df = df[df["entry_date"] >= pd.Timestamp(bt.start)]
    if bt.end and len(df):
        df = df[df["entry_date"] <= pd.Timestamp(bt.end)]
    return df.sort_values("entry_date").reset_index(drop=True) if len(df) else df


def run_portfolio(data: dict[str, pd.DataFrame], p: Params, bt: BTConfig, prep=None, sigs=None,
                  bench_df: pd.DataFrame | None = None) -> Result:
    if prep is None:
        prep, sigs = prepare_all(data, p)
    all_dates = sorted(set().union(*[set(pr.dates) for pr in prep.values()]))
    dates = pd.DatetimeIndex(all_dates)
    if bt.start:
        dates = dates[dates >= pd.Timestamp(bt.start)]
    if bt.end:
        dates = dates[dates <= pd.Timestamp(bt.end)]
    pos_of = {s: {d: i for i, d in enumerate(pr.dates)} for s, pr in prep.items()}

    cash = bt.initial_capital
    positions: dict[str, Position] = {}
    pending: list[tuple[str, int]] = []       # (sym, signal_idx)
    last_close = {}
    trades = []
    eq_vals = []

    def equity_now():
        return cash + sum(ps.shares * last_close.get(s, ps.entry_price) for s, ps in positions.items())

    def close_pos(s, px, d, why):
        nonlocal cash
        ps = positions.pop(s)
        px *= (1 - bt.slippage_pct)
        proceeds = ps.shares * px * (1 - bt.fee_pct)
        cash += proceeds
        total = proceeds + ps.realized
        avg_px = total / (1 - bt.fee_pct) / ps.shares0
        trades.append({"symbol": s, "entry_date": ps.entry_date, "entry": ps.entry_price, "shares": ps.shares0,
                       "stop0": ps.stop0, "exit_date": d, "exit": avg_px,
                       "reason": ("partial + " if ps.realized else "") + why,
                       "pnl": total - ps.cost, "ret": total / ps.cost - 1,
                       "R": (avg_px - ps.entry_price) / max(ps.entry_price - ps.stop0, 1e-9),
                       "days": (d - ps.entry_date).days})

    for d in dates:
        # 1) ออกที่ราคาเปิด / stop ระหว่างวัน
        for s in list(positions):
            i = pos_of[s].get(d)
            if i is None:
                continue
            ps = positions[s]
            pr = prep[s]
            if ps.tm.exit_next_open:
                close_pos(s, pr.o[i], d, "trend line break")
            elif pr.o[i] <= ps.tm.stop:
                close_pos(s, pr.o[i], d, "stop (gap)")
            else:
                px = ps.tm.open_partial(i)
                if px is not None:
                    sell = round_qty(ps.shares * pr.p.partial_fraction, bt.fractional)
                    if 0 < sell < ps.shares:
                        got = sell * px * (1 - bt.slippage_pct) * (1 - bt.fee_pct)
                        cash += got
                        ps.realized += got
                        ps.shares -= sell
                if pr.l[i] <= ps.tm.stop:
                    close_pos(s, ps.tm.stop, d, "stop")

        # 2) เข้าซื้อตามสัญญาณเมื่อวาน (เรียงตาม momentum 6 เดือน มากไปน้อย)
        if pending:
            eq = equity_now()
            def mom(item):
                s, t = item
                pr = prep[s]
                return pr.c[t] / pr.c[max(0, t - 126)] - 1
            for s, t in sorted(pending, key=mom, reverse=True):
                if len(positions) >= bt.max_positions or s in positions:
                    continue
                i = pos_of[s].get(d)
                if i is None or i != t + 1:
                    continue
                pr = prep[s]
                stop = sigs[s][1][t]
                o = pr.o[i]
                if o > pr.c[t] * (1 + bt.max_gap) or o <= stop:
                    continue
                px = o * (1 + bt.slippage_pct)
                risk_ps = px - stop
                sh = round_qty(min(eq * bt.risk_per_trade / risk_ps, eq * bt.max_position_pct / px,
                                   cash / (px * (1 + bt.fee_pct))), bt.fractional)
                if sh <= 0 or sh * px < max(bt.min_order_usd, 0.0) or (not bt.fractional and sh < 1):
                    continue
                cost = sh * px * (1 + bt.fee_pct)
                cash -= cost
                positions[s] = Position(s, i, d, px, sh, stop, TradeManager(pr, i, px, stop), cost, sh)
                if pr.l[i] <= stop:           # โดน stop ในวันเดียวกับที่เข้า
                    close_pos(s, stop, d, "stop")
            pending = []

        # 3) ปิดแท่ง: อัปเดต stop + หาสัญญาณใหม่
        for s, pr in prep.items():
            i = pos_of[s].get(d)
            if i is None:
                continue
            last_close[s] = pr.c[i]
            if s in positions:
                positions[s].tm.on_close(i)
            elif sigs[s][0][i]:
                pending.append((s, i))
        eq_vals.append(equity_now())

    for s in list(positions):                    # ปิดโพซิชันที่ยังถืออยู่ตามราคาล่าสุด (เพื่อคำนวณสถิติ)
        ps = positions[s]
        val = ps.shares * last_close[s] + ps.realized
        trades.append({"symbol": s, "entry_date": ps.entry_date, "entry": ps.entry_price, "shares": ps.shares0,
                       "stop0": ps.stop0, "exit_date": dates[-1], "exit": last_close[s], "reason": "open",
                       "pnl": val - ps.cost, "ret": val / ps.cost - 1,
                       "R": (last_close[s] - ps.entry_price) / max(ps.entry_price - ps.stop0, 1e-9),
                       "days": (dates[-1] - ps.entry_date).days, "stop_now": ps.tm.stop})

    equity = pd.Series(eq_vals, index=dates, name="equity")
    tdf = pd.DataFrame(trades)
    if bench_df is not None and len(bench_df):
        b = bench_df["Close"].reindex(dates).ffill()
        first = b.first_valid_index()
        # benchmark เริ่มทีหลัง -> เริ่มนับจากวันแรกที่มีข้อมูล โดยตั้งต้นเท่ากับมูลค่าพอร์ตกลยุทธ์ ณ วันนั้น
        bench = b / b[first] * float(equity[first])
        bench.name = "benchmark"
    else:
        bench = benchmark_equal_weight(prep, dates, bt.initial_capital)
    sdf = signal_level_trades(prep, sigs, bt)
    metrics = compute_metrics(equity, tdf, bt)
    metrics["bench"] = compute_metrics(bench, pd.DataFrame(), bt, equity_only=True)
    metrics["signals"] = trade_stats(sdf)
    return Result(equity, tdf, sdf, metrics, yearly_table(equity, bench), bench, per_symbol_table(sdf, prep),
                  {s: (str(pr.dates[0].date()), str(pr.dates[-1].date())) for s, pr in prep.items()})


def benchmark_equal_weight(prep, dates, cap):
    """Buy & Hold ถัวเท่ากันทุกตัวที่มีข้อมูลในวันนั้น (รีบาลานซ์รายวัน)"""
    rets = pd.DataFrame({s: pd.Series(pr.c, index=pr.dates).pct_change() for s, pr in prep.items()}).reindex(dates)
    r = rets.mean(axis=1, skipna=True).fillna(0.0)
    return (1 + r).cumprod() * cap


def trade_stats(t: pd.DataFrame) -> dict:
    if t is None or len(t) == 0:
        return {"trades": 0}
    w = t[t["ret"] > 0]
    lo = t[t["ret"] <= 0]
    gp = w["ret"].sum()
    gl = -lo["ret"].sum()
    return {
        "trades": int(len(t)),
        "win_rate": float(len(w) / len(t)),
        "avg_win": float(w["ret"].mean()) if len(w) else 0.0,
        "avg_loss": float(lo["ret"].mean()) if len(lo) else 0.0,
        "profit_factor": float(gp / gl) if gl > 0 else float("inf"),
        "expectancy": float(t["ret"].mean()),
        "avg_R": float(t["R"].mean()),
        "median_days": float(t["days"].median()),
        "best": float(t["ret"].max()),
        "worst": float(t["ret"].min()),
    }


def compute_metrics(equity: pd.Series, trades: pd.DataFrame, bt: BTConfig, equity_only=False) -> dict:
    eq = equity.dropna()
    if len(eq) < 2:
        return {}
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    total = eq.iloc[-1] / eq.iloc[0] - 1
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1 if years > 0 else 0
    dr = eq.pct_change().dropna()
    sharpe = dr.mean() / dr.std() * np.sqrt(252) if dr.std() > 0 else 0
    neg = dr[dr < 0]
    sortino = dr.mean() / neg.std() * np.sqrt(252) if len(neg) and neg.std() > 0 else 0
    dd = eq / eq.cummax() - 1
    m = {"start": str(eq.index[0].date()), "end": str(eq.index[-1].date()), "years": round(years, 1),
         "final": float(eq.iloc[-1]), "total_return": float(total), "cagr": float(cagr),
         "max_dd": float(dd.min()), "sharpe": float(sharpe), "sortino": float(sortino),
         "mar": float(cagr / abs(dd.min())) if dd.min() < 0 else 0.0}
    if not equity_only:
        m.update(trade_stats(trades))
    return m


def yearly_table(equity: pd.Series, bench: pd.Series) -> pd.DataFrame:
    def yr(s):
        s = s.dropna()
        y = s.groupby(s.index.year).last()
        first = s.iloc[0]
        prev = y.shift(1).fillna(first)
        return y / prev - 1
    def ydd(s):
        s = s.dropna()
        return s.groupby(s.index.year).apply(lambda x: (x / x.cummax() - 1).min())
    return pd.DataFrame({"strategy": yr(equity), "benchmark": yr(bench), "strategy_maxdd": ydd(equity)})


def per_symbol_table(sdf: pd.DataFrame, prep) -> pd.DataFrame:
    rows = []
    for s, pr in prep.items():
        t = sdf[sdf["symbol"] == s] if len(sdf) else sdf
        st = trade_stats(t)
        years = (pr.dates[-1] - pr.dates[0]).days / 365.25
        bh = (pr.c[-1] / pr.c[0]) ** (1 / years) - 1 if years > 0 else 0
        comp = float((1 + t["ret"]).prod() - 1) if len(t) else 0.0
        rows.append({"symbol": s, "from": str(pr.dates[0].date()), "to": str(pr.dates[-1].date()),
                     "years": round(years, 1), "trades": st.get("trades", 0), "win_rate": st.get("win_rate", 0),
                     "profit_factor": st.get("profit_factor", 0), "avg_ret": st.get("expectancy", 0),
                     "avg_R": st.get("avg_R", 0), "compound_all_signals": comp, "buyhold_cagr": bh})
    return pd.DataFrame(rows).sort_values("profit_factor", ascending=False)


def decade_table(trades: pd.DataFrame) -> pd.DataFrame:
    if trades is None or len(trades) == 0:
        return pd.DataFrame()
    t = trades.copy()
    t["decade"] = (pd.to_datetime(t["entry_date"]).dt.year // 10 * 10).astype(str) + "s"
    rows = []
    for dec, g in t.groupby("decade"):
        st = trade_stats(g)
        rows.append({"decade": dec, **{k: st[k] for k in ("trades", "win_rate", "profit_factor", "expectancy", "avg_R")}})
    return pd.DataFrame(rows)
