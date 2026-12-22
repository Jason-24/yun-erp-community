"""
上架记录相关 API 路由
提供上架记录的增删改查、状态筛选、统计等接口
"""
from flask import Blueprint, request, g
from models.product import PublishRecord, Product, PublishTask
from services.publish_service import PublishService, publish_task_record_fields, latest_publish_task, _sync_publish_record
from utils.response import success_response, error_response, paginate_response, handle_errors
from utils.validators import extract_pagination
from utils.workbench_filters import ATTENTION_STATUSES

publish_record_bp = Blueprint('publish_records', __name__)


class _PublishTaskLookup:
    """Index a single read snapshot; preserve the existing latest-attempt ordering."""
    def __init__(self, tasks):
        self.tasks = tasks
        self.by_product = {}
        self.by_store = {}
        groups = {}
        for task in tasks:
            product_id = task.get('productId')
            store_id = str(task.get('storeId') or '')
            self.by_product.setdefault(product_id, []).append(task)
            self.by_store.setdefault(str(task.get('storeId')), []).append(task)
            groups.setdefault((product_id, store_id), []).append(task)
        self.latest = {key: latest_publish_task(group, *key) for key, group in groups.items()}

    def candidates(self, record):
        if record.get('productId'):
            return self.by_product.get(record['productId'], [])
        if record.get('storeId'):
            return self.by_store.get(str(record['storeId']), [])
        return self.tasks


def _record_currency(record):
    """推断记录价格所属币种（店铺合同币种优先，其次商品自身币种）

    price 存的始终是店铺币种金额，展示时必须用同一个币种符号，
    不能一律写成 ₽（跨境店铺多为 CNY）。
    """
    store_id = record.get('storeId')
    currency = ''
    if store_id:
        try:
            from services.publish_service import _get_store_currency
            currency = _get_store_currency(store_id) or ''
        except Exception:
            currency = ''
    if not currency:
        product_id = record.get('productId')
        if product_id:
            try:
                product = Product.find_by_id(product_id)
            except Exception:
                product = None
            if product:
                currency = product.get('currencyCode') or product.get('currency') or ''
    return currency


def _with_currency(record):
    """给记录补上 currency 字段（老记录没有该字段，读取时兜底推断）"""
    if not isinstance(record, dict):
        return record
    if not record.get('storeName') and record.get('storeId'):
        from models.account import Store
        store = Store.find_by_store_id(record['storeId'])
        if store:
            record = {**record, 'storeName': store.get('alias') or store.get('store_name') or store.get('name') or ''}
    if record.get('currency'):
        return record
    return {**record, 'currency': _record_currency(record)}


def _find_task_for_record(record, tasks=None):
    """按 ozonTaskId 把上架记录对回真实的 PublishTask

    找不到时退化为最小任务对象（check_status 只依赖 id/productId/ozonTaskId），
    保证「刷新状态」至少能把产品与记录状态改对。
    """
    tasks = PublishTask.find_all() if tasks is None else tasks
    if isinstance(tasks, _PublishTaskLookup):
        newest = tasks.latest.get((record.get('productId'), str(record.get('storeId') or '')))
        tasks = tasks.candidates(record)
    else:
        newest = latest_publish_task(tasks, record.get('productId'), record.get('storeId'))
    if newest:
        return newest
    candidates = [task for task in tasks
                  if (not record.get('productId') or task.get('productId') == record['productId'])
                  and (not record.get('storeId') or str(task.get('storeId')) == str(record['storeId']))]
    if record.get('localTaskId'):
        found = next((task for task in candidates if task.get('id') == record['localTaskId']), None)
        if found:
            return found
    ozon_task_id = record.get('ozonTaskId')
    if ozon_task_id:
        for task in candidates:
            if str(task.get('ozonTaskId') or '') == str(ozon_task_id):
                return task
    elif record.get('productId') and candidates:
        return max(candidates, key=lambda task: (task.get('createdAt') or '', task.get('updatedAt') or ''))
    return {
        'id': record.get('id'),
        'productId': record.get('productId'),
        'ozonTaskId': ozon_task_id,
        'storeId': record.get('storeId'),
    }


