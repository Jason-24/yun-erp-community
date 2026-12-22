# Modified by Yun-ERP maintainers. Rebuilt from the readable source at 3611402.
"""Yun-ERP publishing: post publish."""
import threading
from models.product import PublishTask, Product
from services.ozon_api import update_prices, update_stocks, OzonAPIError
from services.platform_sku_service import ensure_platform_sku_codes
from . import _compat as service


_stock_task_locks = [threading.Lock() for _ in range(32)]

def _publish_stock_snapshot(product):
    from services.publish_inventory_service import stock_snapshot
    ensure_platform_sku_codes(product)
    return stock_snapshot(product)

def sync_publish_inventory(task, product, items, allow_write=False, warehouse_id=None, stock_source=None):
    """One authorized inventory write per attempt; subsequent checks only read back."""
    from services.publish_inventory_service import recheck_inventory, stock_snapshot
    with _stock_task_locks[hash(task['id']) % len(_stock_task_locks)]:
        current = PublishTask.find_by_id(task['id']) or task
        latest = service.latest_publish_task(PublishTask.find_all(), task.get('productId'), task.get('storeId'))
        if latest and latest['id'] != task['id']:
            return None
        previous = current.get('stockPush')
        if previous and not previous.get('status') and not previous.get('pushed'):
            previous = {**previous, 'status': 'failed',
                        'message': '历史任务未提交库存修改，请点击“同步库存”选择仓库并重新提交',
                        'errors': ['历史库存推送为 0 条，不能视为库存已同步']}
        if warehouse_id is not None:
            source = stock_snapshot(stock_source if stock_source is not None else product)
            source['stockWarehouseId'] = str(warehouse_id)
            PublishTask.update(task['id'], {'stockRequest': source})
        elif previous:
            if previous.get('rows') and previous.get('status') != 'verified':
                previous = recheck_inventory(previous, task.get('storeId'), allow_write=allow_write)
                PublishTask.update(task['id'], {'stockPush': previous,
                                               'stockPushed': previous.get('status') == 'verified'})
            return previous
        elif current.get('stockPushed'):
            # Legacy boolean alone is not proof of a successful inventory write.
            return None
        elif not allow_write:
            return None
        else:
            source = current.get('stockRequest', stock_snapshot(product))
        result = service.push_stock_for_published_product(source, items, task.get('storeId'))
        PublishTask.update(task['id'], {'stockPush': result, 'stockPushed': result.get('status') == 'verified'})
        return result

def _local_sku_stock_items(product, ozon_items=None):
    from services.publish_inventory_service import stock_items
    return stock_items(product or {}, ozon_items or [])

def push_stock_for_published_product(product, ozon_items=None, store_id=None):
    from services.publish_inventory_service import submit_inventory
    return submit_inventory(product, ozon_items or [], store_id)

