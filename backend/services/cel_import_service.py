"""Bounded, non-executing adapter for CEL's Russia rFBS/FBP workbook template.

Formula text is parsed against a small supported grammar, never evaluated.
Unknown structures remain visible exclusions and cannot become quotes.
"""
import hashlib
import io
import math
import re
import zipfile

from openpyxl import load_workbook

MAX_FILE = 8 * 1024 * 1024
SHEETS = ('OZON-rFBS', 'OZON-FBP')
GROUPS = ('Extra Small', 'Budget', 'Small', 'Big', 'Premium Small', 'Premium Big')
NUMBER = r'(?:\d+(?:\.\d+)?)'


def compact(value):
    return re.sub(r'\s+', '', str(value or '')).upper().replace('$', '')


def parse_workbook(raw, filename):
    if not filename.lower().endswith('.xlsx') or not 0 < len(raw) <= MAX_FILE:
        raise ValueError('请上传不超过 8 MB 的 .xlsx 资费表')
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) > 2000 or sum(e.file_size for e in entries) > 32 * 1024 * 1024:
                raise ValueError('Excel 解压后过大，请缩小资费表')
            if any('vbaproject' in e.filename.lower() for e in entries):
                raise ValueError('不支持含宏的工作簿')
        workbook = load_workbook(io.BytesIO(raw), data_only=False, keep_links=False)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('无法读取 Excel，请使用完整的 .xlsx 文件') from exc
    try:
        if len(workbook.worksheets) > 20:
            raise ValueError('工作表过多，最多支持 20 张')
        if any(s.max_row > 1000 or s.max_column > 100 for s in workbook):
            raise ValueError('资费表范围过大，最多支持每页 1000 行、100 列')
        if any(name not in workbook.sheetnames for name in SHEETS):
            raise ValueError('缺少 OZON-rFBS / OZON-FBP 页签，请核对供应商模板')
        result = {'adapter': 1, 'sha256': hashlib.sha256(raw).hexdigest(),
                  'routes': [], 'exclusions': [], 'scope': '俄罗斯 · CEL rFBS / FBP',
                  'notes': ['货值选档按 RUB；物流费用按 CNY；文字 1501 与公式 >1500 采用公式边界，保留原文供核对。']}
        for sheet in workbook:
            if sheet.title not in SHEETS:
                result['exclusions'].append({'source': sheet.title, 'reason': '当前仅接入俄罗斯 rFBS / FBP，本页未纳入报价'})
                continue
            _parse_sheet(sheet, result)
        enabled = [r for r in result['routes'] if not r['issues']]
        if not enabled:
            raise ValueError('没有可识别的有效线路，请核对表头、公式及限制说明')
        result['enabledCount'] = len(enabled)
        return result
    finally:
        workbook.close()


