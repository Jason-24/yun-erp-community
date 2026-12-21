"""Explicit per-warehouse stock updates for an existing online product."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from services.ozon_api import (get_warehouses, update_stocks, get_product_stocks, get_product_info_list,
                               get_product_info, _call_ozon_api, OzonAPIError)


def _stock_failure(request, error):
    """A lost HTTP response is uncertain; an explicit rejection is not accepted."""
    message = getattr(error, 'message', str(error))
    uncertain = isinstance(error, OzonAPIError) and (error.status_code is None or error.status_code >= 500)
    retryable = any(code in message.upper() for code in ('PRODUCT_IS_NOT_CREATED', 'NOT_PASS_MODERATION'))
    return {**request, 'status': 'submitted' if uncertain else 'failed',
            'errors': [] if uncertain else [message], 'retryable': retryable,
            'requestUncertain': uncertain, 'acknowledged': False,
            'message': ('库存请求结果未知，先回读确认；不会自动重复写入：' if uncertain else
                        '商品尚未就绪，将在审核通过且当前无库存时补交：' if retryable else '库存提交失败：') + message,
            'checkedAt': datetime.now(timezone.utc).isoformat()}


def warehouse_choices(client_id, api_key, refresh=False):
    choices = []
    for row in get_warehouses(client_id=client_id, api_key=api_key, force=refresh):
        if not isinstance(row, dict) or not row.get('warehouse_id'):
            continue
        status = str(row.get('status') or '').lower()
        choices.append({'warehouseId': str(row['warehouse_id']), 'name': str(row.get('name') or row['warehouse_id']),
                        'status': status, 'disabled': row.get('is_active') is False or status in ('closed', 'disabled', 'archived', 'blocked'),
                        'type': 'rFBS' if row.get('is_rfbs') is True else 'FBS' if row.get('is_rfbs') is False else '',
                        'address': row.get('address') if isinstance(row.get('address'), str) else ''})
    return choices


def stock_request(product, item, client_id, api_key):
    if product.get('stockUpdateRequested') is not True:
        return None
    skus = product.get('skus') or []
    if len(skus) > 1:
        raise ValueError('在线库存更新仅支持当前 SKU')
    raw = skus[0].get('stock') if skus else product.get('stock')
    try:
        value = Decimal(str(raw))
        if not value.is_finite() or value < 0 or value != value.to_integral_value():
            raise ValueError()
        quantity = int(value)
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        raise ValueError('仓库库存必须填写大于或等于 0 的整数')
    warehouse_id = str(product.get('stockWarehouseId') or '')
    if not warehouse_id:
        raise ValueError('请选择库存仓库，再提交库存数量')
    choices = warehouse_choices(client_id, api_key)
    selected = next((choice for choice in choices if choice['warehouseId'] == warehouse_id), None)
    if not selected:
        raise ValueError('所选仓库不属于当前店铺，请刷新仓库列表后重选')
    if selected['disabled']:
        raise ValueError('所选仓库已停用，请选择可用仓库')
    if not (item.get('ozonOfferId') or item.get('sku')) or not (item.get('ozonProductId') or item.get('productId')):
        raise ValueError('该商品缺少 Ozon 货号或商品 ID，无法更新库存')
    return {**selected, 'requested': quantity,
            'offerId': str(item.get('ozonOfferId') or item.get('sku') or ''),
            'productId': str(item.get('ozonProductId') or item.get('productId') or '')}


def stock_requests(product, item, client_id, api_key):
    if product.get('stockUpdateRequested') is not True:
        return []
    if 'warehouseStocks' not in product:
        return [stock_request(product, item, client_id, api_key)]
    rows = product['warehouseStocks']
    if not isinstance(rows, list) or len(rows) > 100:
        raise ValueError('仓库库存格式无效，最多支持 100 个仓库')
    requests, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('仓库库存格式无效')
        if row.get('stock') in (None, ''):
            continue  # Blank means leave unchanged, never zero.
        warehouse_id = str(row.get('warehouseId') or '')
        if warehouse_id in seen:
            raise ValueError('同一仓库不能重复填写')
        seen.add(warehouse_id)
        requests.append(stock_request({'stockUpdateRequested': True, 'stock': row['stock'],
                                       'stockWarehouseId': warehouse_id}, item, client_id, api_key))
    if not requests:
        raise ValueError('请至少填写一个仓库的库存；留空表示不修改，0 表示清零')
    return requests


def summarize_stock_results(results):
    if len(results) == 1:
        return results[0]
    statuses = [row['status'] for row in results]
    status = 'verified' if all(state == 'verified' for state in statuses) else 'failed' if all(state == 'failed' for state in statuses) else 'partial' if 'failed' in statuses else 'submitted'
    actual = next((row['totalPresent'] for row in reversed(results) if row.get('totalPresent') is not None), None)
    return {'rows': results, 'status': status, 'checkedAt': results[-1]['checkedAt'], 'totalPresent': actual,
            'message': '；'.join(row['message'] for row in results)}


def submit_stock_requests(requests, client_id, api_key):
    return summarize_stock_results([submit_stock(row, client_id, api_key) for row in requests])


def verify_stock_result(previous, client_id, api_key, info=None):
    rows, fresh = [], []
    for row in previous.get('rows', [previous]):
        if row['status'] == 'verified':
            # A completed stock write is a receipt, not a permanent stock target.
            # Sales or manual Ozon edits must not turn it back into a pending write.
            rows.append(row)
            continue
        checked = verify_stock(row, client_id, api_key, info=info)
        if checked['status'] == 'verified':
            checked.update(retryable=False, requestUncertain=False)
        elif row['status'] == 'failed':
            # A manual Ozon repair can confirm an earlier rejected request.
            # Unmatched readback keeps that rejection; this function never writes.
            checked = {**row, 'actual': checked.get('actual'), 'totalPresent': checked.get('totalPresent'),
                       'checkedAt': checked['checkedAt']}
        rows.append(checked)
        fresh.append(checked)
    result = summarize_stock_results(rows)
    if fresh and len(rows) > 1:
        result['totalPresent'] = next((row['totalPresent'] for row in reversed(fresh)
                                       if row.get('totalPresent') is not None), None)
        result['checkedAt'] = fresh[-1]['checkedAt']
    return result


def inventory_snapshot(item, client_id, api_key, refresh=False):
    choices = warehouse_choices(client_id, api_key, refresh)
    offer = str(item.get('ozonOfferId') or item.get('sku') or '')
    totals = get_product_stocks(offer_ids=[offer], client_id=client_id, api_key=api_key).get(offer)
    direct = {str(row['warehouse_id']): row['present'] for row in (totals or {}).get('warehouses', []) if row.get('warehouse_id')}
    warning = ''
    # A zero aggregate proves every warehouse has zero stock; otherwise missing rows remain unknown.
    if (totals or {}).get('present') != 0 and any(row['warehouseId'] not in direct for row in choices):
        try:
            info = get_product_info(product_id=item.get('ozonProductId') or item.get('productId'), client_id=client_id, api_key=api_key)
            if info.get('sku'):
                response = _call_ozon_api('/v2/product/info/stocks-by-warehouse/fbs', {'sku': [int(info['sku'])], 'limit': 1000}, client_id, api_key)
                for product in response.get('products') or []:
                    if str(product.get('sku') or '') != str(info['sku']) and str(product.get('offer_id') or '') != offer:
                        continue
                    for row in product.get('stocks') or [product]:
                        value = row.get('present', row.get('free_stock'))
                        if row.get('warehouse_id') and value is not None:
                            direct[str(row['warehouse_id'])] = int(value)
        except (OzonAPIError, ValueError, TypeError) as error:
            warning = '分仓库存读取未完成：' + getattr(error, 'message', str(error))
    return {'warehouses': [{**row, 'present': direct.get(row['warehouseId'], 0 if (totals or {}).get('present') == 0 else None)} for row in choices],
            'totalPresent': (totals or {}).get('present'), 'warning': warning,
            'checkedAt': datetime.now(timezone.utc).isoformat()}


def _warehouse_readback(request, client_id, api_key, info=None):
    credentials = {'client_id': client_id, 'api_key': api_key}
    info = info or get_product_info(product_id=request['productId'], **credentials)
    sku = info.get('sku')
    if not sku:
        return None
    response = _call_ozon_api('/v2/product/info/stocks-by-warehouse/fbs',
                              {'sku': [int(sku)], 'limit': 1000}, client_id, api_key)
    products = response.get('products')
    if not isinstance(products, list) or response.get('has_next'):
        return None
    for product in products:
        if not isinstance(product, dict):
            continue
        if str(product.get('sku') or '') != str(sku) and str(product.get('offer_id') or '') != request['offerId']:
            continue
        for row in product.get('stocks') or [product]:
            if not isinstance(row, dict) or str(row.get('warehouse_id') or '') != request['warehouseId']:
                continue
            present = row.get('present', row.get('free_stock'))
            if present is not None:
                return int(present)
    return None


def verify_stock(request, client_id, api_key, info=None, snapshot=None):
    result = {**request, 'checkedAt': datetime.now(timezone.utc).isoformat(),
              'status': 'submitted', 'errors': [], 'totalPresent': None, 'actual': None}
    try:
        aggregate = snapshot['aggregate'] if snapshot is not None else get_product_stocks(offer_ids=[request['offerId']], client_id=client_id, api_key=api_key)
        actual = aggregate.get(request['offerId'])
        result['totalPresent'] = actual.get('present') if actual else None
        # Some stock responses include warehouse IDs directly; others only contain FBS totals.
        target = next((row for row in (actual or {}).get('warehouses', [])
                       if str(row.get('warehouse_id') or '') == request['warehouseId']), None)
        if target is None and snapshot is not None and snapshot.get('error'):
            raise OzonAPIError(snapshot['error'])
        present = target.get('present') if target else (
            snapshot['warehouses'].get((request['offerId'], request['warehouseId'])) if snapshot is not None
            else _warehouse_readback(request, client_id, api_key, info))
        if present is None and result['totalPresent'] == 0 and request['requested'] == 0:
            present = 0
        result['actual'] = present
        if present == request['requested']:
            result['status'] = 'verified'
            result['message'] = f"{request['name']} 库存已回读确认：{present} 件"
        else:
            current = '尚未返回该仓库库存' if present is None else f'当前回读 {present} 件'
            result['message'] = f"已向 {request['name']} 提交 {request['requested']} 件，{current}，尚未确认生效；可单笔同步复核"
    except (OzonAPIError, ValueError, TypeError) as error:
        result['message'] = f"库存已提交，回读未完成：{getattr(error, 'message', str(error))}；可单笔同步复核"
    return result


def verify_stock_batch(requests, client_id, api_key):
    """Read each batch once, including warehouse stock when totals lack warehouse IDs."""
    if len(requests) == 1:
        return [verify_stock(requests[0], client_id, api_key)]
    results = []
    for start in range(0, len(requests), 100):
        chunk = requests[start:start + 100]
        snapshot = {'aggregate': {}, 'warehouses': {}}
        try:
            snapshot['aggregate'] = get_product_stocks(
                offer_ids=list(dict.fromkeys(row['offerId'] for row in chunk)),
                client_id=client_id, api_key=api_key)
            missing = [row for row in chunk if not any(
                str(stock.get('warehouse_id') or '') == row['warehouseId']
                for stock in snapshot['aggregate'].get(row['offerId'], {}).get('warehouses', []))
                and not (row['requested'] == 0 and snapshot['aggregate'].get(row['offerId'], {}).get('present') == 0)]
            if missing:
                infos = get_product_info_list([row['productId'] for row in missing], client_id=client_id, api_key=api_key)
                offers = {str(row.get('sku')): str(row.get('offer_id') or '') for row in infos if row.get('sku')}
                if offers:
                    response = _call_ozon_api('/v2/product/info/stocks-by-warehouse/fbs',
                                              {'sku': [int(sku) for sku in offers], 'limit': 1000}, client_id, api_key)
                    if not response.get('has_next'):
                        for product in response.get('products') or []:
                            offer = offers.get(str(product.get('sku'))) or str(product.get('offer_id') or '')
                            for stock in product.get('stocks') or [product]:
                                present = stock.get('present', stock.get('free_stock'))
                                if stock.get('warehouse_id') and present is not None:
                                    snapshot['warehouses'][(offer, str(stock['warehouse_id']))] = int(present)
        except (OzonAPIError, ValueError, TypeError) as error:
            snapshot['error'] = getattr(error, 'message', str(error))
        results.extend(verify_stock(row, client_id, api_key, snapshot=snapshot) for row in chunk)
    return results


def submit_stock_batch(requests, client_id, api_key):
    """Submit all SKUs before readback so slow reads cannot delay the next SKU's write."""
    results = []
    for start in range(0, len(requests), 100):
        chunk = requests[start:start + 100]
        try:
            response = update_stocks([
                {'offer_id': row['offerId'], 'product_id': row['productId'],
                 'warehouse_id': int(row['warehouseId']), 'stock': row['requested']} for row in chunk],
                client_id=client_id, api_key=api_key, verify_readback=False)
        except (OzonAPIError, ValueError, TypeError) as error:
            results.extend(_stock_failure(row, error) for row in chunk)
            continue
        accepted = []
        for row in chunk:
            acknowledgements = [ack for ack in response.get('stocks', []) if isinstance(ack, dict)
                                and (str(ack.get('offer_id') or '') == row['offerId']
                                     or str(ack.get('product_id') or '') == row['productId'])
                                and (not ack.get('warehouse_id') or str(ack['warehouse_id']) == row['warehouseId'])]
            rejected = next((ack for ack in acknowledgements if ack.get('errors') or ack.get('updated') is False), None)
            if rejected is not None:
                message = str(rejected.get('errors') or 'Ozon 未接受该仓库的库存更新')
                results.append(_stock_failure(row, OzonAPIError(message, 400)))
            else:
                accepted.append({**row, 'acknowledged': bool(acknowledgements and all(ack.get('updated') is True for ack in acknowledgements))})
        for result in verify_stock_batch(accepted, client_id, api_key):
            if not result['acknowledged'] and result['status'] != 'verified':
                result['message'] = '平台回执未明确确认该货号及仓库；' + result['message']
            results.append(result)
    return results


def submit_stock(request, client_id, api_key):
    return submit_stock_batch([request], client_id, api_key)[0]