def _build_price_stock_items(product, updates):
    """根据更新数据构建 prices_items / stocks_items

    支持三种输入格式（按优先级匹配）：
    1. 显式分项格式：
       { prices: [{offer_id, price, old_price?}], stocks: [{offer_id, stock}] }
    2. SKU 列表格式（使用商品的 skuList 中各 SKU 的 offer_id）：
       { skuList: [{offerId/skuCode, price, oldPrice, stock}] }
    3. 整体格式（用同一价格/库存覆盖商品的所有 SKU）：
       { price, oldPrice?, stock? }

    Returns:
        tuple: (prices_items, stocks_items)
    """
    prices_items = []
    stocks_items = []

    # 格式1：显式分项
    if isinstance(updates.get('prices'), list) or isinstance(updates.get('stocks'), list):
        for p in updates.get('prices') or []:
            if not p or not p.get('offer_id'):
                continue
            price_data = {'offer_id': str(p['offer_id']), 'price': {'price': str(p.get('price', 0))}}
            if p.get('old_price') is not None:
                price_data['price']['old_price'] = str(p['old_price'])
            prices_items.append(price_data)
        for s in updates.get('stocks') or []:
            if not s or not s.get('offer_id'):
                continue
            stocks_items.append({
                'offer_id': str(s['offer_id']),
                'stock': int(s.get('stock', 0) or 0),
            })
        return prices_items, stocks_items

    # 格式2：SKU 列表
    if isinstance(updates.get('skuList'), list):
        for sku in updates['skuList']:
            if not isinstance(sku, dict):
                continue
            offer_id = sku.get('offerId') or sku.get('skuCode') or sku.get('offer_id')
            if not offer_id:
                continue
            offer_id = str(offer_id)
            # 价格（仅当 sku 中包含 price 字段时构建价格项）
            if sku.get('price') is not None:
                price_data = {'offer_id': offer_id, 'price': {'price': str(sku.get('price', 0))}}
                if sku.get('oldPrice') is not None or sku.get('old_price') is not None:
                    price_data['price']['old_price'] = str(sku.get('oldPrice') or sku.get('old_price') or 0)
                prices_items.append(price_data)
            # 库存（仅当 sku 中包含 stock 字段时构建库存项）
            if sku.get('stock') is not None:
                stocks_items.append({
                    'offer_id': offer_id,
                    'stock': int(sku.get('stock', 0) or 0),
                })
        return prices_items, stocks_items

    # 格式3：整体覆盖（用同一价格/库存覆盖商品的所有 SKU）
    product_skus = product.get('skuList') or product.get('skus') or []
    has_price = updates.get('price') is not None
    has_stock = updates.get('stock') is not None
    if not has_price and not has_stock:
        return [], []

    # 若商品没有 SKU 列表，使用 product.offerId/mergeCode 作为单一 offer_id
    if not product_skus:
        offer_id = product.get('offerId') or product.get('mergeCode') or str(product.get('id', ''))
        if not offer_id:
            return [], []
        if has_price:
            price_data = {'offer_id': str(offer_id), 'price': {'price': str(updates.get('price', 0))}}
            if updates.get('oldPrice') is not None or updates.get('old_price') is not None:
                price_data['price']['old_price'] = str(updates.get('oldPrice') or updates.get('old_price') or 0)
            prices_items.append(price_data)
        if has_stock:
            stocks_items.append({
                'offer_id': str(offer_id),
                'stock': int(updates.get('stock', 0) or 0),
            })
        return prices_items, stocks_items

    # 遍历商品的所有 SKU，用整体值覆盖
    for sku in product_skus:
        if not isinstance(sku, dict):
            continue
        offer_id = sku.get('offerId') or sku.get('skuCode') or sku.get('offer_id') or sku.get('sku')
        if not offer_id:
            continue
        offer_id = str(offer_id)
        if has_price:
            price_data = {'offer_id': offer_id, 'price': {'price': str(updates.get('price', 0))}}
            if updates.get('oldPrice') is not None or updates.get('old_price') is not None:
                price_data['price']['old_price'] = str(updates.get('oldPrice') or updates.get('old_price') or 0)
            prices_items.append(price_data)
        if has_stock:
            stocks_items.append({
                'offer_id': offer_id,
                'stock': int(updates.get('stock', 0) or 0),
            })
    return prices_items, stocks_items