def _with_task_state(record, tasks=None):
    task = _find_task_for_record(record, tasks)
    if task.get('id') == record.get('id'):
        return record
    return {**record, **publish_task_record_fields(task),
            'status': 'processing' if task.get('status') == 'pending' else task.get('status', record.get('status')),
            'ozonTaskId': task.get('ozonTaskId'),
            'ozonProductId': task.get('ozonProductId') or record.get('ozonProductId'),
            'error': task.get('error'), 'errors': task.get('errors') or []}


def _refresh_record_status(record):
    """向 Ozon 复核单条记录的状态

    Returns:
        dict: {'status': 'refreshed'|'skipped'|'failed', 'record': dict, 'message': str}
    """
    task = _find_task_for_record(record)
    record = _with_task_state(record, [task])
    if not task.get('ozonTaskId'):
        if record.get('status') == 'failed':
            message = '尚未提交到 Ozon，无法同步平台状态；请修复失败原因后点击“重试”。'
            if record.get('error'):
                message += f"原因：{record['error']}"
        else:
            message = '本地任务尚未提交到 Ozon，当前仅更新本地进度。'
            if record.get('stageMessage'):
                message += record['stageMessage']
        if task.get('status'):
            product = Product.find_by_id(task.get('productId'))
            updated = _sync_publish_record(product, task) if product else record
            return {'status': 'refreshed', 'record': _with_currency(updated or record),
                    'message': message, 'localOnly': True}
        return {'status': 'skipped', 'record': record, 'localOnly': True,
                'message': '未找到本地任务且没有 Ozon 任务 ID，无法同步平台状态，请先提交上架'}

    try:
        status_info = PublishService.check_status(task)
    except Exception as e:
        return {'status': 'failed', 'record': record, 'message': f'刷新失败: {e}'}

    update_data = {'status': status_info.get('status', record.get('status')), 'ozonTaskId': task.get('ozonTaskId')}
    update_data.update({key: status_info[key] for key in ('lastCheckedAt', 'lastCheckSucceeded', 'queryLastError',
                                                        'platformStatuses', 'platformProducts', 'checkMessage',
                                                        'skuProgress', 'completedAt', 'stockPush', 'stockPushed') if key in status_info})
    if status_info.get('ozonProductId'):
        update_data['ozonProductId'] = status_info['ozonProductId']
    if status_info.get('errors'):
        update_data['errors'] = status_info['errors']
    if status_info.get('error'):
        update_data['error'] = status_info['error']
    elif status_info.get('status') in ('published', 'processing') and status_info.get('querySuccess') is not False:
        # 审核错误已消失（用户改完重新提交）时清掉旧原因，避免一直挂红字
        update_data['error'] = None
        update_data['errors'] = []

    product = Product.find_by_id(task.get('productId'))
    if product and task.get('id') != record.get('id'):
        updated = _sync_publish_record(product, {**task, **update_data})
        updated = _with_task_state(updated or record)
        if updated.get('localTaskId') != task.get('id'):
            return {'status': 'refreshed', 'record': _with_currency(updated),
                    'message': '查询期间已有新的提交，现显示最新任务状态'}
    else:
        # Legacy records without a local task still need their queried result saved.
        updated = PublishRecord.update(record['id'], update_data)
    return {
        'status': 'failed' if status_info.get('querySuccess') is False else 'refreshed',
        'record': _with_currency(updated or {**record, **update_data}),
        'message': status_info.get('message', '状态已更新'),
        'localOnly': False,
    }


