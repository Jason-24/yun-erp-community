"""
定时任务调度服务
基于 APScheduler(3.x) 的后台任务调度，执行记录写入 SQLite：
- 新任务在 JOB_REGISTRY 中注册即可（默认 cron + 执行函数），页面自动展示
- job_configs 表保存 cron 覆盖值与启停状态（重启后保留用户设置）
- 每次执行（成功/失败/错过）自动写入 job_execution_logs 表
"""
import time
import threading
from datetime import datetime, timezone

from apscheduler.events import EVENT_JOB_MISSED
from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

import db as database
from services.task_cancellation import TaskCancelled, run_cancellable, check_cancelled

# 调度器单例（init_scheduler 后可用）
_scheduler = None
_execution_lock = threading.Lock()
_active_executions = {}

# 执行日志保留上限：每个任务最多保留最近 200 条且自动清理超过 30 天的历史记录
JOB_LOG_RETENTION_DAYS = 30
JOB_LOG_MAX_PER_JOB = 200


class JobAlreadyRunningError(ValueError):
    """Manual and scheduled invocations share the same execution guard."""


def _claim_execution(job_id, trigger_type):
    with _execution_lock:
        if job_id in _active_executions:
            raise JobAlreadyRunningError('任务正在执行，请等待完成后再试')
        _active_executions[job_id] = {'started_at': _utcnow(), 'trigger_type': trigger_type,
                                      'cancel_event': threading.Event()}


def _release_execution(job_id):
    with _execution_lock:
        _active_executions.pop(job_id, None)


def running_job_count():
    """Count current jobs without loading configuration and logs for each inbox poll."""
    with _execution_lock:
        return len(_active_executions)


def _utcnow():
    """UTC 时间字符串，与库内 datetime('now') 默认值保持同一时区"""
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


# ===== 内置任务函数（新任务函数写在这里，并在下方 JOB_REGISTRY 注册） =====

def _hello_world():
    """示例任务：向服务端控制台打印 hello world（仅作调试用）"""
    print('hello world', _utcnow(), flush=True)
    return {'status': 'success', 'summary': '调试心跳正常（已输出至服务端控制台）'}


def _exchange_rate_sync():
    from services.exchange_rate_sync_service import sync_exchange_rate
    return sync_exchange_rate()


def _category_tree_sync(force=False):
    """Ozon 类目映射库同步

    仅在「需要同步」时真实拉取（库为空 / 超过 TTL / 上次失败），
    避免每次调度都全量替换类目表。
    """
    from services import category_sync_service as css

    need, reason = css.should_sync()
    if not need and not force:
        print(f'[调度] 类目映射库跳过：{reason}', flush=True)
        return {'status': 'skipped', 'reason': f'{reason}。本次无需更新，未请求 Ozon；如需立即拉取，可在数据详情中选择强制全量同步。'}

    if css.is_syncing():
        print('[调度] 类目映射库已有同步任务在跑，本次跳过', flush=True)
        return {'status': 'skipped', 'reason': '已有类目同步任务在运行，本次跳过'}

    print(f'[调度] 开始同步类目映射库（{reason}）', flush=True)
    check_cancelled()
    result = css.sync_category_tree(force=force)
    check_cancelled()
    if not result.get('success'):
        # 抛异常让调度器记录为失败并展示原因
        raise RuntimeError(result.get('message') or '类目映射库同步失败')
    print(
        f'[调度] 类目映射库同步完成：{result.get("total_count", 0)} 个类目，'
        f'耗时 {result.get("duration", 0)}s',
        flush=True,
    )
    return {'status': 'success', 'count': result.get('total_count', 0)}


