"""Versioned CEL tariffs and reproducible decimal pricing, independent of Ozon APIs."""
import json
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP, InvalidOperation

from db import get_connection, query
from services.cel_import_service import parse_workbook
from services.exchange_rate_service import get_settings as get_exchange_settings
from services.commission_service import resolve_selection, BANDS


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _public(row):
    data = dict(row)
    data.pop('source_file', None)
    data['payload'] = json.loads(data['payload'])
    return data


def _apply_due(conn):
    pending = conn.execute("SELECT id FROM cel_tariff_versions WHERE status='scheduled' AND effective_at<=?", (now(),)).fetchone()
    if pending:
        conn.execute("UPDATE cel_tariff_versions SET status='archived' WHERE status='active'")
        conn.execute("UPDATE cel_tariff_versions SET status='active',activated_at=? WHERE id=?", (now(), pending['id']))
        _event(conn, pending['id'], 'scheduled_activation', '')


def _event(conn, version_id, action, note):
    conn.execute('INSERT INTO cel_tariff_events(version_id,action,note,created_at) VALUES (?,?,?,?)',
                 (version_id, action, note, now()))


def list_versions():
    conn = get_connection()
    try:
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            _apply_due(conn)
        rows = conn.execute('SELECT id,filename,label,sha256,status,effective_at,created_at,activated_at,payload FROM cel_tariff_versions ORDER BY created_at DESC,id DESC').fetchall()
        result = []
        for row in rows:
            data = _public(row)
            payload = data.pop('payload')
            data.update(enabledCount=payload['enabledCount'], exclusionCount=len(payload['exclusions']), scope=payload['scope'])
            result.append(data)
        return result
    finally:
        conn.close()


def get_version(version_id=None):
    conn = get_connection()
    try:
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            _apply_due(conn)
        clause, args = ('id=?', (str(version_id),)) if version_id else ("status='active'", ())
        row = conn.execute(f'SELECT id,filename,label,sha256,status,effective_at,created_at,activated_at,payload FROM cel_tariff_versions WHERE {clause}', args).fetchone()
        if not row:
            raise ValueError('未找到资费版本，请先上传并启用 CEL 资费表')
        return _public(row)
    finally:
        conn.close()


def import_version(raw, filename, label=None):
    payload = parse_workbook(raw, filename)
    filename = os.path.basename(filename.replace('\\', '/'))[:180]
    conn = get_connection()
    try:
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            existing = conn.execute('SELECT id FROM cel_tariff_versions WHERE sha256=?', (payload['sha256'],)).fetchone()
            if existing:
                version_id, duplicate = existing['id'], True
            else:
                version_id, duplicate = uuid.uuid4().hex, False
                conn.execute('INSERT INTO cel_tariff_versions(id,filename,label,sha256,source_file,payload,status,created_at) VALUES (?,?,?,?,?,?,?,?)',
                             (version_id, filename, (label or filename.removesuffix('.xlsx'))[:120], payload['sha256'], raw, encode(payload), 'draft', now()))
                _event(conn, version_id, 'import', '上传资费草稿')
        return {'version': get_version(version_id), 'duplicate': duplicate, 'diff': version_diff(version_id)}
    finally:
        conn.close()


def version_diff(version_id):
    new = get_version(version_id)
    try:
        old = get_version()
    except ValueError:
        old = None
    previous = {r['id']: r for r in old['payload']['routes']} if old else {}
    current = {r['id']: r for r in new['payload']['routes']}
    changes = []
    fields = ('perKgCny', 'perParcelCny', 'days', 'constraints', 'divisor', 'issues', 'currency', 'name')
    for identity in sorted(set(previous) | set(current)):
        before, after = previous.get(identity), current.get(identity)
        changed = {key: {'before': before.get(key), 'after': after.get(key)} for key in fields if before and after and before.get(key) != after.get(key)}
        if before is None or after is None or changed:
            route = after or before
            changes.append({'id': identity, 'scheme': route['sheet'], 'name': route['name'], 'source': route['source'],
                            'kind': 'added' if not before else 'removed' if not after else 'changed', 'fields': changed})
    return {'baseVersionId': old['id'] if old else None, 'changes': changes,
            'exclusions': new['payload']['exclusions']}


