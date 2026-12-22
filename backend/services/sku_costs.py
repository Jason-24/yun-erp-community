"""Shop-local unit costs and cent-preserving allocation of reconciled parcels."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json

from services.orders import CENT, money


def product_lines(products):
    """Never infer a match from a product title or another store."""
    grouped = {}
    for item in products:
        offer = str(item.get('offer_id') or '').strip()
        sku = str(item.get('sku') or '').strip()
        key = 'offer:' + offer if offer else 'sku:' + sku if sku else ''
        line = grouped.setdefault(key, dict(key=key, code=offer or sku or '缺少货号',
                                           name=item.get('name') or '', quantity=0, amount=Decimal(0)))
        qty = item.get('quantity')
        if type(qty) != int or qty <= 0 or line['quantity'] is None:
            line.update(quantity=None, amount=None)
            continue
        line['quantity'] += qty
        try:
            price = Decimal(money(item.get('price')))
            if not price or line['amount'] is None:
                line['amount'] = None
            else:
                line['amount'] += price * qty
        except (ValueError, InvalidOperation):
            line['amount'] = None
    return sorted(grouped.values(), key=lambda line: line['key'])


def profiles_for(conn, store, lines):
    keys = [row['key'] for row in lines if row['key']]
    return {r['sku_key']: dict(purchase=r['purchase'], freight=r['freight'], updated=r['updated'])
            for r in conn.execute('''SELECT * FROM sku_costs WHERE store_id=?
                AND sku_key IN (SELECT value FROM json_each(?))''', (store, json.dumps(keys)))}


def suggest(lines, profiles):
    if not lines or any(not line['quantity'] or line['key'] not in profiles for line in lines):
        return None
    return {field: str(sum(Decimal(profiles[row['key']][field]) * row['quantity'] for row in lines))
            for field in ('purchase', 'freight')}


def _split(amount, weights):
    # Round cumulative shares, so negative refunds and the final cent always add up.
    total = sum(weights)
    partial, previous = Decimal(0), Decimal(0)
    for weight in weights:
        partial += weight
        current = (amount * partial / total).quantize(CENT, rounding=ROUND_HALF_UP)
        yield current - previous
        previous = current


def actual_amounts(lines, amounts, facts):
    if (len(lines) < 2 or not all(line['key'] for line in lines) or not isinstance(amounts, dict)
            or set(amounts) != {line['key'] for line in lines}):
        raise ValueError('请逐项核对全部货号')
    actual = {}
    for key, values in amounts.items():
        if not isinstance(values, dict):
            raise ValueError('请填写实际净额及成本')
        actual[key] = dict(received=money(values.get('received'), signed=True), expense=money(values.get('expense')))
    for field, label in [('received', '净额'), ('expense', '成本')]:
        if sum(Decimal(item[field]) for item in actual.values()) != Decimal(facts[field]):
            raise ValueError(f'{label}合计须与包裹一致，应为 ¥{facts[field]}')
    return actual


def allocate(products, lines, facts):
    if facts['profit'] is None or not lines or any(not line['key'] for line in lines):
        return []
    actual = facts['costs'].get('actual')
    if actual:
        results = []
        for line in lines:
            values = actual[line['key']]
            profit = Decimal(values['received']) - Decimal(values['expense'])
            results.append(dict(key=line['key'], code=line['code'], name=line['name'], quantity=line['quantity'],
                                basis='逐项核对', **values, profit=str(profit)))
        return results
    by_value = (all(item.get('currency_code') for item in products)
                and len({str(item['currency_code']) for item in products}) == 1
                and all(line['amount'] for line in lines))
    if not by_value and len(lines) > 1 and any(not line['quantity'] for line in lines):
        return []
    basis = '单品' if len(lines) == 1 else '按货值分摊' if by_value else '按件数分摊'
    weights = [line['amount'] if by_value else line['quantity'] or 1 for line in lines]
    received = list(_split(Decimal(facts['received']), weights))
    costs = facts['costs']
    snapshot = costs.get('units', {})
    suggested = suggest(lines, snapshot)
    expenses = [Decimal(0)] * len(lines)
    for field in ('purchase', 'freight', 'ads', 'other'):
        amount = Decimal(costs[field])
        if suggested and field in suggested and Decimal(suggested[field]) == amount:
            shares = [Decimal(snapshot[row['key']][field]) * row['quantity'] for row in lines]
        else:
            shares = _split(amount, weights)
        expenses = [value + share for value, share in zip(expenses, shares)]
    return [dict(key=line['key'], code=line['code'], name=line['name'], quantity=line['quantity'],
                 basis=basis, received=str(net), expense=str(expense), profit=str(net - expense))
            for line, net, expense in zip(lines, received, expenses)]


def summarize(summary, row, items):
    for line in items:
        key = (row['store_id'], line['key'])
        group = summary.setdefault(key, dict(alias=row['alias'], code=line['code'], name=line['name'],
                                             parcels=0, allocated=0, quantity=0, received=Decimal(0),
                                             expense=Decimal(0), profit=Decimal(0)))
        group['parcels'] += 1
        group['allocated'] += int(line['basis'] not in ('单品', '逐项核对'))
        group['quantity'] = (group['quantity'] + line['quantity']
                             if group['quantity'] is not None and line['quantity'] is not None else None)
        for field in ('received', 'expense', 'profit'):
            group[field] += Decimal(line[field])