def _category_attrs_sync(only_used=True, refresh=False):
    """Ozon 类目属性库同步

    只同步「已采集商品实际用到的类目」（通常几个，秒级完成）——
    全量同步要数小时，不适合放进定时任务。
    如需全量，请到页面手动触发「全量同步」。
    """
    from services import category_sync_service as css

    if css.is_attr_syncing():
        print('[调度] 类目属性库已有同步任务在跑，本次跳过', flush=True)
        return {'status': 'skipped', 'reason': '已有属性同步任务在运行，本次跳过'}

    used = css.get_used_type_ids()
    if only_used and not used:
        print('[调度] 类目属性库跳过：暂无已使用类目的商品', flush=True)
        return {
            'status': 'skipped',
            'reason': '采集箱里没有带 Ozon 类目(type_id) 的商品，无在用类目可同步；'
                      '请先采集商品并匹配类目，或在弹窗里手动点「全量刷新」。',
        }

    print(f'[调度] 开始同步类目属性库（{len(used)} 个在用类目）', flush=True)
    check_cancelled()
    result = css.sync_all_category_attributes_async(only_used=only_used, refresh=refresh)
    if not result.get('success'):
        raise RuntimeError(result.get('message') or '类目属性库同步启动失败')

    # 属性同步在后台线程执行，内部会捕获异常。这里轮询等待完成，
    # 以便把真实结果（成功/失败）记入定时任务日志，而不是一提交就报 success。
    # Keep ownership until the child workers have actually exited, including stop.
    while css.is_attr_syncing():
        time.sleep(0.2)
    check_cancelled()

    # 从同步进度里取结果，失败时抛异常让调度器记录
    # 注意：get_attr_sync_status() 的 progress/status/synced_count 嵌套在 progress 子对象里
    status_data = css.get_attr_sync_status() or {}
    detail = status_data.get('progress') or {}
    if detail.get('status') in ('failed', 'interrupted'):
        raise RuntimeError(detail.get('last_error') or '类目属性库同步失败')
    if detail.get('failed_count'):
        print(
            f'[调度] 类目属性库同步完成，但有 {detail["failed_count"]} 个类目失败',
            flush=True,
        )
        raise RuntimeError(f'部分同步失败：{detail["failed_count"]} 个类目；请查看数据详情')
    print(
        f'[调度] 类目属性库同步完成：本次 {detail.get("synced_count", 0)} 个类目',
        flush=True,
    )
    return {
        'status': 'success',
        'synced_count': int(detail.get('synced_count') or 0),
        'only_used': bool(only_used),
    }


def _format_success_summary(job_id, result):
    """将任务成功返回值整理为可读摘要，写入日志以便页面展示实际产出。"""
    if not isinstance(result, dict):
        return None
    if result.get('summary'):
        return str(result['summary'])
    if job_id == 'exchange_rate_sync' and result.get('rate') is not None:
        if isinstance(result['rate'], (int, float)):
            rate_text = f"{result['rate']:.6f}".rstrip('0').rstrip('.')
        else:
            rate_text = str(result['rate'])
        if result.get('changed') is False:
            return f'汇率无变化，维持 1 CNY = {rate_text} RUB'
        rev = result.get('revision')
        return f'已更新为 1 CNY = {rate_text} RUB' + (f'（版本 v{rev}）' if rev is not None else '')
    if job_id == 'category_tree_sync' and result.get('count') is not None:
        return f'已同步 {int(result["count"]):,} 个 Ozon 类目'
    if job_id == 'category_attrs_sync' and result.get('synced_count') is not None:
        scope = '在用类目' if result.get('only_used', True) else '类目'
        return f'已同步 {int(result["synced_count"]):,} 个{scope}属性'
    return None


# ===== 任务注册表 =====
# 新增定时任务三步走：
#   1. 在上面写好任务函数（无参）
#   2. 在下方 JOB_REGISTRY 添加一条配置
#   3. 重启服务，页面「定时任务」中即可看到并管理
#
# default_enabled：首次创建配置行时的默认启停状态（默认 True）。
#   已存在的配置行不会被覆盖，用户手动启停后重启保持不变。
def _backup():
    from services.backups import create_backup
    return create_backup()


def _orders_sync():
    from services.order_auto_sync import run
    return run()


def _merchant_sync():
    from services.shop_plans import run
    if _merchant_app is None:
        return run()
    with _merchant_app.app_context():
        return run()


