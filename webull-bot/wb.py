#!/usr/bin/env python3
"""Webull Swing Bot - RSI + Trendline Breakout/Fall back + Trailing Stop (TF Day)

คำสั่ง:
  python wb.py backtest            ทดสอบย้อนหลังไกลสุดเท่าที่มีข้อมูล -> reports/backtest.html
  python wb.py scan                ดูสถานะหุ้นใน watchlist วันนี้
  python wb.py screen              เช็กพื้นฐานหุ้นใน watchlist
  python wb.py check               ทดสอบเชื่อมต่อ Webull (อ่านบัญชี/พอร์ต อย่างเดียว)
  python wb.py preview AAPL --usd 10   ให้ Webull ตรวจออเดอร์เศษหุ้นตัวอย่าง (ไม่ส่งจริง)
  python wb.py run                 รันบอท 1 รอบแบบ DRY-RUN (ไม่ส่งออเดอร์จริง)
  python wb.py run --live          ส่งออเดอร์จริง (ต้องตั้ง webull.allow_live: true ใน config.yaml ด้วย)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
os.chdir(HERE)
sys.path.insert(0, str(HERE))


def load_env(path=".env"):
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if v and k not in os.environ:
            os.environ[k] = v


def load_cfg(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def cmd_backtest(cfg, a):
    from wbot import data as D
    from wbot.backtest import BTConfig, run_portfolio
    from wbot.report import write_report
    from wbot.strategy import Params

    p = Params.from_dict(cfg.get("strategy"))
    pf, bc = cfg.get("portfolio", {}), cfg.get("backtest", {})
    bt = BTConfig(initial_capital=float(bc.get("initial_capital", 100000)),
                  risk_per_trade=float(pf.get("risk_per_trade", 0.02)),
                  max_position_pct=float(pf.get("max_position_pct", 0.15)),
                  max_positions=int(pf.get("max_positions", 10)),
                  fee_pct=float(bc.get("fee_pct", 0.001)), slippage_pct=float(bc.get("slippage_pct", 0.0005)),
                  max_gap=float(pf.get("max_gap", 0.03)), start=a.start, end=a.end,
                  fractional=bool(pf.get("fractional", False)),
                  min_order_usd=float(pf.get("min_order_usd", 5.0 if pf.get("fractional") else 0.0)))
    if a.capital:
        bt.initial_capital = a.capital
    syms = a.symbols or cfg["watchlist"]
    data_dir = a.data_dir or cfg.get("data_dir")
    data = D.load_many([s.upper() for s in syms], data_dir, refresh=a.refresh)
    if not data:
        sys.exit("ไม่มีข้อมูลให้ทดสอบ")
    bench = None
    bsym = a.benchmark or bc.get("benchmark")
    if bsym:
        try:
            bench = D.load(bsym, data_dir, refresh=a.refresh)
        except Exception as e:  # noqa: BLE001
            print(f"[warn] โหลด benchmark {bsym} ไม่ได้ ({e}) ใช้ Buy&Hold ถัวเท่ากันแทน")
    if bench is not None and bt.start is None and a.since_benchmark:
        bt.start = str(bench.index[0].date())
    print("กำลังทดสอบ...")
    res = run_portfolio(data, p, bt, bench_df=bench)
    m, b, s = res.metrics, res.metrics["bench"], res.metrics["signals"]
    print(f"\nช่วง {m['start']} -> {m['end']} ({m['years']} ปี)")
    print(f"กลยุทธ์ : CAGR {m['cagr']:.2%}  MaxDD {m['max_dd']:.1%}  Sharpe {m['sharpe']:.2f}  "
          f"เทรด {m['trades']}  win {m['win_rate']:.1%}  PF {m['profit_factor']:.2f}")
    print(f"Benchmark: CAGR {b['cagr']:.2%}  MaxDD {b['max_dd']:.1%}  Sharpe {b['sharpe']:.2f}")
    print(f"ทุกสัญญาณ: {s['trades']} ไม้ win {s['win_rate']:.1%} PF {s['profit_factor']:.2f} เฉลี่ย {s['expectancy']:.2%}/ไม้")
    out = a.out
    write_report(res, p.to_dict(), bt.__dict__, out, title="Backtest: RSI + Trendline Breakout/Fall back + Trailing Stop (Day)")
    res.trades.to_csv(Path(out).with_suffix(".trades.csv"), index=False)
    res.signal_trades.to_csv(Path(out).with_suffix(".signals.csv"), index=False)
    print(f"\nรายงาน: {out}")


def cmd_scan(cfg, a):
    from wbot.bot import scan
    scan(cfg)


def cmd_screen(cfg, a):
    from wbot.fundamentals import fetch, evaluate
    rules = cfg.get("fundamentals", {}).get("rules")
    for s in a.symbols or cfg["watchlist"]:
        try:
            f = fetch(s)
            ok, why = evaluate(f, rules)
            g = lambda k: f.get(k)  # noqa: E731
            pct = lambda v: "-" if v is None else f"{v:.0%}"  # noqa: E731
            print(f"{'ผ่าน ' if ok else 'ไม่ผ่าน'} {s:6s} cap {g('market_cap_b') or 0:7.0f}B  rev {pct(g('revenue_growth')):>5}  "
                  f"GM {pct(g('gross_margin')):>4}  OPM {pct(g('operating_margin')):>4}  ROE {pct(g('roe')):>5}  "
                  f"D/E {g('debt_to_equity') or 0:5.0f}  {'; '.join(why)}")
        except Exception as e:  # noqa: BLE001
            print(f"error  {s}: {e}")


def cmd_check(cfg, a):
    from wbot.broker import from_env
    b = from_env(cfg, live=False)
    print("account_id:", b.account_id)
    print("balance:", json.dumps(b.balance_raw(), indent=1)[:2000])
    print("positions(raw):", json.dumps(b.positions_raw(), indent=1)[:2000])
    print("positions(parsed):", b.positions())
    print("equity(parsed):", b.equity())


def cmd_preview(cfg, a):
    """ให้ Webull ตรวจออเดอร์ตัวอย่าง (ไม่ส่งจริง) เพื่อดูว่าบัญชีรับเศษหุ้น / stop ของเศษหุ้นได้ไหม"""
    from wbot.broker import from_env
    from wbot import data as D
    from wbot.sizing import round_qty, fmt_qty
    b = from_env(cfg, live=False)
    sym = a.symbol.upper()
    px = float(D.load(sym, cfg.get("data_dir"))["Close"].iloc[-1])
    q = round_qty(a.usd / px, True)
    lim = round(px * 0.9, 2)                     # ราคาต่ำกว่าตลาด 10% กันพลาดถ้าเผลอส่งจริง
    wsym = sym.replace("-", ".")
    tests = [
        ("ซื้อเศษหุ้น LIMIT DAY", {"symbol": wsym, "order_type": "LIMIT", "limit_price": f"{lim:.2f}",
                                  "quantity": fmt_qty(q), "side": "BUY", "time_in_force": "DAY"}),
        ("ขายเศษหุ้น MARKET DAY", {"symbol": wsym, "order_type": "MARKET", "quantity": fmt_qty(q),
                                   "side": "SELL", "time_in_force": "DAY"}),
    ]
    for tif in ("GTC", "DAY"):
        tests.append((f"STOP เศษหุ้น {tif}", {"symbol": wsym, "order_type": "STOP_LOSS", "stop_price": f"{lim:.2f}",
                                            "quantity": fmt_qty(q), "side": "SELL", "time_in_force": tif,
                                            "trigger_price_type": "PRICE"}))
    print(f"{sym} ราคาล่าสุด ~{px:.2f} -> ทดสอบ {fmt_qty(q)} หุ้น (~${a.usd:.0f}) ด้วย preview_order (ไม่ส่งจริง)\n")
    for name, o in tests:
        try:
            ok, _, body = b.preview(o)
            print(f"{'ผ่าน  ' if ok else 'ไม่ผ่าน'} {name}: {json.dumps(body, ensure_ascii=False)[:300]}")
        except Exception as e:  # noqa: BLE001
            print(f"error  {name}: {e}")
    print("\nถ้า STOP GTC ไม่ผ่านแต่ DAY ผ่าน -> ตั้ง webull.stop_time_in_force: DAY ใน config.yaml "
          "(บอทจะวาง stop ใหม่ทุกวันเองในรอบ 09:15 / 10:00)")


def cmd_run(cfg, a):
    from wbot.bot import run, log
    live = bool(a.live)
    if live and not cfg.get("webull", {}).get("allow_live"):
        sys.exit("ปฏิเสธ: ต้องตั้ง webull.allow_live: true ใน config.yaml ก่อนใช้ --live")
    broker = None
    if os.getenv("WEBULL_APP_KEY"):
        from wbot.broker import from_env
        try:
            broker = from_env(cfg, live=live)
        except Exception as e:  # noqa: BLE001
            if live:
                sys.exit(f"เชื่อมต่อ Webull ไม่ได้: {e}")
            log(f"[warn] เชื่อมต่อ Webull ไม่ได้ ({e}) -> dry-run แบบไม่มีโบรกเกอร์")
    elif live:
        sys.exit("ไม่มี WEBULL_APP_KEY ในไฟล์ .env")
    run(cfg, live=live, broker=broker)


def main():
    load_env()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.yaml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backtest")
    b.add_argument("--symbols", nargs="*")
    b.add_argument("--data-dir", help="โฟลเดอร์ CSV ของคุณเอง (ไม่ใส่ = ดึงจาก Yahoo ย้อนสุด)")
    b.add_argument("--start")
    b.add_argument("--end")
    b.add_argument("--benchmark")
    b.add_argument("--since-benchmark", action="store_true", help="เริ่มทดสอบตั้งแต่วันที่ benchmark มีข้อมูล")
    b.add_argument("--refresh", action="store_true", help="บังคับโหลดข้อมูลใหม่")
    b.add_argument("--out", default="reports/backtest.html")
    b.add_argument("--capital", type=float, help="เงินต้นที่ใช้ทดสอบ (ทับค่าใน config)")
    sc = sub.add_parser("screen")
    sc.add_argument("--symbols", nargs="*")
    sub.add_parser("scan")
    sub.add_parser("check")
    pv = sub.add_parser("preview")
    pv.add_argument("symbol", nargs="?", default="AAPL")
    pv.add_argument("--usd", type=float, default=10.0)
    r = sub.add_parser("run")
    r.add_argument("--live", action="store_true")
    a = ap.parse_args()
    cfg = load_cfg(a.config)
    {"backtest": cmd_backtest, "scan": cmd_scan, "screen": cmd_screen, "check": cmd_check, "preview": cmd_preview, "run": cmd_run}[a.cmd](cfg, a)


if __name__ == "__main__":
    main()
