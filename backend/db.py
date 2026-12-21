"""
Yun-ERP - 数据库初始化与管理模块
基于 SQLite，提供连接管理、表初始化、迁移支持（含本地账号角色升级）
"""
import os
import sqlite3
from config import DATA_DIR

# 数据库文件路径
DB_PATH = os.path.join(DATA_DIR, 'yunerp.db')

# 项目更名前的旧数据库文件路径（用于自动迁移）
_LEGACY_DB_PATH = os.path.join(DATA_DIR, 'geekozon.db')

# Schema 文件路径
SCHEMA_PATH = os.path.join(os.path.dirname(__file__), 'schema.sql')


def _migrate_legacy_db():
    """项目由 GeekOzon ERP 更名为 Yun-ERP 时，自动迁移旧数据库文件。
    若新库不存在而旧库存在，则重命名为新名称，避免用户数据"丢失"。"""
    if not os.path.exists(DB_PATH) and os.path.exists(_LEGACY_DB_PATH):
        try:
            # WAL 模式下可能存在附属文件，一并迁移
            for suffix in ('', '-wal', '-shm'):
                legacy = _LEGACY_DB_PATH + suffix
                if os.path.exists(legacy):
                    os.rename(legacy, DB_PATH + suffix)
            print(f'[迁移] 已将旧数据库 geekozon.db 迁移为 yunerp.db')
        except OSError as e:
            print(f'[迁移] 旧数据库迁移失败，将创建新数据库: {e}')


_migrate_legacy_db()


# SQLite 连接并发与性能参数（可通过环境变量微调）
SQLITE_CONNECT_TIMEOUT = float(os.environ.get('SQLITE_CONNECT_TIMEOUT', '30'))
SQLITE_BUSY_TIMEOUT_MS = int(os.environ.get('SQLITE_BUSY_TIMEOUT_MS', '10000'))
SQLITE_CACHE_SIZE_KB = int(os.environ.get('SQLITE_CACHE_SIZE_KB', '-16384'))  # 约 16MB 页缓存


def get_connection():
    """获取数据库连接（每次请求新建，用完需关闭）"""
    conn = sqlite3.connect(DB_PATH, timeout=SQLITE_CONNECT_TIMEOUT)
    conn.row_factory = sqlite3.Row  # 返回字典式行
    conn.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")  # 并发写入等待而非立刻报 locked
    conn.execute("PRAGMA journal_mode=WAL")                        # WAL 模式提升读写并发
    conn.execute("PRAGMA synchronous=NORMAL")                      # WAL 官方推荐落盘级别，显著加速提交
    conn.execute(f"PRAGMA cache_size={SQLITE_CACHE_SIZE_KB}")      # 扩大页缓存减少磁盘读
    conn.execute("PRAGMA temp_store=MEMORY")                       # 排序/分组临时表放内存
    conn.execute("PRAGMA foreign_keys=ON")                         # 启用外键约束
    return conn


def init_db():
    """初始化数据库：读取 schema.sql 创建表结构，并执行增量迁移"""
    conn = get_connection()
    try:
        with open(SCHEMA_PATH, 'r', encoding='utf-8') as f:
            conn.executescript(f.read())
        conn.commit()

        # ===== 增量迁移：为旧表添加新列 =====
        _run_migrations(conn)
        from services.sales_storage import migrate_sales_snapshots
        migrate_sales_snapshots(conn)
        # Complete before routes, schedulers or background publishers can write.
        from services.json_migration_service import migrate_json_business_data
        migrate_json_business_data(conn, os.path.dirname(DB_PATH))
    finally:
        conn.close()


