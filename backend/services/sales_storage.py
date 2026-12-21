"""Daily sales writes and a transactional, local-only legacy snapshot migration."""
import json
import math
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation


def save_daily(conn, store_pk, daily, synced_at):
    """Validate the entire batch before writing. Newer observations win per day."""
    timestamp = datetime.fromisoformat(synced_at)
    if timestamp.tzinfo is None:
        raise ValueError('销售同步时间缺少时区')
    timestamp = timestamp.astimezone(timezone.utc).isoformat(timespec='microseconds')
    values, seen = [], set()
    for item in daily:
        day = date.fromisoformat(item['date']).isoformat()
        revenue, units = Decimal(str(item['revenue'])), Decimal(str(item['orderedUnits']))
        if (day in seen or not revenue.is_finite() or revenue < 0
                or not math.isfinite(float(revenue)) or not units.is_finite()
                or units < 0 or units != units.to_integral_value() or units > 2**63 - 1):
            raise ValueError('销售日数据无效')
        seen.add(day)
        values.append((store_pk, day, str(revenue), int(units), timestamp))
    conn.executemany(
        'INSERT INTO sales_daily (store_pk,report_date,revenue,ordered_units,synced_at) '
        'VALUES (?,?,?,?,?) ON CONFLICT(store_pk,report_date) DO UPDATE SET '
        'revenue=excluded.revenue,ordered_units=excluded.ordered_units,synced_at=excluded.synced_at '
        'WHERE excluded.synced_at > sales_daily.synced_at', values)


def migrate_sales_snapshots(conn):
    """Keep original snapshots, abort atomically on corruption, run only once."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        if conn.execute("SELECT 1 FROM schema_migrations WHERE name='sales_daily_v1'").fetchone():
            conn.commit()
            return
        rows = conn.execute('SELECT store_pk,date_from,date_to,payload FROM sales_snapshots '
                            'ORDER BY store_pk,date_from,date_to').fetchall()
        for row in rows:
            try:
                snapshot = json.loads(row['payload'])
                daily = snapshot['daily']
                start, end = date.fromisoformat(row['date_from']), date.fromisoformat(row['date_to'])
                if (start > end or not isinstance(daily, list) or len(daily) != (end - start).days + 1
                        or any(not row['date_from'] <= item['date'] <= row['date_to'] for item in daily)):
                    raise ValueError('日期范围与日数据不一致')
                save_daily(conn, row['store_pk'], daily, snapshot['syncedAt'])
            except (KeyError, TypeError, ValueError, InvalidOperation, OverflowError) as error:
                raise ValueError('销售历史迁移失败：快照格式异常，原始数据已保留') from error
        conn.execute("INSERT INTO schema_migrations (name) VALUES ('sales_daily_v1')")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
