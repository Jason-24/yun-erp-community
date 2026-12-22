"""FBS operations. Reserve writes before dispatch and do not retry missing receipts."""

from collections import Counter
from contextlib import closing
from datetime import date
from decimal import Decimal
import json
from urllib.parse import urlsplit

from db import get_connection, query, execute
from services.merchant import integer, required
from services.orders import settlement
from services.ozon_api import _call_ozon_api, OzonAPIError
from utils.security import decrypt_secret


def credentials(shop):
    client = shop.get("client_id") or shop["store_id"]
    key = decrypt_secret(shop.get("api_key"))
    if not client or not key:
        raise ValueError("请先配置店铺凭证")
    return str(client), key


def dispatch(shop, ref, action, snapshot, path, body):
    """A rejected request can be corrected. Timeouts remain held until platform verification."""
    params = (shop["id"], ref, action, snapshot)
    auth = credentials(shop)
    with closing(get_connection()) as conn, conn:
        if not conn.execute(
            """INSERT OR IGNORE INTO fulfillment(store_id,posting,action,snapshot,outcome)
                              VALUES(?,?,?,?,'pending')""",
            params,
        ).rowcount:
            raise ValueError("相同操作已提交，请同步平台状态，避免重复操作")
    match = " WHERE store_id=? AND posting=? AND action=? AND snapshot=?"
    try:
        result = _call_ozon_api(path, body, *auth)
    except OzonAPIError as exc:
        if exc.status_code in (400, 401, 403, 404, 422, 429):
            execute("DELETE FROM fulfillment" + match, params)
            raise ValueError(exc.message) from exc
        raise ValueError("回执未知，请在 Ozon 核对，不会自动重发") from exc
    payload = result.get("result", result)
    if payload is False or result.get("error") or result.get("errors"):
        raise ValueError("未获成功回执，请在 Ozon 核对")
    if action == "pack":
        try:
            after = _call_ozon_api("/v3/posting/fbs/get", dict(posting_number=ref), *auth)["result"]
        except (OzonAPIError, KeyError) as exc:
            raise ValueError("打包回执待核对，请重新同步订单") from exc
        if after.get("posting_number") != ref:
            raise ValueError("未能核对包裹号，请同步订单")
        if after.get("substatus") == "ship_failed":
            execute("DELETE FROM fulfillment" + match, params)
            raise ValueError("平台打包失败，请检查商品要求后再操作")
        if after.get("status") not in ("awaiting_deliver", "delivering", "driver_pickup", "delivered"):
            raise ValueError("已提交，平台仍在处理，请稍后同步核对")
    if action == "cancel" and payload is not True:
        raise ValueError("未收到取消确认，请同步核对")
    if action == "create":
        ident = payload.get("carriage_id") or payload.get("id") if isinstance(payload, dict) else payload
        if not str(ident).isdecimal() or int(ident) <= 0:
            raise ValueError("未返回发运单号，请到平台核对")
        outcome = str(ident)
    else:
        outcome = "accepted"
    execute("UPDATE fulfillment SET outcome=?" + match, (outcome, *params))
    return outcome


