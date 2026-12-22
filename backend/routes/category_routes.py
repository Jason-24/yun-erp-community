"""
Ozon 商品类目 API 路由
通过 Ozon Seller API 拉取真实类目树和特征（属性）
"""
from flask import Blueprint, request
from utils.response import success_response, error_response, handle_errors, ozon_error_response

category_bp = Blueprint('categories', __name__)


@category_bp.route('/categories', methods=['GET'])
@handle_errors
def get_categories():
    """获取 Ozon 真实类目树（双语：中文（俄语）格式）

    Ozon 类目树三级结构:
    - L1: description_category_id, category_name（中文（俄语））
    - L2: description_category_id, category_name（中文（俄语））
    - L3: type_id, type_name（中文（俄语）） (叶子节点，选择后用于拉取特征)
    """
    from services.ozon_api import get_category_tree_bilingual, OzonAPIError
    from models.category import OzonCategory

    refresh = request.args.get('refresh', '0') == '1'

    # 数据库为空 / 显式刷新 → 就地同步一次（双语各 1 次 API 调用，秒级完成）
    # 目的：用户在商品编辑页「选类目」时就能自举，不必先去模型页手动同步；
    # 同时写入 ozon_categories，保证后续「选中类目就拉属性」能找到 description_category_id。
    if refresh or OzonCategory.count() == 0:
        from services.category_sync_service import sync_category_tree
        result = sync_category_tree(force=True)
        if result.get('success') and OzonCategory.count() > 0:
            tree = get_category_tree_bilingual(use_cache=True)
            return success_response(data=tree, msg=f'已自动同步类目树（{len(tree)} 个一级类目）')
        print(f'[类目树] 自动同步未完成，回退直连拉取: {result.get("message")}')

    try:
        tree = get_category_tree_bilingual(use_cache=(not refresh))
        return success_response(data=tree, msg=f'从 Ozon API 拉取类目树（{len(tree)}个一级类目）')
    except OzonAPIError as e:
        return ozon_error_response(msg=str(e), code=e.status_code or 500)


# 全类目通用属性关键词
# 这些属性已作为 item 顶层字段（name/description/weight/width/height/depth/vat）提交
# 类目属性 API 返回时直接过滤掉，不拉取到前端，避免重复提交
COMMON_ATTR_IDS = {4180}
COMMON_ATTR_EXACT_NAMES = {
    '名称', 'название', 'название товара', 'name', 'title', '标题',
    '描述', 'описание', 'description',
    '增值税', 'ндс', 'vat',
}


def _filter_common_attrs(attrs):
    """过滤掉全类目通用属性（已作为 item 顶层字段提交，不需要作为 attributes 拉取）

    仅过滤明确等同于 item 顶层字段的属性。禁止使用“名称/重量/长度”等
    包含匹配，否则会误删处理器型号、商品重量、包装长度等真实类目属性。
    """
    result = []
    for a in attrs:
        name = str(a.get('name') or '').strip().lower()
        attr_id = a.get('id') or a.get('attribute_id')
        is_common = attr_id in COMMON_ATTR_IDS or name in COMMON_ATTR_EXACT_NAMES
        if not is_common:
            result.append(a)
    return result