def activate_version(version_id, base_version_id, acknowledge=False, effective_at=None, note=''):
    version = get_version(version_id)
    if version['payload']['exclusions'] and acknowledge is not True:
        raise ValueError('请先核对未纳入报价的线路与页签，并确认仅启用可用线路')
    effective = now()
    if effective_at:
        try:
            dt = datetime.fromisoformat(str(effective_at).replace('Z', '+00:00'))
            if dt.tzinfo is None:
                raise ValueError()
            effective = dt.astimezone(timezone.utc).isoformat(timespec='seconds')
        except (ValueError, TypeError):
            raise ValueError('生效时间必须包含时区')
    conn = get_connection()
    try:
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            _apply_due(conn)
            active = conn.execute("SELECT id FROM cel_tariff_versions WHERE status='active'").fetchone()
            if (active['id'] if active else None) != base_version_id:
                raise ValueError('当前资费已变化，请刷新差异后重新启用')
            scheduled = conn.execute("SELECT id FROM cel_tariff_versions WHERE status='scheduled'").fetchone()
            if scheduled and scheduled['id'] != version_id:
                raise ValueError('已有待生效版本，请先取消该版本再操作')
            if active and active['id'] == version_id:
                return version
            if effective > now():
                conn.execute("UPDATE cel_tariff_versions SET status='scheduled',effective_at=? WHERE id=?", (effective, version_id))
                action = 'schedule'
            else:
                conn.execute("UPDATE cel_tariff_versions SET status='archived' WHERE status='active'")
                conn.execute("UPDATE cel_tariff_versions SET status='active',effective_at=?,activated_at=? WHERE id=?", (effective, now(), version_id))
                action = 'rollback' if version['activated_at'] else 'activate'
            _event(conn, version_id, action, str(note)[:500])
        return get_version(version_id)
    finally:
        conn.close()


def cancel_scheduled(version_id):
    conn = get_connection()
    try:
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            _apply_due(conn)
            cursor = conn.execute("UPDATE cel_tariff_versions SET status='draft',effective_at=NULL WHERE id=? AND status='scheduled'", (version_id,))
            if not cursor.rowcount:
                raise ValueError('该版本不是待生效状态，请刷新')
            _event(conn, version_id, 'cancel_schedule', '')
    finally:
        conn.close()


def _decimal(value, label, optional=False, positive=False):
    if value is None or value == '':
        if optional:
            return None
        raise ValueError(f'请填写{label}')
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f'{label}必须是有效数字')
    if not number.is_finite() or number < 0 or number > Decimal('1000000000') or number.as_tuple().exponent < -6 or (positive and number <= 0):
        raise ValueError(f'{label}超出有效范围')
    return number


def _cent(value):
    return float(value.quantize(Decimal('.01'), rounding=ROUND_HALF_UP))


def _reason(constraints, values):
    labels = {'PRICE': '售价 RUB', 'WEIGHT': '实重 kg', 'SUM': '三边和 cm', 'LENGTH': '长 cm', 'WIDTH': '宽 cm', 'HEIGHT': '高 cm', 'BILL': '计费重 kg'}
    for key, op, raw in constraints:
        value, bound = values[key], Decimal(str(raw))
        ok = {'>': value > bound, '>=': value >= bound, '<': value < bound, '<=': value <= bound}[op]
        if not ok:
            return f'{labels[key]}需 {op} {raw:g}'
    return None


