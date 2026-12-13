"""สร้างรายงาน backtest เป็นไฟล์ HTML (เปิดด้วยเบราว์เซอร์ได้เลย)"""
from __future__ import annotations

import html
import json
from pathlib import Path

import pandas as pd

from .backtest import Result, decade_table


def _pct(x, d=1):
    try:
        return f"{x * 100:.{d}f}%"
    except (TypeError, ValueError):
        return "-"


def _num(x, d=2):
    try:
        return "∞" if x == float("inf") else f"{x:.{d}f}"
    except (TypeError, ValueError):
        return "-"


def _table(df: pd.DataFrame, fmt: dict) -> str:
    if df is None or len(df) == 0:
        return "<p class=muted>ไม่มีข้อมูล</p>"
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in df.columns)
    rows = []
    for _, r in df.iterrows():
        tds = []
        for c in df.columns:
            v = r[c]
            f = fmt.get(c)
            s = f(v) if f else (str(v.date()) if isinstance(v, pd.Timestamp) else str(v))
            cls = ""
            if f in (_pct,) and isinstance(v, (int, float)):
                cls = " class=pos" if v > 0 else (" class=neg" if v < 0 else "")
            tds.append(f"<td{cls}>{html.escape(s)}</td>")
        rows.append("<tr>" + "".join(tds) + "</tr>")
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"


