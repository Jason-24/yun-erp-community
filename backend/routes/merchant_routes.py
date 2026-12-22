"""Administrator tools for local operations and explicit shop actions."""

from contextlib import closing
from datetime import date
from decimal import Decimal
import json

from flask import Blueprint, g, request
from db import get_connection, query
from models.account import Store
from services import merchant, fulfillment, shop_plans
from services.orders import ledger_key, money
from services.sku_costs import product_lines, profiles_for, suggest
from services.ozon_api import OzonAPIError
from utils.response import success_response, error_response, handle_errors
from utils.store_scope import local_filter

merchant_bp = Blueprint("merchant", __name__)


@merchant_bp.post("/merchant/drafts/batch")
@handle_errors
def draft_batch():
    from services.draft_tools import batch

    data = request.get_json()
    result = batch(data)
    if data.get("action") == "export":
        return result
    g.audit_detail = f"{data['action']} · {len(data['ids'])} 件"
    return success_response(result)


@merchant_bp.get("/merchant/drafts/template")
@handle_errors
def draft_template():
    from services.draft_tools import export_products

    return export_products([])


@merchant_bp.post("/merchant/drafts/import")
@handle_errors
def draft_import():
    from services.draft_tools import read_excel, insert

    shop = shop_for(request.form.get("storeId"))
    products = read_excel(request.files["file"].stream)
    count = sum(len(p["skus"]) for p in products)
    if request.form.get("commit") != "1":
        return success_response(dict(count=count, products=len(products)))
    with closing(get_connection()) as conn, conn:
        ids = [insert(conn, p, shop) for p in products]
    g.audit_detail = f"导入 {len(ids)} 件商品"
    return success_response(dict(ids=ids))


def shop_for(pk):
    if not str(pk).isdecimal():
        raise ValueError("请先选择店铺")
    shop = Store.find_by_id(int(pk))
    if not shop:
        raise ValueError("找不到店铺")
    g.audit_store = shop["id"]
    return shop


def interval(params):
    start, end = (date.fromisoformat(params[k]) for k in ("dateFrom", "dateTo"))
    if not 0 <= (end - start).days <= 365:
        raise ValueError("请选择 1 至 366 天")
    return start.isoformat(), end.isoformat()


@merchant_bp.get("/merchant/<section>")
@handle_errors
def details(section):
    params = request.args
    if section == "summary":
        shops = [shop_for(params["storeId"])] if params.get("storeId") else Store.find_all()
        return success_response(merchant.overview(shops, *interval(params)))
    shop = shop_for(params.get("storeId"))
    pk = shop["id"]
    if section == "stock":
        return success_response(merchant.inventory(shop))
    if section == "purchase":
        return success_response(merchant.purchases(pk))
    if section == "returns":
        return success_response(fulfillment.aftersales(pk))
    if section == "plan":
        return success_response(shop_plans.read(shop))
    if section == "fulfillment":
        return success_response(
            query(
                "SELECT posting,action,outcome,updated FROM fulfillment WHERE store_id=? ORDER BY updated DESC LIMIT 100",
                (pk,),
            )
        )
    return error_response("无效的页面", 404)


@merchant_bp.post("/merchant/<section>")
@handle_errors
def save(section):
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        raise ValueError("请求格式无效")
    shop = shop_for(body.get("storeId"))
    pk = shop["id"]
    action = body.get("action")
    if section in ("fulfillment", "purchase", "sync") and action not in (
        "pack",
        "confirm",
        "cancel",
        "labels",
        "labelFile",
        "create",
        "approve",
        "supplier",
        "order",
        "receipt",
        "ads",
        "returns",
    ):
        raise ValueError("操作无效")
    g.audit_detail = section + (" " + action if section in ("fulfillment", "purchase", "sync") else "")
    try:
        if section == "stock":
            result = merchant.save_rule(shop, body)
        elif section == "purchase":
            result = merchant.purchase(pk, body)
        elif section == "fulfillment":
            result = fulfillment.shipment(shop, body)
        elif section == "plan":
            result = shop_plans.configure(shop, body)
        elif section == "sync":
            start, end = interval(body)
            kind = body["action"]
            if (
                kind not in ("ads", "returns")
                or (date.fromisoformat(end) - date.fromisoformat(start)).days >= 31
            ):
                raise ValueError("单次同步请选择 1 至 31 天")
            row = query(
                "SELECT * FROM shop_plans WHERE store_id=? AND binding=?",
                (pk, shop_plans.shop_binding(shop)),
                one=True,
            )
            result = shop_plans.perform(shop, kind, json.loads(row["config"]) if row else {}, start, end, {})
        else:
            return error_response("无效的操作", 404)
        return success_response(result)
    except OzonAPIError as exc:
        return error_response(exc.message, 409)