@publish_record_bp.route('/publish-records', methods=['GET'])
@handle_errors
def get_publish_records():
    """获取上架记录列表（支持分页、状态筛选、关键词搜索）"""
    pagination = extract_pagination(request.args)
    status = request.args.get('status', '')
    keyword = request.args.get('keyword', '')
    store_id = request.args.get('storeId', '')

    tasks = _PublishTaskLookup(PublishTask.find_all())
    records = PublishRecord.find_all()
    product_ids = set(filter(None, request.args.get('productIds', '').split(',')))
    if product_ids:
        records = [record for record in records if str(record.get('productId')) in product_ids]
    if store_id:
        records = [r for r in records if str(r.get('storeId') or '') == store_id]
    filtered = [_with_task_state(record, tasks) for record in records]
    extra = {}
    if request.args.get('includeStats') == '1':
        extra['stats'] = _record_stats(filtered)

    # Status filtering must use current tasks, not the record's historical status.
    if status == 'attention':
        filtered = [r for r in filtered if r.get('status') in ATTENTION_STATUSES]
    elif status:
        filtered = [r for r in filtered if r.get('status') == status]
    if keyword:
        kw = keyword.lower()
        fields = ('title', 'sourceName', 'sourceId', 'publisher', 'ozonProductId',
                  'sku', 'offerId', 'offer_id', 'error', 'errors')
        filtered = [r for r in filtered if str(r.get('id')) == keyword
                    or any(kw in str(r.get(field) or '').lower() for field in fields)]

    # 按创建时间倒序
    filtered.sort(key=lambda x: x.get('createdAt', ''), reverse=True)

    total = len(filtered)
    start = (pagination['page'] - 1) * pagination['pageSize']
    end = start + pagination['pageSize']
    page_items = [_with_currency(r) for r in filtered[start:end]]

    return paginate_response(page_items, total, **pagination, **extra)


@publish_record_bp.route('/publish-records/stats', methods=['GET'])
@handle_errors
def get_publish_stats():
    """获取上架记录各状态统计"""
    tasks = _PublishTaskLookup(PublishTask.find_all())
    store_id = request.args.get('storeId')
    stats = _record_stats(_with_task_state(record, tasks) for record in PublishRecord.find_all()
                          if not store_id or str(record.get('storeId') or '') == store_id)
    total = stats.pop('total')
    return success_response(data={'stats': stats, 'total': total})


def _record_stats(records):
    stats = {key: 0 for key in ('pending', 'processing', 'published', 'failed', 'cancelled', 'published_with_errors', 'skipped')}
    for record in records:
        status = record.get('status', 'pending')
        stats[status] = stats.get(status, 0) + 1
    return {**stats, 'total': sum(stats.values())}


@publish_record_bp.route('/publish-records', methods=['POST'])
@handle_errors
def create_publish_record():
    """创建上架记录（手动添加或从商品发布）"""
    data = request.get_json()
    if not data:
        return error_response("请求体不能为空")

    product_id = data.get('productId')

    # 如果关联了商品，从商品中获取信息
    if product_id:
        product = Product.find_by_id(product_id)
        if product:
            data.setdefault('title', product.get('title', ''))
            data.setdefault('price', product.get('price', 0))
            data.setdefault('images', product.get('images', []))
            data.setdefault('currency', product.get('currencyCode') or product.get('currency') or '')

    record = PublishRecord.create(data)
    return success_response(data=_with_currency(record), msg="上架记录已创建")


@publish_record_bp.route('/publish-records/batch', methods=['POST'])
@handle_errors
def batch_create_publish_records():
    """批量创建上架记录（从商品列表发布）"""
    data = request.get_json()
    if not data:
        return error_response("请求体不能为空")

    product_ids = data.get('productIds', [])
    store_id = data.get('storeId')
    store_name = data.get('storeName', '')
    publisher = data.get('publisher', '')

    if not product_ids:
        return error_response("请选择要发布的商品")

    records = []
    for pid in product_ids:
        product = Product.find_by_id(pid)
        if not product:
            continue

        record = PublishRecord.create({
            "productId": pid,
            "title": product.get('title', ''),
            "price": product.get('price', 0),
            "images": product.get('images', []),
            "status": "pending",
            "platform": "ozon",
            "storeId": store_id,
            "storeName": store_name,
            "sourceUrl": product.get('originalUrl', ''),
            "sourceName": product.get('sourceName', ''),
            "sourceId": product.get('sourceId', ''),
            "publisher": publisher,
            "currency": _record_currency({'storeId': store_id, 'productId': pid}),
        })
        records.append(_with_currency(record))

    if not records:
        return error_response("未找到有效的商品")

    return success_response(
        data={"records": records, "count": len(records)},
        msg=f"已创建 {len(records)} 条上架记录"
    )