@category_bp.route('/categories/attributes', methods=['GET'])
@handle_errors
def get_category_attributes():
    """获取类目下的特征（属性）列表

    需要传入 Ozon 的 description_category_id 和 type_id
    优先从数据库属性库读取，未同步时从 Ozon API 拉取并写入数据库
    """
    description_category_id = request.args.get('description_category_id', type=int)
    type_id = request.args.get('type_id', type=int)
    force_refresh = request.args.get('refresh', '0') == '1'

    if not description_category_id or not type_id:
        return error_response(msg='缺少 description_category_id 或 type_id 参数', code=400)

    # 1. 优先从数据库属性库读取
    if not force_refresh:
        from models.category import CategoryAttribute
        attrs = CategoryAttribute.get_attributes_with_dict(description_category_id, type_id)
        if attrs:
            # 过滤掉全类目通用属性（已作为 item 顶层字段提交）
            attrs = _filter_common_attrs(attrs)
            # 按 group_name 分组排序，必填在前
            attrs.sort(key=lambda x: (0 if x.get('is_required') else 1, x.get('group_name', ''), x.get('name', '')))
            if request.args.get('prepare') == '1':
                from services.attribute_dictionary_service import prepare_category
                prepare_category(description_category_id, type_id, attrs)
            return success_response(data=attrs, msg=f'从属性库读取 {len(attrs)} 个特征')

    # 2. 数据库无数据，从 Ozon API 拉取并写入数据库
    from services.category_sync_service import sync_single_category_attributes
    result = sync_single_category_attributes(description_category_id, type_id, force=force_refresh)

    if not result.get('success'):
        return error_response(msg=result.get('message', '拉取属性失败'), code=500)

    # 从数据库读取刚写入的属性
    from models.category import CategoryAttribute
    attrs = CategoryAttribute.get_attributes_with_dict(description_category_id, type_id)
    # 过滤掉全类目通用属性（已作为 item 顶层字段提交）
    attrs = _filter_common_attrs(attrs)
    attrs.sort(key=lambda x: (0 if x.get('is_required') else 1, x.get('group_name', ''), x.get('name', '')))
    if request.args.get('prepare') == '1':
        from services.attribute_dictionary_service import prepare_category
        prepare_category(description_category_id, type_id, attrs)
    return success_response(data=attrs, msg=result.get('message', f'拉取到 {len(attrs)} 个特征'))


@category_bp.route('/categories/attribute-values', methods=['GET'])
@handle_errors
def get_attribute_values():
    """获取特征的可选值（字典值）

    优先从数据库属性库读取，未同步时启动后台同步并返回 syncing=true。
    前端收到 syncing=true 后应轮询重试（每 2 秒一次）。
    """
    description_category_id = request.args.get('description_category_id', type=int)
    type_id = request.args.get('type_id', type=int)
    attribute_id = request.args.get('attribute_id', type=int)
    force_refresh = request.args.get('refresh', '0') == '1'

    if not all([description_category_id, type_id, attribute_id]):
        return error_response(msg='缺少必要参数', code=400)

    # 查询属性的 dictionary_id
    from models.category import CategoryAttribute, AttributeDictionaryValue
    attr = CategoryAttribute.find_by_category_and_attr_id(
        description_category_id, type_id, attribute_id
    )
    dictionary_id = attr.get('dictionary_id', 0) if attr else 0

    sync_key = f'{description_category_id}_{type_id}_{attribute_id}'
    # 完整快照优先展示，过期时后台更新，不让编辑器等待整本字典重拉。
    state = AttributeDictionaryValue.get_cache_states(
        [dictionary_id], type_id, description_category_id
    ).get(int(dictionary_id), {}) if dictionary_id else {}
    if dictionary_id and not force_refresh and state.get('usable'):
        refreshing = is_attr_values_syncing(sync_key)
        if not state.get('complete') and not state.get('retry_pending') and not refreshing:
            start_attr_values_sync(
                sync_key, description_category_id, type_id, attribute_id, dictionary_id, False
            )
            refreshing = True
        rows = AttributeDictionaryValue.find_by_dictionary_id(
            dictionary_id, type_id, description_category_id
        )
        values = [dict(r) for r in rows]
        return success_response(data=values, msg=f'从属性库读取 {len(values)} 个可选值',
                                complete=True, refreshing=refreshing,
                                refresh_error=state.get('last_error') or None)

    # 2. 有 dictionary_id 但未同步 → 异步后台同步，立即返回 syncing
    if dictionary_id:
        if is_attr_values_syncing(sync_key):
            return success_response(data=[], msg='字典值同步中，请稍后重试', syncing=True)
        if not force_refresh and state.get('retry_pending'):
            return error_response(msg=f"字典同步失败，请稍后重试：{state.get('last_error') or ''}", code=503)
        if not is_attr_values_syncing(sync_key):
            start_attr_values_sync(
                sync_key,
                description_category_id, type_id, attribute_id, dictionary_id, force_refresh
            )
        # 返回 syncing 状态，前端轮询重试
        return success_response(data=[], msg='字典值同步中，请稍后重试', syncing=True)

    # 3. 缺少字典元数据时也必须拉完分页，不能把第一页作为完整选项缓存。
    from services.ozon_api import get_attribute_values_full as ozon_get_values, OzonAPIError
    try:
        result = ozon_get_values(
            description_category_id=description_category_id,
            type_id=type_id,
            attribute_id=attribute_id,
            language='ZH_HANS',
            refresh=force_refresh,
        )
        values = [dict(value, value_id=value['id']) for value in result['result']]
        return success_response(data=values, msg=f'拉取到 {len(values)} 个可选值', complete=True)
    except OzonAPIError as e:
        return ozon_error_response(msg=str(e), code=e.status_code or 500)