_merchant_app = None
JOB_REGISTRY = {
    'merchant_sync': {
        'name': '店铺运营计划', 'category': 'business',
        'description': '按运营中心的店铺设置同步商品、库存、销量、流水、退货与广告，发送已启用的邮件提醒。',
        'default_cron': '*/5 * * * *', 'default_enabled': False, 'func': _merchant_sync,
    },
    'orders_sync': {
        'name': '订单自动同步', 'category': 'business',
        'description': '在订单管理选择店铺和履约方式。默认每 15 分钟增量同步，每日回查最近 7 天，停机缺口自动补拉。',
        'default_cron': '*/15 * * * *', 'default_enabled': False, 'func': _orders_sync,
    },
    'data_backup': {
        'name': '本地数据备份', 'category': 'business',
        'description': '创建本机备份，包含敏感数据和本地密钥，请保护数据目录并定期检查磁盘空间。',
        'default_cron': '0 2 * * *', 'default_enabled': False, 'func': _backup,
    },
    'exchange_rate_sync': {
        'name': '人民币兑卢布汇率更新',
        'category': 'business',
        'description': '定时查询并更新系统 CNY→RUB 汇率，限流或超时最多请求 3 次，失败保留原汇率。',
        'default_cron': '0 9 * * *',
        'default_enabled': False,
        'func': _exchange_rate_sync,
    },
    'category_tree_sync': {
        'name': 'Ozon 类目映射库同步',
        'category': 'business',
        'description': '检查并同步 Ozon 类目树（本地 30 天有效期内自动跳过），默认每周一 03:00',
        'default_cron': '0 3 * * 0',
        'default_enabled': False,
        # 系统任务不给删：删了选品/发布就失去类目数据，但可删除标记，
        # 真的不想要请用「暂停」；如需彻底移除再改成 deletable=True。
        'func': _category_tree_sync,
    },
    'category_attrs_sync': {
        'name': 'Ozon 类目属性库同步',
        'category': 'business',
        'description': '同步「已采集商品用到的类目」的属性定义（不含全量，全量请在页面手动触发），默认每天 04:00',
        'default_cron': '0 4 * * *',
        'default_enabled': False,
        'func': _category_attrs_sync,
    },
    'hello_world': {
        'name': '示例任务：Hello World',
        'category': 'demo',
        'description': '调试示例：向服务端控制台输出心跳日志，默认关闭（每小时一次），不影响业务数据。',
        'default_cron': '0 * * * *',
        'default_enabled': False,
        'deletable': True,   # 示例任务允许删除
        'func': _hello_world,
    },
}


# ===== 内部工具 =====

def _prune_logs(conn, job_id=None):
    """清理过期和超出条数上限的定时任务日志，防止 job_execution_logs 无限增长。"""
    retention = f'-{int(JOB_LOG_RETENTION_DAYS)} days'
    if job_id:
        conn.execute(
            "DELETE FROM job_execution_logs WHERE job_id = ? AND created_at < datetime('now', ?)",
            (job_id, retention),
        )
        conn.execute(
            "DELETE FROM job_execution_logs WHERE job_id = ? AND id NOT IN ("
            "  SELECT id FROM job_execution_logs WHERE job_id = ? ORDER BY id DESC LIMIT ?"
            ")",
            (job_id, job_id, int(JOB_LOG_MAX_PER_JOB)),
        )
        return

    conn.execute(
        "DELETE FROM job_execution_logs WHERE created_at < datetime('now', ?)",
        (retention,),
    )
    job_ids = [
        row['job_id']
        for row in conn.execute("SELECT DISTINCT job_id FROM job_execution_logs").fetchall()
    ]
    for jid in job_ids:
        conn.execute(
            "DELETE FROM job_execution_logs WHERE job_id = ? AND id NOT IN ("
            "  SELECT id FROM job_execution_logs WHERE job_id = ? ORDER BY id DESC LIMIT ?"
            ")",
            (jid, jid, int(JOB_LOG_MAX_PER_JOB)),
        )


