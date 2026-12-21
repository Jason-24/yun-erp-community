"""Shared workbench/list predicates so counters and drill-downs agree."""
from datetime import datetime, timedelta, timezone

WORKBENCH_TZ = timezone(timedelta(hours=8))
ATTENTION_STATUSES = ('failed', 'published_with_errors')


def workbench_date(value=None):
    if value is None:
        value = datetime.now(timezone.utc)
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError):
            return ''
    if not isinstance(value, datetime):
        return ''
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(WORKBENCH_TZ).date().isoformat()


def is_pending_product(product):
    return (product.get('status', 'unpublished') == 'unpublished'
            and product.get('publishStatus') not in
            ('processing', 'published', 'published_with_errors', 'failed'))


def filter_workbench_products(products, view='', created_date=''):
    result = products
    if view == 'pending':
        result = [item for item in result if is_pending_product(item)]
    if created_date:
        day = workbench_date() if created_date == 'today' else created_date
        result = [item for item in result if item.get('createdAt')
                  and workbench_date(item['createdAt']) == day]
    return result