# ===== 属性字典值异步同步管理（与后台准备共用服务） =====

def is_attr_values_syncing(sync_key):
    from services.attribute_dictionary_service import is_syncing
    return is_syncing(sync_key)


def start_attr_values_sync(sync_key, desc_cat_id, type_id, attr_id, dict_id, force):
    from services.attribute_dictionary_service import start_sync
    start_sync(sync_key, desc_cat_id, type_id, attr_id, dict_id, force)


@category_bp.route('/categories/attribute-values/options', methods=['GET'])
@handle_errors
def get_attribute_options():
    """编辑器统一选择器：本地分页、独立回显已选值，缺失字典在后台准备。"""
    desc_id = request.args.get('description_category_id', type=int)
    type_id = request.args.get('type_id', type=int)
    attr_id = request.args.get('attribute_id', type=int)
    if not all([desc_id, type_id, attr_id]):
        return error_response(msg='缺少类目或属性参数', code=400)
    from models.category import CategoryAttribute, AttributeDictionaryValue
    attr = CategoryAttribute.find_by_category_and_attr_id(desc_id, type_id, attr_id)
    dict_id = int(attr.get('dictionary_id') or 0) if attr else 0
    if not dict_id:
        return error_response(msg='该属性没有可选字典', code=400)
    page = max(1, request.args.get('page', 1, type=int) or 1)
    page_size = min(100, max(1, request.args.get('page_size', 40, type=int) or 40))
    selected_ids = list(dict.fromkeys(int(v) for v in request.args.get('selected_ids', '').split(',') if v))
    if len(selected_ids) > 500:
        return error_response(msg='已选项数量过多', code=400)
    state = AttributeDictionaryValue.get_cache_states([dict_id], type_id, desc_id).get(dict_id, {})
    sync_key = f'{desc_id}_{type_id}_{attr_id}'
    force = request.args.get('refresh') == '1'
    running = is_attr_values_syncing(sync_key)
    if not running and (force or (not state.get('complete') and not state.get('retry_pending'))):
        start_attr_values_sync(sync_key, desc_id, type_id, attr_id, dict_id, force)
        running = True
    usable = bool(state.get('usable'))
    result = AttributeDictionaryValue.search_options(
        dict_id, type_id, desc_id, request.args.get('query', '').strip(), page, page_size, selected_ids
    ) if usable else {'items': [], 'selected': [], 'total': 0, 'page': page, 'page_size': page_size}
    result.update(syncing=running and not usable, refreshing=running and usable,
                  ready=usable, error=state.get('last_error') if not running else None)
    return success_response(data=result)


@category_bp.route('/categories/attribute-values/prepare', methods=['POST'])
@handle_errors
def prepare_attribute_options():
    body = request.get_json(silent=True) or {}
    desc_id = int(body.get('description_category_id') or 0)
    type_id = int(body.get('type_id') or 0)
    if not desc_id or not type_id:
        return error_response(msg='缺少类目参数', code=400)
    from models.category import CategoryAttribute
    from services.attribute_dictionary_service import prepare_category
    attrs = CategoryAttribute.find_by_category(desc_id, type_id)
    if not attrs:
        return error_response(msg='请先加载该类目的属性', code=400)
    result = prepare_category(desc_id, type_id, attrs, force=body.get('refresh') is True)
    return success_response(data=result, msg='选项已加入后台更新，可继续填写')