@publish_record_bp.route('/publish-records/<record_id>', methods=['GET'])
@handle_errors
def get_publish_record(record_id):
    """获取单条上架记录详情"""
    record = PublishRecord.find_by_id(record_id)
    if not record:
        return error_response("记录不存在", 404)
    return success_response(data=_with_currency(_with_task_state(record)))


@publish_record_bp.route('/publish-records/<record_id>', methods=['PUT'])
@handle_errors
def update_publish_record(record_id):
    """更新上架记录"""
    data = request.get_json()
    if not data:
        return error_response("请求体不能为空")

    # 移除不允许更新的字段
    for field in ['id', 'createdAt']:
        data.pop(field, None)

    updated = PublishRecord.update(record_id, data)
    if not updated:
        return error_response("记录不存在", 404)

    return success_response(data=updated, msg="更新成功")


@publish_record_bp.route('/publish-records/<record_id>', methods=['DELETE'])
@handle_errors
def delete_publish_record(record_id):
    """删除上架记录"""
    success = PublishRecord.delete(record_id)
    if not success:
        return error_response("记录不存在", 404)

    return success_response(msg="删除成功")


@publish_record_bp.route('/publish-records/<record_id>/submit', methods=['POST'])
@handle_errors
def submit_publish_record(record_id):
    """提交上架记录到 Ozon 平台"""
    record = PublishRecord.find_by_id(record_id)
    if not record:
        return error_response("记录不存在", 404)

    product_id = record.get('productId')
    if not product_id:
        return error_response("该记录未关联商品，无法提交发布")

    # 调用发布服务
    try:
        task = PublishService.create_task(
            product_id, record.get('platform', 'ozon'), store_id=record.get('storeId'),
        )

        # The service synchronizes the record. A stale HTTP snapshot must not
        # overwrite a worker that has already submitted or completed the task.
        if task.get('status') == 'failed':
            return error_response(task.get('error') or '后台发布任务启动失败，请重试', data=task)
        return success_response(data=task, msg="已提交发布")
    except Exception as e:
        return error_response(f"发布失败: {str(e)}")


@publish_record_bp.route('/publish-records/<record_id>/refresh', methods=['POST'])
@handle_errors
def refresh_publish_record(record_id):
    """刷新上架记录状态（从 Ozon 查询最新状态）"""
    record = PublishRecord.find_by_id(record_id)
    if not record:
        return error_response("记录不存在", 404)

    result = _refresh_record_status(record)
    if result['status'] == 'skipped':
        return success_response(data=_with_currency(record), msg=result['message'], localOnly=True)
    if result['status'] == 'failed':
        return error_response(result['message'], 502, data=result.get('record'))
    return success_response(data=result['record'], msg=result['message'], localOnly=result.get('localOnly', False))


@publish_record_bp.route('/publish-records/<record_id>/stock', methods=['GET'])
@handle_errors
def preview_publish_record_stock(record_id):
    from services.ozon_api import _get_store_credentials
    from services.online_stock_service import warehouse_choices
    from services.publish_inventory_service import stock_editor_items
    record = PublishRecord.find_by_id(record_id)
    if not record:
        return error_response('记录不存在', 404)
    task = _find_task_for_record(record)
    product = Product.find_by_id(record.get('productId'))
    if not product or not task.get('storeId'):
        return error_response('缺少关联商品或目标店铺')
    client_id, api_key = _get_store_credentials(task['storeId'])
    items = [{'offer_id': row.get('offerId'), 'product_id': row.get('productId')}
             for row in task.get('skuProgress') or []]
    return success_response(data={'warehouses': warehouse_choices(client_id, api_key),
                                  'items': stock_editor_items(product, items),
                                  'taskId': task['id'], 'productUpdatedAt': product.get('updatedAt')})