def write_report(res: Result, params: dict, bt: dict, out_path: str, title: str = "Backtest", notes: list[str] | None = None):
    m, b, s = res.metrics, res.metrics.get("bench", {}), res.metrics.get("signals", {})
    eq = res.equity
    step = max(1, len(eq) // 2500)
    eqs = eq.iloc[::step]
    bns = res.benchmark.reindex(eqs.index)
    dd = (eq / eq.cummax() - 1).iloc[::step]
    bdd = (res.benchmark / res.benchmark.cummax() - 1).reindex(eqs.index)
    chart = {
        "labels": [str(d.date()) for d in eqs.index],
        "eq": [round(float(v), 2) for v in eqs],
        "bn": [None if pd.isna(v) else round(float(v), 2) for v in bns],
        "dd": [round(float(v) * 100, 2) for v in dd],
        "bdd": [None if pd.isna(v) else round(float(v) * 100, 2) for v in bdd],
    }
    yearly = res.yearly.copy()
    yearly.index.name = "year"
    yearly = yearly.reset_index()
    dec = decade_table(res.signal_trades)
    trades = res.trades.copy()
    if len(trades):
        trades = trades.sort_values("entry_date", ascending=False)
        cols = [c for c in ["symbol", "entry_date", "entry", "stop0", "exit_date", "exit", "reason", "ret", "R", "days", "pnl"] if c in trades]
        trades = trades[cols]
    bench_name = "SPY (Buy & Hold)" if res.benchmark.name == "benchmark" else "Buy & Hold ถัวเท่ากันทุกตัว"

    def card(label, a, bb=None):
        return f"<div class=card><div class=lbl>{label}</div><div class=val>{a}</div>" + (f"<div class=sub>{bench_name}: {bb}</div>" if bb is not None else "") + "</div>"

    cards = "".join([
        card("CAGR (ต่อปี)", _pct(m.get("cagr"), 2), _pct(b.get("cagr"), 2)),
        card("Max Drawdown", _pct(m.get("max_dd")), _pct(b.get("max_dd"))),
        card("Sharpe", _num(m.get("sharpe")), _num(b.get("sharpe"))),
        card("MAR (CAGR/MDD)", _num(m.get("mar")), _num(b.get("mar"))),
        card("จำนวนเทรด (พอร์ต)", f"{m.get('trades', 0):,}"),
        card("Win rate", _pct(m.get("win_rate"))),
        card("Profit factor", _num(m.get("profit_factor"))),
        card("กำไรเฉลี่ย/ไม้", _pct(m.get("expectancy"), 2)),
        card("ถือเฉลี่ย (มัธยฐาน)", f"{m.get('median_days', 0):.0f} วัน"),
        card("เงินต้น → เงินสุดท้าย", f"${bt.get('initial_capital', 0):,.0f} → ${m.get('final', 0):,.0f}"),
    ])
    sig_line = (f"ทุกสัญญาณ (ไม่จำกัดเงินทุน): {s.get('trades', 0):,} ไม้ · win {_pct(s.get('win_rate'))} · "
                f"PF {_num(s.get('profit_factor'))} · เฉลี่ย {_pct(s.get('expectancy'), 2)}/ไม้ · "
                f"ไม้ดีสุด {_pct(s.get('best'))} · แย่สุด {_pct(s.get('worst'))}")
    notes_html = "".join(f"<li>{html.escape(n)}</li>" for n in (notes or []))
    ranges = ", ".join(f"{k} ({v[0][:4]}–{v[1][:4]})" for k, v in sorted(res.data_ranges.items()))

    doc = f"""<!DOCTYPE html><html lang="th"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>
<style>
body{{font-family:-apple-system,Segoe UI,Sarabun,sans-serif;background:#0f1115;color:#e6e6e6;margin:0;padding:24px;max-width:1200px;margin:auto}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:17px;margin:28px 0 10px;border-bottom:1px solid #2a2f3a;padding-bottom:6px}}
.muted{{color:#8b93a3;font-size:13px}} .cards{{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px;margin-top:14px}}
.card{{background:#171a21;border:1px solid #262b36;border-radius:10px;padding:12px}} .lbl{{color:#8b93a3;font-size:12px}}
.val{{font-size:20px;font-weight:600;margin-top:4px}} .sub{{color:#8b93a3;font-size:12px;margin-top:4px}}
table{{border-collapse:collapse;width:100%;font-size:13px}} th,td{{padding:5px 8px;border-bottom:1px solid #222733;text-align:right}}
th{{color:#8b93a3;font-weight:500;position:sticky;top:0;background:#0f1115}} td:first-child,th:first-child{{text-align:left}}
.pos{{color:#3fb950}} .neg{{color:#f85149}} .scroll{{max-height:480px;overflow:auto}} .warn{{background:#2a1f0f;border:1px solid #5c4318;border-radius:10px;padding:10px 14px;font-size:13px}}
canvas{{background:#171a21;border-radius:10px;display:block}} code{{background:#1d212b;padding:1px 5px;border-radius:4px}}
</style></head><body>
<h1>{html.escape(title)}</h1>
<div class=muted>ช่วงทดสอบ {m.get('start')} → {m.get('end')} ({m.get('years')} ปี) · หุ้น {len(res.data_ranges)} ตัว · benchmark นับตั้งแต่ {b.get('start')}</div>
<div class=cards>{cards}</div>
<p class=muted>{sig_line}</p>
<h2>มูลค่าพอร์ต (สเกล log)</h2><canvas id=eq style='width:100%;height:360px'></canvas>
<h2>Drawdown (%)</h2><canvas id=dd style='width:100%;height:180px'></canvas>
<h2>ผลรายปี</h2><div class=scroll>{_table(yearly, {'strategy': _pct, 'benchmark': _pct, 'strategy_maxdd': _pct})}</div>
<h2>คุณภาพสัญญาณแยกตามทศวรรษ (ทุกสัญญาณ)</h2>{_table(dec, {'win_rate': _pct, 'profit_factor': _num, 'expectancy': lambda v: _pct(v, 2), 'avg_R': _num})}
<h2>แยกรายหุ้น (ทุกสัญญาณ)</h2><div class=scroll>{_table(res.per_symbol, {'win_rate': _pct, 'profit_factor': _num, 'avg_ret': lambda v: _pct(v, 2), 'avg_R': _num, 'compound_all_signals': _pct, 'buyhold_cagr': _pct})}</div>
<h2>รายการเทรดในพอร์ต (ล่าสุดก่อน)</h2><div class=scroll>{_table(trades, {'entry': lambda v: _num(v), 'stop0': lambda v: _num(v), 'exit': lambda v: _num(v), 'ret': _pct, 'R': _num, 'pnl': lambda v: f'{v:,.0f}'})}</div>
<h2>ข้อควรระวัง</h2><div class=warn><ul>{notes_html}
<li>ผลในอดีตไม่รับประกันอนาคต · หุ้นที่เลือกวันนี้ว่า "พื้นฐานดี" คือหุ้นที่รอดและโตมาแล้ว (survivorship bias) ผลจริงมักแย่กว่า backtest</li>
<li>จำลองค่าธรรมเนียม {_pct(bt.get('fee_pct'), 2)}/ข้าง + slippage {_pct(bt.get('slippage_pct'), 2)} · ซื้อที่ราคาเปิดวันถัดจากสัญญาณ · ไม่ซื้อถ้าเปิด gap เกิน {_pct(bt.get('max_gap'))}</li></ul></div>
<h2>พารามิเตอร์</h2><pre class=muted>{html.escape(json.dumps({'strategy': params, 'portfolio': bt}, indent=2, ensure_ascii=False))}</pre>
<p class=muted>ข้อมูล: {html.escape(ranges)}</p>
<script>
const D={json.dumps(chart)};
function draw(id, series, log, unit){{
 const cv=document.getElementById(id), dpr=window.devicePixelRatio||1, W=cv.clientWidth, H=cv.clientHeight;
 cv.width=W*dpr; cv.height=H*dpr; const g=cv.getContext('2d'); g.scale(dpr,dpr);
 const L=64,R=12,T=26,B=24, n=D.labels.length; let lo=Infinity, hi=-Infinity;
 const f=v=>log?Math.log10(v):v;
 series.forEach(s=>s.d.forEach(v=>{{if(v!==null&&(!log||v>0)){{lo=Math.min(lo,f(v));hi=Math.max(hi,f(v));}}}}));
 if(hi===lo)hi=lo+1; const X=i=>L+(W-L-R)*i/(n-1), Y=v=>T+(H-T-B)*(1-(f(v)-lo)/(hi-lo));
 g.font='11px sans-serif'; g.fillStyle='#888'; g.strokeStyle='#262b36';
 for(let k=0;k<=5;k++){{const fv=lo+(hi-lo)*k/5, y=T+(H-T-B)*(1-k/5), v=log?Math.pow(10,fv):fv;
  g.beginPath();g.moveTo(L,y);g.lineTo(W-R,y);g.stroke();
  g.fillText(unit==='%'?v.toFixed(0)+'%':(v>=1e6?(v/1e6).toFixed(1)+'M':v>=1e3?(v/1e3).toFixed(0)+'k':v.toFixed(0)),4,y+4);}}
 const yrs=[...new Set(D.labels.map(x=>x.slice(0,4)))], stepY=Math.ceil(yrs.length/14);
 let lastY=''; D.labels.forEach((x,i)=>{{const y=x.slice(0,4); if(y!==lastY){{lastY=y; if((+y)%stepY===0)g.fillText(y,X(i)-12,H-6);}}}});
 series.forEach((s,si)=>{{g.strokeStyle=s.c; g.lineWidth=s.w; g.beginPath(); let on=false;
  s.d.forEach((v,i)=>{{if(v===null||(log&&v<=0)){{on=false;return;}} if(!on){{g.moveTo(X(i),Y(v));on=true;}} else g.lineTo(X(i),Y(v));}}); g.stroke();
  g.fillStyle=s.c; g.fillRect(L+si*170,6,14,3); g.fillStyle='#ccc'; g.fillText(s.n,L+si*170+20,11);}});
}}
const BN='{bench_name}';
function render(){{draw('eq',[{{n:'กลยุทธ์',d:D.eq,c:'#4f8cff',w:1.6}},{{n:BN,d:D.bn,c:'#9a9a9a',w:1}}],true,'$');
 draw('dd',[{{n:'กลยุทธ์',d:D.dd,c:'#f85149',w:1.2}},{{n:BN,d:D.bdd,c:'#9a9a9a',w:1}}],false,'%');}}
render(); window.addEventListener('resize',render);
</script></body></html>"""
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(doc, encoding="utf-8")
    return out_path