@category_bp.route('/categories/attribute-values/search', methods=['GET'])
@handle_errors
def search_attribute_values_endpoint():
    """搜索属性字典值（适用于品牌等大字典）

    Ozon API 的 query 参数对大字典不生效（始终返回前 N 条），
    因此改为：全量加载（24h 缓存 + 翻页）→ 本地按 query 过滤。

    查询参数: ?description_category_id=X&type_id=Y&attribute_id=Z&query=关键词&lang=ZH_HANS
    返回: { code: 200, data: [{id, value, info, picture}, ...] }
    """
    description_category_id = request.args.get('description_category_id', type=int)
    type_id = request.args.get('type_id', type=int)
    attribute_id = request.args.get('attribute_id', type=int)
    query = request.args.get('query', '').strip()
    language = request.args.get('lang', 'ZH_HANS')

    if not all([description_category_id, type_id, attribute_id]):
        return error_response(msg='缺少必要参数', code=400)

    from services.ozon_api import get_attribute_values_full, OzonAPIError
    try:
        full_result = get_attribute_values_full(
            description_category_id=description_category_id,
            type_id=type_id,
            attribute_id=attribute_id,
            language=language,
        )
        all_values = full_result.get('result', [])

        if not query:
            return success_response(data=all_values[:50], msg=f'共 {len(all_values)} 个值')

        # 本地过滤：大小写不敏感子串匹配 value 和 info 字段
        q_lower = query.lower()
        matched = [
            v for v in all_values
            if q_lower in (v.get('value', '') or '').lower()
            or q_lower in (v.get('info', '') or '').lower()
        ]
        return success_response(data=matched[:50], msg=f'搜索到 {len(matched)} 个匹配项')
    except OzonAPIError as e:
        return ozon_error_response(msg=str(e), code=e.status_code or 500)


@category_bp.route('/categories/match', methods=['POST'])
@handle_errors
def match_category_endpoint():
    """根据采集的原始分类名称，自动匹配 Ozon 类目树

    请求体: { "category": "电子 > 手机", "platform": "1688" }
    返回: { "matched": true, "description_category_id": 123, "type_id": 456, "label": "...", "confidence": "high", "candidates": [...] }

    用户需求：类目匹配不要从标题推断，必须提供 category 参数。
    """
    from services.ozon_api import match_category as do_match

    body = request.get_json(silent=True) or {}
    source_category = body.get('category', '')
    source_platform = body.get('platform', 'ozon')

    if not source_category:
        return error_response(msg='缺少 category 参数（不再从标题推断类目）', code=400)

    result = do_match(source_category, source_platform)
    return success_response(data=result, msg='匹配成功' if result.get('matched') else '未找到匹配类目')


@category_bp.route('/categories/ai-match', methods=['POST'])
@handle_errors
def ai_match_category_endpoint():
    """使用 AI 强制重新匹配类目（跳过关键词匹配和缓存）

    请求体: { "category": "男装 > T恤", "description": "商品描述" }
    返回: { "matched": true, "description_category_id": 123, "type_id": 456, "label": "...", "confidence": "high", "reason": "..." }

    用户需求：AI 匹配也不再依赖标题，必须提供 category 参数。
    """
    from services.ai_category_matcher import ai_match_category

    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict) or not all(isinstance(body.get(k, ''), str) for k in ('category', 'description')):
        return error_response('AI 请求参数格式不正确', 400)
    source_category = body.get('category', '').strip()
    description = body.get('description', '').strip()

    if not source_category:
        return error_response(msg='缺少 category 参数（不再从标题推断类目）', code=400)

    result = ai_match_category(source_category, '', description, use_cache=False)
    return success_response(data=result, msg='AI匹配成功' if result.get('matched') else 'AI匹配未成功')


