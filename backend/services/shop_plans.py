"""Explicit shop-level read schedules and opt-in merchant notifications."""

from datetime import datetime, timedelta, timezone, date
from email.message import EmailMessage
import json
import os
import smtplib
import ssl
import threading

import requests

from db import query, execute
from services import merchant, sales_service, orders, fulfillment
from services.work_queue import now, shop_binding
from utils.security import encrypt_secret, decrypt_secret

JOBS = ("online", "sales", "finance", "returns", "ads", "email")
ALERTS = ("stock", "margin", "freight", "deadline", "failures")
HOST = "https://api-performance.ozon.ru"
_lock = threading.Lock()


def read(shop):
    row = query("SELECT * FROM shop_plans WHERE store_id=?", (shop["id"],), one=True)
    if not row or row["binding"] != shop_binding(shop):
        return dict(interval=60, days=7, jobs=[], alerts=[], currency="", history={})
    config = json.loads(row["config"])
    config["hasSecret"] = bool(config.pop("secret", None))
    config["history"] = json.loads(row["history"])
    return config


def configure(shop, data):
    pk = shop["id"]
    jobs, alerts = data.get("jobs"), data.get("alerts")
    if (
        not isinstance(jobs, list)
        or not set(jobs) <= set(JOBS)
        or not isinstance(alerts, list)
        or not set(alerts) <= set(ALERTS)
    ):
        raise ValueError("请选择有效的同步计划或通知类别")
    interval = merchant.integer(data["interval"], 15, 10080)
    days = merchant.integer(data["days"], 1, 31)
    currency = data.get("currency", "")
    if "finance" in jobs and currency not in ("CNY", "RUB", "USD", "EUR", "KZT", "BYN"):
        raise ValueError("请确认结算原币")
    old = query("SELECT * FROM shop_plans WHERE store_id=?", (pk,), one=True)
    prev = json.loads(old["config"]) if old and old["binding"] == shop_binding(shop) else {}
    client = str(data.get("client") or "").strip()
    secret = (
        encrypt_secret(data["secret"])
        if data.get("secret")
        else prev.get("secret")
        if client and prev.get("client") == client
        else ""
    )
    if "ads" in jobs and not (client and secret):
        raise ValueError("请配置 Performance 凭证")
    if "email" in jobs and (
        not alerts
        or not os.getenv("YUN_MAIL_TO")
        or not os.getenv("YUN_SMTP_FROM")
        or not os.getenv("YUN_SMTP_HOST")
    ):
        raise ValueError("请配置邮件环境变量并选择提醒类别")
    config = dict(
        interval=interval,
        days=days,
        jobs=jobs,
        alerts=alerts,
        currency=currency,
        client=client,
        secret=secret,
    )
    execute(
        """INSERT INTO shop_plans(store_id,binding,config) VALUES(?,?,?)
            ON CONFLICT(store_id) DO UPDATE SET binding=excluded.binding,config=excluded.config,history='{}'""",
        (pk, shop_binding(shop), json.dumps(config)),
    )
    return read(shop)


def ad_rows(response, start, end):
    rows = (
        response.get("rows", response.get("data", response.get("list")))
        if isinstance(response, dict)
        else response
    )
    if not isinstance(rows, list):
        raise ValueError("广告报表格式未知，未覆盖历史数据")
    normalized = {}
    for row in rows:
        day = date.fromisoformat(str(row.get("date") or row.get("day"))[:10]).isoformat()
        campaign = str(row.get("id") or row.get("campaignId") or row.get("campaign_id") or "")
        if not start <= day <= end or not campaign or (day, campaign) in normalized:
            raise ValueError("广告日期、活动编号或重复行异常")
        spend = row.get("moneySpent", row.get("expense", row.get("spend")))
        revenue = row.get("ordersMoney", row.get("ordersSum", row.get("revenue")))
        normalized[day, campaign] = (
            day,
            campaign,
            str(row.get("title") or row.get("name") or campaign),
            orders.money(str(spend).replace(",", ".")),
            orders.money(str(revenue).replace(",", ".")),
        )
    return list(normalized.values())


def sync_ads(pk, config, start, end):
    if not config.get("client") or not config.get("secret"):
        raise ValueError("缺少 Performance 凭证")
    try:
        response = requests.post(
            HOST + "/api/client/token",
            json={
                "client_id": config["client"],
                "client_secret": decrypt_secret(config["secret"]),
                "grant_type": "client_credentials",
            },
            timeout=20,
            allow_redirects=False,
        )
        response.raise_for_status()
        token = response.json()["access_token"]
        report = requests.get(
            HOST + "/api/client/statistics/daily/json",
            params={"dateFrom": start, "dateTo": end},
            headers={"Authorization": "Bearer " + token},
            timeout=40,
            allow_redirects=False,
        )
        report.raise_for_status()
        rows = ad_rows(report.json(), start, end)
    except (requests.RequestException, KeyError):
        raise ValueError("广告服务未返回有效报表，请核对授权及限流") from None
    from db import execute_many

    execute_many("INSERT OR REPLACE INTO ad_daily VALUES(?,?,?,?,?,?)", [(pk, *row) for row in rows])
    return len(rows)


