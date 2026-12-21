"""Read Ozon China's ordinary RFBS/FBP tariff workbook without evaluating formulas."""
import hashlib
import io
import math
import re
import zipfile
from datetime import datetime, timezone, timedelta

from openpyxl import load_workbook
from db import get_connection

MAX_FILE = 8 * 1024 * 1024
SHEETS = {'MP Tree Tarifs CN': 'summary', 'Full ChinaHK': 'detail'}
RATE_KEYS = ('rfbs_low', 'rfbs_mid', 'rfbs_high', 'fbp_low', 'fbp_mid', 'fbp_high')
BANDS = (
    {'key': 'low', 'label': '≤ 1,500 RUB', 'minRub': '0', 'maxRub': '1500'},
    {'key': 'mid', 'label': '1,500.01–5,000 RUB', 'minRub': '1500.01', 'maxRub': '5000'},
    {'key': 'high', 'label': '≥ 5,000.01 RUB', 'minRub': '5000.01', 'maxRub': None},
)


def today():
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def resolve_selection(entry_id=None, expected_version_id=None):
    """Match a deliberately selected detail/brand rule into the latest effective import.

    Never fuzzy-match or downgrade a missing brand rule to the generic tariff.
    Identical duplicate official rows are harmless; conflicting duplicates are ambiguous.
    """
    conn = get_connection()
    try:
        conn.execute('BEGIN')  # One consistent version and entry snapshot for the whole read.
        version = conn.execute('SELECT id,filename,effective_date,imported_at FROM commission_versions WHERE effective_date<=? ORDER BY id DESC LIMIT 1', (today(),)).fetchone()
        if version is None:
            exists = conn.execute('SELECT 1 FROM commission_versions LIMIT 1').fetchone()
            return {'mode': 'auto', 'status': 'unavailable', 'message': '佣金表尚未生效，请检查生效日期或切换手动填写' if exists else '尚未导入佣金表，请先到类目佣金导入 Excel，或切换手动填写', 'version': None}
        version = dict(version)
        if expected_version_id not in (None, '') and str(expected_version_id) != str(version['id']):
            raise ValueError('佣金版本已更新，请刷新佣金后重新计算再保存')
        base = {'mode': 'auto', 'version': version, 'bands': list(BANDS)}
        if entry_id in (None, ''):
            return {**base, 'status': 'unselected', 'message': '请选择商品类型与品牌规则，自动带出对应佣金'}
        if isinstance(entry_id, bool) or not str(entry_id).isdigit() or int(entry_id) <= 0:
            raise ValueError('商品佣金规则编号无效')
        original = conn.execute("SELECT * FROM commission_entries WHERE id=? AND kind='detail'", (int(entry_id),)).fetchone()
        if not original:
            return {**base, 'status': 'missing', 'message': '所选商品佣金规则不存在，请重新选择'}
        original = dict(original)
        clauses, args = ["version_id=?", "kind='detail'"], [version['id']]
        for group in (('type_ru','type_en','type_zh'), ('category_ru','category_en','category_zh'), ('mp_ru','mp_en','mp_zh')):
            key = next((key for key in group if original[key]), group[0])
            clauses.append(key + '=?'); args.append(original[key])
        clauses.append('lower(brand)=?'); args.append(original['brand'].lower())
        matches = [dict(row) for row in conn.execute('SELECT * FROM commission_entries WHERE ' + ' AND '.join(clauses) + ' ORDER BY source_row', args)]
        if not matches:
            return {**base, 'status': 'missing', 'message': '新版佣金表中未找到原商品与品牌规则，请重新选择；不会使用旧费率'}
        if len({tuple(row[key] for key in RATE_KEYS) for row in matches}) > 1:
            return {**base, 'status': 'ambiguous', 'message': '此商品与品牌存在不同佣金规则，请核对官方表或切换手动填写'}
        entry = matches[0]
        alternatives = [row[0] for row in conn.execute("SELECT DISTINCT brand FROM commission_entries WHERE version_id=? AND kind='detail' AND type_ru=? AND category_ru=? AND lower(brand) NOT IN ('all','') ORDER BY brand", (version['id'], entry['type_ru'], entry['category_ru']))]
        return {**base, 'status': 'ready', 'message': '已匹配有效佣金表', 'entry': entry,
                'brandAlternatives': alternatives, 'source': f"Full ChinaHK!{entry['source_row']}"}
    finally:
        conn.close()


def text(value):
    return ' '.join(str(value).split()) if value is not None else ''