# ============================================================================
# 类目映射表管理 API
# ============================================================================

@category_bp.route('/categories/mappings', methods=['GET'])
@handle_errors
def list_mappings():
    """获取所有动态映射条目

    查询参数: ?page=1&page_size=20
    返回: { "entries": [...], "stats": {...} }
    """
    from services.category_mapping_cache import get_all_mappings, get_cache_stats

    page = int(request.args.get('page', 1))
    page_size = int(request.args.get('page_size', 50))

    entries = get_all_mappings()
    stats = get_cache_stats()

    # 分页
    start = (page - 1) * page_size
    end = start + page_size
    paged = entries[start:end]

    return success_response(data={
        'entries': paged,
        'total': len(entries),
        'page': page,
        'page_size': page_size,
        'stats': stats,
    })


@category_bp.route('/categories/mappings', methods=['POST'])
@handle_errors
def add_mapping():
    """手动添加一条映射

    请求体: {
        "source_category": "玩具/毛绒玩具",
        "title": "",
        "description_category_id": 12345,
        "type_id": 67890,
        "label": "玩具 / 毛绒玩具",
        "confidence": "high"
    }
    """
    from services.category_mapping_cache import add_manual_mapping

    body = request.get_json(silent=True) or {}
    source_category = body.get('source_category', '')
    source_platform = str(body.get('source_platform') or body.get('platform') or '1688').strip().lower()
    description_category_id = body.get('description_category_id')
    type_id = body.get('type_id')
    label = body.get('label', '')
    confidence = body.get('confidence', 'high')

    if not description_category_id or not type_id:
        return error_response(msg='缺少 description_category_id 或 type_id', code=400)

    from services.ozon_api import validate_category_pair
    pair = validate_category_pair(description_category_id, type_id)
    if not pair.get('valid'):
        return error_response(msg=pair.get('reason') or 'Ozon category pair is invalid', code=400)

    label = label or pair.get('label', '')
    key = add_manual_mapping(source_category, source_platform, description_category_id,
                             type_id, label, confidence)
    return success_response(data={'key': key}, msg='映射添加成功')


@category_bp.route('/categories/mappings', methods=['DELETE'])
@handle_errors
def delete_mapping_endpoint():
    """删除一条映射

    请求体: { "source_category": "玩具/毛绒玩具", "title": "" }
    """
    from services.category_mapping_cache import delete_mapping

    body = request.get_json(silent=True) or {}
    source_category = body.get('source_category', '')
    title = body.get('title', '')

    deleted = delete_mapping(source_category, title)
    if deleted:
        return success_response(msg='映射删除成功')
    return error_response(msg='未找到对应映射', code=404)


@category_bp.route('/categories/mappings/clear', methods=['POST'])
@handle_errors
def clear_mappings():
    """清空所有动态映射"""
    from services.category_mapping_cache import clear_all_mappings

    clear_all_mappings()
    return success_response(msg='已清空所有动态映射')


@category_bp.route('/categories/mappings/stats', methods=['GET'])
@handle_errors
def mapping_stats():
    """获取动态映射缓存统计信息"""
    from services.category_mapping_cache import get_cache_stats

    stats = get_cache_stats()
    return success_response(data=stats)


