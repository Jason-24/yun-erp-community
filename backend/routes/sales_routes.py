"""GET reads local data only; the manual POST is the sole Ozon analytics entrypoint."""
from datetime import timedelta
from flask import Blueprint, request, g
from models.account import Store
from services.sales_service import (
    SalesError, get_store, read_control, read_histories, report_today, sync_sales, validate_range,
    sync_availability,
)
from utils.response import success_response, error_response, handle_errors

sales_bp = Blueprint('sales', __name__)


def _selection(values):
    start, end = validate_range(values.get('dateFrom'), values.get('dateTo'), for_sync=True)
    return get_store(values.get('storeId')), start, end


@sales_bp.route('/sales/stats', methods=['GET'])
@handle_errors
def get_sales_stats():
    try:
        stores = Store.find_all()
        # Explicit allowlist: no keys, cookies or other authorization material.
        choices = [{'id': s['id'], 'name': s.get('alias') or s.get('store_id'),
                    'storeId': s.get('store_id') or '',
                    'currency': s.get('currency') or '',
                    'authorized': s.get('auth_status') == 'active'} for s in stores]
        today = report_today()
        values = {'storeId': request.args.get('storeId') or (stores[0]['id'] if stores else None),
                  'dateFrom': request.args.get('dateFrom') or (today - timedelta(days=6)).isoformat(),
                  'dateTo': request.args.get('dateTo') or today.isoformat()}
        start, end = validate_range(values['dateFrom'], values['dateTo'])
        values.update(dateFrom=start, dateTo=end)
        snapshot = None
        coverage = None
        availability = sync_availability(start, end)
        if values['storeId'] == 'all':
            # Read all stores in one local query. Never combine their monetary amounts.
            saved = read_histories(stores, start, end, include_daily=False)
            return success_response(data={'stores': choices, 'selection': values, 'snapshot': None,
                'scope': 'all', 'snapshots': [{'store': store, **saved[store['id']]} for store in choices],
                'syncAvailability': availability,
                'today': today.isoformat(), 'control': read_control()})
        if values['storeId'] is not None:
            store = get_store(values['storeId'])
            values['storeId'] = store['id']
            history = read_histories([store], start, end)[store['id']]
            snapshot, coverage = history['snapshot'], history['coverage']
        return success_response(data={'stores': choices, 'selection': values, 'snapshot': snapshot,
                                      'coverage': coverage, 'syncAvailability': availability,
                                      'today': today.isoformat(), 'control': read_control()})
    except SalesError as error:
        return error_response(str(error), error.code)


@sales_bp.route('/sales/sync', methods=['POST'])
@handle_errors
def post_sales_sync():
    try:
        values = request.get_json(silent=True)
        if not isinstance(values, dict):
            raise SalesError('请求参数无效')
        store, start, end = _selection(values)
        g.audit_store = store['id']
        g.audit_detail = f'{start} 至 {end}'
        snapshot = sync_sales(store, start, end)
        return success_response(data={'snapshot': snapshot, 'control': read_control()}, msg='销售统计已同步')
    except SalesError as error:
        response, code = error_response(str(error), error.code, data={'control': read_control()})
        if code == 429:
            response.headers['Retry-After'] = str(read_control()['retryAfterSeconds'])
        return response, code