@publish_record_bp.route('/publish-records/<record_id>/stock', methods=['POST'])
@handle_errors
def sync_publish_record_stock(record_id):
    """Submit edited SKU quantities to an explicitly selected shop warehouse."""
    from services.publish_service import sync_publish_inventory
    from services.publish_inventory_service import stock_snapshot, edited_stock_source, save_submitted_quantities
    record = PublishRecord.find_by_id(record_id)
    if not record:
        return error_response('记录不存在', 404)
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return error_response('库存请求格式无效')
    warehouse_id = str(data.get('warehouseId') or '')
    if not warehouse_id.isascii() or not warehouse_id.isdigit():
        return error_response('请选择目标库存仓库')
    task = _find_task_for_record(record)
    if not task.get('id') or not task.get('ozonTaskId'):
        return error_response('商品尚未提交到 Ozon，暂时无法同步库存')
    product = Product.find_by_id(task['productId'])
    if not product:
        return error_response('关联商品不存在', 404)
    if (data.get('taskId') and data['taskId'] != task['id']) or (
            data.get('productUpdatedAt') and data['productUpdatedAt'] != product.get('updatedAt')):
        return error_response('商品或发布任务已变化，请重新打开“同步库存”核对数量')
    reviewed_stock = stock_snapshot(product)
    source = None
    if 'stocks' in data:
        identities = [{'offer_id': row.get('offerId'), 'product_id': row.get('productId')}
                      for row in task.get('skuProgress') or []]
        try:
            source = edited_stock_source(product, data['stocks'], identities)
        except ValueError as error:
            return error_response(str(error))
    # Refresh identities with the record's own shop before any inventory write.
    status = PublishService.check_status(task, allow_stock_write=False, check_inventory=False)
    if status.get('querySuccess') is False or status.get('status') not in ('published', 'published_with_errors'):
        return error_response(status.get('message') or '尚未确认商品已创建，无法提交库存')
    task = PublishTask.find_by_id(task['id'])
    product = Product.find_by_id(task['productId'])
    if not product or stock_snapshot(product) != reviewed_stock:
        return error_response('查询期间 SKU 库存已变化，请重新打开“同步库存”核对数量')
    items = [{'offer_id': row.get('offerId'), 'product_id': row.get('productId')}
             for row in task.get('skuProgress') or []]
    result = sync_publish_inventory(task, product, items, warehouse_id=warehouse_id, stock_source=source)
    if not result:
        return error_response('查询期间已有新提交，请刷新后重试')
    if source is not None:
        save_submitted_quantities(product['id'], reviewed_stock, result, warehouse_id)
    # The stock service already read the selected warehouse. Persist that result
    # without repeating the full import query and every SKU's inventory readback.
    errors = list(status.get('errors') or [])
    if result.get('status') in ('failed', 'partial', 'submitted'):
        errors.append(result.get('message') or '库存尚未回读确认')
    state = 'published_with_errors' if errors else status['status']
    message = (status.get('checkMessage') or status.get('message') or '').split('；其中 ')[0]
    fields = {'status': state, 'errors': errors, 'error': '; '.join(errors) or None,
              'checkMessage': message + '；' + result.get('message', '')}
    PublishTask.update(task['id'], fields)
    from services.publish_service import _update_product_for_publish_task
    _update_product_for_publish_task(task, {'publishStatus': state, 'publishError': fields['error']})
    _sync_publish_record(Product.find_by_id(product['id']) or product, PublishTask.find_by_id(task['id']), store_name='')
    updated = PublishRecord.find_by_id(record_id)
    current_product = Product.find_by_id(product['id']) or product
    return success_response(data={'record': _with_currency(updated or record), 'stockPush': result,
                                  'productUpdatedAt': current_product.get('updatedAt')},
                            msg=result.get('message') or status.get('message'))


