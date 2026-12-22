"""Inventory submission is independent of a product import being skipped."""
import copy
import os
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation

from services.ozon_api import _get_store_credentials, get_product_info_list
from services.online_stock_service import warehouse_choices, submit_stock_batch, verify_stock_batch


def stock_snapshot(product):
    snapshot = {key: product[key] for key in ('stock', 'stockWarehouseId') if key in product}
    snapshot['skus'] = [{key: sku[key] for key in ('skuCode', 'offerId', 'offer_id', 'stock') if key in sku}
                        for sku in product.get('skus') or [] if isinstance(sku, dict)]
    return copy.deepcopy(snapshot)


def stock_items(product, imported_items):
    """Blank means unchanged; an explicit zero is a real inventory update."""
    identities = {str(row.get('offer_id')): row.get('product_id')
                  for row in imported_items or [] if isinstance(row, dict) and row.get('offer_id')}
    rows = []
    skus = product.get('skus') or []
    for sku in skus:
        if not isinstance(sku, dict):
            continue
        offer = str(sku.get('offerId') or sku.get('skuCode') or sku.get('offer_id') or '')
        raw = sku.get('stock')
        if not offer or raw in (None, ''):
            continue
        rows.append((offer, raw))
    if not any('stock' in s for s in skus if isinstance(s, dict)) and len(identities) == 1 and product.get('stock') not in (None, ''):
        rows.append((next(iter(identities)), product['stock']))
    result = []
    seen = set()
    for offer, raw in rows:
        try:
            value = Decimal(str(raw))
            if isinstance(raw, bool) or not value.is_finite() or value < 0 or value != value.to_integral_value():
                raise ValueError()
        except (InvalidOperation, ValueError):
            raise ValueError(f'{offer}: 库存必须是大于或等于 0 的整数')
        if offer in seen:
            raise ValueError(f'库存货号重复: {offer}')
        seen.add(offer)
        row = {'offer_id': offer, 'stock': int(value)}
        if identities.get(offer):
            row['product_id'] = identities[offer]
        result.append(row)
    return result


def stock_editor_items(product, imported_items):
    identities = {str(row['offer_id']): row.get('product_id') for row in imported_items if row.get('offer_id')}
    rows = [{'offer_id': str(sku.get('offerId') or sku.get('skuCode') or sku.get('offer_id') or ''),
             'stock': sku.get('stock') if sku.get('stock') is not None else ''}
            for sku in product.get('skus') or [] if isinstance(sku, dict)]
    if not rows and len(identities) == 1:
        rows = [{'offer_id': next(iter(identities)), 'stock': product.get('stock', '')}]
    return [{**row, 'product_id': identities.get(row['offer_id'])} for row in rows if row['offer_id']]


def edited_stock_source(product, updates, imported_items):
    if not isinstance(updates, list) or not updates or len(updates) > 1000:
        raise ValueError('请至少填写一个 SKU 的库存，单次最多 1000 个 SKU')
    allowed = {row['offer_id'] for row in stock_editor_items(product, imported_items)}
    skus = []
    for row in updates:
        if not isinstance(row, dict) or row.get('offer_id') not in allowed:
            raise ValueError('库存修改包含不属于当前商品的货号，请刷新后重试')
        if 'stock' not in row or row['stock'] in (None, ''):
            continue
        skus.append({'skuCode': row['offer_id'], 'stock': row['stock']})
    entries = stock_items({'skus': skus}, imported_items)
    if not entries:
        raise ValueError('请至少填写一个 SKU 的库存数量')
    if any(row['stock'] > 9007199254740991 for row in entries):
        raise ValueError('库存数量过大')
    return {'skus': [{'skuCode': row['offer_id'], 'stock': row['stock']} for row in entries]}


def save_submitted_quantities(product_id, reviewed_stock, result, warehouse_id):
    """Merge accepted quantities only; preserve unrelated edits and omitted SKU rows."""
    import json
    from db import get_connection
    from models.product import Product
    from models.business_store import write_record
    accepted = {row['offerId']: row['requested'] for row in result.get('rows', [])
                if row.get('status') in ('submitted', 'verified')}
    if not accepted:
        return
    conn = get_connection()
    try:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT data FROM products WHERE id=?', (product_id,)).fetchone()
        if not row:
            return
        product = json.loads(row['data'])
        if stock_snapshot(product) != reviewed_stock:
            return
        for field in ('skus', 'skuList', 'variants'):
            for sku in product.get(field) or []:
                if not isinstance(sku, dict):
                    continue
                offer = str(sku.get('offerId') or sku.get('skuCode') or sku.get('offer_id') or '')
                if offer in accepted:
                    sku['stock'] = accepted[offer]
        if len(product.get('skus') or []) <= 1 and len(accepted) == 1 and 'stock' in product:
            product['stock'] = next(iter(accepted.values()))
        product.update(stockWarehouseId=str(warehouse_id), updatedAt=Product.now_iso())
        write_record(conn, 'products', product)
        conn.commit()
    finally:
        conn.close()


