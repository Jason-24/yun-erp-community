"""All seller, mail, image and Performance calls use local fixtures."""

from datetime import datetime, timezone
from io import BytesIO
import os
import unittest
from unittest.mock import patch

import test_operations_workspace as fixtures
import db
from models.product import Product
from models.online_product import OnlineProduct
from services import shop_plans, work_queue
from services.online_price import verify_before_write
from services.publish_inventory_service import stock_items


class MerchantTests(unittest.TestCase):
    login = fixtures.WorkspaceTests.login
    synchronize = fixtures.WorkspaceTests.synchronize

    def setUp(self):
        fixtures.WorkspaceTests.setUp(self)
        self.pk = self.shop["id"]
        self.item = OnlineProduct.upsert(
            dict(
                store_id=self.pk,
                ozon_product_id="123",
                ozon_offer_id="cup",
                status="onsale",
                title="Cup",
                stock=8,
                price=12,
            )
        )
        self.day = datetime.now(timezone.utc).date().isoformat()
        self.posting.update(
            status="awaiting_packaging",
            created_at=self.day + "T01:00:00Z",
            products=[dict(sku=123, quantity=2, offer_id="cup", price="50", currency_code="RUB")],
        )
        self.sync_order = lambda: self.synchronize(
            dict(postings=[self.posting], has_next=False), scheme="FBS"
        )

    def post(self, path, **values):
        res = self.client.post("/api/merchant/" + path, json=dict(storeId=self.pk, **values))
        self.assertEqual(res.status_code, 200, res.json)
        return res.json["data"]

    def get(self, path):
        res = self.client.get(
            "/api/merchant/" + path, query_string=dict(storeId=self.pk, dateFrom=self.day, dateTo=self.day)
        )
        self.assertEqual(res.status_code, 200, res.json)
        return res.json["data"]

    def test_new_stock_and_idempotency(self):
        body = dict(
            title="test",
            storeId="east",
            draftRequest="12345678-12345678",
            platform="manual",
            skus=[dict(skuCode="first", stock=None), dict(skuCode="second", stock=0)],
        )
        a, b = [self.client.post("/api/products/collect", json=body) for _ in range(2)]
        self.assertEqual(200, a.status_code, a.json)
        self.assertEqual(a.json["data"]["id"], b.json["data"]["id"])
        self.assertEqual(1, db.query("SELECT count(*) n FROM products", one=True)["n"])
        self.assertEqual([0], [row["stock"] for row in stock_items(a.json["data"], [])])
        self.assertEqual(
            400, self.client.post("/api/products/collect", json=dict(body, title="different")).status_code
        )
        self.assertFalse(
            stock_items({"stock": 99, "skus": [{"offerId": "first", "stock": None}]}, [{"offer_id": "first"}])
        )

    def test_purchase_alert_cost_and_margin(self):
        self.sync_order()
        self.post(
            "stock",
            offer="cup",
            threshold=10,
            days=14,
            purchase=4,
            freight=1,
            margin=20,
            fee=5,
            link="cup-code",
        )
        self.assertEqual(1, self.client.get("/api/online-products?status=low_stock").json["data"]["total"])
        inv = self.get("stock")[0]
        self.assertEqual((6, 2, True), (inv["replenish"], inv["units"], inv["below"]))
        self.assertEqual("cup-code", self.get("summary")["links"][0]["link"])
        with self.assertRaisesRegex(ValueError, "利润保护"):
            verify_before_write(self.shop, [dict(offer_id="cup", price=1)], "", "")
        self.post("purchase", action="supplier", name="S")
        supplier = self.get("purchase")["suppliers"][0]["id"]
        self.post(
            "purchase", action="order", supplier=supplier, offer="cup", quantity=4, purchase=3, freight=2
        )
        po = self.get("purchase")["orders"][0]
        receipt = dict(action="receipt", id=po["id"], quantity=2, expected=0, updateCost=True)
        self.post("purchase", **receipt)
        self.assertEqual("1.00", self.get("stock")[0]["previous_freight"])
        self.assertEqual(
            400, self.client.post("/api/merchant/purchase", json=dict(receipt, storeId=self.pk)).status_code
        )
        self.assertEqual(2, self.get("purchase")["orders"][0]["received"])

    def test_sparse_excel_must_not_drop_rows(self):
        from openpyxl import Workbook
        from services.draft_tools import COLUMNS, read_excel

        book = Workbook()
        book.active.append(COLUMNS)
        book.active.append([None, "Cup", "cup", 12])
        book.active.cell(2010, 2, "Hidden")
        data = BytesIO()
        book.save(data)
        data.seek(0)
        with self.assertRaisesRegex(ValueError, "2000"):
            read_excel(data)

    def test_drafts_excel_ai_copy(self):
        from openpyxl import load_workbook

        source = Product.create(
            dict(title="=not a formula", storeId="east", skus=[dict(skuCode="q", stock=12, price=2)])
        )
        ids = [source["id"]]
        exported = self.client.post("/api/merchant/drafts/batch", json=dict(ids=ids, action="export"))
        self.assertEqual(200, exported.status_code)
        data = exported.data
        self.assertEqual("s", load_workbook(BytesIO(data)).active["B2"].data_type)
        for commit in ("0", "1"):
            res = self.client.post(
                "/api/merchant/drafts/import",
                data=dict(storeId=self.pk, commit=commit, file=(BytesIO(data), "p.xlsx")),
            )
            self.assertEqual(200, res.status_code, res.json)
        self.assertEqual(2, len(Product.find_all()))
        copy = self.post("drafts/batch", ids=ids, action="copy", target=self.other["id"])
        clone = Product.find_by_id(copy["ids"][0])
        self.assertEqual("west", clone["storeId"])
        self.assertIsNone(clone["skus"][0]["stock"])
        with patch("services.ai_service.AIService.generate", return_value="Чашка"):
            suggestion = self.post("drafts/batch", ids=ids, action="ai", fields=["title"])
        self.assertEqual(source["title"], Product.find_by_id(ids[0])["title"])
        suggestion["keywords"] = "чашка"
        self.post("drafts/batch", ids=ids, action="apply", drafts={ids[0]: suggestion})
        self.assertEqual("чашка", Product.find_by_id(ids[0])["keywords"])
        self.assertEqual("Чашка", Product.find_by_id(ids[0])["title"])

    def test_returns_finance_assignment_and_export(self):
        self.sync_order()
        self.post("stock", offer="cup", threshold=1, days=1, purchase=3, freight=2, margin=None, fee=0)
        tx = dict(posting={}, operation_id=41, operation_date=self.day, amount="-10", type="returns")
        for i in range(2):
            self.synchronize(dict(operations=[tx], page_count=1), currency="RUB")
            if not i:
                item = self.client.get("/api/finance").json["data"]["exceptions"][0]
                res = self.client.post("/api/finance/assign", json=dict(item, target="P1"))
                self.assertEqual(200, res.status_code, res.json)
        row = self.client.get("/api/finance").json["data"]["list"][0]
        payload = dict(storeId=self.pk, rate="0.1", currency="RUB", confirmed=True, rows=[row])
        res = self.client.post("/api/finance/reconcile", json=payload)
        self.assertEqual(200, res.status_code, res.json)
        self.assertEqual(400, self.client.post("/api/finance/reconcile", json=payload).status_code)
        result = dict(returns=[dict(id=55, posting_number="P1", return_reason_name="broken")], has_next=False)
        with patch("services.fulfillment._call_ozon_api", return_value=result):
            self.post("sync", action="returns", dateFrom=self.day, dateTo=self.day)
        stats = self.get("returns")
        self.assertEqual(1, len(stats["refunds"]))
        self.assertEqual("11.00", stats["loss"])
        self.assertEqual("-11.00", self.get("summary")["reports"][0]["profit"])
        self.assertTrue(self.client.get("/api/finance?report=export").data.startswith(b"PK"))

    def test_fulfillment_does_not_duplicate(self):
        self.sync_order()
        ids = [self.client.get("/api/orders").json["data"]["list"][0]["id"]]
        with patch(
            "services.fulfillment._call_ozon_api",
            side_effect=[
                {"result": self.posting},
                {"result": self.posting},
                {"result": ["P1"]},
                {"result": dict(self.posting, status="awaiting_deliver")},
                {"result": self.posting},
                {"tasks": [{"task_id": 77}]},
                {"result": {"file_url": "https://example.invalid/test.pdf"}},
            ],
        ) as send:
            self.assertTrue(self.post("fulfillment", action="confirm", ids=ids)["results"][0]["ok"])
            self.assertTrue(self.post("fulfillment", action="pack", ids=ids)["results"][0]["ok"])
            self.assertFalse(self.post("fulfillment", action="pack", ids=ids)["results"][0]["ok"])
            self.assertEqual(["77"], self.post("fulfillment", action="labels", ids=ids)["tasks"])
            self.assertTrue(self.post("fulfillment", action="labelFile", task="77")["url"])
            self.assertEqual(1, sum(c.args[0].endswith("/ship") for c in send.call_args_list))

    def test_shipping_confirmation_and_cancel_stay_in_one_store(self):
        self.sync_order()
        ids = [self.client.get("/api/orders").json["data"]["list"][0]["id"]]
        with patch(
            "services.fulfillment._call_ozon_api",
            side_effect=[{"result": self.posting}, {"result": True}, {"carriage_id": 123}, {"result": True}],
        ) as call:
            result = self.post("fulfillment", action="cancel", ids=ids, reason=352, message="No stock")
            self.assertTrue(result["results"][0]["ok"])
            self.assertEqual(
                "123", self.post("fulfillment", action="create", number="991", date=self.day)["result"]
            )
            self.assertEqual("accepted", self.post("fulfillment", action="approve", number="123")["result"])
            repeat = self.client.post(
                "/api/merchant/fulfillment", json=dict(storeId=self.pk, action="approve", number=123)
            )
            self.assertEqual(400, repeat.status_code)
            self.assertEqual(4, call.call_count)
            self.assertEqual({"carriage_id": 123}, call.call_args.args[1])
        self.assertEqual(3, len(self.get("fulfillment")))
        with patch("services.fulfillment._call_ozon_api") as call:
            res = self.client.post(
                "/api/merchant/fulfillment", json=dict(storeId=self.other["id"], action="pack", ids=ids)
            )
            self.assertEqual(400, res.status_code)
            call.assert_not_called()

    def test_schedule_reads_selected_store_and_excludes_inactive_plans(self):
        from services import scheduler_service

        self.assertFalse(scheduler_service.JOB_REGISTRY["merchant_sync"]["default_enabled"])
        self.post(
            "plan",
            jobs=["online", "finance", "sales", "returns"],
            alerts=[],
            interval=60,
            days=7,
            currency="RUB",
        )
        with (
            self.client.application.app_context(),
            patch("services.online_product_sync_service.start_sync", return_value={"id": "sync1"}) as online,
            patch("services.orders.synchronize", return_value=3) as finance,
            patch("services.sales_service.sync_sales") as sales,
            patch("services.fulfillment.sync_returns", return_value=2) as returns,
        ):
            shop_plans.run()
            shop_plans.run()
            self.assertEqual(self.pk, online.call_args.args[1][-1])
            self.assertEqual((self.pk, "RUB"), (finance.call_args.args[0], finance.call_args.args[-1]))
            self.assertEqual(self.pk, sales.call_args.args[0]["id"])
            self.assertEqual(self.pk, returns.call_args.args[0]["id"])
            for service in [online, finance, sales, returns]:
                service.assert_called_once()
            self.assertEqual(3, self.get("plan")["history"]["finance"]["count"])

    def test_warehouse_choice_is_confirmed_in_publish_task(self):
        from models import store_warehouse
        from models.product import PublishTask
        from services.publish_service import PublishService

        store_warehouse.save(self.pk, [dict(warehouseId="77", name="Stock A")])
        product = Product.create(dict(storeId="east", title="test", skus=[dict(skuCode="cup", stock=3)]))
        args = dict(
            storeId="east", productIds=[product["id"]], reviewed={product["id"]: product["updatedAt"]}
        )
        report = self.client.post("/api/publish/preflight", json=args).json["data"]
        self.assertEqual({"77": "Stock A"}, report["warehouses"])
        self.assertEqual(["cup × 3"], report["rows"][0]["quantities"])
        with patch.object(
            PublishService, "create_task", return_value=dict(id="task", productId=product["id"])
        ) as task:
            self.assertEqual(
                400, self.client.post("/api/publish", json=dict(args, inventoryTarget="99")).status_code
            )
            task.assert_not_called()
            self.assertEqual(
                200, self.client.post("/api/publish", json=dict(args, inventoryTarget="77")).status_code
            )
            self.assertEqual("77", task.call_args.kwargs["inventory_target"])
            self.assertEqual(product["updatedAt"], task.call_args.kwargs["reviewed_at"])
        self.assertEqual([], PublishTask.find_all())

    def test_scheduled_jobs_and_mail(self):
        with patch.dict(
            os.environ, dict(YUN_SMTP_HOST="smtp.invalid", YUN_SMTP_FROM="a@invalid", YUN_MAIL_TO="b@invalid")
        ):
            self.post("stock", offer="cup", threshold=9, days=14, fee=10)
            reply = self.post(
                "plan",
                jobs=["email", "ads"],
                alerts=["stock"],
                interval=15,
                days=1,
                client="account",
                secret="example",
            )
            self.assertTrue(reply["hasSecret"])
            self.assertNotIn("secret", reply)
            with (
                patch("services.shop_plans.smtplib.SMTP_SSL") as mail,
                patch("services.shop_plans.requests.post") as auth,
                patch("services.shop_plans.requests.get") as report,
            ):
                auth.return_value.json.return_value = {"access_token": "fixture"}
                report.return_value.json.return_value = {
                    "rows": [dict(id=10, date=self.day, moneySpent="10", ordersMoney=50)]
                }
                shop_plans.run()
                shop_plans.run()
                mail.return_value.__enter__.return_value.send_message.assert_called_once()
                report.assert_called_once()
            self.assertEqual("5.00", self.get("summary")["reports"][0]["roas"])

    def test_stock_mismatch_never_replays_even_when_total_matches(self):
        payload = dict(
            storeId=self.pk,
            warehouseId="a",
            requestKey="uncertain-stock-01",
            lines=[dict(id=self.item["id"], offer="cup", before=8, after=6)],
        )
        with patch("services.work_queue.wake"):
            pk = self.client.post("/api/online-products/batches/stock", json=payload).json["data"]["id"]
        job = db.query("SELECT * FROM work_batches WHERE id=?", (pk,), one=True)

        def snapshot(n):
            return dict(totalPresent=6, warehouses=[dict(warehouseId="a", present=n, disabled=False)])

        with (
            self.client.application.app_context(),
            patch(
                "routes.online_product_routes.inventory_snapshot",
                side_effect=[snapshot(8), snapshot(4), snapshot(6)],
            ),
            patch("routes.online_product_routes.stock_requests", return_value=[{}]),
            patch("routes.online_product_routes.submit_stock_requests", side_effect=TimeoutError) as write,
        ):
            work_queue.run(job)
            status = db.query("SELECT status FROM work_steps WHERE batch=?", (pk,), one=True)
            self.assertEqual("uncertain", status["status"])
            work_queue.reconcile(pk)
            write.assert_called_once()
        self.assertEqual("success", self.client.get("/api/tasks/batches/" + pk).json["data"]["status"])

    def test_access_and_automatic_readback(self):
        user, _, _ = fixtures.access.AccessPolicyTests.add_user(self, "operator")
        self.assertEqual(403, user.get("/api/merchant/summary").status_code)
        self.assertEqual(403, user.post("/api/merchant/fulfillment").status_code)
        payload = dict(
            storeId=self.pk,
            currency="RUB",
            requestKey="uncertain-01",
            lines=[dict(id=self.item["id"], offer="cup", before=12, after=14)],
        )
        with patch("services.work_queue.wake"):
            pk = self.client.post("/api/online-products/batches/price", json=payload).json["data"]["id"]
        job = db.query("SELECT * FROM work_batches WHERE id=?", (pk,), one=True)
        with (
            self.client.application.app_context(),
            patch(
                "services.ozon_api.read_offer_price",
                side_effect=[dict(price="12"), dict(price="14", currency_code="RUB")],
            ),
            patch("routes.online_product_routes.update_prices", return_value={}) as send,
        ):
            work_queue.run(job)
            send.assert_called_once()
        self.assertEqual("success", self.client.get("/api/tasks/batches/" + pk).json["data"]["status"])
