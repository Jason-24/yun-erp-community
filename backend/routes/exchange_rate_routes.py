"""
汇率 API 路由
替代毛子 ERP 云端 /api.exchange_rate/index，提供专用的 CNY→RUB 汇率查询/更新接口

汇率数据复用 pricing_config 表中的 exchange_rate_cny_to_rub 字段，
本接口仅作为专用入口，便于前端汇率卡片单独调用。

接口:
- GET  /api/exchange_rate     获取当前汇率信息
- POST /api/exchange_rate      更新汇率
"""
from flask import Blueprint, request
from services.exchange_rate_service import get_settings, update_rate
from utils.response import success_response, error_response, handle_errors

exchange_rate_bp = Blueprint('exchange_rate', __name__)


@exchange_rate_bp.route('/exchange_rate', methods=['GET'])
@handle_errors
def get_exchange_rate():
    """获取当前汇率信息

    返回:
    {
        "currencyFrom": "CNY",
        "currencyTo": "RUB",
        "rate": 12.5,
        "updatedAt": "2026-06-29 12:00:00"
    }
    """
    return success_response(data=get_settings(required=False))


@exchange_rate_bp.route('/exchange_rate', methods=['POST'])
@handle_errors
def update_exchange_rate():
    """更新汇率（复用 update_pricing_config 持久化到 pricing_config 表）

    请求体:
    {
        "rate": 12.8        // 必填，新的 CNY→RUB 汇率（必须大于0）
    }
    """
    data = request.get_json()
    if not isinstance(data,dict):
        return error_response("请求体不能为空")

    return success_response(data=update_rate(data.get('rate'),data.get('revision')),msg='系统汇率已保存，新的测算和金额换算将使用此汇率')