def _rate(value, location):
    if isinstance(value, str) and value.strip().endswith('%'):
        try:
            value = float(value.strip()[:-1]) / 100
        except ValueError:
            value = None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f'{location}：佣金必须是 0–100% 的有效数值，不能留空或使用公式')
    return float(value)


def parse_workbook(raw, filename):
    if not filename.lower().endswith('.xlsx') or not 0 < len(raw) <= MAX_FILE:
        raise ValueError('请上传不超过 8 MB 的 .xlsx 官方类目佣金表')
    if 'whd' in filename.lower():
        raise ValueError('本模块用于普通 RFBS / FBP 佣金，请勿导入 WHD 专用表')
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) > 2000 or sum(e.file_size for e in entries) > 64 * 1024 * 1024:
                raise ValueError('Excel 解压后过大，请检查文件')
            if any('vbaproject' in e.filename.lower() for e in entries):
                raise ValueError('不支持含宏的工作簿')
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('无法读取 Excel，请上传完整的 .xlsx 文件') from exc
    try:
        if any(name not in workbook.sheetnames for name in SHEETS):
            raise ValueError('缺少 MP Tree Tarifs CN 或 Full ChinaHK 工作表，请使用官方普通佣金表')
        result, dates = [], set()
        for name, kind in SHEETS.items():
            sheet = workbook[name]
            if sheet.max_row > 50000 or sheet.max_column > 64:
                raise ValueError(f'{name} 范围过大，最多支持 50000 行、64 列')
            header = None
            for row_number, cells in enumerate(sheet.iter_rows(values_only=True), 1):
                values = [text(v) for v in cells]
                if header is None:
                    if row_number > 20:
                        raise ValueError(f'{name}：前 20 行内未找到 RFBS / FBP 表头')
                    for v in values:
                        if 'whd' in v.lower():
                            raise ValueError('检测到 WHD 专用表，请使用普通 RFBS / FBP 类别表')
                        match = re.search(r'Starts\s+from\s+(\d{2}/\d{2}/\d{4})', v, re.I)
                        if match:
                            dates.add(datetime.strptime(match[1], '%d/%m/%Y').date().isoformat())
                    rate_columns = {}
                    for col, value in enumerate(values):
                        match = re.match(r'^(RFBS|FBP)\s*->\s*(0\s*-\s*1500|1500\.01\s*-\s*5000|5000\.01\+)\s*->', value, re.I)
                        if match:
                            band = 'low' if match[2].startswith('0') else 'mid' if match[2].startswith('1500') else 'high'
                            key = match[1].lower() + '_' + band
                            if key in rate_columns:
                                raise ValueError(f'{name}：佣金列重复')
                            rate_columns[key] = col
                    if len(rate_columns) == 6:
                        expected = ['DescriptiveType', 'ZH', 'EN', 'DescriptiveCategory3', 'ZH', 'EN', 'MP Category', 'ZH', 'EN', 'Brand'] if kind == 'detail' else None
                        if expected and values[:10] != expected:
                            raise ValueError(f'{name}：商品明细表头不匹配，请核对官方模板')
                        if kind == 'summary' and (values[1:3] != ['EN', 'ZH'] or values[4:6] != ['EN', 'ZH']):
                            raise ValueError(f'{name}：类目汇总表头不匹配')
                        header = rate_columns
                    continue
                if not any(v is not None for v in cells):
                    continue
                if kind == 'detail':
                    type_ru, type_zh, type_en, cat_ru, cat_zh, cat_en, mp_ru, mp_zh, mp_en, brand = values[:10]
                else:
                    cat_ru, cat_en, cat_zh, mp_ru, mp_en, mp_zh = values[:6]
                    type_ru = type_zh = type_en = brand = ''
                if not (mp_ru or mp_zh or mp_en) or (kind == 'detail' and not (type_ru or type_zh or type_en)):
                    raise ValueError(f'{name} 第 {row_number} 行缺少商品类型或类目，导入已取消')
                rates = [_rate(cells[header[key]], f'{name} 第 {row_number} 行 {key}') for key in RATE_KEYS]
                result.append((kind, row_number, type_ru, type_zh, type_en, cat_ru, cat_zh, cat_en, mp_ru, mp_zh, mp_en, brand, *rates))
            if header is None or not any(row[0] == kind for row in result):
                raise ValueError(f'{name} 没有可识别的佣金数据')
        if len(dates) != 1:
            raise ValueError('未找到一致的 Starts from 生效日期，请核对官方模板')
        return {'effectiveDate': dates.pop(), 'rows': result}
    except (IndexError, TypeError) as exc:
        raise ValueError('Excel 列结构不完整，请核对官方模板') from exc
    finally:
        workbook.close()


