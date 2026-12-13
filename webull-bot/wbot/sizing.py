"""ปัดจำนวนหุ้น (หุ้นเต็มตัว หรือ เศษหุ้น)"""
import math

QTY_DECIMALS = 4      # เศษหุ้นละเอียดสุด 0.0001 หุ้น


def round_qty(x: float, fractional: bool) -> float:
    """ปัดลงเสมอ (ไม่ซื้อเกินงบ/ไม่ขายเกินที่มี)"""
    if x <= 0 or math.isnan(x):
        return 0
    if not fractional:
        return int(x)
    f = 10 ** QTY_DECIMALS
    return math.floor(x * f + 1e-9) / f


def fmt_qty(q: float) -> str:
    """แปลงเป็นข้อความสำหรับส่งออเดอร์: 3 -> '3', 0.25 -> '0.25'"""
    s = f"{q:.{QTY_DECIMALS}f}".rstrip("0").rstrip(".")
    return s or "0"


def same_qty(a, b) -> bool:
    return abs(float(a or 0) - float(b or 0)) < 10 ** -QTY_DECIMALS
