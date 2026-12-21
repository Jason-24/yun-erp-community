"""Database settings API; saving/testing never changes the active database."""
from flask import Blueprint, request
from services import database_config_service as service
from utils.response import success_response, handle_errors

database_config_bp = Blueprint('database_config', __name__)


@database_config_bp.route('/config/database', methods=['GET'])
@handle_errors
def get_config():
    return success_response(data=service.public_config())


@database_config_bp.route('/config/database', methods=['PUT'])
@handle_errors
def save_config():
    return success_response(data=service.save_config(request.get_json(silent=True)),
                            msg='连接配置已保存，当前业务数据库仍为 SQLite')


@database_config_bp.route('/config/database/test', methods=['POST'])
@handle_errors
def test_config():
    data = request.get_json(silent=True)
    return success_response(data=service.test_connection({} if data is None and not request.data else data))


@database_config_bp.route('/config/database/status', methods=['GET'])
@handle_errors
def get_status():
    return success_response(data=service.status())
