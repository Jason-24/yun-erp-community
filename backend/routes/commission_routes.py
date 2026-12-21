"""Ozon category commission browsing and atomic official workbook updates."""
from flask import Blueprint, request
from services import commission_service as service
from utils.response import success_response, error_response, handle_errors

commission_bp = Blueprint('commissions', __name__)


@commission_bp.get('/commissions/resolve')
@handle_errors
def resolve():
    return success_response(service.resolve_selection(request.args.get('entryId')))


@commission_bp.get('/commissions/versions')
@handle_errors
def versions():
    return success_response(service.versions())


@commission_bp.get('/commissions')
@handle_errors
def entries():
    return success_response(service.list_entries(request.args))


@commission_bp.post('/commissions/import')
@handle_errors
def upload():
    file = request.files.get('file')
    if file is None:
        return error_response('请选择 .xlsx 官方类目佣金表')
    result = service.import_workbook(file.stream.read(service.MAX_FILE + 1), file.filename or '')
    return success_response(result, msg='该文件已导入，数据未重复更新' if result['duplicate'] else '类目佣金已更新')