@category_bp.route('/categories/mappings/promote-candidates', methods=['GET'])
@handle_errors
def promote_candidates():
    """获取可提升为通用映射的高命中动态映射候选

    查询 category_mappings 中 hit_count 较高、匹配成功、非手动的条目，
    排除已存在于 GENERAL_MAPPINGS 的 (description_category_id, type_id) 组合，
    便于运营审核后手动加入 data/category_mapping_general.py 扩大快路径覆盖。

    Query params:
        min_hits: 最小命中次数阈值（默认 5）
        limit: 返回条数上限（默认 50）
    """
    from db import query
    from data.category_mapping_general import get_general_mappings

    min_hits = int(request.args.get('min_hits', 5))
    limit = min(int(request.args.get('limit', 50)), 200)

    # 已在通用映射表中的 (desc_cat_id, type_id) 组合，用于排除
    existing = {
        (m['description_category_id'], m['type_id'])
        for m in get_general_mappings()
    }

    rows = query(
        """SELECT source_category, title, description_category_id, type_id,
                  label, confidence, hit_count, updated_at
           FROM category_mappings
           WHERE matched = 1 AND manual = 0 AND hit_count >= ?
           ORDER BY hit_count DESC, updated_at DESC
           LIMIT ?""",
        (min_hits, limit)
    ) or []

    candidates = []
    for r in rows:
        key = (r['description_category_id'], r['type_id'])
        if key in existing:
            continue  # 已是通用映射，跳过
        candidates.append({
            'source_category': r['source_category'],
            'title': r['title'],
            'description_category_id': r['description_category_id'],
            'type_id': r['type_id'],
            'label': r['label'],
            'confidence': r['confidence'],
            'hit_count': r['hit_count'],
            'updated_at': r['updated_at'],
            # 生成可直接粘贴到 GENERAL_MAPPINGS 的代码片段
            'general_entry': {
                'source_keywords': r['title'].split()[:3] if r['title'] else [r['source_category']],
                'description_category_id': r['description_category_id'],
                'type_id': r['type_id'],
                'label': r['label'],
            },
        })

    return success_response(data={
        'candidates': candidates,
        'total': len(candidates),
        'min_hits': min_hits,
        'existing_general_count': len(existing),
    })


@category_bp.route('/categories/mappings/general', methods=['GET'])
@handle_errors
def general_mappings_info():
    """获取通用映射表信息（同义词映射 + 精确映射 + 分组）"""
    from data.category_mapping_general import (
        get_synonym_map, get_general_mappings, get_category_groups
    )

    synonym_map = get_synonym_map()
    general_mappings = get_general_mappings()
    groups = get_category_groups()

    return success_response(data={
        'synonym_count': len(synonym_map),
        'general_mappings_count': len(general_mappings),
        'general_mappings': general_mappings,
        'category_groups': groups,
        'synonym_keys': list(synonym_map.keys()),
    })


