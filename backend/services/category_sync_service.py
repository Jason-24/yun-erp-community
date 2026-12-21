"""
Ozon 类目树数据库同步服务
- 启动时检查是否需要同步（30 天 TTL）
- 后台线程从 Ozon API 拉取完整类目树写入数据库
- 支持手动触发同步
"""
import os
import time
import threading
import datetime
import collections
from services.task_cancellation import (
    TaskCancelled, current_event, cancellation_scope, check_cancelled, run_cancellable,
)

# 同步间隔（30 天）
SYNC_INTERVAL_DAYS = 30

# 类目树同步看门狗：超过该秒数仍未结束则认为线程异常（避免按钮永久置灰）
CATEGORY_SYNC_STALE_SECONDS = 600
# 属性同步看门狗：进度 updated_at 超过该秒数未刷新 → 判定线程已中断（后端重启/崩溃）
ATTR_SYNC_STALE_SECONDS = 180

# 属性同步最近错误（内存保留，供状态接口实时返回给前端）
_attr_sync_errors = collections.deque(maxlen=5)

# 同步锁（防止并发同步）
_sync_lock = threading.Lock()
_sync_running = False
_category_sync_started_at = None
_sync_cancel_event = None
_attr_cancel_event = None


def request_sync_stop(job_id):
    event = _sync_cancel_event if job_id == 'category_tree_sync' else _attr_cancel_event
    if event is None:
        return False
    event.set()
    return True


def _sqlite_utc_age(ts):
    """sqlite 的 datetime('now') 存的是 UTC，计算距今秒数"""
    if not ts:
        return None
    try:
        dt = datetime.datetime.strptime(str(ts)[:19], '%Y-%m-%d %H:%M:%S')
    except Exception:
        return None
    return (datetime.datetime.utcnow() - dt).total_seconds()


def _set_running(flag):
    """设置同步状态（线程安全）"""
    global _sync_running, _category_sync_started_at
    _sync_running = flag
    _category_sync_started_at = time.time() if flag else None


def is_syncing():
    """是否正在同步中（带看门狗，避免线程死后按钮永久置灰）"""
    global _sync_running
    if not _sync_running:
        return False
    if _category_sync_started_at and (time.time() - _category_sync_started_at) > CATEGORY_SYNC_STALE_SECONDS:
        print('[类目同步] 检测到同步线程超过 %s 秒未结束，重置同步状态' % CATEGORY_SYNC_STALE_SECONDS)
        _sync_running = False
        return False
    return True


def should_sync():
    """检查是否需要同步

    规则：
    1. 数据库无类目数据 → 需要同步
    2. 最后一次成功同步超过 30 天 → 需要同步
    3. 最后一次同步状态为 failed → 需要重试
    """
    from models.category import OzonCategory, CategorySyncLog

    # 数据库无数据
    if OzonCategory.count() == 0:
        return True, '数据库为空，需要首次同步'

    # 检查最后一次同步
    last = CategorySyncLog.get_last_success()
    if not last:
        return True, '从未成功同步过'

    # 检查是否超过 30 天
    try:
        last_time = datetime.datetime.strptime(last['created_at'], '%Y-%m-%d %H:%M:%S')
        days_passed = (datetime.datetime.now() - last_time).days
        if days_passed >= SYNC_INTERVAL_DAYS:
            return True, f'距上次同步已 {days_passed} 天，超过 {SYNC_INTERVAL_DAYS} 天阈值'
    except (ValueError, TypeError):
        return True, '无法解析上次同步时间'

    return False, f'本地类目数据仍在 {SYNC_INTERVAL_DAYS} 天有效期内（上次成功同步: {last["created_at"]}）'


def sync_category_tree(force=False):
    with cancellation_scope(current_event() or threading.Event()):
        try:
            return _sync_category_tree(force)
        except TaskCancelled as error:
            return {'success': False, 'cancelled': True, 'message': str(error)}