def _parse_sheet(sheet, result):
    def merged_value(row, col):
        value = sheet.cell(row, col).value
        if value is None:
            for area in sheet.merged_cells.ranges:
                if area.min_row <= row <= area.max_row and area.min_col <= col <= area.max_col:
                    return sheet.cell(area.min_row, area.min_col).value
        return value

    keys = {'group': '产品分类', 'name': '渠道名称', 'days': '时效', 'rate': '资费标准',
            'logic': '计费逻辑', 'weight': '重量限制', 'price': '货值限制', 'size': '尺寸限制',
            'fee': '运费试算值', 'bill': '计费重量', 'volume': '体积重'}
    columns, header = {}, None
    for row in sheet.iter_rows(min_row=1, max_row=min(10, sheet.max_row)):
        found = {}
        for cell in row:
            for key, label in keys.items():
                if compact(cell.value).startswith(label):
                    found[key] = cell.column
        if set(found) == set(keys):
            columns, header = found, row[0].row
            break
    if header is None:
        raise ValueError(f'{sheet.title} 表头结构无法识别，需要适配新版模板')
    for key, units in [('weight', ('KG',)), ('price', ('RUB',)), ('size', ('CM',)), ('fee', ('RMB', 'CNY'))]:
        if not any(unit in compact(sheet.cell(header, columns[key]).value) for unit in units):
            raise ValueError(f'{sheet.title} {keys[key]}单位无法识别，请核对模板')
    # Locate the input cells through their labels, rather than fixed row numbers.
    inputs = {}
    for row in sheet:
        for cell in row:
            label = compact(cell.value)
            token = {'售价（RUB）': 'PRICE', '实重（KG）': 'WEIGHT', '长（CM）': 'LENGTH',
                     '宽（CM）': 'WIDTH', '高（CM）': 'HEIGHT'}.get(label)
            if token and cell.column > 1:
                if token in inputs:
                    raise ValueError(f'{sheet.title} 测算输入标签重复，需核对模板')
                inputs[token] = sheet.cell(cell.row, cell.column - 1).coordinate
    if len(inputs) != 5:
        raise ValueError(f'{sheet.title} 无法识别售价、实重和长宽高输入位置')
    seen = set()
    for row in range(header + 1, sheet.max_row + 1):
        name = sheet.cell(row, columns['name']).value
        group_raw = merged_value(row, columns['group'])
        if not name:
            continue
        if not group_raw:
            result['exclusions'].append({'source': f'{sheet.title}!{row}', 'name': str(name), 'reason': '缺少产品组，未纳入报价'})
            continue
        group = str(group_raw).splitlines()[0].strip()
        # Notes spanning all columns are not product rows.
        if sheet.cell(row, columns['name']).value is None:
            continue
        source = f'{sheet.title}!{row}'
        if group not in GROUPS:
            result['exclusions'].append({'source': source, 'name': str(name), 'reason': f'{group} 暂不支持，未纳入报价'})
            continue
        try:
            speed = next(s for s in ('Express', 'Standard', 'Economy') if s.upper() in compact(name))
        except StopIteration:
            result['exclusions'].append({'source': source, 'name': str(name), 'reason': '无法识别线路服务类型'})
            continue
        identity = f'RU:{sheet.title}:{group}:{speed}'
        if identity in seen:
            raise ValueError(f'{source} 出现重复线路 {group} / {speed}，需核对')
        seen.add(identity)
        evidence = {k: str(merged_value(row, col) or '') for k, col in columns.items()}
        route = {'id': identity, 'sheet': sheet.title, 'row': row, 'group': group,
                 'name': ' '.join(str(name).split()), 'speed': speed, 'days': evidence['days'],
                 'currency': 'CNY', 'source': source, 'evidence': evidence, 'issues': []}
        try:
            _parse_rule(route, inputs, columns, sheet, row)
        except ValueError as exc:
            route['issues'].append(str(exc))
        result['routes'].append(route)
        if route['issues']:
            result['exclusions'].append({'source': source, 'name': route['name'], 'reason': '；'.join(route['issues'])})