@category_bp.route('/categories/attribute-values/batch', methods=['POST'])
@handle_errors
def batch_get_attribute_values():
    """批量预加载多个属性的字典值

    请求体: { "description_category_id": 123, "type_id": 456, "attribute_ids": [1,2,3], "lang": "ZH_HANS" }
    返回: { "1": [...], "2": [...], "3": [...] }

    优先从数据库读取，未同步的属性启动后台同步并标记 syncing。
    前端收到 syncing=true 后应轮询重试。
    """
    from models.category import CategoryAttribute, AttributeDictionaryValue

    body = request.get_json(silent=True) or {}
    description_category_id = body.get('description_category_id')
    type_id = body.get('type_id')
    attribute_ids = body.get('attribute_ids', [])
    force_refresh = bool(body.get('refresh', False))

    if not description_category_id or not type_id or not attribute_ids:
        return error_response(msg='缺少必要参数', code=400)

    attrs = CategoryAttribute.find_by_category_and_attr_ids(
        description_category_id, type_id, attribute_ids
    )
    attrs_by_id = {int(attr['attribute_id']): attr for attr in attrs}
    dictionary_ids = {
        int(attr.get('dictionary_id') or 0)
        for attr in attrs
        if int(attr.get('dictionary_id') or 0) > 0
    }
    cached_rows = AttributeDictionaryValue.find_by_dictionary_ids(
        dictionary_ids, type_id, description_category_id
    )
    cached_by_dictionary = {}
    for row in cached_rows:
        cached_by_dictionary.setdefault(int(row['dictionary_id']), []).append(dict(row))
    states = AttributeDictionaryValue.get_cache_states(dictionary_ids, type_id, description_category_id)

    results = {}
    pending_attrs = []
    failed_attrs = {}
    refreshing_attrs = []
    for raw_attr_id in attribute_ids:
        attr_id = int(raw_attr_id)
        attr = attrs_by_id.get(attr_id)
        dictionary_id = int(attr.get('dictionary_id') or 0) if attr else 0
        cached_values = cached_by_dictionary.get(dictionary_id, [])
        state = states.get(dictionary_id, {})
        sync_key = f'{description_category_id}_{type_id}_{attr_id}'

        if dictionary_id and state.get('usable') and not force_refresh:
            results[str(attr_id)] = cached_values
            refreshing = is_attr_values_syncing(sync_key)
            if not state.get('complete') and not state.get('retry_pending') and not refreshing:
                start_attr_values_sync(
                    sync_key, description_category_id, type_id, attr_id, dictionary_id, False
                )
                refreshing = True
            if refreshing:
                refreshing_attrs.append(str(attr_id))
        elif dictionary_id and is_attr_values_syncing(sync_key):
            pending_attrs.append(str(attr_id))
            results[str(attr_id)] = []
        elif dictionary_id and state.get('retry_pending') and not force_refresh:
            failed_attrs[str(attr_id)] = state.get('last_error') or '字典同步失败'
            results[str(attr_id)] = []
        elif dictionary_id:
            # 未缓存，启动后台同步
            sync_key = f'{description_category_id}_{type_id}_{attr_id}'
            if not is_attr_values_syncing(sync_key):
                start_attr_values_sync(
                    sync_key, description_category_id, type_id, attr_id, dictionary_id, force_refresh
                )
            pending_attrs.append(str(attr_id))
            results[str(attr_id)] = []
        else:
            # 无 dictionary_id，跳过
            results[str(attr_id)] = []

    syncing = len(pending_attrs) > 0
    msg = f'批量读取 {len(attribute_ids)} 个属性'
    if pending_attrs:
        msg += f'，{len(pending_attrs)} 个正在同步'

    return success_response(data=results, msg=msg, syncing=syncing,
                            pending_attribute_ids=pending_attrs, errors=failed_attrs,
                            refreshing_attribute_ids=refreshing_attrs)


# ============================================================================
# 类目映射库同步管理 API（每月同步一次完整类目树到数据库）
# ============================================================================

@category_bp.route('/categories/sync/status', methods=['GET'])
@handle_errors
def category_sync_status():
    """获取类目映射库同步状态

    返回: {
        is_syncing, needs_sync, reason,
        last_success: { created_at, total_count, duration_seconds },
        last_sync: { created_at, status, error_message },
        category_count, l1_count, l2_count, l3_count,
        sync_interval_days
    }
    """
    from services.category_sync_service import get_sync_status
    status = get_sync_status()
    return success_response(data=status, msg='获取同步状态成功')


@category_bp.route('/categories/sync', methods=['POST'])
@handle_errors
def category_sync_trigger():
    """触发类目映射库同步（后台异步执行）

    请求体: { "force": false }  # force=true 强制同步（忽略 30 天 TTL）
    返回: { started: true, message: "后台同步任务已启动" }
    """
    from services.category_sync_service import sync_category_tree_async, is_syncing, should_sync

    if is_syncing():
        return success_response(data={'started': False, 'is_syncing': True},
                                msg='已有同步任务正在运行')

    body = request.get_json(silent=True) or {}
    force = bool(body.get('force', False))

    if not force:
        need, reason = should_sync()
        if not need:
            return success_response(data={'started': False, 'reason': reason},
                                    msg='数据已最新，无需同步')

    result = sync_category_tree_async(force=force)
    return success_response(data=result, msg='后台同步任务已启动')


@category_bp.route('/categories/sync/run', methods=['POST'])
@handle_errors
def category_sync_run():
    """同步执行类目同步（阻塞等待完成，用于手动刷新按钮）

    请求体: { "force": false }
    返回: { success, message, total_count, duration }
    """
    from services.category_sync_service import sync_category_tree, is_syncing

    if is_syncing():
        return error_response(msg='已有同步任务正在运行，请稍后', code=409)

    body = request.get_json(silent=True) or {}
    force = bool(body.get('force', False))

    result = sync_category_tree(force=force)
    if result.get('success'):
        return success_response(data=result, msg=result.get('message', '同步成功'))
    return error_response(msg=result.get('message', '同步失败'), code=500)