def _run_migrations(conn):
    """执行增量数据库迁移（幂等：列已存在时跳过）"""
    _migrate_account_roles(conn)
    columns = {row['name'] for row in conn.execute('PRAGMA table_info(accounts)')}
    if 'custom_role_id' not in columns:
        conn.execute('ALTER TABLE accounts ADD COLUMN custom_role_id INTEGER REFERENCES custom_roles(id) ON DELETE RESTRICT')
    if 'store_ids' not in columns:
        conn.execute('ALTER TABLE accounts ADD COLUMN store_ids TEXT')
    pricing_cols={row['name'] for row in conn.execute('PRAGMA table_info(pricing_config)')}
    if 'exchange_rate_updated_at' not in pricing_cols:
        conn.execute('ALTER TABLE pricing_config ADD COLUMN exchange_rate_updated_at TEXT')
    if 'exchange_rate_revision' not in pricing_cols:
        conn.execute('ALTER TABLE pricing_config ADD COLUMN exchange_rate_revision INTEGER NOT NULL DEFAULT 1')
    # 迁移1：ozon_attribute_dictionary_values 添加 description_category_id 和 type_id 列
    # 原因：dictionary_id 在 Ozon 中可能被多个类目共享（如"类型"属性），
    #       不同类目下同一 dictionary_id 返回不同的可选值，
    #       旧表仅按 dictionary_id 存储，导致后同步的类目覆盖先前类目的字典值。
    existing_cols = {
        row['name']
        for row in conn.execute("PRAGMA table_info(ozon_attribute_dictionary_values)")
    }
    if 'description_category_id' not in existing_cols:
        conn.execute(
            "ALTER TABLE ozon_attribute_dictionary_values "
            "ADD COLUMN description_category_id INTEGER NOT NULL DEFAULT 0"
        )
    if 'type_id' not in existing_cols:
        conn.execute(
            "ALTER TABLE ozon_attribute_dictionary_values "
            "ADD COLUMN type_id INTEGER NOT NULL DEFAULT 0"
        )

    # 迁移2：stores 表添加 seller_cookies 列
    # 用途：保存从 seller.ozon.ru 上传的 Cookie（含 sc_company_id 等），
    #       供后端直接调用 seller API 或刷新 Cookie 时使用
    stores_cols = {
        row['name']
        for row in conn.execute("PRAGMA table_info(stores)")
    }
    if 'seller_cookies' not in stores_cols:
        conn.execute(
            "ALTER TABLE stores ADD COLUMN seller_cookies TEXT"
        )
    online_cols = {
        row['name'] for row in conn.execute("PRAGMA table_info(online_products)")
    }
    if 'content_score' not in online_cols:
        conn.execute("ALTER TABLE online_products ADD COLUMN content_score REAL")
    if 'ozon_diagnostics' not in online_cols:
        conn.execute("ALTER TABLE online_products ADD COLUMN ozon_diagnostics TEXT NOT NULL DEFAULT '{}'")

    # 迁移3：ozon_attr_sync_progress 添加 last_error 列
    # 原因：后台同步失败时界面看不到原因（如未配置 Ozon 凭证、类目树为空），
    #       需要把失败原因持久化，供 /categories/attributes/sync/status 返回。
    progress_cols = {
        row['name']
        for row in conn.execute("PRAGMA table_info(ozon_attr_sync_progress)")
    }
    if progress_cols and 'last_error' not in progress_cols:
        conn.execute("ALTER TABLE ozon_attr_sync_progress ADD COLUMN last_error TEXT")

    # 迁移4：storage_config 表添加腾讯云对象存储字段
    # 原因：schema.sql 为 CREATE TABLE IF NOT EXISTS，已建库不会自动补列；
    #       不迁移会出现“设置页保存腾讯云配置报 no such column”。
    storage_cols = {
        row['name'] for row in conn.execute("PRAGMA table_info(storage_config)")
    }
    if storage_cols:
        for col in (
            'tencent_secret_id',
            'tencent_secret_key',
            'tencent_bucket',
            'tencent_region',
            'tencent_endpoint',
            'tencent_domain',
        ):
            if col not in storage_cols:
                conn.execute(f"ALTER TABLE storage_config ADD COLUMN {col} TEXT DEFAULT ''")

    # 迁移5：job_execution_logs 的 status 约束增加 'skipped'
    # 原因：任务「无操作直接返回」过去被记为 success，导致「没同步任何数据却显示成功」。
    #       SQLite 不能直接修改 CHECK 约束，只能重建表再迁移数据。
    _migrate_job_logs_status(conn)

    # 迁移6：job_configs 添加 deleted 列
    # 原因：定时任务页面原来只能暂停、不能删除，示例任务会永远挂在列表里。
    #       删除标记要持久化，否则重启后 _ensure_config_rows 又会把它插回来。
    job_config_cols = {
        row['name'] for row in conn.execute("PRAGMA table_info(job_configs)")
    }
    if job_config_cols and 'deleted' not in job_config_cols:
        conn.execute("ALTER TABLE job_configs ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0")

    conn.commit()


