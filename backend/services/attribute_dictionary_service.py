"""Shared background preparation for category dictionary options.

Schema sync, editor preparation and picker requests use the same queue and keys.
Completed snapshots stay available while a refresh is in progress.
"""
import threading

_guard = threading.Lock()
_pending = set()
_slots = threading.BoundedSemaphore(4)


def is_syncing(key):
    with _guard:
        return key in _pending


def start_sync(key, description_category_id, type_id, attribute_id, dictionary_id, force=False):
    with _guard:
        if key in _pending:
            return
        _pending.add(key)

    def worker():
        try:
            from services.category_sync_service import sync_single_attribute_values
            with _slots:
                sync_single_attribute_values(description_category_id, type_id, attribute_id, dictionary_id, force=force)
        except Exception as error:
            from models.category import AttributeDictionaryValue
            AttributeDictionaryValue.record_sync_failure(dictionary_id, type_id, description_category_id, error)
        finally:
            with _guard:
                _pending.discard(key)

    try:
        threading.Thread(target=worker, daemon=True, name=f'dictionary_{key}').start()
    except Exception:
        with _guard:
            _pending.discard(key)
        raise


def prepare_category(description_category_id, type_id, attributes, force=False):
    """Queue missing options once, with required fields ahead of optional fields."""
    from models.category import AttributeDictionaryValue
    attributes = sorted((attr for attr in attributes if int(attr.get('dictionary_id') or 0) > 0),
                        key=lambda attr: not (attr.get('required') or attr.get('is_required')))
    states = AttributeDictionaryValue.get_cache_states(
        [attr['dictionary_id'] for attr in attributes], type_id, description_category_id)
    seen = set()
    queued = 0
    ready = 0
    for attr in attributes:
        dictionary_id = int(attr['dictionary_id'])
        attr_id = attr.get('id') or attr.get('attribute_id')
        state = states.get(dictionary_id, {})
        if not attr_id or dictionary_id in seen:
            continue
        seen.add(dictionary_id)
        if state.get('usable'):
            ready += 1
        if not force and (state.get('complete') or state.get('retry_pending')):
            continue
        start_sync(f'{description_category_id}_{type_id}_{attr_id}', description_category_id,
                   type_id, attr_id, dictionary_id, force)
        queued += 1
    return {'total': len(seen), 'ready': ready, 'queued': queued}