def summarize(rows):
    statuses = [row['status'] for row in rows]
    status = ('verified' if all(value == 'verified' for value in statuses)
              else 'failed' if all(value == 'failed' for value in statuses)
              else 'partial' if 'failed' in statuses else 'submitted')
    return {'status': status, 'rows': rows,
            'pushed': sum(value in ('verified', 'submitted') for value in statuses),
            'verified': sum(value == 'verified' for value in statuses),
            'errors': [str(error) for row in rows for error in row.get('errors', [])],
            'message': '；'.join(row['message'] for row in rows),
            'checkedAt': datetime.now(timezone.utc).isoformat()}


def submit_inventory(product, imported_items, store_id):
    try:
        entries = stock_items(product, imported_items)
        if not entries:
            return {'status': 'skipped', 'pushed': 0, 'verified': 0, 'errors': [], 'rows': [],
                    'message': '未填写库存，本次未提交库存修改'}
        if not store_id:
            raise ValueError('缺少目标店铺，无法同步库存')
        if any(not row.get('product_id') for row in entries):
            raise ValueError('部分货号尚未确认 Ozon 商品 ID，未提交库存修改')
        client_id, api_key = _get_store_credentials(store_id)
        choices = warehouse_choices(client_id, api_key)
        warehouse_id = str(product.get('stockWarehouseId') or os.environ.get('OZON_WAREHOUSE_ID') or '')
        if not warehouse_id:
            available = [row for row in choices if not row['disabled']]
            if len(available) != 1:
                raise ValueError('店铺有多个可用仓库或没有可用仓库，请点击“同步库存”选择目标仓库')
            warehouse_id = available[0]['warehouseId']
        selected = next((row for row in choices if row['warehouseId'] == warehouse_id and not row['disabled']), None)
        if selected is None:
            raise ValueError('所选库存仓库不属于目标店铺或已停用，请重新选择')
        requests = [{**selected, 'requested': row['stock'], 'offerId': row['offer_id'],
                     'productId': str(row['product_id'])} for row in entries]
        return summarize(submit_stock_batch(requests, client_id, api_key))
    except Exception as error:
        message = getattr(error, 'message', str(error))
        return {'status': 'failed', 'pushed': 0, 'verified': 0, 'rows': [], 'errors': [message],
                'message': f'库存同步失败：{message}', 'checkedAt': datetime.now(timezone.utc).isoformat()}


def recheck_inventory(previous, store_id, allow_write=False):
    """Recover external repairs and lost responses before considering a rejected write."""
    client_id, api_key = _get_store_credentials(store_id)
    pending = [row for row in previous.get('rows') or [] if row['status'] in ('submitted', 'failed')]
    checked = iter(verify_stock_batch(pending, client_id, api_key))
    rows = []
    now = datetime.now(timezone.utc)
    for row in previous.get('rows') or []:
        if row['status'] not in ('submitted', 'failed'):
            rows.append(row)
            continue
        result = next(checked)
        if result['status'] == 'verified':
            result.update(retryable=False, requestUncertain=False)
        elif row['status'] == 'failed':
            # Keep a clear rejection if readback does not prove the requested
            # quantity. Historical failures are only read, never silently retried.
            result = {**row, 'actual': result.get('actual'), 'checkedAt': result['checkedAt'],
                      'message': row.get('message') or '库存提交未生效，请同步库存'}
        rows.append(result)
    candidates = [row for row in rows if allow_write and row.get('retryable') is True
                  and row['status'] == 'failed' and row.get('retryCount', 0) < 3
                  and (not row.get('nextRetryAt') or row['nextRetryAt'] <= now.isoformat())
                  and row.get('actual') == 0]
    if candidates:
        # A product ID from import is allocated before creation/moderation ends.
        # Only retry an explicitly rejected request once the current card is ready.
        infos = get_product_info_list(list(dict.fromkeys(row['productId'] for row in candidates)),
                                      client_id=client_id, api_key=api_key)
        ready = {str(info.get('id')): info for info in infos if isinstance(info, dict)}
        retry = []
        for row in candidates:
            info = ready.get(row['productId'], {})
            state = info.get('statuses') or {}
            if (str(info.get('offer_id')) == row['offerId'] and state.get('is_created') is True
                    and state.get('moderate_status') == 'approved' and state.get('validation_status') == 'success'
                    and not info.get('errors') and (info.get('visibility_details') or {}).get('has_stock') is False):
                retry.append(row)
        if retry:
            submitted = submit_stock_batch(retry, client_id, api_key)
            replacements = {}
            for result in submitted:
                # Batch results may list rejected rows before accepted rows.
                old = next(row for row in retry if row['offerId'] == result['offerId'] and row['warehouseId'] == result['warehouseId'])
                count = old.get('retryCount', 0) + 1
                result.update(retryCount=count, nextRetryAt=(now + timedelta(minutes=5 * count)).isoformat())
                if count >= 3 and result.get('retryable'):
                    result['retryable'] = False
                    result['message'] += '；已达自动补交上限，请手动同步库存'
                replacements[(result['offerId'], result['warehouseId'])] = result
            rows = [replacements.get((row['offerId'], row['warehouseId']), row) for row in rows]
    return summarize(rows) if rows else previous