def _migrate_account_roles(conn):
    """扩展旧版角色约束，保留账号 ID 和店铺关联。旧版运营账号原本不能登录。"""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='accounts'").fetchone()
    if not row or "'viewer'" in row[0]:
        return

    # stores.account_id 有 ON DELETE CASCADE，重建父表时必须在事务外临时关闭外键。
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""
                CREATE TABLE accounts_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    nickname TEXT NOT NULL DEFAULT '',
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'operator' CHECK(role IN ('admin', 'operator', 'viewer')),
                    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'disabled')),
                    last_login_at TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
            """)
            conn.execute("""
                INSERT INTO accounts_new
                SELECT id, username, nickname, password_hash, role,
                       CASE WHEN role='admin' THEN status ELSE 'disabled' END,
                       last_login_at, created_at, updated_at FROM accounts
            """)
            conn.execute("DROP TABLE accounts")
            conn.execute("ALTER TABLE accounts_new RENAME TO accounts")
            conn.execute("CREATE UNIQUE INDEX idx_accounts_username ON accounts(username)")
            if conn.execute("PRAGMA foreign_key_check(stores)").fetchone():
                raise sqlite3.IntegrityError("账号升级失败，店铺关联无效")
    finally:
        conn.execute("PRAGMA foreign_keys=ON")


def _migrate_job_logs_status(conn):
    """重建 job_execution_logs 以允许 skipped/cancelled（幂等且保留历史）。"""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='job_execution_logs'"
    ).fetchone()
    if not row:
        return
    table_sql = row['sql'] if isinstance(row, sqlite3.Row) else row[0]
    if "'cancelled'" in (table_sql or ''):
        return  # 已是新结构

    print('[迁移] job_execution_logs 增加已停止状态（重建表）')
    conn.execute("ALTER TABLE job_execution_logs RENAME TO job_execution_logs_old")
    conn.executescript('''
        CREATE TABLE job_execution_logs (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id       TEXT    NOT NULL,
            trigger_type TEXT    NOT NULL DEFAULT 'cron' CHECK(trigger_type IN ('cron', 'manual')),
            status       TEXT    NOT NULL CHECK(status IN ('success', 'error', 'missed', 'skipped', 'cancelled')),
            started_at   TEXT,
            finished_at  TEXT,
            duration_ms  INTEGER,
            error        TEXT,
            created_at   TEXT    NOT NULL DEFAULT (datetime('now'))
        );
    ''')
    conn.execute(
        "INSERT INTO job_execution_logs "
        "(id, job_id, trigger_type, status, started_at, finished_at, duration_ms, error, created_at) "
        "SELECT id, job_id, trigger_type, status, started_at, finished_at, duration_ms, error, created_at "
        "FROM job_execution_logs_old"
    )
    conn.execute("DROP TABLE job_execution_logs_old")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_joblog_job ON job_execution_logs(job_id, id DESC)"
    )


def query(sql, params=(), one=False):
    """执行查询，返回字典列表或单条字典"""
    conn = get_connection()
    try:
        cursor = conn.execute(sql, params)
        rows = cursor.fetchall()
        if one:
            return dict(rows[0]) if rows else None
        return [dict(row) for row in rows]
    finally:
        conn.close()


def execute(sql, params=()):
    """执行写操作（INSERT/UPDATE/DELETE），返回 lastrowid"""
    conn = get_connection()
    try:
        cursor = conn.execute(sql, params)
        conn.commit()
        return cursor.lastrowid
    finally:
        conn.close()


def execute_many(sql, params_list):
    """批量执行写操作"""
    conn = get_connection()
    try:
        conn.executemany(sql, params_list)
        conn.commit()
    finally:
        conn.close()