def _log_run(job_id, trigger_type, status, started_at=None, finished_at=None, duration_ms=None, error=None):
    """写入一条执行记录，并按保留策略自动裁剪旧日志"""
    try:
        conn = database.get_connection()
        conn.execute(
            "INSERT INTO job_execution_logs (job_id, trigger_type, status, started_at, finished_at, duration_ms, error) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (job_id, trigger_type, status, started_at, finished_at, duration_ms, error),
        )
        _prune_logs(conn, job_id=job_id)
        conn.commit()
        conn.close()
    except Exception as e:
        print(f'[调度] 写入执行记录失败({job_id}): {e}')


def _wrapped(job_id, func, trigger_type, reserved=False):
    """包裹任务函数：记录开始/结束时间、耗时与异常

    任务函数可以返回 dict 表示执行结果：
        {'status': 'skipped', 'reason': '暂无已使用类目的商品'}  → 记为 skipped
    返回其他值（或 None）视为 success。
    """
    def inner():
        if not reserved:
            try:
                _claim_execution(job_id, trigger_type)
            except JobAlreadyRunningError:
                _log_run(job_id, trigger_type, 'skipped', error='已有同一任务正在执行，本次调度跳过')
                return
        started_at = _utcnow()
        start = time.monotonic()
        try:
            with _execution_lock:
                event = _active_executions[job_id]['cancel_event']
            result = run_cancellable(event, func)
        except TaskCancelled as e:
            _log_run(job_id, trigger_type, 'cancelled', started_at, _utcnow(),
                     int((time.monotonic() - start) * 1000), str(e))
        except Exception as e:
            duration_ms = int((time.monotonic() - start) * 1000)
            _log_run(job_id, trigger_type, 'error', started_at, _utcnow(), duration_ms, str(e) or repr(e))
            print(f'[调度] 任务 {job_id} 执行失败: {e}')
        else:
            duration_ms = int((time.monotonic() - start) * 1000)
            # 任务主动声明「跳过」时不要记 success，否则容易误以为真的同步了数据
            if isinstance(result, dict) and result.get('status') == 'skipped':
                reason = result.get('reason') or '未执行（无满足条件的数据）'
                _log_run(job_id, trigger_type, 'skipped', started_at, _utcnow(), duration_ms, reason)
                print(f'[调度] 任务 {job_id} 跳过: {reason}')
                return
            _log_run(
                job_id,
                trigger_type,
                'success',
                started_at,
                _utcnow(),
                duration_ms,
                _format_success_summary(job_id, result),
            )
        finally:
            _release_execution(job_id)
    return inner


def _on_job_missed(event):
    """错过调度的任务（如服务重启期间到点）记录为 missed"""
    _log_run(event.job_id, 'cron', 'missed')


def _ensure_config_rows():
    """为注册表中的每个任务补齐配置行

    新建行使用 default_cron 与 default_enabled；已存在的行保持不变，
    避免用户手动调整过的 cron/启停状态在重启后被覆盖。
    """
    conn = database.get_connection()
    for job_id, spec in JOB_REGISTRY.items():
        default_enabled = 1 if spec.get('default_enabled', True) else 0
        conn.execute(
            "INSERT OR IGNORE INTO job_configs (job_id, cron, enabled) VALUES (?, ?, ?)",
            (job_id, spec['default_cron'], default_enabled),
        )
    conn.commit()
    conn.close()


def _get_config(job_id):
    """读取单个任务配置；无记录时回退注册表默认值"""
    conn = database.get_connection()
    row = conn.execute("SELECT cron, enabled, deleted FROM job_configs WHERE job_id = ?", (job_id,)).fetchone()
    conn.close()
    if row:
        return {'cron': row['cron'], 'enabled': row['enabled'], 'deleted': row['deleted']}
    spec = JOB_REGISTRY[job_id]
    return {'cron': spec['default_cron'], 'enabled': int(spec.get('default_enabled', True)), 'deleted': 0}


def _is_deleted(job_id):
    """任务是否被用户在页面删除了"""
    try:
        return bool(_get_config(job_id).get('deleted'))
    except Exception:
        return False


