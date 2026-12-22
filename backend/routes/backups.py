"""Administrator-only local snapshots. Never serve the database or key over HTTP."""
from flask import Blueprint, request
from services.backups import archives, create_backup, directory, inspect_backup
from utils.response import success_response, handle_errors

backups_bp = Blueprint('backups', __name__)


def _body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get('password', ''), str):
        raise ValueError('备份请求格式无效')
    return data


@backups_bp.get('/backups')
@handle_errors
def list_backups():
    return success_response({'directory': str(directory()), 'rows': archives()})


@backups_bp.post('/backups')
@handle_errors
def snapshot():
    return success_response(create_backup(_body().get('password', '')))


@backups_bp.post('/backups/verify')
@backups_bp.post('/backups/restore')
@handle_errors
def verify_or_restore():
    body = _body()
    return success_response(inspect_backup(body.get('name'), body.get('password'), request.path.endswith('/restore')))
