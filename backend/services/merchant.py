"""Seller analytics use local orders, verified settlement snapshots and explicit costs."""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING
import json
import math

from db import get_connection, query
from services.exchange_rate_service import get_settings
from services.orders import money, settlement
from services.work_queue import now


def integer(value, minimum=0, maximum=10000000):
    if not str(value).isdecimal() or not minimum <= int(value) <= maximum:
        raise ValueError(f"请输入 {minimum} 至 {maximum} 的整数")
    return int(value)


def required(value, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("请核对必填项和文本长度")
    return value.strip()


def floor(rule, currency, exchange):
    if rule["margin"] is None:
        return None
    if rule["purchase"] is None or rule["freight"] is None:
        raise ValueError("请补齐 SKU 成本")
    if currency not in ("RUB", "CNY") or (currency == "RUB" and not exchange):
        raise ValueError("利润保护需要人民币或卢布店铺及有效汇率")
    landed = Decimal(rule["purchase"]) + Decimal(rule["freight"])
    multiplier = Decimal(str(exchange)) if currency == "RUB" else Decimal(1)
    return (landed * multiplier * 100 / (100 - Decimal(rule["margin"]) - Decimal(rule["fee"]))).quantize(
        Decimal("0.01"), rounding=ROUND_CEILING
    )


def price_guard(store, offers):
    """Load one set of rules per preview or write, even for large batches."""
    rows = query(
        """SELECT r.*,c.purchase,c.freight FROM sku_rules r LEFT JOIN sku_costs c
                  ON c.store_id=r.store_id AND c.sku_key='offer:'||r.offer
                  WHERE r.store_id=? AND r.offer IN (SELECT value FROM json_each(?))
                  AND r.margin IS NOT NULL""",
        (store, json.dumps(list(offers))),
    )
    rules = {row["offer"]: row for row in rows}
    rate = get_settings(required=False)["rate"] if rules else None

    def check(offer, price, currency):
        rule = rules.get(str(offer))
        if rule:
            minimum = floor(rule, currency, rate)
            if Decimal(str(price)) < minimum:
                raise ValueError(f"利润保护：{offer} 最低售价 {minimum} {currency}")

    return check


def save_rule(shop, data):
    pk, offer = shop["id"], required(data.get("offer"))
    threshold, days = integer(data["threshold"]), integer(data["days"], 1, 365)
    fee = money(data["fee"])
    margin = None if data.get("margin") in (None, "") else money(data["margin"])
    if Decimal(fee) + Decimal(margin or 0) >= 100:
        raise ValueError("费率与目标利润率之和必须小于 100%")
    link = str(data.get("link") or "").strip()[:120]
    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute(
            """SELECT 1 FROM online_products WHERE store_id=?
                            AND coalesce(nullif(ozon_offer_id,''),sku)=?""",
            (pk, offer),
        ).fetchone():
            raise ValueError("请先同步在线货号")
        if "costVersion" in data:
            current = conn.execute(
                "SELECT updated FROM sku_costs WHERE store_id=? AND sku_key='offer:'||?", (pk, offer)
            ).fetchone()
            if (current["updated"] if current else None) != data["costVersion"]:
                raise ValueError("成本档案已变化，请刷新后重试")
        if data.get("purchase") is not None or data.get("freight") is not None:
            save_cost(conn, pk, offer, money(data.get("purchase")), money(data.get("freight")))
        cost = conn.execute(
            "SELECT * FROM sku_costs WHERE store_id=? AND sku_key='offer:'||?", (pk, offer)
        ).fetchone()
        if margin is not None:
            if not cost:
                raise ValueError("设置最低利润率前请补齐采购和运费")
            floor(dict(cost, margin=margin, fee=fee), shop["currency"], get_settings(conn, False)["rate"])
        conn.execute(
            """INSERT INTO sku_rules(store_id,offer,threshold,days,margin,fee,link)
                     VALUES(?,?,?,?,?,?,?) ON CONFLICT(store_id,offer) DO UPDATE SET threshold=excluded.threshold,
                     days=excluded.days,margin=excluded.margin,fee=excluded.fee,link=excluded.link,
                     previous_freight=CASE WHEN ? THEN NULL ELSE sku_rules.previous_freight END""",
            (pk, offer, threshold, days, margin, fee, link, data.get("ack") is True),
        )
    return {"offer": offer}


def save_cost(conn, pk, offer, purchase, freight):
    conn.execute(
        """INSERT INTO sku_costs VALUES(?,?,?,?,?) ON CONFLICT(store_id,sku_key) DO UPDATE SET
                 purchase=excluded.purchase,freight=excluded.freight,updated=excluded.updated""",
        (pk, "offer:" + offer, purchase, freight, now()),
    )


def inventory(shop):
    pk = shop["id"]
    offers = query(
        """SELECT o.id,o.title,o.stock,o.price,o.status,coalesce(nullif(o.ozon_offer_id,''),o.sku) offer,
                    o.last_synced_at synced,coalesce(r.threshold,5) threshold,coalesce(r.days,14) days,
                    r.margin,coalesce(r.fee,'0') fee,r.link,r.previous_freight,c.purchase,c.freight,c.updated costVersion
                    FROM online_products o LEFT JOIN sku_rules r ON r.store_id=o.store_id
                    AND r.offer=coalesce(nullif(o.ozon_offer_id,''),o.sku)
                    LEFT JOIN sku_costs c ON c.store_id=o.store_id AND c.sku_key='offer:'||coalesce(nullif(o.ozon_offer_id,''),o.sku)
                    WHERE o.store_id=? ORDER BY o.stock,o.id""",
        (pk,),
    )
    exchange = get_settings(required=False)["rate"]
    today = datetime.now(timezone.utc).date()
    sales = [Counter(), Counter()]
    for p in query(
        """SELECT date(placed) day,products FROM seller_postings WHERE store_id=? AND status!='cancelled'
                      AND date(placed) BETWEEN date('now','-29 days') AND date('now')""",
        (pk,),
    ):
        for item in json.loads(p["products"]):
            key, qty = item.get("offer_id"), item.get("quantity")
            if key and type(qty) is int and qty > 0:
                sales[1][str(key)] += qty
                if date.fromisoformat(p["day"]) >= today - timedelta(days=6):
                    sales[0][str(key)] += qty
    for row in offers:
        key = row["offer"]
        n, m = sales[0][key], sales[1][key]
        speed = max(n / 7, m / 30)
        row.update(
            units=m,
            avg7=round(n / 7, 2),
            avg30=round(m / 30, 2),
            low=row["stock"] <= row["threshold"],
            cover=round(row["stock"] / speed, 1) if speed else None,
            replenish=max(0, row["threshold"] + math.ceil(speed * row["days"]) - row["stock"]),
        )
        try:
            price = floor(row, shop["currency"], exchange)
            breakeven = (
                floor(dict(row, margin=0), shop["currency"], exchange)
                if row["purchase"] is not None
                else None
            )
            actual = Decimal(str(row["price"]))
            row.update(
                minimum=str(price) if price is not None else None,
                breakeven=str(breakeven) if breakeven is not None else None,
                loss=breakeven is not None and actual < breakeven,
                below=price is not None and actual < price,
            )
        except ValueError as exc:
            row.update(below=True, error=str(exc))
    return offers


def purchase(pk, data):
    action = data["action"]
    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if action == "supplier":
            name = required(data.get("name"))
            conn.execute(
                """INSERT INTO purchase_suppliers(store_id,name,contact) VALUES(?,?,?)
                         ON CONFLICT(store_id,name) DO UPDATE SET contact=excluded.contact""",
                (pk, name, str(data.get("contact") or "")[:300]),
            )
        elif action == "order":
            supplier = integer(data["supplier"], 1)
            if not conn.execute(
                "SELECT id FROM purchase_suppliers WHERE store_id=? AND id=?", (pk, supplier)
            ).fetchone():
                raise ValueError("供应商不属于该店铺")
            conn.execute(
                """INSERT INTO purchase_orders(store_id,supplier,offer,quantity,purchase,freight)
                         VALUES(?,?,?,?,?,?)""",
                (
                    pk,
                    supplier,
                    required(data.get("offer")),
                    integer(data["quantity"], 1),
                    money(data["purchase"]),
                    money(data["freight"]),
                ),
            )
        elif action == "receipt":
            row = conn.execute(
                "SELECT * FROM purchase_orders WHERE store_id=? AND id=?", (pk, data["id"])
            ).fetchone()
            qty = integer(data["quantity"], 1)
            if not row or row["received"] != data["expected"] or qty + row["received"] > row["quantity"]:
                raise ValueError("请刷新到货进度，不能重复或超量入库")
            conn.execute("INSERT INTO receipts(po,quantity) VALUES(?,?)", (row["id"], qty))
            conn.execute("UPDATE purchase_orders SET received=received+? WHERE id=?", (qty, row["id"]))
            if data.get("updateCost") is True:
                save_cost(conn, pk, row["offer"], row["purchase"], row["freight"])
        else:
            raise ValueError("采购操作无效")


def purchases(pk):
    return dict(
        suppliers=query("SELECT * FROM purchase_suppliers WHERE store_id=? ORDER BY id DESC", (pk,)),
        orders=query(
            """SELECT p.*,s.name,lag(p.purchase) OVER (PARTITION BY p.offer ORDER BY p.id) prior
                    FROM purchase_orders p JOIN purchase_suppliers s ON s.id=p.supplier WHERE p.store_id=?
                    ORDER BY p.id DESC""",
            (pk,),
        ),
        receipts=query(
            """SELECT r.*,p.offer FROM receipts r JOIN purchase_orders p ON p.id=r.po
                    WHERE p.store_id=? ORDER BY r.id DESC""",
            (pk,),
        ),
    )


def overview(shops, start, end):
    """UTC order cohorts. Report actual verified profit separately from ad spend."""
    reports, links = [], defaultdict(list)
    for shop in shops:
        pk = shop["id"]
        days, volumes = {}, Counter()
        ads = query(
            "SELECT * FROM ad_daily WHERE store_id=? AND day BETWEEN ? AND ? ORDER BY day DESC",
            (pk, start, end),
        )
        for p in query(
            """SELECT p.*,date(placed) day,(SELECT json_group_array(json_object('operation',t.operation,
                       'currency',t.currency,'amount',t.amount)) FROM seller_transactions t
                       WHERE t.posting=p.posting AND t.store_id=p.store_id) ledger FROM seller_postings p
                       WHERE p.store_id=? AND date(placed) BETWEEN ? AND ? ORDER BY placed DESC""",
            (pk, start, end),
        ):
            day = days.setdefault(
                p["day"],
                dict(day=p["day"], count=0, units=0, verified=0, profit=Decimal(0), expense=Decimal(0)),
            )
            day["count"] += 1
            if p["status"] != "cancelled":
                for item in json.loads(p["products"]):
                    qty = item.get("quantity")
                    if type(qty) is int and qty > 0:
                        day["units"] += qty
                        volumes[str(item.get("offer_id") or item.get("sku") or "—")] += qty
            result = settlement(p, json.loads(p["ledger"]))
            if result["profit"] is not None:
                day["verified"] += 1
                day["profit"] += Decimal(result["profit"])
                day["expense"] += Decimal(result["costs"]["ads"])
        for row in query(
            """SELECT r.link,r.offer,o.stock FROM sku_rules r JOIN online_products o
                      ON r.store_id=o.store_id AND r.offer=coalesce(nullif(o.ozon_offer_id,''),o.sku)
                      WHERE r.store_id=? AND r.link<>''""",
            (pk,),
        ):
            links[row["link"]].append(dict(row, shop=shop["alias"]))
        totals = {
            key: sum(d[key] for d in days.values())
            for key in ("count", "verified", "profit", "expense", "units")
        }
        for d in days.values():
            if not d["verified"]:
                d["profit"] = None
        if not totals["verified"]:
            totals["profit"] = None
        spend = sum((Decimal(a["spend"]) for a in ads), Decimal(0))
        revenue = sum((Decimal(a["revenue"]) for a in ads), Decimal(0))
        reports.append(
            dict(
                **totals,
                alias=shop["alias"],
                days=list(days.values()),
                ads=ads,
                spend=str(spend) if ads else None,
                revenue=str(revenue) if ads else None,
                roas=str(round(revenue / spend, 2)) if spend else None,
                best=[dict(offer=k, units=v) for k, v in volumes.most_common(20)],
            )
        )
    return dict(reports=reports, links=[item for rows in links.values() for item in rows])