@category_bp.route('/categories/sync/history', methods=['GET'])
@handle_errors
def category_sync_history():
    """获取同步历史记录"""
    from models.category import CategorySyncLog

    limit = int(request.args.get('limit', 10))
    rows = CategorySyncLog.get_recent(limit=limit)
    return success_response(data=[dict(r) for r in rows], msg=f'获取 {len(rows)} 条同步记录')


@category_bp.route('/categories/search', methods=['GET'])
@handle_errors
def category_search():
    """搜索 Ozon 类目（从数据库映射库查询）

    查询参数: ?keyword=毛绒&limit=20
    返回: [ { description_category_id, type_id, category_name, level, ... } ]
    """
    from models.category import OzonCategory

    keyword = request.args.get('keyword', '').strip()
    limit = int(request.args.get('limit', 20))

    if not keyword:
        return error_response(msg='缺少 keyword 参数', code=400)

    rows = OzonCategory.search(keyword, limit=limit)
    return success_response(data=[dict(r) for r in rows], msg=f'搜索到 {len(rows)} 个类目')


# ============================================================================
# 类目属性库同步管理 API
# ============================================================================

@category_bp.route('/categories/attributes/sync/status', methods=['GET'])
@handle_errors
def attr_sync_status():
    """获取属性库同步状态

    返回: {
        is_syncing, attr_count, synced_type_count, dict_value_count,
        progress: { total, synced, failed, current, status },
        last_sync: { created_at, total_count, duration_seconds }
    }
    """
    from services.category_sync_service import get_attr_sync_status
    status = get_attr_sync_status()
    return success_response(data=status, msg='获取属性同步状态成功')


@category_bp.route('/categories/attributes/sync', methods=['POST'])
@handle_errors
def attr_sync_trigger():
    """触发后台批量同步类目属性（异步）

    请求体（均可选）:
        { "only_used": false, "refresh": false }

    - only_used=true ：只同步「采集箱商品实际用到的类目」，通常几个，秒级完成
    - refresh=false（默认）：跳过已同步的类目（断点续传）；true = 强制重新拉取全部

    全量（7422 个类目 × 2 语言）受 Ozon 限速约束，务必优先用 only_used 模式。
    """
    from services.category_sync_service import sync_all_category_attributes_async, is_attr_syncing

    if is_attr_syncing():
        return success_response(data={'started': False, 'is_syncing': True},
                                msg='已有属性同步任务正在运行')

    body = request.get_json(silent=True) or {}
    only_used = bool(body.get('only_used') or body.get('onlyUsed'))
    refresh = bool(body.get('refresh'))

    result = sync_all_category_attributes_async(only_used=only_used, refresh=refresh)
    return success_response(data=result, msg=result.get('message', '后台属性同步任务已启动'))


@category_bp.route('/categories/attributes/sync/single', methods=['POST'])
@handle_errors
def attr_sync_single():
    """同步单个类目的属性（同步执行，用于按需同步）

    请求体: { "description_category_id": 123, "type_id": 456, "force": false }
    返回: { success, message, attr_count, from_cache }
    """
    from services.category_sync_service import sync_single_category_attributes, is_attr_syncing

    body = request.get_json(silent=True) or {}
    desc_cat_id = body.get('description_category_id')
    type_id = body.get('type_id')
    force = bool(body.get('force', False))

    if not desc_cat_id or not type_id:
        return error_response(msg='缺少 description_category_id 或 type_id', code=400)

    result = sync_single_category_attributes(desc_cat_id, type_id, force=force)
    if result.get('success'):
        return success_response(data=result, msg=result.get('message'))
    return error_response(msg=result.get('message', '同步失败'), code=500)