def shipment(shop, data):
    action, pk = data["action"], shop["id"]
    auth = credentials(shop)
    if action == "labelFile":
        result = _call_ozon_api(
            "/v2/posting/fbs/package-label/get", {"task_id": integer(data["task"], 1, 10**20)}, *auth
        )
        result = result.get("result", result)
        url = result.get("file_url") or ""
        if url and (urlsplit(url).scheme != "https" or not urlsplit(url).hostname):
            raise ValueError("无效的面单地址")
        return dict(url=url, status=result.get("status"), error=result.get("error"))
    if action in ("create", "approve"):
        ident = integer(data["number"], 1, 10**20)
        if action == "create":
            depart = date.fromisoformat(data["date"]).isoformat()
            body = dict(delivery_method_id=ident, departure_date=depart + "T00:00:00Z")
            snapshot = depart
        else:
            body, snapshot = dict(carriage_id=ident), "approve"
        return dict(result=dispatch(shop, str(ident), action, snapshot, "/v1/carriage/" + action, body))
    ids = data.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 50 or any(type(i) is not int for i in ids):
        raise ValueError("请选择 1 至 50 个 FBS 包裹")
    rows = query(
        """SELECT * FROM seller_postings WHERE store_id=? AND scheme='FBS'
                    AND id IN (SELECT value FROM json_each(?))""",
        (pk, json.dumps(ids)),
    )
    if len(rows) != len(ids):
        raise ValueError("仅可操作同店铺的 FBS 包裹")
    if action == "labels":
        result = _call_ozon_api(
            "/v3/posting/fbs/package-label/create", {"posting_numbers": [p["posting"] for p in rows]}, *auth
        )
        tasks = result.get("tasks") or (result.get("result") or {}).get("tasks")
        if not tasks:
            raise ValueError("未收到面单任务号")
        return dict(tasks=[str(t["task_id"]) for t in tasks])
    if action not in ("confirm", "pack", "cancel"):
        raise ValueError("无效的操作")
    results = []
    for row in rows:
        ref = row["posting"]
        try:
            live = _call_ozon_api("/v3/posting/fbs/get", dict(posting_number=ref), *auth)["result"]
            if live.get("posting_number") != ref or live.get("status") != row["status"]:
                raise ValueError("状态已改变，先同步订单")
            if action == "confirm":
                if row["status"] not in ("awaiting_approve", "awaiting_packaging", "awaiting_verification"):
                    raise ValueError("当前状态不可确认")
                execute(
                    """INSERT OR REPLACE INTO fulfillment(store_id,posting,action,snapshot,outcome)
                         VALUES(?,?,'confirm',?,'checked')""",
                    (pk, ref, row["products"]),
                )
                result = "已核对并在本机接单"
            elif action == "cancel":
                reason = integer(data.get("reason"), 1)
                body = dict(
                    posting_number=ref,
                    cancel_reason_id=reason,
                    cancel_reason_message=required(data.get("message"), 500),
                )
                result = dispatch(shop, ref, action, row["status"], "/v2/posting/fbs/cancel", body)
            else:
                if row["status"] != "awaiting_packaging":
                    raise ValueError("仅可打包待打包订单")

                def lines(items):
                    return sorted((integer(v["sku"], 1, 10**20), integer(v["quantity"], 1)) for v in items)

                current = lines(live["products"])
                if not current or current != lines(json.loads(row["products"])):
                    raise ValueError("商品明细有变，请重新同步")
                body = dict(
                    posting_number=ref,
                    packages=[dict(products=[dict(product_id=sku, quantity=n) for sku, n in current])],
                )
                result = dispatch(shop, ref, action, row["status"], "/v4/posting/fbs/ship", body)
            results.append(dict(posting=ref, ok=True, result=result))
        except (KeyError, ValueError, OzonAPIError) as exc:
            results.append(dict(posting=ref, ok=False, result=str(exc)[:300]))
            if getattr(exc, "status_code", None) == 429:
                break
    return dict(results=results, skipped=len(rows) - len(results))


def sync_returns(shop, start, end):
    auth, cursor, seen = credentials(shop), 0, {}
    for _ in range(100):
        reply = _call_ozon_api(
            "/v1/returns/list",
            {
                "filter": {"visual_status_change_moment": {"time_from": start, "time_to": end}},
                "limit": 100,
                "last_id": cursor,
            },
            *auth,
        )
        if not isinstance(reply.get("returns"), list):
            raise ValueError("售后数据格式异常")
        for row in reply["returns"]:
            rid = integer(row["id"], 1, 10**20)
            visual = row.get("visual") or {}
            product = row.get("product") or {}
            seen[rid] = (
                shop["id"],
                str(rid),
                str(row.get("posting_number") or ""),
                str(product.get("offer_id") or product.get("sku") or ""),
                row.get("return_reason_name") or "—",
                (visual.get("status") or {}).get("display_name") or row.get("type") or "",
                visual.get("change_moment") or "",
            )
        if not reply.get("has_next"):
            break
        if not reply["returns"] or cursor == reply["returns"][-1]["id"]:
            raise ValueError("退货记录分页异常，请缩短日期区间")
        cursor = reply["returns"][-1]["id"]
    else:
        raise ValueError("请缩短日期区间")
    with closing(get_connection()) as conn, conn:
        conn.executemany("INSERT OR REPLACE INTO seller_returns VALUES(?,?,?,?,?,?,?)", seen.values())
    return len(seen)


def aftersales(pk):
    rows = query("SELECT * FROM seller_returns WHERE store_id=? ORDER BY changed DESC", (pk,))
    reasons = Counter(r["reason"] for r in rows)
    losses, included = Decimal(0), set()
    for r in rows:
        ref = r["posting"]
        if not ref or ref in included:
            continue
        included.add(ref)
        order = query(
            "SELECT costs,status FROM seller_postings WHERE store_id=? AND posting=?", (pk, ref), one=True
        )
        if order:
            ledger = query("SELECT * FROM seller_transactions WHERE store_id=? AND posting=?", (pk, ref))
            profit = settlement(order, ledger)["profit"]
            r["profit"] = profit
            if profit is not None:
                losses += max(0, -Decimal(profit))
    refunds = query(
        """SELECT t.* FROM seller_transactions t JOIN refund_keys r USING(store_id,operation)
                     WHERE t.store_id=? ORDER BY t.occurred DESC""",
        (pk,),
    )
    return dict(
        returns=rows,
        reasons=[dict(name=k, count=v) for k, v in reasons.most_common()],
        loss=str(losses),
        refunds=refunds,
    )