@merchant_bp.post("/finance/reconcile")
@handle_errors
def reconcile():
    """Only previously unchecked parcels with exact costs, explicit rate and reviewed ledger."""
    data = request.get_json(silent=True) or {}
    rows = data.get("rows")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100 or data.get("confirmed") is not True:
        raise ValueError("请勾选并确认本次核对范围")
    rate, currency = money(data["rate"], rate=True), data["currency"]
    if currency == "CNY" and Decimal(rate) != 1:
        raise ValueError("人民币流水换算率须为 1")
    scope, args = local_filter("store_id")
    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        for r in rows:
            row = conn.execute(
                "SELECT * FROM seller_postings WHERE id=? AND store_id=? AND " + (scope or "1=1"),
                (r["id"], data["storeId"], *args),
            ).fetchone()
            if (
                not row
                or row["costs"]
                or row["status"] != r["status"]
                or json.loads(row["products"]) != r["products"]
            ):
                raise ValueError("包裹已变化或已核对，本批未保存")
            tx = conn.execute(
                "SELECT * FROM seller_transactions WHERE store_id=? AND posting=?",
                (row["store_id"], row["posting"]),
            ).fetchall()
            lines = product_lines(r["products"])
            profiles = profiles_for(conn, row["store_id"], lines)
            amounts = suggest(lines, profiles)
            if (
                not amounts
                or profiles != r["profiles"]
                or {t["currency"] for t in tx} != {currency}
                or ledger_key(tx) != ledger_key(r["ledger"])
            ):
                raise ValueError("流水或成本已变化，本批未保存")
            costs = dict(
                amounts,
                units=profiles,
                rate=rate,
                ads="0.00",
                other="0.00",
                ledger=ledger_key(tx),
                orderStatus=row["status"],
            )
            conn.execute("UPDATE seller_postings SET costs=? WHERE id=?", (json.dumps(costs), row["id"]))
    g.audit_store, g.audit_detail = data["storeId"], f"批量核对 {len(rows)} 个包裹"
    return success_response(dict(count=len(rows)))


@merchant_bp.post("/finance/assign")
@handle_errors
def assign():
    row = request.get_json()
    pk, operation, target = row["store_id"], row["operation"], merchant.required(row["target"])
    scope, args = local_filter("store_id")
    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        source = conn.execute(
            "SELECT * FROM seller_transactions WHERE store_id=? AND operation=? AND " + (scope or "1=1"),
            (pk, operation, *args),
        ).fetchone()
        if not source or any(source[k] != row[k] for k in ("amount", "currency", "posting", "occurred")):
            raise ValueError("流水已变化，请刷新")
        if conn.execute(
            "SELECT 1 FROM seller_postings WHERE store_id=? AND posting=?", (pk, source["posting"])
        ).fetchone():
            raise ValueError("该流水已匹配")
        if not conn.execute(
            "SELECT 1 FROM seller_postings WHERE store_id=? AND posting=?", (pk, target)
        ).fetchone():
            raise ValueError("请填写同一店铺的完整包裹号")
        conn.execute(
            "INSERT OR REPLACE INTO ledger_assignments VALUES(?,?,?,?)",
            (pk, operation, source["posting"], target),
        )
        conn.execute(
            "UPDATE seller_transactions SET posting=? WHERE store_id=? AND operation=?",
            (target, pk, operation),
        )
    g.audit_store, g.audit_target = pk, str(operation) + " → " + target
    return success_response()