def calculate(data, version_id=None):
    if not isinstance(data, dict):
        raise ValueError('请求参数必须是对象')
    version = get_version(version_id or data.get('versionId'))
    commission_mode = data.get('commissionMode', 'manual')
    if commission_mode not in ('auto', 'manual'):
        raise ValueError('请选择自动匹配或手动填写佣金')
    commission = resolve_selection(data.get('commissionEntryId'), data.get('commissionVersionId')) if commission_mode == 'auto' else {'mode': 'manual', 'status': 'manual', 'message': '手动佣金，全部方案与价档使用同一费率'}
    a = {}
    for key, label in [('weightG', '包裹重量'), ('lengthCm', '长'), ('widthCm', '宽'), ('heightCm', '高')]:
        a[key] = _decimal(data.get(key), label, positive=True)
    exchange_settings=get_exchange_settings()
    from services.exchange_rate_service import check_revision
    check_revision(data.get('exchangeRateRevision'),exchange_settings)
    a['exchangeRate']=Decimal(str(exchange_settings['rate']))
    for key, label in [('costCny', '采购成本'), ('commissionPct', '佣金率'), ('domesticCny', '国内运费'), ('packingCny', '包装费'), ('adsPct', '广告费率'), ('otherPct', '其他费率'), ('fbpExtraCny', 'FBP 额外成本'), ('sellPrice', '售价')]:
        a[key] = None if key == 'commissionPct' and commission_mode == 'auto' else _decimal(data.get(key), label, optional=True)
    currency = data.get('currency', 'CNY')
    if currency not in ('CNY', 'RUB') or data.get('scheme', 'both') not in ('both', 'OZON-rFBS', 'OZON-FBP'):
        raise ValueError('币种或发货方案无效')
    targets = data.get('targets', [20, 25, 30])
    if not isinstance(targets, list) or not 1 <= len(targets) <= 6:
        raise ValueError('请设置 1 至 6 档目标利润率')
    targets = [_decimal(v, '目标利润率') for v in targets]
    if any(t >= 100 for t in targets):
        raise ValueError('目标利润率必须小于 100%')
    for key in ('commissionPct', 'adsPct', 'otherPct'):
        if a[key] is not None and a[key] >= 100:
            raise ValueError('各项费率必须小于 100%')
    cost_keys = ('costCny', 'domesticCny', 'packingCny', 'adsPct', 'otherPct')
    complete = all(a[key] is not None for key in cost_keys) and (commission['status'] == 'ready' if commission_mode == 'auto' else a['commissionPct'] is not None)
    other_fee_pct = sum((a[key] or Decimal(0) for key in ('adsPct', 'otherPct')), Decimal(0))
    if complete and commission_mode == 'manual' and other_fee_pct + a['commissionPct'] >= 100:
        raise ValueError('佣金、广告与其他费率之和必须小于 100%')
    fixed = sum((a[key] or Decimal(0) for key in ('costCny', 'domesticCny', 'packingCny')), Decimal(0))
    exchange = a['exchangeRate']
    values = {'WEIGHT': a['weightG'] / 1000, 'LENGTH': a['lengthCm'], 'WIDTH': a['widthCm'], 'HEIGHT': a['heightCm']}
    values['SUM'] = sum(values[key] for key in ('LENGTH', 'WIDTH', 'HEIGHT'))
    routes = [r for r in version['payload']['routes'] if data.get('scheme', 'both') == 'both' or r['sheet'] == data['scheme']]

    def quote_band(route, target=None, band=None):
        if route['issues']:
            return None, '；'.join(route['issues'])
        v = dict(values)
        vol = a['lengthCm'] * a['widthCm'] * a['heightCm'] / Decimal(str(route['divisor'])) if route['divisor'] else Decimal(0)
        v['BILL'] = max(v['WEIGHT'], vol)
        reason = _reason([c for c in route['constraints'] if c[0] != 'PRICE'], v)
        if reason:
            return None, reason
        shipping = v['BILL'] * Decimal(str(route['perKgCny'])) + Decimal(str(route['perParcelCny']))
        prefix = 'fbp' if route['sheet'] == 'OZON-FBP' else 'rfbs'
        rate = Decimal(str(commission['entry'][prefix + '_' + band['key']])) * 100 if commission_mode == 'auto' and commission['status'] == 'ready' else a['commissionPct']
        fee_pct = other_fee_pct + (rate or Decimal(0))
        extra = a['fbpExtraCny'] if route['sheet'] == 'OZON-FBP' else Decimal(0)
        route_complete = complete and extra is not None
        missing = commission['message'] if commission_mode == 'auto' and commission['status'] != 'ready' else '待补 FBP 额外成本，无则填 0' if complete and extra is None else '待补成本与费率，无则填 0'
        if target is None:
            if a['sellPrice'] is None or a['sellPrice'] <= 0:
                return None, '填写售价后可查看当前利润与运费'
            price_rub = a['sellPrice'] * exchange if currency == 'CNY' else a['sellPrice']
            if commission_mode == 'auto':
                price_rub = price_rub.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
            sale = price_rub / exchange
        else:
            if not route_complete:
                return None, missing
            denominator = 1 - (fee_pct + target) / 100
            if denominator <= 0:
                return None, '目标利润与费用之和达到 100%，无法反推'
            sale = (fixed + shipping + extra) / denominator
            price_rub = sale * exchange
            if band:
                price_rub = max(price_rub, Decimal(band['minRub']))
            # Clamp into this group's lower price bound, then recheck all bounds.
            for key, op, raw in route['constraints']:
                if key == 'PRICE' and op in ('>', '>='):
                    floor = Decimal(str(raw)) + (Decimal('.01') if op == '>' else 0)
                    price_rub = max(price_rub, floor)
            # Reject enormous inverses before cent quantization, including near-100% goals.
            for key, op, raw in route['constraints']:
                if key == 'PRICE' and op in ('<', '<='):
                    bound=Decimal(str(raw))
                    if price_rub > bound or (op == '<' and price_rub == bound):
                        return None, f'反推售价超过本线路货值上限 {raw:g} RUB'
            if currency == 'CNY':
                sale = (price_rub / exchange).quantize(Decimal('.01'), rounding=ROUND_CEILING)
                price_rub = (sale * exchange).quantize(Decimal('.01'), rounding=ROUND_CEILING)
                sale = price_rub / exchange
            else:
                price_rub = price_rub.quantize(Decimal('.01'), rounding=ROUND_CEILING)
                sale = price_rub / exchange
        if band and (price_rub < Decimal(band['minRub']) or (band['maxRub'] is not None and price_rub > Decimal(band['maxRub']))):
            return None, '反推售价不在此佣金档位内'
        v['PRICE'] = price_rub
        reason = _reason([c for c in route['constraints'] if c[0] == 'PRICE'], v)
        if reason:
            return None, reason
        fees = sale * fee_pct / 100
        profit = sale - fixed - shipping - extra - fees if route_complete else None
        result = {'routeId': route['id'], 'scheme': route['sheet'], 'name': route['name'], 'group': route['group'],
                  'speed': route['speed'], 'days': route['days'], 'source': route['source'], 'targetPct': float(target) if target is not None else None,
                  'billKg': float(v['BILL']), 'volumetricKg': float(vol), 'divisor': route['divisor'],
                  'perKgCny': route['perKgCny'], 'perParcelCny': route['perParcelCny'], 'shippingCny': _cent(shipping),
                  'saleCny': _cent(sale), 'saleRub': _cent(price_rub), 'profitCny': _cent(profit) if profit is not None else None,
                  'marginPct': float(profit / sale * 100) if profit is not None and sale else None,
                  'pendingReason': '' if route_complete else missing,
                  'commission': {'mode': commission_mode, 'ratePct': float(rate) if rate is not None else None,
                                 'band': band, 'version': commission.get('version'), 'source': commission.get('source'),
                                 'brand': commission.get('entry', {}).get('brand'),
                                 'typeName': commission.get('entry', {}).get('type_zh') or commission.get('entry', {}).get('type_en') or commission.get('entry', {}).get('type_ru')},
                  'costs': {key: _cent(value) if value is not None else None for key, value in {
                      'purchase': a['costCny'], 'domestic': a['domesticCny'], 'packing': a['packingCny'], 'shipping': shipping,
                      'commission': sale * rate / 100 if rate is not None else None,
                      'ads': sale * a['adsPct'] / 100 if a['adsPct'] is not None else None,
                      'other': sale * a['otherPct'] / 100 if a['otherPct'] is not None else None, 'fbpExtra': extra}.items()}}
        return result, None

    def quote(route, target=None):
        if commission_mode != 'auto' or commission['status'] != 'ready':
            return quote_band(route, target)
        if target is None:
            raw_price = (a['sellPrice'] or Decimal(0)) * (exchange if currency == 'CNY' else 1)
            price = raw_price.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
            band = BANDS[0] if price <= 1500 else BANDS[1] if price <= 5000 else BANDS[2]
            return quote_band(route, target, band)
        candidates, reasons = [], []
        for band in BANDS:
            candidate, reason = quote_band(route, target, band)
            if candidate:
                candidates.append(candidate)
            elif reason:
                reasons.append(reason)
        if candidates:
            return min(candidates, key=lambda row: row['saleRub']), None
        return None, '；'.join(dict.fromkeys(reasons))

    current, rejected = [], []
    for route in routes:
        row, reason = quote(route)
        if row:
            current.append(row)
        else:
            rejected.append({'routeId': route['id'], 'name': route['name'], 'source': route['source'], 'reason': reason})
    matrices = []
    schemes = ['OZON-rFBS', 'OZON-FBP'] if data.get('scheme', 'both') == 'both' else [data['scheme']]
    for scheme in schemes:
        for speed in ('Economy', 'Standard', 'Express'):
            rows = []
            for target in targets:
                candidates, reasons = [], []
                for route in routes:
                    if route['sheet'] == scheme and route['speed'] == speed:
                        row, reason = quote(route, target)
                        if row:
                            candidates.append(row)
                        else:
                            reasons.append(reason)
                best = min(candidates, key=lambda q: q['saleRub']) if candidates else None
                rows.append({'targetPct': float(target), 'quote': best, 'reason': '' if best else
                             ('待补 FBP 额外成本，无则填 0' if scheme == 'OZON-FBP' and complete and a['fbpExtraCny'] is None else
                              commission['message'] if commission_mode == 'auto' and commission['status'] != 'ready' else
                              '待补成本与费率，无则填 0' if not complete else '；'.join(dict.fromkeys(reasons)))})
            matrices.append({'scheme': scheme, 'speed': speed, 'rows': rows})
    return {'version': {k: version[k] for k in ('id', 'label', 'filename', 'effective_at', 'status', 'sha256')},
            'exchangeRate': float(exchange), 'exchangeRateSettings':exchange_settings, 'calculatedAt': now(), 'currency': currency,
            'rounding': '建议售价先以输入币种分向上取整，卢布售价再向上取分，以实际卢布售价复核货值档位与利润；人民币为换算值',
            'commission': commission, 'current': sorted(current, key=lambda q: q['shippingCny']), 'rejected': rejected, 'matrices': matrices}


def save_calculation(data):
    result = calculate(data)
    if not result['current'] and not any(row['quote'] for matrix in result['matrices'] for row in matrix['rows']):
        raise ValueError('没有有效测算结果可保存')
    identity = uuid.uuid4().hex
    conn = get_connection()
    try:
        with conn:
            conn.execute('INSERT INTO cel_pricing_history(id,version_id,inputs,result,created_at) VALUES (?,?,?,?,?)',
                         (identity, result['version']['id'], encode({**data,'exchangeRate':result['exchangeRate'],'exchangeRateSettings':result['exchangeRateSettings']}), encode(result), result['calculatedAt']))
    finally:
        conn.close()
    return {'id': identity, 'result': result}


def get_history(history_id=None):
    if history_id:
        row = query('SELECT * FROM cel_pricing_history WHERE id=?', (history_id,), one=True)
        if not row:
            raise ValueError('未找到测算记录')
        return {**row, 'inputs': json.loads(row['inputs']), 'result': json.loads(row['result'])}
    return query('SELECT h.id,h.version_id,h.created_at,v.label FROM cel_pricing_history h JOIN cel_tariff_versions v ON v.id=h.version_id ORDER BY h.created_at DESC,h.rowid DESC LIMIT 50')
