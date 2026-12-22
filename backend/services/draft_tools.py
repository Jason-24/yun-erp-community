"""Batch edits never publish. Use real shop assignments and fresh identifiers on copies."""

from contextlib import closing
from io import BytesIO
import json
from zipfile import ZipFile, BadZipFile
from flask import send_file

from db import get_connection
from models.account import Store
from models.business_store import write_record
from models.product import Product
from services.ai_service import AIService
from services.merchant import required, integer
from services.orders import money

COLUMNS = [
    "商品组",
    "标题",
    "货号",
    "售价",
    "库存",
    "采购价",
    "重量g",
    "长mm",
    "宽mm",
    "高mm",
    "图片URL",
    "描述",
    "类目ID",
    "类型ID",
]


def spreadsheet(name, rows):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    output = BytesIO()
    book = Workbook(write_only=True)
    sheet = book.create_sheet(name)
    sheet.freeze_panes = "A2"
    for values in rows:
        cells = []
        for value in values:
            cell = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                cell.data_type = "s"
            cells.append(cell)
        sheet.append(cells)
    book.save(output)
    output.seek(0)
    return send_file(output, download_name=name + ".xlsx", as_attachment=True)


def export_products(products):
    rows = [COLUMNS]
    for i, p in enumerate(products, 1):
        for s in p.get("skus") or [p]:
            images = s.get("images") or p.get("images") or []
            dimensions = p if p.get("packageMode") == "spu" else s
            rows.append(
                [
                    i,
                    p["title"],
                    s.get("offerId") or s.get("skuCode"),
                    s.get("price"),
                    s.get("stock"),
                    s.get("sourcePrice"),
                    *(dimensions.get(k) for k in ("weight", "length", "width", "height")),
                    images[0] if images else "",
                    p.get("description"),
                    p.get("descriptionCategoryId"),
                    p.get("typeId"),
                ]
            )
    return spreadsheet("products", rows)


def read_excel(stream):
    from openpyxl import load_workbook

    try:
        with ZipFile(stream) as archive:
            if sum(f.file_size for f in archive.infolist()) > 32 * 1024 * 1024:
                raise ValueError("文件解压后不能超过 32 MB")
        stream.seek(0)
        wb = load_workbook(stream, read_only=True, keep_links=False)
        try:
            rows = []
            sheet = wb.active
            if sheet is None or not hasattr(sheet, "iter_rows"):
                raise ValueError("请选择商品工作表")
            # Ignore stale XLSX dimension metadata. Stop before a sparse worksheet
            # can hide a later SKU outside the accepted import range.
            sheet.reset_dimensions()
            for index, row in enumerate(sheet.iter_rows(max_col=len(COLUMNS)), 1):
                if index > 2001:
                    raise ValueError("请按模板上传 1 至 2000 行 SKU，删除多余空行")
                if any(c.data_type == "f" for c in row):
                    raise ValueError("请将公式转换为值")
                if any(c.value is not None for c in row):
                    rows.append([c.value for c in row])
        finally:
            wb.close()
    except (BadZipFile, KeyError, OSError) as exc:
        raise ValueError("请使用有效的 xlsx 文件") from exc
    if not rows or rows[0] != COLUMNS or not 2 <= len(rows) <= 2001:
        raise ValueError("请按模板上传 1 至 2000 行 SKU")
    products, offers = {}, set()
    for i, values in enumerate(rows[1:], 2):
        (
            group,
            title,
            code,
            price,
            stock,
            cost,
            weight,
            length,
            width,
            height,
            image,
            description,
            category,
            kind,
        ) = values
        key = ("row", i) if group is None else ("group", str(group))
        title = required(title, 500)
        offer = required(str(code or ""))
        if offer in offers:
            raise ValueError(f"第 {i} 行货号重复")
        offers.add(offer)
        if image and not str(image).startswith(("https://", "http://", "/uploads/", "/api/gallery/files/")):
            raise ValueError(f"第 {i} 行图片地址不正确")
        product = products.setdefault(
            key,
            dict(
                title=title,
                platform="manual",
                description=str(description or ""),
                descriptionCategoryId=integer(category, 1, 10**12) if category else None,
                typeId=integer(kind, 1, 10**12) if kind else None,
                skus=[],
                images=[],
                packageMode="sku",
            ),
        )
        if product["title"] != title:
            raise ValueError(f"第 {i} 行分组与标题不一致")
        images = [image] if image else []
        if image and image not in product["images"]:
            product["images"].append(image)
        sku = dict(
            skuCode=offer,
            offerId=offer,
            price=float(money(price)),
            sourcePrice=float(money(cost or 0)),
            stock=integer(stock) if stock is not None else None,
            manual=True,
            images=images,
            weight=integer(weight or 0),
            length=integer(length or 0),
            width=integer(width or 0),
            height=integer(height or 0),
        )
        product["skus"].append(sku)
        product["price"] = product["skus"][0]["price"]
    return list(products.values())


def insert(conn, product, shop):
    stamp = Product.now_iso()
    data = dict(
        product,
        id=Product.generate_id(),
        storeId=shop["store_id"],
        store=shop["alias"],
        status="unpublished",
        createdAt=stamp,
        updatedAt=stamp,
    )
    write_record(conn, "products", data, insert=True)
    return data["id"]