def _sync_category_tree(force=False):
    """同步 Ozon 类目树到数据库

    流程：
    1. 检查是否正在同步（防止重复）
    2. 创建同步日志（status=running）
    3. 调用 Ozon API 拉取双语类目树
    4. 扁平化并写入 ozon_categories 表（全量替换）
    5. 更新同步日志（status=success/failed）

    参数:
        force: 是否强制同步（忽略 TTL 检查）

    返回:
        dict: { success, message, total_count, duration }
    """
    if not _sync_lock.acquire(blocking=False):
        return {'success': False, 'message': '已有同步任务正在运行', 'total_count': 0, 'duration': 0}

    global _sync_cancel_event
    _sync_cancel_event = current_event()
    _set_running(True)
    start_time = time.time()

    from models.category import OzonCategory, CategorySyncLog

    # 创建同步日志
    log_id = None
    try:
        log_id = CategorySyncLog.create(sync_type='category_tree', status='running')
        check_cancelled()
        # 检查是否需要同步
        if not force:
            need, reason = should_sync()
            if not need:
                CategorySyncLog.update(log_id, status='success',
                                       total_count=OzonCategory.count(),
                                       duration_seconds=0,
                                       error_message='跳过（数据已最新）')
                return {'success': True, 'message': reason, 'total_count': OzonCategory.count(), 'duration': 0}

        # 拉取双语类目树（优先绕缓存从 Ozon API 直拉）
        from services.ozon_api import get_category_tree_bilingual
        tree = None
        tree_source = 'api'
        try:
            tree = get_category_tree_bilingual(use_cache=False)
        except Exception as api_err:
            # 没配凭证 / 网络异常时回退本地缓存，实现「离线导入类目树」（0 次 API 调用）
            print(f'[类目同步] API 拉取失败（{api_err}），尝试从本地缓存导入类目树...')
            try:
                tree = get_category_tree_bilingual(use_cache=True)
            except Exception:
                tree = None
            if not tree:
                raise api_err
            tree_source = 'cache'

        if not tree:
            raise Exception('Ozon API 返回空类目树')

        # 扁平化类目树（保留层级关系，记录 parent_id 本表 id）
        flat_rows = []

        def _flatten(nodes, parent_id=None, level=1):
            for node in nodes:
                # L3 叶子节点用 type_name 系列字段，L1/L2 用 category_name 系列字段
                if level == 3:
                    row = {
                        'level': level,
                        'parent_id': parent_id,
                        'category_name': node.get('type_name', ''),
                        'category_name_zh': node.get('type_name_zh', ''),
                        'category_name_ru': node.get('type_name_ru', ''),
                        'disabled': 1 if node.get('disabled') else 0,
                        'description_category_id': None,
                        'type_id': node.get('type_id'),
                    }
                else:
                    row = {
                        'level': level,
                        'parent_id': parent_id,
                        'category_name': node.get('category_name', ''),
                        'category_name_zh': node.get('category_name_zh', ''),
                        'category_name_ru': node.get('category_name_ru', ''),
                        'disabled': 1 if node.get('disabled') else 0,
                        'description_category_id': node.get('description_category_id'),
                        'type_id': None,
                    }
                flat_rows.append(row)
                children = node.get('children', [])
                if children:
                    _flatten(children, parent_id=None, level=level + 1)

        _flatten(tree, parent_id=None, level=1)
        check_cancelled()

        # 由于 parent_id 需要本表 id，分两阶段插入：
        # 阶段1: 按 level 顺序插入，记录 Ozon ID → 本表 id 的映射
        # 阶段2: 用映射表更新 parent_id
        from db import get_connection
        conn = get_connection()
        try:
            conn.execute("DELETE FROM ozon_categories")

            # 按 level 升序插入（L1 → L2 → L3）
            flat_rows.sort(key=lambda r: r['level'])

            # 记录 Ozon ID → 本表 id 的映射
            # L1/L2 用 description_category_id，L3 用 type_id
            id_map = {}  # (level, ozon_id) → 本表 id

            for row in flat_rows:
                check_cancelled()
                cursor = conn.execute(
                    """INSERT INTO ozon_categories
                       (description_category_id, type_id, parent_id, level,
                        category_name, category_name_zh, category_name_ru, disabled)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        row.get('description_category_id'),
                        row.get('type_id'),
                        None,  # parent_id 稍后更新
                        row['level'],
                        row['category_name'],
                        row['category_name_zh'],
                        row['category_name_ru'],
                        row['disabled'],
                    )
                )
                this_id = cursor.lastrowid
                if row['level'] < 3:
                    ozon_id = row.get('description_category_id')
                    if ozon_id:
                        id_map[(row['level'], ozon_id)] = this_id
                else:
                    ozon_id = row.get('type_id')
                    if ozon_id:
                        id_map[(row['level'], ozon_id)] = this_id

            # 由于扁平化时丢失了 parent 的 Ozon ID，需要重新遍历原始树来建立映射
            # 重新遍历，构建 (level, ozon_id) → parent 本表 id 的映射
            parent_map = {}  # (level, ozon_id) → parent 本表 id

            def _build_parent_map(nodes, parent_table_id=None, parent_level=0, level=1):
                for node in nodes:
                    if level < 3:
                        ozon_id = node.get('description_category_id')
                    else:
                        ozon_id = node.get('type_id')
                    if ozon_id:
                        this_table_id = id_map.get((level, ozon_id))
                        if this_table_id and parent_table_id:
                            parent_map[this_table_id] = parent_table_id
                        children = node.get('children', [])
                        if children:
                            _build_parent_map(children, parent_table_id=this_table_id,
                                              parent_level=level, level=level + 1)

            _build_parent_map(tree, parent_table_id=None, parent_level=0, level=1)

            # 批量更新 parent_id
            for child_id, parent_id in parent_map.items():
                conn.execute(
                    "UPDATE ozon_categories SET parent_id = ? WHERE id = ?",
                    (parent_id, child_id)
                )

            check_cancelled()
            conn.commit()
            total = len(flat_rows)
        finally:
            conn.close()

        duration = round(time.time() - start_time, 2)
        source_label = '本地缓存导入（未调用 Ozon API）' if tree_source == 'cache' else 'Ozon API'
        print(f'[类目同步] 同步完成: 共 {total} 个类目，来源 {source_label}，耗时 {duration}s')

        CategorySyncLog.update(log_id, status='success', total_count=total,
                               duration_seconds=duration, error_message=None)

        return {
            'success': True,
            'message': f'同步成功，共 {total} 个类目（来源：{source_label}）',
            'total_count': total,
            'duration': duration,
            'source': tree_source,
        }

    except TaskCancelled as e:
        duration = round(time.time() - start_time, 2)
        CategorySyncLog.update(log_id, status='failed', total_count=0,
                               duration_seconds=duration, error_message=str(e))
        raise
    except Exception as e:
        duration = round(time.time() - start_time, 2)
        error_msg = str(e)
        print(f'[类目同步] 同步失败: {error_msg} (耗时 {duration}s)')

        CategorySyncLog.update(log_id, status='failed', total_count=0,
                               duration_seconds=duration, error_message=error_msg)

        return {
            'success': False,
            'message': f'同步失败: {error_msg}',
            'total_count': 0,
            'duration': duration,
        }
    finally:
        _sync_cancel_event = None
        _set_running(False)
        _sync_lock.release()


def sync_category_tree_async(force=False):
    """异步同步（后台线程执行，立即返回）"""
    thread = threading.Thread(
        target=sync_category_tree,
        kwargs={'force': force},
        name='ozon-category-sync',
        daemon=True
    )
    thread.start()
    return {'success': True, 'message': '后台同步任务已启动'}


def get_sync_status():
    """获取同步状态

    返回:
        dict: {
            is_syncing,         # 是否正在同步
            needs_sync,         # 是否需要同步
            reason,             # 原因说明
            last_success,       # 上次成功同步信息
            last_sync,          # 上次同步信息（不论成功失败）
            category_count,     # 数据库类目总数
            sync_interval_days, # 同步间隔天数
        }
    """
    from models.category import OzonCategory, CategorySyncLog

    need, reason = should_sync()
    last_success = CategorySyncLog.get_last_success()
    last_sync = CategorySyncLog.get_last()
    category_count = OzonCategory.count()

    return {
        'is_syncing': is_syncing(),
        'stop_requested': bool(_sync_cancel_event and _sync_cancel_event.is_set()),
        'needs_sync': need,
        'reason': reason,
        'last_success': dict(last_success) if last_success else None,
        'last_sync': dict(last_sync) if last_sync else None,
        'category_count': category_count,
        'l1_count': OzonCategory.count_by_level(1),
        'l2_count': OzonCategory.count_by_level(2),
        'l3_count': OzonCategory.count_by_level(3),
        'sync_interval_days': SYNC_INTERVAL_DAYS,
    }


def init_sync_on_startup():
    """启动时初始化：检查并触发后台同步（如果需要）

    应在 Flask create_app 中调用
    """
    try:
        need, reason = should_sync()
        if need:
            print(f'[类目同步] 启动检查: {reason}，触发后台同步...')
            sync_category_tree_async(force=False)
        else:
            print(f'[类目同步] 启动检查: {reason}')
    except Exception as e:
        print(f'[类目同步] 启动检查异常: {e}')


# ============================================================================
# 类目属性同步（按需 + 批量）
# ============================================================================

# 属性同步锁
_attr_sync_lock = threading.Lock()
_attr_sync_running = False

# 批量同步的并发数（避免 Ozon 限流）
# 重叠网络等待；所有请求仍通过全局令牌桶，保持配置的 RPS 限制。
ATTR_SYNC_MAX_WORKERS = 4


def _set_attr_sync_running(flag):
    global _attr_sync_running
    _attr_sync_running = flag


def is_attr_syncing():
    """属性是否正在批量同步

    除内存标志外，额外用数据库进度兜底：
    - 后端重启后内存标志会丢失，但进度表里仍是 running → 仍视为同步中
    - 若进度表超过 ATTR_SYNC_STALE_SECONDS 未刷新 → 判定线程已中断，自动标记 interrupted
    """
    global _attr_sync_running
    if _attr_sync_running:
        return True

    try:
        from models.category import AttrSyncProgress
        progress = AttrSyncProgress.get()
        if not progress or (progress.get('status') or '') != 'running':
            return False

        age = _sqlite_utc_age(progress.get('updated_at'))
        if age is not None and age > ATTR_SYNC_STALE_SECONDS:
            AttrSyncProgress.finish(
                status='interrupted',
                error='同步线程已中断（后端重启或进程退出），可重新发起同步',
            )
            print('[属性同步] 检测到僵尸进度（超过 %s 秒未刷新），已标记为中断' % ATTR_SYNC_STALE_SECONDS)
            return False
        return True
    except Exception as e:
        print(f'[属性同步] 检测同步状态失败: {e}')
        return False


# 单类目属性同步的单飞锁：同一 (desc_cat_id, type_id) 同时只允许一次 Ozon 调用
# 避免用户连点/多标签页/前端切类目时把限流配额打满
_single_sync_locks = {}
_single_sync_locks_guard = threading.Lock()


def _get_single_sync_lock(description_category_id, type_id):
    key = (description_category_id, type_id)
    with _single_sync_locks_guard:
        lock = _single_sync_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _single_sync_locks[key] = lock
        return lock


def sync_single_category_attributes(description_category_id, type_id, force=False):
    """同步单个类目的属性（带单飞锁）

    同一类目并发请求只会真正打一次 Ozon API，其余请求等锁后直接读库。
    这是「选中类目就自动拉属性」的入口：数据库没有就拉一份（2 次请求），有就直接返回。

    返回: dict: { success, message, attr_count, from_cache }
    """
    from models.category import CategoryAttribute

    lock = _get_single_sync_lock(description_category_id, type_id)
    deadline = time.monotonic() + 120
    acquired = False
    while not acquired and time.monotonic() < deadline:
        check_cancelled()
        acquired = lock.acquire(timeout=0.1)
    if not acquired:
        return {
            'success': False,
            'message': '该类目属性正在同步中，请稍后重试',
            'attr_count': 0,
            'from_cache': False,
        }
    try:
        check_cancelled()
        # 等锁期间其它线程可能已经写完 → 再确认一次，避免重复调 API
        if not force:
            cached = CategoryAttribute.find_by_category(description_category_id, type_id)
            if cached:
                return {
                    'success': True,
                    'message': '属性已存在（从数据库读取）',
                    'attr_count': len(cached),
                    'from_cache': True,
                }
        return _sync_single_category_attributes_impl(description_category_id, type_id, force=force)
    finally:
        lock.release()


def _sync_single_category_attributes_impl(description_category_id, type_id, force=False):
    """同步单个类目的属性到数据库（实际实现）

    流程：
    1. 检查数据库是否已有该类目属性（非 force 时跳过）
    2. 调用 Ozon API 拉取中文和俄语属性
    3. 合并名称，写入 ozon_category_attributes 表

    返回: dict: { success, message, attr_count, from_cache }
    """
    from models.category import CategoryAttribute

    try:
        from services.ozon_api import get_category_attributes as ozon_get_attrs

        # 拉取中文和俄语属性
        result_zh = ozon_get_attrs(
            description_category_id=description_category_id,
            type_id=type_id,
            language='ZH_HANS',
            refresh=force,
        )
        result_ru = ozon_get_attrs(
            description_category_id=description_category_id,
            type_id=type_id,
            language='DEFAULT',
            refresh=force,
        )

        raw_attrs_zh = result_zh.get('result', []) if result_zh else []
        raw_attrs_ru = result_ru.get('result', []) if result_ru else []

        if not raw_attrs_zh and not raw_attrs_ru:
            return {
                'success': False,
                'message': 'Ozon 未返回任何类目属性，已保留本地属性库',
                'attr_count': 0,
                'from_cache': False,
            }

        zh_by_id = {a.get('id'): a for a in raw_attrs_zh if a.get('id') is not None}
        ru_by_id = {a.get('id'): a for a in raw_attrs_ru if a.get('id') is not None}
        attribute_ids = list(zh_by_id)
        attribute_ids.extend(attr_id for attr_id in ru_by_id if attr_id not in zh_by_id)

        # 按属性 ID 合并两种语言，避免某个语言端点暂时缺项造成特征丢失。
        attrs = []
        for attr_id in attribute_ids:
            zh_attr = zh_by_id.get(attr_id, {})
            ru_attr = ru_by_id.get(attr_id, {})
            source_attr = zh_attr or ru_attr
            zh_name = zh_attr.get('name', '')
            ru_name = ru_attr.get('name', '')
            if zh_name and ru_name and ru_name != zh_name:
                merged_name = f'{zh_name}（{ru_name}）'
            else:
                merged_name = zh_name or ru_name

            attrs.append({
                'attribute_id': attr_id,
                'name': merged_name,
                'name_zh': zh_name,
                'name_ru': ru_name,
                'description': zh_attr.get('description') or ru_attr.get('description') or '',
                'attr_type': source_attr.get('type', 'String'),
                'is_required': source_attr.get('is_required', False),
                'is_collection': source_attr.get('is_collection', False),
                'is_aspect': source_attr.get('is_aspect', False),
                'group_name': source_attr.get('group_name', '') or '基本信息',
                'group_id': source_attr.get('group_id', 0),
                'dictionary_id': source_attr.get('dictionary_id', 0),
                'max_value_count': source_attr.get('max_value_count', 0),
            })

        # 写入数据库
        check_cancelled()
        CategoryAttribute.replace_for_category(description_category_id, type_id, attrs)

        return {
            'success': True,
            'message': f'同步成功，共 {len(attrs)} 个属性',
            'attr_count': len(attrs),
            'from_cache': False,
        }

    except Exception as e:
        return {
            'success': False,
            'message': f'同步失败: {e}',
            'attr_count': 0,
            'from_cache': False,
        }


def sync_single_attribute_values(description_category_id, type_id, attribute_id, dictionary_id, force=False):
    """同步单个属性字典的值到数据库（按需同步）

    返回:
        dict: { success, message, value_count, from_cache }
    """
    from models.category import AttributeDictionaryValue

    if not dictionary_id:
        return {'success': False, 'message': '无 dictionary_id', 'value_count': 0, 'from_cache': False}

    # 必须有完整快照且未过期；历史残缺数据不能阻止补拉。
    if not force and AttributeDictionaryValue.has_values(dictionary_id, type_id, description_category_id):
        cached_values = AttributeDictionaryValue.find_by_dictionary_id(
            dictionary_id, type_id, description_category_id
        )
        return {
            'success': True,
            'message': '字典值已完整同步（从数据库读取）',
            'value_count': len(cached_values),
            'from_cache': True,
        }

    try:
        from services.ozon_api import get_attribute_values_full

        # 拉取中文和俄语字典值
        result_zh = get_attribute_values_full(
            description_category_id=description_category_id,
            type_id=type_id,
            attribute_id=attribute_id,
            language='ZH_HANS',
            refresh=force,
        )
        result_ru = get_attribute_values_full(
            description_category_id=description_category_id,
            type_id=type_id,
            attribute_id=attribute_id,
            language='DEFAULT',
            refresh=force,
        )

        for result in (result_zh, result_ru):
            if not result or result.get('complete') is not True:
                raise ValueError('字典尚未完整拉取，保留原有数据')
        vals_zh = result_zh['result']
        vals_ru = result_ru['result']

        # 构建俄语值映射
        ru_val_map = {v.get('id'): v for v in vals_ru}
        zh_val_map = {v.get('id'): v for v in vals_zh}

        # 合并字典值
        values = []
        for val_id in dict.fromkeys([*zh_val_map, *ru_val_map]):
            v = zh_val_map.get(val_id, {})
            zh_val = v.get('value', '')
            ru_v = ru_val_map.get(val_id, {})
            ru_val = ru_v.get('value', '')
            merged_val = f'{zh_val}（{ru_val}）' if zh_val and ru_val and ru_val != zh_val else (zh_val or ru_val)

            values.append({
                'value_id': val_id,
                'value': merged_val,
                'value_zh': zh_val,
                'value_ru': ru_val,
                'info': v.get('info') or ru_v.get('info') or '',
                'picture_url': v.get('picture') or ru_v.get('picture') or '',
            })

        # 写入数据库（按类目上下文存储，避免共享字典污染）
        AttributeDictionaryValue.replace_for_dictionary(
            dictionary_id, attribute_id, values,
            type_id=type_id, description_category_id=description_category_id
        )

        return {
            'success': True,
            'message': f'同步成功，共 {len(values)} 个字典值',
            'value_count': len(values),
            'from_cache': False,
        }

    except Exception as e:
        AttributeDictionaryValue.record_sync_failure(dictionary_id, type_id, description_category_id, e)
        return {
            'success': False,
            'message': f'同步失败: {e}',
            'value_count': 0,
            'from_cache': False,
        }


def sync_all_category_attributes_async(only_used=False, refresh=False):
    """异步批量同步类目属性（后台线程）

    参数:
        only_used: 只同步「已采集商品实际用到的类目」（通常几个，秒级完成）
        refresh:   True = 强制重新拉取已同步的类目；False（默认）= 跳过已有属性，支持断点续传

    默认行为（only_used=False, refresh=False）只补拉缺失的类目，
    中断后重跑不会从头开始——这是首次全量同步耗时 4 小时却无法续传的修复点。
    """
    if not _attr_sync_lock.acquire(blocking=False):
        return {'success': False, 'message': '已有属性同步任务正在运行'}

    global _attr_cancel_event
    _attr_cancel_event = current_event() or threading.Event()
    _set_attr_sync_running(True)
    thread = threading.Thread(
        target=_sync_all_attributes_worker,
        kwargs={'only_used': only_used, 'refresh': refresh, 'cancel_event': _attr_cancel_event},
        name='ozon-attr-sync',
        daemon=True
    )
    try:
        thread.start()
    except Exception:
        _attr_cancel_event = None
        _set_attr_sync_running(False)
        _attr_sync_lock.release()
        raise
    return {
        'success': True,
        'message': ('后台属性同步任务已启动（仅在用类目）' if only_used else '后台属性同步任务已启动'),
    }


def get_synced_type_ids():
    """已同步过属性的 type_id 集合（用于断点续传）"""
    from db import query
    try:
        rows = query("SELECT DISTINCT type_id FROM ozon_category_attributes")
        return {r['type_id'] for r in rows if r['type_id'] is not None}
    except Exception as e:
        print(f'[属性同步] 读取已同步类目失败: {e}')
        return set()


def get_synced_category_keys():
    """属性缓存按完整类目上下文判断，不能只凭共享的 type_id 跳过。"""
    from db import query
    rows = query('SELECT DISTINCT description_category_id, type_id FROM ozon_category_attributes')
    return {(r['description_category_id'], r['type_id']) for r in rows}


def get_used_type_ids():
    """从采集箱商品里收集实际用到的 type_id

    返回: {type_id: description_category_id or None}
    """
    from models.product import Product

    used = {}
    try:
        for p in (Product.find_all() or []):
            tid = p.get('typeId') or p.get('type_id')
            if not tid:
                continue
            try:
                tid = int(tid)
            except (TypeError, ValueError):
                continue
            did = p.get('descriptionCategoryId') or p.get('description_category_id')
            if tid not in used or used[tid] is None:
                used[tid] = did
    except Exception as e:
        print(f'[属性同步] 读取商品 type_id 失败: {e}')
    return used


def _sync_all_attributes_worker(only_used=False, refresh=False, cancel_event=None):
    with cancellation_scope(cancel_event or current_event() or threading.Event()):
        return _sync_all_attributes_impl(only_used, refresh)


def _sync_all_attributes_impl(only_used=False, refresh=False):
    """批量同步属性的工作线程"""
    _set_attr_sync_running(True)
    _attr_sync_errors.clear()
    start_time = time.time()

    from models.category import OzonCategory, CategoryAttribute, AttrSyncProgress, CategorySyncLog

    # 创建同步日志
    log_id = None
    try:
        log_id = CategorySyncLog.create(sync_type='attributes', status='running')
        check_cancelled()
        # 获取所有 L3 类目
        l3_categories = query_l3_categories()
        skipped = 0

        # 前置检查：类目树未同步时直接失败，避免“ 0.02 秒跑完但实际上啥都没做”
        if not l3_categories:
            raise RuntimeError('类目映射库为空：请先同步类目树，再执行属性同步')

        # 去重并优先处理采集箱正在使用的类目，让当前编辑尽早可用。
        l3_categories = list({(c['description_category_id'], c['type_id']): c
                              for c in l3_categories}.values())
        used = get_used_type_ids()
        def is_used(cat):
            return cat['type_id'] in used and (
                not used[cat['type_id']] or
                str(used[cat['type_id']]) == str(cat['description_category_id']))
        l3_categories.sort(key=lambda cat: not is_used(cat))

        # 模式一：只同步「已采集商品用到的类目」
        if only_used:
            if not used:
                raise RuntimeError('采集箱里没有商品带 type_id（类目尚未匹配），请先在商品编辑页匹配 Ozon 类目')
            l3_categories = [c for c in l3_categories if is_used(c)]
            if not l3_categories:
                raise RuntimeError('在用类目不在类目映射库中：请先同步类目树')
            print(f'[属性同步] 仅同步在用类目（{len(l3_categories)} 个）')

        # 模式二（默认）：跳过已有属性的类目，支持断点续传
        if not refresh:
            synced_keys = get_synced_category_keys()
            before = len(l3_categories)
            l3_categories = [c for c in l3_categories
                             if (c['description_category_id'], c['type_id']) not in synced_keys]
            skipped = before - len(l3_categories)
            if skipped:
                print(f'[属性同步] 跳过已同步的 {skipped} 个类目（断点续传）')

        total = len(l3_categories)

        # 全部已同步 → 直接结束，不用跑几千个任务
        if total == 0:
            duration = round(time.time() - start_time, 2)
            msg = f'属性库已是最新（跳过 {skipped} 个已同步类目）'
            AttrSyncProgress.finish(status='completed', error=None)
            CategorySyncLog.update(log_id, status='success', total_count=0,
                                   duration_seconds=duration, error_message=msg)
            print(f'[属性同步] {msg}')
            return

        # 前置检查：无 Ozon 凭证时直接失败，避免几千个任务全部报 401
        try:
            from services.ozon_api import _get_store_credentials
            client_id, api_key = _get_store_credentials()
        except Exception:
            client_id, api_key = None, None
        if not client_id or not api_key:
            raise RuntimeError('未配置 Ozon API 凭证：请在「店铺管理」填写并启用 Client-Id / Api-Key')

        print(f'[属性同步] 开始批量同步 {total} 个类目的属性（跳过 {skipped} 个，refresh={refresh}）...')
        AttrSyncProgress.start(total)

        from concurrent.futures import ThreadPoolExecutor, as_completed
        from services.ozon_api import reuse_api_connections

        synced = 0
        failed = 0

        # 并发重叠网络等待，请求速率由 Ozon API 全局限流器控制。
        with reuse_api_connections(sync_single_category_attributes) as sync_reusing_connections, \
                ThreadPoolExecutor(max_workers=ATTR_SYNC_MAX_WORKERS) as executor:
            futures = {}
            for cat in l3_categories:
                type_id = cat['type_id']
                desc_cat_id = cat['description_category_id']
                future = executor.submit(
                    run_cancellable, current_event(), sync_reusing_connections,
                    desc_cat_id, type_id, force=refresh
                )
                futures[future] = (type_id, desc_cat_id)

            for future in as_completed(futures):
                type_id, desc_cat_id = futures[future]
                ok = False
                try:
                    result = future.result()
                    ok = bool(result.get('success'))
                    if ok:
                        synced += 1
                    else:
                        failed += 1
                        err = f'type_id={type_id}: {result.get("message")}'
                        _attr_sync_errors.append(err)
                        print(f'[属性同步] type_id={type_id} 失败: {result.get("message")}')
                except Exception as e:
                    failed += 1
                    _attr_sync_errors.append(f'type_id={type_id}: {e}')
                    print(f'[属性同步] type_id={type_id} 异常: {e}')

                # 更新进度（只算一次 result，避免重复调用）
                AttrSyncProgress.update(
                    synced_delta=1 if ok else 0,
                    failed_delta=0 if ok else 1,
                    current_type_id=type_id,
                )

                # 每 100 个打印一次进度
                if (synced + failed) % 100 == 0:
                    print(f'[属性同步] 进度: {synced + failed}/{total} (成功 {synced}, 失败 {failed})')

        check_cancelled()
        duration = round(time.time() - start_time, 2)
        AttrSyncProgress.finish(
            status='completed',
            error=(f'部分失败 {failed} 个：' + '; '.join(list(_attr_sync_errors)[:3])) if failed else None,
        )

        print(f'[属性同步] 全量同步完成: 本次 {total} 个类目，成功 {synced}，失败 {failed}，跳过 {skipped}，耗时 {duration}s')

        CategorySyncLog.update(log_id, status='success',
                               total_count=synced,
                               duration_seconds=duration,
                               error_message=f'失败 {failed} 个' if failed else None)

    except TaskCancelled as e:
        duration = round(time.time() - start_time, 2)
        AttrSyncProgress.finish(status='interrupted', error=str(e))
        CategorySyncLog.update(log_id, status='failed', total_count=0,
                               duration_seconds=duration, error_message=str(e))
    except Exception as e:
        duration = round(time.time() - start_time, 2)
        AttrSyncProgress.finish(status='failed', error=str(e))
        CategorySyncLog.update(log_id, status='failed',
                               total_count=0,
                               duration_seconds=duration,
                               error_message=str(e))
        print(f'[属性同步] 同步失败: {e} (耗时 {duration}s)')
    finally:
        global _attr_cancel_event
        _attr_cancel_event = None
        _set_attr_sync_running(False)
        _attr_sync_lock.release()


def query_l3_categories():
    """获取所有 L3 类目及其 description_category_id（来自父节点）

    返回: [ { type_id, description_category_id, category_name } ]
    """
    from db import query
    # L3 的 description_category_id 来自其父节点（L2）
    return query(
        """SELECT
               l3.type_id,
               l2.description_category_id,
               l3.category_name
           FROM ozon_categories l3
           JOIN ozon_categories l2 ON l3.parent_id = l2.id
           WHERE l3.level = 3
           ORDER BY l3.id"""
    )


def get_attr_sync_status():
    """获取属性同步状态（含进度、速度、ETA、失败原因）"""
    from models.category import CategoryAttribute, AttributeDictionaryValue, AttrSyncProgress, CategorySyncLog
    from db import query as db_query

    progress_row = AttrSyncProgress.get()
    progress = dict(progress_row) if progress_row else None
    last_sync = CategorySyncLog.get_last_success('attributes')
    last_attempt = CategorySyncLog.get_last('attributes')
    syncing = is_attr_syncing()

    # Ozon 限速配置（供前端估算总耗时）
    try:
        rps = float(os.environ.get('OZON_API_RPS', '1') or 1)
    except Exception:
        rps = 1.0

    total = (progress or {}).get('total_type_ids') or 0
    done = ((progress or {}).get('synced_count') or 0) + ((progress or {}).get('failed_count') or 0)

    # 速度 / 剩余时间 / 当前类目
    rate_per_min = None
    eta_seconds = None
    elapsed_seconds = None
    status = (progress or {}).get('status')
    if progress and status == 'running':
        age = _sqlite_utc_age(progress.get('started_at'))
        if age and age > 0:
            elapsed_seconds = round(age, 1)
            rate_per_min = round(done / age * 60, 1)
            if rate_per_min > 0 and total > done:
                eta_seconds = int((total - done) / (done / age))

    current_category_name = None
    current_type_id = (progress or {}).get('current_type_id')
    if current_type_id:
        try:
            row = db_query(
                "SELECT category_name FROM ozon_categories WHERE type_id = ? LIMIT 1",
                (current_type_id,), one=True
            )
            if row:
                current_category_name = row.get('category_name')
        except Exception:
            pass

    # 在用类目统计：只同步这些就够了（通常几个，秒级完成）
    used_total = 0
    used_missing = 0
    try:
        used = get_used_type_ids()
        used_total = len(used)
        if used_total:
            synced_ids = get_synced_type_ids()
            used_missing = len([tid for tid in used if tid not in synced_ids])
    except Exception as e:
        print(f'[属性同步] 统计在用类目失败: {e}')

    return {
        'is_syncing': syncing,
        'stop_requested': bool(_attr_cancel_event and _attr_cancel_event.is_set()),
        'attr_count': CategoryAttribute.count(),
        'synced_type_count': CategoryAttribute.count_distinct_type_ids(),
        'dict_value_count': AttributeDictionaryValue.count(),
        'progress': progress,
        'last_sync': dict(last_sync) if last_sync else None,
        'last_attempt': dict(last_attempt) if last_attempt else None,
        'errors': list(_attr_sync_errors),
        'rate_per_min': rate_per_min,
        'eta_seconds': eta_seconds,
        'elapsed_seconds': elapsed_seconds,
        'current_type_id': current_type_id,
        'current_category_name': current_category_name,
        'used_total': used_total,
        'used_missing': used_missing,
        # 每个类目需要 2 次 API 调用（中文 + 俄语），据此估算总耗时
        'expected_total_seconds': int(total * 2 / rps) if (total and rps > 0) else None,
        'ozon_rps': rps,
        'workers': ATTR_SYNC_MAX_WORKERS,
        'connection_reuse': True,
        **_attribute_workload(),
    }


def _attribute_workload():
    """Only compare context keys; do not load all attribute rows to plan a resume."""
    categories = {(row['description_category_id'], row['type_id']) for row in query_l3_categories()}
    synced = get_synced_category_keys()
    cached = len(categories & synced)
    missing = len(categories - synced)
    try:
        rps = float(os.environ.get('OZON_API_RPS', '1') or 1)
        if rps <= 0:
            rps = 1
    except (TypeError, ValueError):
        rps = 1
    return {'total_category_count': len(categories), 'cached_category_count': cached,
            'missing_category_count': missing,
            'missing_requests_estimate': missing * 2,
            'missing_min_seconds': int(missing * 2 / rps),
            'avoided_requests_estimate': cached * 2}
