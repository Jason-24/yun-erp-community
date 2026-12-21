"""
定时任务管理路由
提供任务列表、启停、手动触发、调度修改与执行记录查询接口
"""
from flask import Blueprint, request

from services import scheduler_service
from utils.response import success_response, error_response, handle_errors

job_bp = Blueprint('jobs', __name__)


@job_bp.route('/jobs', methods=['GET'])
@handle_errors
def list_jobs():
    """获取所有定时任务及其状态"""
    return success_response(data=scheduler_service.get_jobs())


@job_bp.route('/jobs/<job_id>/pause', methods=['POST'])
@handle_errors
def pause_job(job_id):
    """暂停任务"""
    scheduler_service.pause_job(job_id)
    return success_response(msg=f'任务 {job_id} 已暂停')


@job_bp.route('/jobs/<job_id>/resume', methods=['POST'])
@handle_errors
def resume_job(job_id):
    """恢复任务"""
    scheduler_service.resume_job(job_id)
    return success_response(msg=f'任务 {job_id} 已恢复')


@job_bp.route('/jobs/<job_id>/run', methods=['POST'])
@handle_errors
def run_job_now(job_id):
    """手动触发一次任务（后台执行，不等待完成）"""
    try:
        data = request.get_json(silent=True)
        if data is None:
            data = {}
        if not isinstance(data, dict):
            return error_response('执行选项无效', 400)
        scheduler_service.run_job_now(job_id, data.get('options'))
    except scheduler_service.JobAlreadyRunningError as exc:
        return error_response(str(exc), 409)
    return success_response(msg=f'任务 {job_id} 已触发，正在后台执行')


@job_bp.route('/jobs/<job_id>/stop', methods=['POST'])
@handle_errors
def stop_job_now(job_id):
    result = scheduler_service.stop_job(job_id)
    return success_response(data=result, msg='正在停止，等待当前请求结束；已完成的数据保留' if result['stopping'] else '本次任务已结束')


@job_bp.route('/jobs/<job_id>/schedule', methods=['PUT'])
@handle_errors
def update_schedule(job_id):
    """修改任务调度规则

    请求体: {"cron": "0 3 * * *"}
    """
    data = request.get_json(silent=True) or {}
    cron = scheduler_service.update_schedule(job_id, data.get('cron', ''))
    return success_response(msg=f'调度规则已更新为 {cron}')


@job_bp.route('/jobs/<job_id>/logs', methods=['GET'])
@handle_errors
def get_job_logs(job_id):
    """分页查询任务执行记录

    Query: page, pageSize
    """
    page = max(1, int(request.args.get('page', 1)))
    page_size = min(100, max(1, int(request.args.get('pageSize', 10))))
    logs, total = scheduler_service.get_logs(job_id, page, page_size)
    return success_response(data={
        'list': logs,
        'total': total,
        'page': page,
        'pageSize': page_size,
    })


@job_bp.route('/jobs/<job_id>/logs', methods=['DELETE'])
@handle_errors
def clear_job_logs(job_id):
    """清空指定任务的执行记录"""
    deleted = scheduler_service.clear_logs(job_id)
    return success_response(data={'deleted': deleted}, msg=f'已清空 {deleted} 条执行记录')


@job_bp.route('/jobs/deleted', methods=['GET'])
@handle_errors
def list_deleted_jobs():
    """已删除的任务（页面用「恢复默认任务」入口）"""
    return success_response(data=scheduler_service.get_deleted_jobs())


@job_bp.route('/jobs/<job_id>', methods=['DELETE'])
@handle_errors
def delete_job(job_id):
    """删除任务

    仅允许删除注册表里标了 deletable 的任务（如示例任务）；
    系统任务（类目同步）请用「暂停」，避免选品/发布缺数据。
    删除后不再注册、列表不再显示，可用 POST /api/jobs/restore 恢复。
    """
    info = scheduler_service.delete_job(job_id)
    return success_response(data=info, msg=f'任务「{info["name"]}」已删除')


@job_bp.route('/jobs/restore', methods=['POST'])
@handle_errors
def restore_jobs():
    """恢复被删除的任务

    请求体: {"jobIds": ["hello_world"]}，不传则恢复全部
    """
    data = request.get_json(silent=True) or {}
    job_ids = data.get('jobIds') or data.get('job_ids') or None
    restored = scheduler_service.restore_jobs(job_ids)
    if not restored:
        return success_response(data=[], msg='没有需要恢复的任务')
    return success_response(data=restored, msg=f'已恢复 {len(restored)} 个任务')
