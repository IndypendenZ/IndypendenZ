"""ตัวเชื่อม Webull OpenAPI (SDK ทางการ: pip install webull-openapi-python-sdk)

ต้องสมัคร OpenAPI ก่อน: เข้าเว็บ Webull > บัญชี > API Management / OpenAPI > สร้าง App Key + App Secret
(ครั้งแรก SDK จะขอยืนยัน 2FA ในแอป Webull และเก็บ token ไว้ใน conf/token.txt)

ทุกฟังก์ชันที่ส่งคำสั่งจะเช็ก self.live ก่อน ถ้าไม่ใช่โหมด live จะแค่พิมพ์ว่า "จะส่งอะไร" (dry-run)
"""
from __future__ import annotations

import json
import os
import uuid

from .sizing import fmt_qty


class BrokerError(RuntimeError):
    pass


def _find_lists(obj):
    """หา list ของ dict ใน JSON (เพราะรูปแบบ response แต่ละภูมิภาคไม่เหมือนกัน)"""
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            yield obj
        for x in obj:
            yield from _find_lists(x)
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _find_lists(v)


def _first(d: dict, keys, default=None):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


class WebullBroker:
    def __init__(self, region: str, app_key: str, app_secret: str, account_id: str | None,
                 endpoint: str | None = None, live: bool = False, order_api: str = "v3", token_dir: str | None = None, stop_tif: str = "GTC"):
        try:
            from webull.core.client import ApiClient
            from webull.trade.trade_client import TradeClient
        except ImportError as e:  # pragma: no cover
            raise BrokerError("ยังไม่ได้ติดตั้ง SDK: pip install webull-openapi-python-sdk") from e
        if not app_key or not app_secret:
            raise BrokerError("ยังไม่ได้ใส่ WEBULL_APP_KEY / WEBULL_APP_SECRET ในไฟล์ .env")
        self.api = ApiClient(app_key, app_secret, region)
        if endpoint:
            self.api.add_endpoint(region, endpoint)
        if token_dir and hasattr(self.api, "set_token_dir"):
            self.api.set_token_dir(token_dir)
        self.tc = TradeClient(self.api)
        self.live = live
        self.stop_tif = stop_tif
        self.order = self.tc.order_v3 if order_api == "v3" else self.tc.order_v2
        self.account_id = account_id or self._auto_account()

    # ---------- อ่านข้อมูล ----------
    @staticmethod
    def _json(res, what):
        if res is None or getattr(res, "status_code", 0) != 200:
            body = getattr(res, "text", "")
            raise BrokerError(f"{what} ล้มเหลว: HTTP {getattr(res, 'status_code', '?')} {body[:300]}")
        return res.json()

    def account_list(self):
        return self._json(self.tc.account_v2.get_account_list(), "get_account_list")

    def _auto_account(self):
        data = self.account_list()
        for lst in _find_lists(data):
            for a in lst:
                acc = _first(a, ["account_id", "accountId", "id"])
                if acc:
                    return str(acc)
        raise BrokerError(f"หา account_id ไม่เจอ กรุณาใส่ WEBULL_ACCOUNT_ID เอง (ข้อมูลที่ได้: {json.dumps(data)[:300]})")

    def balance_raw(self):
        return self._json(self.tc.account_v2.get_account_balance(self.account_id), "get_account_balance")

    def equity(self) -> float | None:
        data = self.balance_raw()
        keys = ["net_liquidation_value", "total_net_liquidation_value", "net_liquidation", "total_asset",
                "total_assets", "netLiquidation", "totalAsset", "total_market_value_and_cash"]

        def walk(o):
            if isinstance(o, dict):
                for k in keys:
                    if k in o:
                        try:
                            return float(o[k])
                        except (TypeError, ValueError):
                            pass
                for v in o.values():
                    r = walk(v)
                    if r is not None:
                        return r
            elif isinstance(o, list):
                for v in o:
                    r = walk(v)
                    if r is not None:
                        return r
            return None
        return walk(data)

    def positions_raw(self):
        return self._json(self.tc.account_v2.get_account_position(self.account_id), "get_account_position")

    def positions(self) -> dict[str, float]:
        """คืน {symbol: จำนวนหุ้น}"""
        data = self.positions_raw()
        out: dict[str, float] = {}
        for lst in _find_lists(data):
            for p in lst:
                sym = _first(p, ["symbol", "ticker", "disSymbol"])
                if isinstance(sym, dict):
                    sym = _first(sym, ["symbol", "disSymbol"])
                qty = _first(p, ["quantity", "qty", "position", "holding_quantity", "total_quantity"])
                if sym and qty is not None:
                    try:
                        q = float(qty)
                    except (TypeError, ValueError):
                        continue
                    if q:
                        out[str(sym).upper()] = q
        return out

    def order_detail(self, client_order_id: str):
        return self._json(self.order.get_order_detail(self.account_id, client_order_id), "get_order_detail")

    def order_status(self, client_order_id: str) -> str:
        try:
            d = self.order_detail(client_order_id)
        except BrokerError:
            return "UNKNOWN"
        for lst in [[d]] + list(_find_lists(d)):
            for o in lst:
                st = _first(o, ["status", "order_status", "orderStatus"])
                if st:
                    return str(st).upper()
        return "UNKNOWN"

    # ---------- ส่งคำสั่ง ----------
    def _build(self, order: dict) -> dict:
        return {"combo_type": "NORMAL", "client_order_id": uuid.uuid4().hex, "instrument_type": "EQUITY",
                "market": "US", "support_trading_session": "CORE", "entrust_type": "QTY", **order}

    def preview(self, order: dict):
        """ให้ Webull ตรวจออเดอร์โดยไม่ส่งจริง (preview_order) คืน (ผ่าน?, ข้อความ)"""
        o = self._build(order)
        res = self.order.preview_order(self.account_id, [o])
        ok = getattr(res, "status_code", 0) == 200
        body = res.json() if ok else getattr(res, "text", "")
        return ok, o, body

    def _place(self, order: dict, label: str):
        order = {"combo_type": "NORMAL", "client_order_id": uuid.uuid4().hex, "instrument_type": "EQUITY",
                 "market": "US", "support_trading_session": "CORE", "entrust_type": "QTY", **order}
        if not self.live:
            print(f"   [DRY-RUN] {label}: {json.dumps(order)}")
            return order["client_order_id"]
        res = self.order.place_order(self.account_id, [order])
        self._json(res, f"place_order {label}")
        print(f"   [LIVE] ส่งแล้ว {label}: id={order['client_order_id']}")
        return order["client_order_id"]

    def buy_limit(self, symbol: str, qty: int, limit_price: float):
        return self._place({"symbol": symbol, "order_type": "LIMIT", "limit_price": f"{limit_price:.2f}",
                            "quantity": fmt_qty(qty), "side": "BUY", "time_in_force": "DAY"},
                           f"BUY LIMIT {symbol} x{fmt_qty(qty)} @ {limit_price:.2f}")

    def sell_market(self, symbol: str, qty: int):
        return self._place({"symbol": symbol, "order_type": "MARKET", "quantity": fmt_qty(qty),
                            "side": "SELL", "time_in_force": "DAY"}, f"SELL MARKET {symbol} x{fmt_qty(qty)}")

    def place_stop(self, symbol: str, qty: int, stop_price: float):
        return self._place({"symbol": symbol, "order_type": "STOP_LOSS", "stop_price": f"{stop_price:.2f}",
                            "quantity": fmt_qty(qty), "side": "SELL", "time_in_force": self.stop_tif,
                            "trigger_price_type": "PRICE"}, f"STOP {symbol} x{fmt_qty(qty)} @ {stop_price:.2f}")

    def replace_stop(self, client_order_id: str, qty: int, stop_price: float):
        body = [{"client_order_id": client_order_id, "stop_price": f"{stop_price:.2f}", "quantity": fmt_qty(qty)}]
        if not self.live:
            print(f"   [DRY-RUN] ยก STOP id={client_order_id[:8]} -> {stop_price:.2f}")
            return
        self._json(self.order.replace_order(self.account_id, body), "replace_order")
        print(f"   [LIVE] ยก stop แล้ว -> {stop_price:.2f}")

    def cancel(self, client_order_id: str):
        if not self.live:
            print(f"   [DRY-RUN] ยกเลิกออเดอร์ id={client_order_id[:8]}")
            return
        self._json(self.order.cancel_order(self.account_id, client_order_id), "cancel_order")


def from_env(cfg: dict, live: bool) -> WebullBroker:
    w = cfg.get("webull", {})
    return WebullBroker(
        region=os.getenv("WEBULL_REGION", w.get("region", "us")),
        app_key=os.getenv("WEBULL_APP_KEY", ""),
        app_secret=os.getenv("WEBULL_APP_SECRET", ""),
        account_id=os.getenv("WEBULL_ACCOUNT_ID") or None,
        endpoint=os.getenv("WEBULL_ENDPOINT") or w.get("endpoint") or None,
        live=live,
        order_api=w.get("order_api", "v3"),
        token_dir=w.get("token_dir"),
        stop_tif=w.get("stop_time_in_force", "GTC"),
    )