def update_published_product(product_id, updates, store_id=None):
    """独立更新已发布商品的价格/库存（不重新发布商品）

    适用于"已发布商品管理"场景：商品已在 Ozon 上架，仅需调整价格/库存。
    价格逐项检查 /v1/product/import/prices 回执，并从 /v5/product/info/prices 回读。

    支持的 updates 格式参见 _build_price_stock_items。

    Args:
        product_id: 本地商品 ID
        updates: 更新数据（prices/stocks/skuList/整体字段）
        store_id: 目标店铺 ID（多店铺时透传凭证）。

    Returns:
        dict: {
            'updated': bool,           # 是否成功
            'priceUpdated': int,       # 价格更新 SKU 数
            'stockUpdated': int,       # 库存更新 SKU 数
            'priceResult': dict,       # Ozon 价格 API 返回
            'stockResult': dict,       # Ozon 库存 API 返回
            'errors': list[str],       # 错误列表
        }

    Raises:
        ValueError: 商品不存在/未发布/无可更新数据
        OzonAPIError: Ozon API 调用失败
    """
    product = Product.find_by_id(product_id)
    if not product:
        raise ValueError(f'商品不存在: {product_id}')
    if not store_id:
        raise ValueError('缺少目标店铺，无法更新 Ozon 商品')

    ozon_product_id = product.get('ozonProductId')
    if not ozon_product_id and product.get('status') != 'published':
        raise ValueError('商品尚未发布到 Ozon，无法独立更新。请先使用"一键上架"功能发布商品。')

    if not isinstance(updates, dict) or not updates:
        raise ValueError('更新数据不能为空')

    # 构建 prices_items / stocks_items
    prices_items, stocks_items = _build_price_stock_items(product, updates)
    if not prices_items and not stocks_items:
        raise ValueError('未识别到有效的价格/库存更新数据。支持格式：{prices:[...]}/{{stocks:[...]}}/{skuList:[...]} 或 {price,oldPrice,stock} 整体覆盖')

    # 解析店铺凭证
    from services.ozon_api import _get_store_credentials
    client_id, api_key = _get_store_credentials(store_id)
    if not client_id or not api_key:
        raise ValueError('未配置 Ozon API 凭证，请先在店铺管理中添加 API Key')

    errors = []
    price_result = None
    price_verified = 0
    stock_result = None

    # 调用价格更新接口
    if prices_items:
        from models.account import Store
        from services.online_price import checked_price, confirm_price, verify_before_write
        from services.ozon_api import read_offer_price
        store = Store.find_by_store_id(store_id)
        if not store or not store.get('currency'):
            raise ValueError('缺少店铺合同币种')
        payloads = []
        for row in prices_items:
            fields = {key: checked_price(value, key == 'old_price') for key, value in row['price'].items()}
            payloads.append(dict(fields, offer_id=row['offer_id'], currency_code=store['currency']))
        verify_before_write(store, payloads, client_id, api_key)
        try:
            price_result = update_prices(payloads, client_id=client_id, api_key=api_key)
            for payload in payloads:
                offer = payload['offer_id']
                status, reason = confirm_price(price_result, payload,
                                               lambda key=offer: read_offer_price(key, client_id, api_key))
                if status == 'verified':
                    price_verified += 1
                else:
                    errors.append(f'{offer} {reason}')
        except OzonAPIError as e:
            errors.append(f'价格更新失败: {e.message}')
            print(f'[已发布更新] 商品 {product_id} 价格更新失败: {e.message}')

    # 调用库存更新接口
    if stocks_items:
        # 单 SKU 时带上 Ozon product_id，多 SKU 时靠 offer_id 定位
        if len(stocks_items) == 1 and ozon_product_id and not stocks_items[0].get('product_id'):
            stocks_items[0]['product_id'] = ozon_product_id
        try:
            service._ozon_rate_limiter.acquire(timeout=60)
            stock_result = update_stocks(stocks_items, client_id=client_id, api_key=api_key)
            print(f'[已发布更新] 商品 {product_id} 库存更新 {len(stocks_items)} 个 SKU')
            # Ozon 可能返回 200 但逐条报错（例如仓库已关闭），不能当成功
            for warning in (stock_result or {}).get('errors') or []:
                errors.append(f'库存部分失败: {warning}')
        except OzonAPIError as e:
            errors.append(f'库存更新失败: {e.message}')
            print(f'[已发布更新] 商品 {product_id} 库存更新失败: {e.message}')

    # 同步更新本地商品数据
    local_update = {}
    if updates.get('price') is not None and prices_items and price_verified == len(prices_items):
        local_update['price'] = updates['price']
    if updates.get('oldPrice') is not None and prices_items and price_verified == len(prices_items):
        local_update['oldPrice'] = updates['oldPrice']
    if isinstance(updates.get('skuList'), list) and not errors:
        # 全部确认后再更新整组 SKU 的本地快照。
        local_update['skuList'] = updates['skuList']
    if local_update:
        Product.update(product_id, local_update)

    return {
        'updated': len(errors) == 0,
        'priceUpdated': price_verified,
        'stockUpdated': len(stocks_items) if stock_result else 0,
        'priceResult': price_result,
        'stockResult': stock_result,
        'errors': errors,
    }