def _save_config(job_id, cron=None, enabled=None, deleted=None):
    conn = database.get_connection()
    if cron is not None:
        conn.execute("UPDATE job_configs SET cron = ?, updated_at = datetime('now') WHERE job_id = ?", (cron, job_id))
    if enabled is not None:
        conn.execute("UPDATE job_configs SET enabled = ?, updated_at = datetime('now') WHERE job_id = ?", (enabled, job_id))
    if deleted is not None:
        conn.execute("UPDATE job_configs SET deleted = ?, updated_at = datetime('now') WHERE job_id = ?",
                     (1 if deleted else 0, job_id))
    conn.commit()
    conn.close()


def _log_counts():
    """每个任务当前保留的日志总条数"""
    conn = database.get_connection()
    rows = conn.execute(
        "SELECT job_id, COUNT(*) AS cnt FROM job_execution_logs GROUP BY job_id"
    ).fetchall()
    conn.close()
    return {row['job_id']: row['cnt'] for row in rows}


def _latest_logs():
    """每个任务最近一次执行记录：{job_id: {status, finished_at, duration_ms, error}}"""
    conn = database.get_connection()
    rows = conn.execute(
        "SELECT l.job_id, l.status, l.finished_at, l.duration_ms, l.error "
        "FROM job_execution_logs l "
        "JOIN (SELECT job_id, MAX(id) AS max_id FROM job_execution_logs GROUP BY job_id) t "
        "ON l.job_id = t.job_id AND l.id = t.max_id"
    ).fetchall()
    conn.close()
    return {
        row['job_id']: {
            'status': row['status'],
            'finished_at': row['finished_at'],
            'duration_ms': row['duration_ms'],
            'error': row['error'],
        }
        for row in rows
    }


def _get_cron_trigger(job_id, spec):
    """解析任务的 cron 配置（覆盖值非法时回退默认值）"""
    cfg = _get_config(job_id)
    for expr in (cfg['cron'], spec['default_cron']):
        try:
            return CronTrigger.from_crontab(expr)
        except (ValueError, KeyError):
            continue
    return None


# ===== 对外 API =====

def init_scheduler():
    """初始化并启动调度器（在应用工厂中调用一次）"""
    global _scheduler, _merchant_app
    from flask import has_app_context, current_app
    if has_app_context():
        _merchant_app = current_app._get_current_object()
    if _scheduler is not None:
        return

    _ensure_config_rows()
    try:
        conn = database.get_connection()
        _prune_logs(conn)
        conn.commit()
        conn.close()
    except Exception as e:
        print(f'[调度] 启动日志清理失败: {e}')
    _scheduler = BackgroundScheduler()
    registered = 0

    for job_id, spec in JOB_REGISTRY.items():
        if _is_deleted(job_id):
            print(f'[调度] 任务 {job_id} 已被用户删除，本次不注册')
            continue
        cfg = _get_config(job_id)
        if not cfg['enabled']:
            continue
        trigger = _get_cron_trigger(job_id, spec)
        if trigger is None:
            print(f'[调度] 任务 {job_id} 的 cron 配置非法，已跳过')
            continue
        _scheduler.add_job(
            _wrapped(job_id, spec['func'], 'cron'),
            trigger=trigger,
            id=job_id,
            name=spec['name'],
            max_instances=1,   # 同一任务禁止并发
            coalesce=True,     # 积压的多次到点合并为一次
            misfire_grace_time=3600,
        )
        registered += 1

    _scheduler.add_listener(_on_job_missed, EVENT_JOB_MISSED)
    _scheduler.start()
    print(f'[启动] 定时任务调度器已启动（注册 {registered}/{len(JOB_REGISTRY)} 个任务）')


