"""Persist actionable platform feedback, keeping moderation and update failures separate."""
import json
from datetime import datetime, timezone

from models import online_product_editor as editor_cache
from services.ozon_api import get_import_info, OzonAPIError


def normalize_errors(errors):
    result, seen = [], set()
    if not isinstance(errors, list):
        errors = [errors] if errors else []
    for error in errors[:100]:
        if isinstance(error, str):
            item = {'message': error}
        elif isinstance(error, dict):
            item = {key: str(error[key]) for key in
                    ('code', 'field', 'attribute_id', 'attribute_name', 'level', 'state')
                    if error.get(key) not in (None, '')}
            item['message'] = str(error.get('description') or error.get('message') or error.get('text') or '')
        else:
            continue
        identity = json.dumps(item, sort_keys=True)
        if identity not in seen and (item.get('message') or item.get('code')):
            seen.add(identity)
            result.append(item)
    return result


def extract_diagnostics(info):
    statuses = info.get('statuses') if isinstance(info.get('statuses'), dict) else {}
    return {
        'statusName': str(statuses.get('status_name') or ''),
        'statusDescription': str(statuses.get('status_description') or ''),
        'statusTooltip': str(statuses.get('status_tooltip') or ''),
        'moderateStatus': str(statuses.get('moderate_status') or ''),
        'validationStatus': str(statuses.get('validation_status') or ''),
        'failedStage': str(statuses.get('status_failed') or ''),
        'statusUpdatedAt': str(statuses.get('status_updated_at') or ''),
        'errors': normalize_errors(info.get('errors')),
    }


def enrich_update_diagnostics(local_data, existing, client_id, api_key):
    """Only query locally known update tasks for products with an active issue."""
    if not existing or local_data.get('status') not in ('update_failed', 'rejected', 'reviewing'):
        return local_data
    cached = editor_cache.read(existing['id'])
    if not cached or not cached.get('task_id'):
        return local_data
    diagnostics = json.loads(local_data.get('ozon_diagnostics') or '{}')
    diagnostics.update(updateTaskId=str(cached['task_id']),
                       updateCheckedAt=datetime.now(timezone.utc).isoformat())
    try:
        response = get_import_info(cached['task_id'], client_id=client_id, api_key=api_key)
        result = response.get('result') if isinstance(response, dict) else None
        items = result.get('items') if isinstance(result, dict) else None
        if not isinstance(items, list):
            raise OzonAPIError('平台未返回有效的更新任务明细', 502)
        offer_id = str(local_data.get('ozon_offer_id') or '')
        product_id = str(local_data.get('ozon_product_id') or '')
        matching = [item for item in items if isinstance(item, dict)
                    and ((offer_id and str(item.get('offer_id') or '') == offer_id)
                         or (product_id and str(item.get('product_id') or '') == product_id))]
        diagnostics['updateErrors'] = normalize_errors([error for item in matching for error in normalize_errors(item.get('errors'))])
        diagnostics['updateStatuses'] = [str(item.get('status') or '') for item in matching]
        if not matching:
            diagnostics['updateQueryError'] = '平台暂未返回这件商品的更新结果'
    except OzonAPIError as error:
        # Do not replace the actual product status with a diagnostic query failure.
        diagnostics['updateQueryError'] = error.message
        if error.status_code in (401, 403, 429):
            local_data['_diagnostics_api_error'] = error
    local_data['ozon_diagnostics'] = json.dumps(diagnostics, ensure_ascii=False)
    return local_data