def selected(ids):
    if not isinstance(ids, list) or not 1 <= len(ids) <= 200 or not all(isinstance(i, str) for i in ids):
        raise ValueError("请选择 1 至 200 件商品")
    products = [Product.find_by_id(pid) for pid in dict.fromkeys(ids)]
    if not all(products):
        raise ValueError("部分商品已不存在，请刷新")
    return products


def batch(body):
    from routes.product_routes import ALLOWED_UPDATE_FIELDS

    action = body["action"]
    products = selected(body.get("ids"))
    if action == "export":
        return export_products(products)
    if action == "ai":
        if len(products) != 1:
            raise ValueError("每次请求生成一个商品")
        return generate(products[0], body["fields"])
    shop = Store.find_by_id(body.get("target")) if action == "copy" else None
    if action == "copy" and not shop:
        raise ValueError("请选择目标店铺")
    changed = []
    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        for product in products:
            pid = product["id"]
            saved = conn.execute("SELECT data FROM products WHERE id=?", (pid,)).fetchone()
            if not saved or json.loads(saved["data"]) != product:
                raise ValueError("商品已变化，请刷新")
            if action == "copy":
                copy = {
                    k: v
                    for k, v in product.items()
                    if k in ALLOWED_UPDATE_FIELDS
                    and k not in ("storeId", "store", "productId", "assignee", "claimedAt")
                }
                for field in ("skus", "skuList", "variants"):
                    for s in copy.get(field) or []:
                        if isinstance(s, dict):
                            s["stock"] = None
                            for k in ("ozonProductId", "product_id", "warehouseId"):
                                s.pop(k, None)
                changed.append(insert(conn, copy, shop))
                continue
            if action == "attributes":
                key = integer(body.get("attribute"), 1)
                if key in (4191, 11254, 9048):
                    raise ValueError("请在编辑器修改专属字段")
                meta = conn.execute(
                    """SELECT name,dictionary_id FROM ozon_category_attributes
                       WHERE attribute_id=? AND description_category_id=? AND type_id=? LIMIT 1""",
                    (key, product.get("descriptionCategoryId"), product.get("typeId")),
                ).fetchone()
                if not meta or meta["dictionary_id"]:
                    raise ValueError("仅支持当前类目已有的非字典属性，请检查选中商品")
                attrs = [a for a in product.get("attributes") or [] if str(a.get("id")) != str(key)]
                product["attributes"] = attrs + [
                    dict(id=key, name=meta["name"], value=required(body.get("value"), 4000))
                ]
            elif action == "apply":
                draft = body["drafts"][pid]
                if product.get("updatedAt") != draft.get("updatedAt"):
                    raise ValueError("草稿已变化，请重新生成")
                if "description" in draft and product.get("richContent"):
                    raise ValueError("已有图文富内容，请先在编辑器核对或移除本条简介建议")
                for k in ("title", "description", "keywords"):
                    if k in draft:
                        product[k] = required(draft[k], 6000 if k == "description" else 12000)
                for attr in product.get("attributes") or []:
                    k = str(attr.get("id"))
                    if k == "4191" and "description" in draft:
                        attr["value"] = product["description"]
                    elif k in draft.get("translations", {}) and translatable(attr):
                        attr["value"] = required(draft["translations"][k], 4000)
            else:
                raise ValueError("无效的批量操作")
            product["updatedAt"] = Product.now_iso()
            write_record(conn, "products", product)
            changed.append(pid)
    return dict(ids=changed)


def translatable(a):
    return (
        str(a.get("id")) not in ("4191", "11254", "9048")
        and not a.get("dictionary_value_id")
        and not a.get("dictionary_value_ids")
        and isinstance(a.get("value"), str)
        and any(c.isalpha() for c in a["value"])
    )


def generate(product, fields):
    draft = dict(updatedAt=product.get("updatedAt"))
    source = product["title"] + "\n" + str(product.get("description") or "")[:5000]
    if (
        not isinstance(fields, list)
        or not fields
        or not set(fields) <= {"title", "description", "keywords", "attributes"}
    ):
        raise ValueError("请选择生成内容")
    try:
        for k in dict.fromkeys(fields):
            if k == "attributes":
                values = {
                    str(a["id"]): a["value"]
                    for a in product.get("attributes") or []
                    if a.get("id") and translatable(a)
                }
                if values:
                    text = AIService.generate(
                        "custom",
                        "Translate the values into Russian. Return JSON only, preserve keys and units.\n"
                        + json.dumps(values, ensure_ascii=False),
                        {"language": "ru"},
                    )
                    translated = json.loads(text.strip().removeprefix("```json").strip("` \n"))
                    if not isinstance(translated, dict) or set(translated) != set(values):
                        raise ValueError("属性翻译缺少字段，请重试")
                    draft["translations"] = {key: required(value, 4000) for key, value in translated.items()}
            else:
                draft[k] = AIService.generate(k, source, {"language": "ru"})
    except (RuntimeError, ValueError) as exc:
        raise ValueError("生成失败，请检查模型设置或返回格式") from exc
    return draft
