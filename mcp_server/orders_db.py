"""訂單系統（模擬企業 ERP/OMS）。資料存在 SQLite，啟動時若為空就 seed。"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path

REFUND_WINDOW_DAYS = 7

SEED = [
    # order_id, customer, phone, address, items, amount, status, delivered_days_ago, installed
    ("CH240001", "王小明", "0912345678", "台北市大安區復興南路一段 100 號", "LED 護眼檯燈 x1", 890, "已送達", 3, 0),
    ("CH240002", "陳美玲", "0922335678", "新北市板橋區文化路二段 50 號", "無線吸塵器 X9 x1", 6990, "已送達", 2, 0),
    ("CH240003", "林志豪", "0933111222", "台中市西屯區台灣大道三段 99 號", "變頻冷氣 5kW（含安裝）x1", 32900, "已送達", 5, 1),
    ("CH240004", "張雅婷", "0955666777", "高雄市苓雅區四維三路 2 號", "氣炸鍋 6L x1", 2490, "已出貨", None, 0),
    ("CH240005", "黃建國", "0988777666", "桃園市中壢區中大路 300 號", "快煮壺 x1", 1290, "處理中", None, 0),
    ("CH240006", "李佩珊", "0910101010", "台南市東區大學路 1 號", "除濕機 12L x1", 8990, "已送達", 20, 0),
]


class OrdersDB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        c = self.conn
        c.execute("""CREATE TABLE IF NOT EXISTS orders(order_id TEXT PRIMARY KEY, customer TEXT, phone TEXT,
                     address TEXT, items TEXT, amount INTEGER, status TEXT, delivered_at TEXT, installed INTEGER)""")
        c.execute("""CREATE TABLE IF NOT EXISTS refunds(refund_id TEXT PRIMARY KEY, order_id TEXT, amount INTEGER,
                     reason TEXT, approved_by TEXT, approval_id TEXT UNIQUE, created_at TEXT)""")
        if c.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0:
            self.seed()

    def seed(self) -> None:
        now = datetime.now()
        rows = []
        for oid, cust, phone, addr, items, amt, status, days, inst in SEED:
            d = (now - timedelta(days=days)).strftime("%Y-%m-%d") if days is not None else None
            rows.append((oid, cust, phone, addr, items, amt, status, d, inst))
        self.conn.execute("DELETE FROM orders")
        self.conn.execute("DELETE FROM refunds")
        self.conn.executemany("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?)", rows)
        self.conn.commit()

    def get(self, order_id: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM orders WHERE order_id=?", (order_id.upper(),)).fetchone()
        if not r:
            return None
        o = dict(r)
        o["refund_eligible"], o["refund_reason"] = self._eligibility(o)
        o.pop("installed", None)
        return o

    def _eligibility(self, o: dict) -> tuple[bool, str]:
        if o["status"] == "已退款":
            return False, "此訂單已完成退款"
        if o["status"] != "已送達" or not o["delivered_at"]:
            return False, "商品尚未送達，若不需要可申請取消訂單或拒收"
        if o.get("installed"):
            return False, "已由技師完成安裝之空調與大型家電不適用猶豫期退貨"
        days = (datetime.now() - datetime.strptime(o["delivered_at"], "%Y-%m-%d")).days
        if days > REFUND_WINDOW_DAYS:
            return False, f"已超過到貨 {REFUND_WINDOW_DAYS} 天猶豫期（到貨已 {days} 天），如有瑕疵可申請保固維修"
        return True, f"到貨第 {days} 天，在猶豫期內"

    def find_refund(self, approval_id: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM refunds WHERE approval_id=?", (approval_id,)).fetchone()
        return {**dict(r), "idempotent_replay": True} if r else None

    def create_refund(self, order_id: str, amount: int, reason: str, approved_by: str, approval_id: str) -> dict:
        dup = self.conn.execute("SELECT * FROM refunds WHERE approval_id=?", (approval_id,)).fetchone()
        if dup:  # 冪等：同一個核准只會退款一次（續跑重送也安全）
            return {**dict(dup), "idempotent_replay": True}
        rid = "R" + uuid.uuid4().hex[:8].upper()
        now = datetime.now().isoformat(timespec="seconds")
        self.conn.execute("INSERT INTO refunds VALUES(?,?,?,?,?,?,?)",
                          (rid, order_id, amount, reason, approved_by, approval_id, now))
        self.conn.execute("UPDATE orders SET status='已退款' WHERE order_id=?", (order_id,))
        self.conn.commit()
        return {"refund_id": rid, "order_id": order_id, "amount": amount, "approved_by": approved_by, "created_at": now}

    def cancel(self, order_id: str) -> dict:
        self.conn.execute("UPDATE orders SET status='已取消' WHERE order_id=?", (order_id,))
        self.conn.commit()
        return {"order_id": order_id, "status": "已取消"}