def notify(shop, config, previous):
    rules = config["alerts"]
    pk = shop["id"]
    reports = []
    if set(rules).intersection({"stock", "freight", "margin"}):
        for row in merchant.inventory(shop):
            for code, condition, title in [
                ("stock", row["low"] and row["status"] in ("onsale", "ready"), "库存不足"),
                ("margin", row.get("below") or row.get("loss"), "低于保本或目标价"),
                ("freight", row["previous_freight"] is not None, "运费变化"),
            ]:
                if code in rules and condition:
                    reports.append(
                        f"{row['offer']} · {title} · {row['stock']} / {row['price']} / {row['freight']}"
                    )
    if "deadline" in rules:
        from services.overview import ACTIONABLE

        reports += [
            "临近发货期限 · " + r["posting"]
            for r in query(
                f"""SELECT posting FROM seller_postings p
                    WHERE store_id=? AND {ACTIONABLE} AND julianday(deadline)<=julianday('now','+1 day')""",
                (pk,),
            )
        ]
    if "failures" in rules:
        reports += [
            "后台任务异常 · " + r["id"]
            for r in query(
                """SELECT id FROM work_batches
                    WHERE store_id=? AND status IN ('partial','failed','paused') AND updated>=date('now','-1 day')""",
                (pk,),
            )
        ]
    import hashlib

    key = hashlib.sha256(json.dumps(sorted(reports)).encode()).hexdigest()
    if not reports or previous.get("digest") == key:
        return {"digest": key, "count": 0}
    msg = EmailMessage()
    msg["From"], msg["To"] = os.environ["YUN_SMTP_FROM"], os.environ["YUN_MAIL_TO"]
    msg["Subject"] = f"Yun-ERP · {shop['alias']} · {len(reports)} 条提醒"
    msg.set_content("\n".join(reports))
    with smtplib.SMTP_SSL(
        os.environ["YUN_SMTP_HOST"],
        int(os.getenv("YUN_SMTP_PORT", "465")),
        context=ssl.create_default_context(),
        timeout=20,
    ) as smtp:
        if os.getenv("YUN_SMTP_USER"):
            smtp.login(os.environ["YUN_SMTP_USER"], os.environ["YUN_SMTP_PASSWORD"])
        smtp.send_message(msg)
    return {"digest": key, "count": len(reports)}


def perform(shop, kind, config, start, end, previous):
    pk = shop["id"]
    if kind == "email":
        return notify(shop, config, previous)
    if kind == "ads":
        return dict(count=sync_ads(pk, config, start, end))
    if kind == "sales":
        sales_service.sync_sales(shop, start, end)
        return dict(count=(date.fromisoformat(end) - date.fromisoformat(start)).days + 1)
    if kind == "online":
        if previous.get("task"):
            last = query(
                "SELECT status FROM online_product_sync_runs WHERE id=?", (previous["task"],), one=True
            )
            if last and last["status"] in ("running", "queued"):
                return dict(task=previous["task"])
        from flask import current_app
        from services.online_product_sync_service import start_sync

        run = start_sync(
            current_app._get_current_object(), (*fulfillment.credentials(shop), shop["alias"], pk)
        )
        return dict(task=run["id"])
    left, right = start + "T00:00:00.000Z", end + "T23:59:59.999Z"
    if kind == "returns":
        return dict(count=fulfillment.sync_returns(shop, left, right))
    if kind == "finance":
        if not orders.sync_lock.acquire(False):
            raise ValueError("有其他同步任务正在执行")
        try:
            return dict(
                count=orders.synchronize(
                    pk, *fulfillment.credentials(shop), left, right, "finance", config["currency"]
                )
            )
        finally:
            orders.sync_lock.release()
    raise ValueError("无效的同步任务")


def run():
    from models.account import Store

    if not _lock.acquire(False):
        return dict(status="skipped", reason="同步计划正在运行")
    failures, count = [], 0
    try:
        for row in query("SELECT * FROM shop_plans ORDER BY store_id"):
            shop = Store.find_by_id(row["store_id"])
            if not shop or row["binding"] != shop_binding(shop):
                failures.append(str(row["store_id"]) + " 授权变更")
                continue
            config, history = json.loads(row["config"]), json.loads(row["history"])
            # Process notification digests only after the synchronous reads finish.
            config["jobs"].sort(key=lambda kind: kind == "email")
            for kind in config["jobs"]:
                previous = history.get(kind, {})
                current = datetime.now(timezone.utc)
                if (
                    previous.get("at")
                    and (current - datetime.fromisoformat(previous["at"])).total_seconds()
                    < (min(config["interval"], 15) if previous.get("error") else config["interval"]) * 60
                ):
                    continue
                if not query(
                    "SELECT 1 FROM shop_plans WHERE store_id=? AND config=? AND binding=?",
                    (shop["id"], row["config"], row["binding"]),
                    one=True,
                ):
                    break
                today = sales_service.report_today() if kind == "sales" else current.date()
                start = today - timedelta(days=config["days"] - 1)
                try:
                    result = perform(shop, kind, config, start.isoformat(), today.isoformat(), previous)
                except Exception:
                    result = dict(error="任务失败，请检查授权、限流和上次同步记录")
                    failures.append(f"{shop['alias']} {kind}")
                history[kind] = dict(result, at=now())
                execute(
                    "UPDATE shop_plans SET history=? WHERE store_id=? AND config=? AND binding=?",
                    (json.dumps(history), shop["id"], row["config"], row["binding"]),
                )
                count += 1
    finally:
        _lock.release()
    if failures:
        raise RuntimeError("同步失败：" + ", ".join(failures))
    return dict(summary=f"处理 {count} 个店铺计划")