def get_jobs():
    """任务列表：注册表 + 调度状态 + 最近一次执行结果"""
    running = {job.id: job for job in (_scheduler.get_jobs() if _scheduler else [])}
    latest = _latest_logs()
    counts = _log_counts()
    with _execution_lock:
        executing = {job_id: dict(info) for job_id, info in _active_executions.items()}

    jobs = []
    for job_id, spec in JOB_REGISTRY.items():
        cfg = _get_config(job_id)
        if cfg.get('deleted'):
            continue   # 已删除的任务不再出现在列表里
        sched = running.get(job_id)
        next_run = sched.next_run_time if sched else None
        jobs.append({
            'job_id': job_id,
            'name': spec['name'],
            'category': spec.get('category', 'business'),
            'description': spec['description'],
            'cron': cfg['cron'] or spec['default_cron'],
            'default_cron': spec['default_cron'],
            'enabled': bool(cfg['enabled']),
            'deletable': bool(spec.get('deletable')),
            'running': sched is not None,
            'executing': job_id in executing,
            'execution_started_at': executing.get(job_id, {}).get('started_at'),
            'execution_trigger': executing.get(job_id, {}).get('trigger_type'),
            'stop_requested': bool(executing.get(job_id, {}).get('cancel_event') and
                                   executing[job_id]['cancel_event'].is_set()),
            'timezone': str(getattr(getattr(sched, 'trigger', None), 'timezone', None)
                            or getattr(_scheduler, 'timezone', None)
                            or CronTrigger.from_crontab(spec['default_cron']).timezone),
            'next_run_at': next_run.isoformat() if next_run else None,
            'log_count': int(counts.get(job_id, 0)),
            'last': latest.get(job_id),
        })
    return jobs


def get_deleted_jobs():
    """被删除的任务（供页面提供「恢复」入口）"""
    deleted = []
    for job_id, spec in JOB_REGISTRY.items():
        if _is_deleted(job_id):
            deleted.append({
                'job_id': job_id,
                'name': spec['name'],
                'default_cron': spec['default_cron'],
            })
    return deleted


def delete_job(job_id):
    """删除定时任务（持久化，重启后不再出现）

    只允许删除注册表里标了 deletable 的任务（示例任务等）；
    系统任务（类目同步）删除后选品/发布会缺数据，请改用「暂停」。
    删除只是隐藏 + 不再注册，历史执行日志保留，可随时用 restore_jobs() 恢复。
    """
    spec = get_job(job_id)
    if not spec.get('deletable'):
        raise ValueError(f'任务「{spec["name"]}」属于系统任务，不支持删除，请使用「暂停」')

    _save_config(job_id, enabled=0, deleted=True)
    if _scheduler:
        try:
            _scheduler.remove_job(job_id)
        except JobLookupError:
            pass
    print(f'[调度] 任务 {job_id} 已删除')
    return {'job_id': job_id, 'name': spec['name']}


def restore_jobs(job_ids=None):
    """恢复被删除的任务（不传 job_ids 则恢复全部）

    删除时已把任务置为暂停，恢复时顺手重新启用并注册回调度器，
    否则用户点完「恢复」还得再点一次「恢复」才会真正调度。
    """
    targets = job_ids if job_ids else [job_id for job_id in JOB_REGISTRY if _is_deleted(job_id)]
    restored = []
    for job_id in targets:
        if job_id not in JOB_REGISTRY:
            continue
        _save_config(job_id, deleted=False)
        restored.append(job_id)
        try:
            resume_job(job_id)
        except Exception as e:
            print(f'[调度] 任务 {job_id} 已恢复，但重新调度失败: {e}')
    print(f'[调度] 已恢复任务: {restored}')
    return restored


def get_job(job_id):
    """校验任务 ID 并返回注册表条目，不存在/已删除时抛 ValueError"""
    if job_id not in JOB_REGISTRY:
        raise ValueError(f'任务不存在: {job_id}')
    spec = JOB_REGISTRY[job_id]
    if _is_deleted(job_id):
        raise ValueError(f'任务已删除，请先恢复：{spec["name"]}')
    return spec


def pause_job(job_id):
    """暂停任务（状态持久化，重启后仍为暂停）"""
    get_job(job_id)
    if _scheduler:
        try:
            _scheduler.pause_job(job_id)
        except JobLookupError:
            # 任务未在调度中（如暂停后重启过服务），无需处理
            pass
    _save_config(job_id, enabled=0)


