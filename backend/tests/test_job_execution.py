"""Execution guards use temporary SQLite and blocked test functions, never Ozon."""
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest import mock

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import db as database
from services import scheduler_service as ss


class JobExecutionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(__file__)))
        self.addCleanup(directory.cleanup)
        db_path = os.path.join(directory.name, 'jobs.db')
        with sqlite3.connect(db_path) as conn:
            with open(os.path.join(BACKEND_DIR, 'schema.sql'), encoding='utf-8') as source:
                conn.executescript(source.read())
        conn.close()
        for patcher in (mock.patch.object(database, 'DB_PATH', db_path),
                        mock.patch.object(ss, '_scheduler', None),
                        mock.patch.object(ss, '_active_executions', {})):
            patcher.start()
            self.addCleanup(patcher.stop)
        ss._ensure_config_rows()
        self.release = threading.Event()
        self.entered = threading.Event()
        self.workers = []
        self.addCleanup(self.finish_workers)

    def finish_workers(self):
        self.release.set()
        for worker in self.workers:
            worker.join(3)
            self.assertFalse(worker.is_alive())

    def blocking(self):
        self.entered.set()
        if not self.release.wait(5):
            raise RuntimeError('test did not release worker')

    def start_manual(self):
        spec = dict(ss.JOB_REGISTRY['hello_world'], func=self.blocking)
        with mock.patch.dict(ss.JOB_REGISTRY, hello_world=spec):
            ss.run_job_now('hello_world')
        self.assertTrue(self.entered.wait(2))
        self.workers.extend(t for t in threading.enumerate() if t.name == 'manual-hello_world')

    def test_manual_duplicate_is_rejected_and_executing_is_separate_from_enabled(self):
        ss.pause_job('hello_world')
        self.start_manual()
        with self.assertRaises(ss.JobAlreadyRunningError):
            ss.run_job_now('hello_world')
        job = next(j for j in ss.get_jobs() if j['job_id'] == 'hello_world')
        self.assertTrue(job['executing'])
        self.assertFalse(job['enabled'])
        self.assertFalse(job['running'])
        self.assertEqual(job['execution_trigger'], 'manual')
        self.assertTrue(job['execution_started_at'])
        self.finish_workers()
        self.assertFalse(next(j for j in ss.get_jobs() if j['job_id'] == 'hello_world')['executing'])

    def test_scheduled_invocation_cannot_overlap_manual_execution(self):
        self.start_manual()
        task = mock.Mock()
        ss._wrapped('hello_world', task, 'cron')()
        task.assert_not_called()
        self.assertTrue(ss._active_executions.get('hello_world'))
        logs, _ = ss.get_logs('hello_world')
        self.assertEqual(logs[0]['status'], 'skipped')

    def test_scheduled_execution_blocks_manual_and_releases_on_completion(self):
        worker = threading.Thread(target=ss._wrapped('hello_world', self.blocking, 'cron'))
        self.workers.append(worker)
        worker.start()
        self.assertTrue(self.entered.wait(2))
        with self.assertRaises(ss.JobAlreadyRunningError):
            ss.run_job_now('hello_world')
        self.finish_workers()
        task = mock.Mock()
        ss._wrapped('hello_world', task, 'cron')()
        task.assert_called_once()

    def test_failed_function_releases_guard_and_records_reason(self):
        ss._wrapped('hello_world', mock.Mock(side_effect=RuntimeError('test failure')), 'manual')()
        self.assertNotIn('hello_world', ss._active_executions)
        logs, _ = ss.get_logs('hello_world')
        self.assertEqual(logs[0]['status'], 'error')
        self.assertEqual(logs[0]['error'], 'test failure')
        task = mock.Mock()
        ss._wrapped('hello_world', task, 'cron')()
        task.assert_called_once()

    def test_thread_start_failure_does_not_leave_task_busy(self):
        with mock.patch.object(ss.threading.Thread, 'start', side_effect=RuntimeError('cannot start')):
            with self.assertRaises(RuntimeError):
                ss.run_job_now('hello_world')
        self.assertNotIn('hello_world', ss._active_executions)

    def test_api_returns_conflict_for_a_running_task(self):
        from flask import Flask
        from routes.job_routes import job_bp
        app = Flask(__name__)
        app.register_blueprint(job_bp, url_prefix='/api')
        self.start_manual()
        response = app.test_client().post('/api/jobs/hello_world/run')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 409)

    def test_stop_keeps_guard_until_worker_exits_and_does_not_change_schedule(self):
        ss.pause_job('hello_world')
        self.start_manual()
        self.assertTrue(ss.stop_job('hello_world')['stopping'])
        self.assertTrue(ss.stop_job('hello_world')['stopping'])
        job = next(j for j in ss.get_jobs() if j['job_id'] == 'hello_world')
        self.assertTrue(job['executing'])
        self.assertTrue(job['stop_requested'])
        self.assertFalse(job['enabled'])
        with self.assertRaises(ss.JobAlreadyRunningError):
            ss.run_job_now('hello_world')
        self.finish_workers()
        logs, _ = ss.get_logs('hello_world')
        self.assertEqual('cancelled', logs[0]['status'])
        self.assertFalse(ss.stop_job('hello_world')['stopping'])
        task = mock.Mock()
        ss._wrapped('hello_world', task, 'cron')()
        task.assert_called_once()
        self.assertEqual('success', ss.get_logs('hello_world')[0][0]['status'])

    def test_stop_before_worker_starts_prevents_work(self):
        ss._claim_execution('hello_world', 'manual')
        ss.stop_job('hello_world')
        task = mock.Mock()
        ss._wrapped('hello_world', task, 'manual', reserved=True)()
        task.assert_not_called()
        self.assertEqual('cancelled', ss.get_logs('hello_world')[0][0]['status'])

    def test_stop_api_and_unknown_id(self):
        from flask import Flask
        from routes.job_routes import job_bp
        app = Flask(__name__)
        app.register_blueprint(job_bp, url_prefix='/api')
        ss.resume_job('hello_world')
        self.start_manual()
        self.assertTrue(app.test_client().post('/api/jobs/hello_world/stop').get_json()['data']['stopping'])
        self.assertEqual(400, app.test_client().post('/api/jobs/missing/stop').status_code)
        self.assertTrue(ss._get_config('hello_world')['enabled'])

    def test_invalid_execution_options_are_rejected_before_start(self):
        for options in ([], {'unknown': True}, {'force': 'yes'}):
            with self.assertRaises(ValueError):
                ss.run_job_now('category_tree_sync', options)
        self.assertNotIn('category_tree_sync', ss._active_executions)

    def test_fresh_category_check_explains_that_no_upstream_request_was_needed(self):
        from services import category_sync_service as css
        with mock.patch.object(css, 'should_sync', return_value=(False, '本地类目数据仍在 30 天有效期内')), \
                mock.patch.object(css, 'sync_category_tree') as sync:
            ss._wrapped('category_tree_sync', ss._category_tree_sync, 'manual')()
            sync.assert_not_called()
        result = ss.get_logs('category_tree_sync')[0][0]
        self.assertEqual('skipped', result['status'])
        self.assertIn('无需更新，未请求 Ozon', result['error'])

    def test_log_migration_preserves_existing_history(self):
        conn = database.get_connection()
        conn.executescript("""DROP TABLE job_execution_logs;
            CREATE TABLE job_execution_logs (
              id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL,
              trigger_type TEXT NOT NULL DEFAULT 'cron',
              status TEXT NOT NULL CHECK(status IN ('success','error','missed','skipped')),
              started_at TEXT, finished_at TEXT, duration_ms INTEGER, error TEXT,
              created_at TEXT NOT NULL DEFAULT (datetime('now')));
            INSERT INTO job_execution_logs(job_id,status) VALUES('hello_world','success');""")
        database._migrate_job_logs_status(conn)
        conn.commit()
        database._migrate_job_logs_status(conn)
        conn.close()
        self.assertEqual('success', ss.get_logs('hello_world')[0][0]['status'])
        ss._log_run('hello_world', 'manual', 'cancelled')
        self.assertEqual(2, ss.get_logs('hello_world')[1])

    def test_stop_tree_during_request_preserves_existing_tree(self):
        from services import category_sync_service as css, ozon_api
        conn = database.get_connection()
        conn.execute("INSERT INTO ozon_categories(level,category_name) VALUES(1,'原有类目')")
        conn.commit()
        conn.close()
        def upstream(*args, **kwargs):
            self.blocking()
            return mock.Mock(status_code=200, json=mock.Mock(return_value={'result': []}))
        with mock.patch.object(css, 'should_sync', return_value=(True, 'test')), \
                mock.patch.object(ozon_api, '_get_store_credentials', return_value=('id', 'key')), \
                mock.patch.object(ozon_api, '_get_rate_limiter', return_value=mock.Mock()), \
                mock.patch.object(ozon_api.requests, 'post') as post:
            post.side_effect = upstream
            ss.run_job_now('category_tree_sync')
            self.assertTrue(self.entered.wait(2))
            self.workers.extend(t for t in threading.enumerate() if t.name == 'manual-category_tree_sync')
            ss.stop_job('category_tree_sync')
            self.finish_workers()
            self.assertEqual(1, post.call_count)
        self.assertEqual('原有类目', database.query('SELECT category_name FROM ozon_categories', one=True)['category_name'])
        self.assertEqual('cancelled', ss.get_logs('category_tree_sync')[0][0]['status'])

    def test_stop_attribute_children_prevents_queued_network_requests(self):
        from services import category_sync_service as css, ozon_api
        from models.category import AttrSyncProgress
        def upstream(*args, **kwargs):
            self.blocking()
            return mock.Mock(status_code=200, json=mock.Mock(return_value={'result': []}))
        with mock.patch.object(css, 'query_l3_categories', return_value=[
                {'description_category_id': 100, 'type_id': i} for i in range(1, 13)]), \
                mock.patch.object(css, 'get_used_type_ids', return_value={1: 100}), \
                mock.patch.object(ozon_api, '_cache_get_with_language_alias', return_value=None), \
                mock.patch.object(ozon_api, '_get_store_credentials', return_value=('id', 'key')), \
                mock.patch.object(ozon_api, '_get_rate_limiter', return_value=mock.Mock()), \
                mock.patch.object(ozon_api.requests, 'Session') as session_factory:
            post = session_factory.return_value.post
            post.side_effect = upstream
            ss.run_job_now('category_attrs_sync', {'onlyUsed': False, 'refresh': True})
            self.assertTrue(self.entered.wait(2))
            self.workers.extend(t for t in threading.enumerate() if t.name in ('manual-category_attrs_sync', 'ozon-attr-sync'))
            ss.stop_job('category_attrs_sync')
            self.assertTrue(css.is_attr_syncing())
            self.assertIn('category_attrs_sync', ss._active_executions)
            self.finish_workers()
            self.assertLessEqual(post.call_count, css.ATTR_SYNC_MAX_WORKERS)
        self.assertFalse(css.is_attr_syncing())
        self.assertEqual('interrupted', AttrSyncProgress.get()['status'])
        self.assertEqual('cancelled', ss.get_logs('category_attrs_sync')[0][0]['status'])

    def test_defaults_disable_demo_job_and_order_business_jobs_first(self):
        jobs = ss.get_jobs()
        ids = [j['job_id'] for j in jobs]
        self.assertEqual(ids[-1], 'hello_world')
        demo = next(j for j in jobs if j['job_id'] == 'hello_world')
        self.assertFalse(demo['enabled'])
        self.assertEqual(demo['default_cron'], '0 * * * *')
        self.assertEqual(demo['category'], 'demo')
        tree = next(j for j in jobs if j['job_id'] == 'category_tree_sync')
        self.assertEqual(tree['default_cron'], '0 3 * * 0')
        self.assertEqual(tree['category'], 'business')

    def test_success_execution_records_readable_summary(self):
        ss._wrapped('hello_world', ss._hello_world, 'manual')()
        log = ss.get_logs('hello_world')[0][0]
        self.assertEqual(log['status'], 'success')
        self.assertIn('调试心跳正常', log['error'])

        ss._wrapped('category_tree_sync', lambda: {'status': 'success', 'count': 7931}, 'manual')()
        tree_log = ss.get_logs('category_tree_sync')[0][0]
        self.assertEqual(tree_log['status'], 'success')
        self.assertIn('7,931', tree_log['error'])

        ss._wrapped('category_attrs_sync', lambda: {'status': 'success', 'synced_count': 4, 'only_used': True}, 'manual')()
        attr_log = ss.get_logs('category_attrs_sync')[0][0]
        self.assertEqual(attr_log['status'], 'success')
        self.assertIn('4 个在用类目属性', attr_log['error'])

    def test_log_pruning_caps_count_and_removes_expired_entries(self):
        conn = database.get_connection()
        conn.execute(
            "INSERT INTO job_execution_logs (job_id, trigger_type, status, created_at) "
            "VALUES ('hello_world', 'cron', 'success', datetime('now', '-45 days'))"
        )
        conn.executemany(
            "INSERT INTO job_execution_logs (job_id, trigger_type, status) VALUES ('hello_world', 'cron', 'success')",
            [() for _ in range(12)],
        )
        conn.commit()
        conn.close()
        with mock.patch.object(ss, 'JOB_LOG_MAX_PER_JOB', 5):
            ss._log_run('hello_world', 'manual', 'success', error='最新记录')
        logs, total = ss.get_logs('hello_world', page=1, page_size=20)
        self.assertEqual(total, 5)
        self.assertEqual(logs[0]['error'], '最新记录')

    def test_clear_logs_api_deletes_history(self):
        from flask import Flask
        from routes.job_routes import job_bp
        app = Flask(__name__)
        app.register_blueprint(job_bp, url_prefix='/api')
        client = app.test_client()
        ss._log_run('hello_world', 'manual', 'success', error='条目 1')
        ss._log_run('hello_world', 'manual', 'success', error='条目 2')
        self.assertEqual(ss.get_logs('hello_world')[1], 2)
        res = client.delete('/api/jobs/hello_world/logs').get_json()
        self.assertEqual(res['code'], 200)
        self.assertEqual(res['data']['deleted'], 2)
        self.assertEqual(ss.get_logs('hello_world')[1], 0)
        pause_res = client.post('/api/jobs/hello_world/pause').get_json()
        self.assertEqual(pause_res['code'], 200)


if __name__ == '__main__':
    unittest.main()