@publish_record_bp.route('/publish-records/batch/refresh', methods=['POST'])
@handle_errors
def batch_refresh_publish_records():
    """批量刷新上架记录状态

    body: {"ids": [...]}；不传 ids 时刷新所有 pending / processing 的记录。
    一次请求里逐个向 Ozon 复核，避免前端为每条记录各发一次请求。
    """
    data = request.get_json(silent=True) or {}
    ids = data.get('ids')

    if isinstance(ids, list) and ids:
        targets = []
        for record_id in ids:
            record = PublishRecord.find_by_id(record_id)
            if record:
                targets.append(record)
    else:
        targets = [
            record for record in PublishRecord.find_all()
            if record.get('status') in ('pending', 'processing') and record.get('ozonTaskId')
        ]

    refreshed = 0
    local_only = 0
    skipped = 0
    failed = 0
    messages = []
    for record in targets:
        result = _refresh_record_status(record)
        if result['status'] == 'refreshed':
            if result.get('localOnly'):
                local_only += 1
            else:
                refreshed += 1
            if result['message']:
                messages.append(result['message'])
        elif result['status'] == 'skipped':
            skipped += 1
        else:
            failed += 1
            messages.append(result['message'])

    return success_response(data={
        'total': len(targets),
        'refreshed': refreshed,
        'localOnly': local_only,
        'skipped': skipped,
        'failed': failed,
        'messages': messages[:10],
    }, msg=f'已查询 Ozon {refreshed} 条；未提交平台 {local_only} 条；查询失败 {failed} 条；跳过 {skipped} 条')


@publish_record_bp.route('/publish-records/batch/delete', methods=['POST'])
@handle_errors
def batch_delete_publish_records():
    """批量删除上架记录"""
    data = request.get_json()
    if not data:
        return error_response("请求体不能为空")

    ids = data.get('ids', [])
    if not ids:
        return error_response("请选择要删除的记录")

    g.audit_target = f'共 {len(ids)} 条上架记录'
    g.audit_detail = '、'.join(str(rid) for rid in ids[:10])
    deleted = 0
    for rid in ids:
        if PublishRecord.delete(rid):
            deleted += 1

    return success_response(data={"deleted": deleted}, msg=f"已删除 {deleted} 条记录")


@publish_record_bp.route('/publish-records/batch/submit', methods=['POST'])
@handle_errors
def batch_submit_publish_records():
    """批量提交上架记录"""
    data = request.get_json()
    if not data:
        return error_response("请求体不能为空")

    ids = data.get('ids', [])
    if (not isinstance(ids, list) or not ids
            or any(not isinstance(rid, str) or not rid for rid in ids)):
        return error_response("请选择要提交的记录")

    g.audit_target = f'共 {len(ids)} 条上架记录'
    g.audit_detail = '、'.join(ids[:10])
    results = []
    for rid in dict.fromkeys(ids):
        record = PublishRecord.find_by_id(rid)
        if not record or not record.get('productId'):
            results.append({'id': rid, 'status': 'skipped', 'error': '记录不存在或未关联商品'})
            continue

        try:
            task = PublishService.create_task(
                record['productId'], record.get('platform', 'ozon'), store_id=record.get('storeId'),
            )
            if task.get('status') == 'failed':
                results.append({'id': rid, 'status': 'failed', 'error': task.get('error') or '后台发布任务启动失败'})
            else:
                results.append({'id': rid, 'status': 'submitted', 'taskId': task['id'],
                                'reused': bool(task.get('reused'))})
        except Exception as e:
            results.append({"id": rid, "status": "failed", "error": str(e)})

    submitted = sum(item['status'] == 'submitted' for item in results)
    failed = sum(item['status'] == 'failed' for item in results)
    skipped = sum(item['status'] == 'skipped' for item in results)
    result_data = {'results': results, 'count': submitted, 'failedCount': failed, 'skippedCount': skipped}
    reused = sum(1 for item in results if item.get('reused'))
    result_data['reusedCount'] = reused
    message = f'新提交 {submitted - reused} 条，进行中 {reused} 条，失败 {failed} 条，跳过 {skipped} 条'
    if not submitted:
        first_error = next((item['error'] for item in results if item.get('error')), '')
        return error_response(f'{message}；{first_error}', data=result_data)
    return success_response(data=result_data, msg=message)