def import_workbook(raw, filename):
    parsed = parse_workbook(raw, filename)
    digest = hashlib.sha256(raw).hexdigest()
    conn = get_connection()
    try:
        conn.execute('BEGIN IMMEDIATE')
        existing = conn.execute('SELECT id FROM commission_versions WHERE sha256=?', (digest,)).fetchone()
        if existing:
            conn.rollback()
            return {'duplicate': True, 'versionId': existing['id']}
        counts = {kind: sum(row[0] == kind for row in parsed['rows']) for kind in ('summary', 'detail')}
        cursor = conn.execute('INSERT INTO commission_versions (filename,sha256,effective_date,imported_at,summary_count,detail_count) VALUES (?,?,?,?,?,?)',
                              (filename.replace('\\', '/').rsplit('/', 1)[-1], digest, parsed['effectiveDate'], datetime.now(timezone.utc).isoformat(), counts['summary'], counts['detail']))
        version_id = cursor.lastrowid
        conn.executemany('INSERT INTO commission_entries (version_id,kind,source_row,type_ru,type_zh,type_en,category_ru,category_zh,category_en,mp_ru,mp_zh,mp_en,brand,rfbs_low,rfbs_mid,rfbs_high,fbp_low,fbp_mid,fbp_high) VALUES (' + ','.join('?' * 19) + ')',
                         [(version_id, *row) for row in parsed['rows']])
        conn.commit()
        return {'duplicate': False, 'versionId': version_id, 'summaryCount': counts['summary'], 'detailCount': counts['detail']}
    finally:
        conn.close()


def versions():
    conn = get_connection()
    try:
        return [dict(row) for row in conn.execute('SELECT id,filename,effective_date,imported_at,summary_count,detail_count FROM commission_versions ORDER BY id DESC')]
    finally:
        conn.close()


def list_entries(params):
    try:
        page = int(params.get('page', 1))
        size = int(params.get('pageSize', 25))
        version_id = int(params['versionId']) if params.get('versionId') else None
    except (ValueError, TypeError) as exc:
        raise ValueError('分页和版本编号必须是整数') from exc
    if page < 1 or not 1 <= size <= 100:
        raise ValueError('页码至少为 1，每页条数应为 1–100')
    kind = params.get('kind', 'detail')
    if kind not in ('summary', 'detail'):
        raise ValueError('请选择商品明细或类目汇总')
    conn = get_connection()
    try:
        version = conn.execute('SELECT id FROM commission_versions ' + ('WHERE id=?' if version_id is not None else 'ORDER BY id DESC LIMIT 1'),
                               (version_id,) if version_id is not None else ()).fetchone()
        if version is None:
            if version_id is not None:
                raise ValueError('佣金版本不存在，请重新读取')
            return {'list': [], 'total': 0, 'page': 1, 'pageSize': size, 'categories': [], 'versionId': None}
        version_id = version['id']
        where, args = ['version_id=?', 'kind=?'], [version_id, kind]
        category = text(params.get('category'))
        keyword = text(params.get('keyword'))
        if len(keyword) > 200 or len(category) > 500:
            raise ValueError('搜索内容过长')
        if category:
            where.append('mp_zh=?')
            args.append(category)
        if keyword:
            columns = ('type_ru', 'type_zh', 'type_en', 'category_ru', 'category_zh', 'category_en', 'mp_ru', 'mp_zh', 'mp_en', 'brand')
            where.append('(' + ' OR '.join(f"{col} LIKE ? ESCAPE '\\'" for col in columns) + ')')
            pattern = '%' + keyword.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
            args.extend([pattern] * len(columns))
        clause = ' AND '.join(where)
        total = conn.execute('SELECT COUNT(*) FROM commission_entries WHERE ' + clause, args).fetchone()[0]
        page = min(page, max(1, math.ceil(total / size)))
        rows = conn.execute('SELECT * FROM commission_entries WHERE ' + clause + ' ORDER BY source_row LIMIT ? OFFSET ?', (*args, size, (page - 1) * size))
        categories = [row[0] for row in conn.execute("SELECT DISTINCT mp_zh FROM commission_entries WHERE version_id=? AND kind=? AND mp_zh<>'' ORDER BY mp_zh", (version_id, kind))]
        return {'list': [dict(row) for row in rows], 'total': total, 'page': page, 'pageSize': size, 'categories': categories, 'versionId': version_id}
    finally:
        conn.close()