def resume_job(job_id):
    """恢复任务"""
    spec = get_job(job_id)
    if _scheduler:
        trigger = _get_cron_trigger(job_id, spec)
        if trigger is None:
            raise ValueError('cron 配置非法，无法恢复，请先修改调度规则')
        try:
            # 已在调度中：更新触发器并恢复调度
            _scheduler.reschedule_job(job_id, trigger=trigger)
        except JobLookupError:
            # 不在调度中（如重启前处于暂停态）：重新注册
            _scheduler.add_job(
                _wrapped(job_id, spec['func'], 'cron'),
                trigger=trigger,
                id=job_id,
                name=spec['name'],
                max_instances=1,
                coalesce=True,
                misfire_grace_time=3600,
            )
    _save_config(job_id, enabled=1)


def run_job_now(job_id, options=None):
    """手动触发一次（后台线程执行，不阻塞请求）"""
    spec = get_job(job_id)
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise ValueError('执行选项无效')
    allowed = {'force'} if job_id == 'category_tree_sync' else {'onlyUsed', 'refresh'} if job_id == 'category_attrs_sync' else set()
    if set(options) - allowed or any(type(value) is not bool for value in options.values()):
        raise ValueError('执行选项无效')
    func = spec['func']
    if options and job_id == 'category_tree_sync':
        func = lambda: _category_tree_sync(force=options.get('force', False))
    elif options and job_id == 'category_attrs_sync':
        func = lambda: _category_attrs_sync(only_used=options.get('onlyUsed', False), refresh=options.get('refresh', False))
    _claim_execution(job_id, 'manual')
    try:
        thread = threading.Thread(
            target=_wrapped(job_id, func, 'manual', reserved=True),
            daemon=True,
            name=f'manual-{job_id}',
        )
        thread.start()
    except Exception:
        _release_execution(job_id)
        raise


def stop_job(job_id):
    """Request stop without releasing ownership or changing future scheduling."""
    get_job(job_id)
    with _execution_lock:
        active = _active_executions.get(job_id)
        if active:
            active['cancel_event'].set()
            return {'stopping': True}
    if job_id in ('category_tree_sync', 'category_attrs_sync'):
        from services import category_sync_service as css
        if css.request_sync_stop(job_id):
            return {'stopping': True}
    return {'stopping': False}


def update_schedule(job_id, cron):
    """修改调度规则（立即生效并持久化）"""
    spec = get_job(job_id)
    if not cron or len(cron.strip().split()) != 5:
        raise ValueError('cron 表达式必须为 5 段格式，如 "0 3 * * *"')
    cron = cron.strip()
    try:
        trigger = CronTrigger.from_crontab(cron)  # 校验合法性
    except (ValueError, KeyError) as e:
        raise ValueError(f'cron 表达式非法: {e}')

    _save_config(job_id, cron=cron)
    cfg = _get_config(job_id)
    if cfg['enabled'] and _scheduler:
        try:
            _scheduler.reschedule_job(job_id, trigger=trigger)
        except JobLookupError:
            _scheduler.add_job(
                _wrapped(job_id, spec['func'], 'cron'),
                trigger=trigger,
                id=job_id,
                name=spec['name'],
                max_instances=1,
                coalesce=True,
                misfire_grace_time=3600,
            )
    return cron


def clear_logs(job_id):
    """清空指定任务的全部执行日志"""
    get_job(job_id)
    conn = database.get_connection()
    cur = conn.execute("DELETE FROM job_execution_logs WHERE job_id = ?", (job_id,))
    deleted = cur.rowcount
    conn.commit()
    conn.close()
    return int(deleted or 0)


def get_logs(job_id, page=1, page_size=10):
    """分页查询某个任务的执行记录（按时间倒序）"""
    get_job(job_id)
    conn = database.get_connection()
    total = conn.execute(
        "SELECT COUNT(*) AS c FROM job_execution_logs WHERE job_id = ?", (job_id,)
    ).fetchone()['c']
    rows = conn.execute(
        "SELECT id, trigger_type, status, started_at, finished_at, duration_ms, error, created_at "
        "FROM job_execution_logs WHERE job_id = ? ORDER BY id DESC LIMIT ? OFFSET ?",
        (job_id, page_size, (page - 1) * page_size),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows], total