def _parse_rule(route, inputs, columns, sheet, row):
    refs = {coordinate: token for token, coordinate in inputs.items()}
    refs[sheet.cell(row, columns['bill']).coordinate] = 'BILL'
    refs[sheet.cell(row, columns['volume']).coordinate] = 'VOL'

    def normalize(formula):
        text = compact(formula)
        return re.sub(r'(?<![A-Z])([A-Z]{1,3}\d+)(?!\d)', lambda m: refs.get(m[1], m[1]), text)

    formula = normalize(route['evidence']['fee'])
    match = re.fullmatch(r'=IF\(AND\((.+)\),BILL\*(' + NUMBER + r')\+(' + NUMBER + r'),""\)', formula)
    if not match:
        raise ValueError('运费公式结构无法识别，需要适配；未执行公式')
    conditions = match[1].replace('(LENGTH+WIDTH+HEIGHT)', 'SUM')
    constraints = []
    for part in conditions.split(','):
        condition = re.fullmatch(r'(PRICE|WEIGHT|SUM|LENGTH|WIDTH|HEIGHT|BILL)(<=|>=|<|>)(' + NUMBER + ')', part)
        if not condition:
            raise ValueError('限制公式含不支持的条件，需核对模板')
        constraints.append([condition[1], condition[2], float(condition[3])])
    if any(not math.isfinite(c[2]) or not 0 <= c[2] <= 1000000000 for c in constraints):
        raise ValueError('线路限制数值超出支持范围')
    for token in ('PRICE', 'WEIGHT', 'SUM', 'LENGTH', 'WIDTH', 'HEIGHT'):
        if not any(c[0] == token and c[1] == '<=' for c in constraints):
            raise ValueError(f'缺少 {token} 的有效上限')
    # The source omits positive lower bounds in some formulas; source text supplies them.
    for token, lower in [('PRICE', 1), ('WEIGHT', .001)]:
        if not any(c[0] == token and c[1] in ('>', '>=') for c in constraints):
            constraints.append([token, '>=', lower])
    route.update(perKgCny=float(match[2]), perParcelCny=float(match[3]), constraints=constraints)
    if not all(math.isfinite(route[k]) and 0 <= route[k] <= 1000000 for k in ('perKgCny', 'perParcelCny')):
        raise ValueError('资费数值超出支持范围')
    bill = normalize(route['evidence']['bill'])
    volume = normalize(route['evidence']['volume'])
    if bill == '=WEIGHT':
        route['divisor'] = None
        if '不计抛' not in route['evidence']['weight'] or '实重计费' not in route['evidence']['logic']:
            raise ValueError('实重计费公式与文字说明不一致')
    else:
        if bill != '=IF(AND(VOL>WEIGHT,VOL<>""),VOL,WEIGHT)':
            raise ValueError('计费重量公式无法识别')
        vm = re.fullmatch(r'=IF\(AND\((.+)\),LENGTH\*WIDTH\*HEIGHT/(' + NUMBER + r'),""\)', volume)
        base = [c for c in match[1].split(',') if not c.startswith('BILL')]
        if not vm or vm[1].split(',') != base or not math.isfinite(float(vm[2])) or not 0 < float(vm[2]) <= 1000000000:
            raise ValueError('体积重公式或适用条件不一致，需核对')
        route['divisor'] = float(vm[2])
        logic_div = re.search(r'[÷/]\s*(' + NUMBER + ')', route['evidence']['logic'])
        if not logic_div or float(logic_div[1]) != route['divisor']:
            raise ValueError('体积重系数与文字不一致')
    evidence = route['evidence']
    # Validate independent textual restrictions instead of trusting formulas alone.
    size = compact(evidence['size'])
    expected_sum = next(c[2] for c in constraints if c[0] == 'SUM' and c[1] == '<=')
    expected_side = [next(c[2] for c in constraints if c[0] == token and c[1] == '<=') for token in ('LENGTH', 'WIDTH', 'HEIGHT')]
    sm = re.fullmatch(r'三边和不超(' + NUMBER + r')CM最长边不超(' + NUMBER + r')CM', size)
    if not sm or float(sm[1]) != expected_sum or any(v != float(sm[2]) for v in expected_side):
        raise ValueError('尺寸文字与公式不一致或含额外限制，待供应商确认；本线路暂不报价')
    price = re.fullmatch(r'(' + NUMBER + r')-(' + NUMBER + r')[₽]', compact(evidence['price']))
    lows = [c for c in constraints if c[0] == 'PRICE' and c[1] in ('>', '>=')]
    upper = next(c[2] for c in constraints if c[0] == 'PRICE' and c[1] == '<=')
    if not price or float(price[2]) != upper or float(price[1]) != lows[0][2] + (1 if lows[0][1] == '>' else 0):
        raise ValueError('货值文字与公式边界不一致')
    weight_text = compact(evidence['weight'])
    wm = re.match(r'(' + NUMBER + r')-(' + NUMBER + r')KG', weight_text)
    low = next(c for c in constraints if c[0] == 'WEIGHT' and c[1] in ('>', '>='))
    high = next(c[2] for c in constraints if c[0] == 'WEIGHT' and c[1] == '<=')
    if not wm or abs(float(wm[1]) - (low[2] + (.001 if low[1] == '>' else 0))) > 1e-8 or float(wm[2]) != high:
        raise ValueError('实重限制文字与公式不一致')
    bill_max = re.search(r'体积重不超(' + NUMBER + r')KG', weight_text)
    if route['divisor'] and (not bill_max or not any(c == ['BILL', '<=', float(bill_max[1])] for c in constraints)):
        raise ValueError('计费重量上限文字与公式不一致')
    tariff = re.fullmatch(r'(' + NUMBER + r')元/票\+(' + NUMBER + r')元/克', compact(evidence['rate']))
    if not tariff or abs(float(tariff[1]) - route['perParcelCny']) > 1e-8 or abs(float(tariff[2]) * 1000 - route['perKgCny']) > 1e-8:
        raise ValueError('资费文字与公式金额不一致，请核对后重新上传')
    if not re.fullmatch(r'\d+[-–]\d+天', compact(evidence['days'])):
        raise ValueError('时效格式无法识别')
