"""CEL calculator and tariff management, using existing local business API policy."""
import io
from flask import Blueprint, request, send_file
from db import query
from services import cel_pricing_service as cel
from services.cel_import_service import MAX_FILE
from utils.response import success_response, error_response, handle_errors

cel_pricing_bp = Blueprint('cel_pricing', __name__)


@cel_pricing_bp.route('/cel/versions', methods=['GET'])
@handle_errors
def versions():
    return success_response(cel.list_versions())


@cel_pricing_bp.route('/cel/versions/import', methods=['POST'])
@handle_errors
def upload():
    uploaded = request.files.get('file')
    if uploaded is None:
        return error_response('请选择 .xlsx 资费文件')
    raw = uploaded.stream.read(MAX_FILE + 1)
    return success_response(cel.import_version(raw, uploaded.filename or '', request.form.get('label')), msg='资费草稿已解析，请核对差异后启用')


@cel_pricing_bp.route('/cel/versions/<version_id>', methods=['GET'])
@handle_errors
def version(version_id):
    return success_response({'version': cel.get_version(version_id), 'diff': cel.version_diff(version_id),
                             'events': query('SELECT action,note,created_at FROM cel_tariff_events WHERE version_id=? ORDER BY id DESC', (version_id,))})


@cel_pricing_bp.route('/cel/versions/<version_id>/file', methods=['GET'])
@handle_errors
def original(version_id):
    row = query('SELECT filename,source_file FROM cel_tariff_versions WHERE id=?', (version_id,), one=True)
    if not row:
        return error_response('未找到资费文件', 404)
    return send_file(io.BytesIO(row['source_file']), download_name=row['filename'], as_attachment=True,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@cel_pricing_bp.route('/cel/versions/<version_id>/activate', methods=['POST'])
@handle_errors
def activate(version_id):
    data = request.get_json()
    if not isinstance(data, dict) or 'baseVersionId' not in data:
        return error_response('请先查看与当前版本的差异')
    return success_response(cel.activate_version(version_id, data['baseVersionId'], data.get('acknowledgeExclusions'), data.get('effectiveAt'), data.get('note', '')))


@cel_pricing_bp.route('/cel/versions/<version_id>/cancel', methods=['POST'])
@handle_errors
def cancel(version_id):
    cel.cancel_scheduled(version_id)
    return success_response(msg='已取消待生效版本')


@cel_pricing_bp.route('/cel/calculate', methods=['POST'])
@handle_errors
def calculate():
    return success_response(cel.calculate(request.get_json()))


@cel_pricing_bp.route('/cel/history', methods=['POST', 'GET'])
@handle_errors
def history():
    if request.method == 'POST':
        return success_response(cel.save_calculation(request.get_json()), msg='已保存测算与资费版本')
    return success_response(cel.get_history())


@cel_pricing_bp.route('/cel/history/<history_id>', methods=['GET'])
@handle_errors
def history_detail(history_id):
    return success_response(cel.get_history(history_id))
