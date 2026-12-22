"""
发布任务相关 API 路由
提供发布任务的提交、状态查询等接口
"""
from flask import Blueprint, request, g
from models.product import Product, PublishTask
from services.publish_service import PublishService
from utils.response import success_response, error_response, handle_errors

publish_bp = Blueprint('publish', __name__)


@publish_bp.route('/publish', methods=['POST'])
@handle_errors
def submit_publish():
    """提交发布任务

    请求体: { "productIds": ["id1", ...], "platform"?: "ozon", "storeId"?: "店铺ID" }
    storeId 用于多店铺发布，透传到 Ozon API 凭证和币种选择。
    """
    data = request.get_json()
    if not isinstance(data, dict) or not data:
        return error_response("请求体不能为空")

    product_ids = data.get('productIds', [])
    platform = data.get('platform', 'ozon')
    store_id = data.get('storeId')  # 多店铺发布：目标店铺 ID
    publish_mode = data.get('publishMode') or data.get('publish_mode')
    price_offset = data.get('price_offset', data.get('priceOffset', 0))

    if (not isinstance(product_ids, list) or not product_ids
            or any(not isinstance(pid, str) or not pid for pid in product_ids)):
        return error_response("请选择要发布的商品")
    product_ids = list(dict.fromkeys(product_ids))
    if not store_id:
        return error_response('请选择要发布到的 Ozon 店铺')

    options = {}
    if 'inventoryTarget' in data:
        from models.account import Store
        from models.store_warehouse import read
        target = data['inventoryTarget']
        shop = Store.find_by_store_id(str(store_id))
        if not shop or (target != 'skip' and target not in [
                str(w.get('warehouseId') or w.get('warehouse_id')) for w in read(shop['id']) if not w.get('disabled')]):
            raise ValueError('请同步并重新选择库存仓库')
        options['inventory_target'] = target
    g.audit_target = f'平台店铺 {store_id} · {len(product_ids)} 件商品'
    g.audit_detail = '、'.join(product_ids[:10])
    tasks = []
    invalid_ids = []
    for pid in product_ids:
        # 验证商品存在
        product = Product.find_by_id(pid)
        if not product:
            invalid_ids.append(pid)
            continue
        if 'reviewed' in data and (not isinstance(data['reviewed'], dict) or pid not in data['reviewed']
                                   or data['reviewed'][pid] != product.get('updatedAt')):
            tasks.append({'id': None, 'productId': pid, 'status': 'failed', 'error': '商品已变化，请重新检查'})
            continue

        try:
            if 'inventoryTarget' in data:
                options['reviewed_at'] = product.get('updatedAt')
            task = PublishService.create_task(
                pid, platform, store_id=store_id, publish_mode=publish_mode, price_offset=price_offset, **options,
            )
        except ValueError as exc:
            task = {'id': None, 'status': 'failed', 'productId': pid, 'error': str(exc)}
        tasks.append(task)

    if not tasks:
        hint = ''
        if invalid_ids:
            hint = f'（无效商品ID: {invalid_ids}；请确认传入的是后端返回的 data.id 而非源平台 productId）'
        return error_response(f"未找到有效的商品{hint}")

    # 返回任务详情（含状态和错误信息），便于前端识别立即失败的任务
    task_details = [
        {
            "id": t['id'],
            "productId": t.get('productId'),
            "status": t.get('status', 'pending'),
            "error": t.get('error'),
            "reused": t.get('reused', False),
        }
        for t in tasks
    ]
    failed_count = sum(1 for t in task_details if t['status'] == 'failed')

    # 若所有任务都立即失败，返回错误响应让前端明确感知
    if failed_count == len(task_details):
        first_error = task_details[0].get('error') or '发布失败'
        return error_response(
            f"发布失败: {first_error}",
            data={"tasks": task_details, "taskIds": [t['id'] for t in tasks if t['id']], "count": len(tasks),
                  "failedCount": failed_count, "skipped": invalid_ids, "skippedCount": len(invalid_ids)}
        )

    reused = sum(1 for t in task_details if t['reused'])
    msg = (f"新提交 {len(tasks) - failed_count - reused} 件，进行中 {reused} 件，"
           f"失败 {failed_count} 件，跳过 {len(invalid_ids)} 件")

    return success_response(
        data={
            "taskIds": [t['id'] for t in tasks if t['id']],
            "skipped": invalid_ids,
            "skippedCount": len(invalid_ids),
            "count": len(tasks),
            "tasks": task_details,
            "failedCount": failed_count,
        },
        msg=msg
    )


@publish_bp.route('/publish/<task_id>/status', methods=['GET'])
@handle_errors
def get_publish_status(task_id):
    """查询发布任务状态"""
    task = PublishTask.find_by_id(task_id)
    if not task:
        return error_response("任务不存在", 404)

    # 查询 Ozon 真实发布状态并同步到本地任务
    status_info = PublishService.check_status(task)

    current = PublishTask.find_by_id(task_id) or task
    return success_response(data={**status_info, 'imageProgress': current.get('imageProgress'),
                                  'stage': current.get('stage'), 'stageMessage': current.get('stageMessage')})


@publish_bp.route('/publish/<task_id>/retry', methods=['POST'])
@handle_errors
def retry_publish_task(task_id):
    """重试失败的发布任务（支持断点续传）

    将 failed 状态的任务重新提交到后台线程池。
    若任务在失败前已完成图片预处理和数据组装，且商品未被修改，
    则跳过前两步直接调用 Ozon API。
    """
    try:
        task = PublishService.retry_task(task_id)
    except ValueError as e:
        return error_response(str(e), 400)

    return success_response(data=task, msg="任务已重新提交，支持断点续传")
