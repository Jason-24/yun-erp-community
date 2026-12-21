"""定时任务删除 / 恢复相关测试

覆盖：
- 删除后任务从列表消失，且模拟重启（新建 app）后仍不出现
- 系统任务不允许删除（避免误删类目同步导致选品/发布缺数据）
- 恢复接口能把任务找回来
- 已删除任务不能再被暂停/改 cron/手动执行
- API 契约：DELETE /api/jobs/<id>、GET /api/jobs/deleted、POST /api/jobs/restore
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import db as database  # noqa: E402
from services import scheduler_service as ss  # noqa: E402


class JobDeleteTestBase(unittest.TestCase):
    """每个用例使用独立的临时 SQLite，避免污染真实 job_configs"""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(__file__)))
        self.db_path = os.path.join(self.tmpdir.name, 'test.db')
        schema = os.path.join(BACKEND_DIR, 'schema.sql')
        conn = sqlite3.connect(self.db_path)
        with open(schema, encoding='utf-8') as f:
            conn.executescript(f.read())
        conn.commit()
        conn.close()

        self._patch_db = mock.patch.object(database, 'DB_PATH', self.db_path)
        self._patch_db.start()
        self.addCleanup(self._patch_db.stop)
        # 注意：create_app() 会启动类目同步/发布轮询等后台线程并长期持住
        # 临时库文件（Windows 下会 PermissionError），所以这里只做尽力清理。
        self.addCleanup(self._cleanup_tmpdir)

        self._patch_scheduler = mock.patch.object(ss, '_scheduler', None)
        self._patch_scheduler.start()
        self.addCleanup(self._patch_scheduler.stop)

        ss._ensure_config_rows()
        self.addCleanup(ss.restore_jobs)

    def ids(self):
        return [j['job_id'] for j in ss.get_jobs()]

    def _cleanup_tmpdir(self):
        try:
            self.tmpdir.cleanup()
        except Exception:
            pass  # 文件被其他连接短暂占用，交给系统临时目录回收


class JobDeleteTests(JobDeleteTestBase):
    def test_delete_demo_job_hides_it_from_list(self):
        self.assertIn('hello_world', self.ids())
        info = ss.delete_job('hello_world')
        self.assertEqual(info['job_id'], 'hello_world')
        self.assertNotIn('hello_world', self.ids())

    def test_deleted_flag_survives_restart(self):
        ss.delete_job('hello_world')
        # 模拟重启：_ensure_config_rows 会为注册表补齐配置行，
        # 不能把刚才的删除标记覆盖掉
        ss._ensure_config_rows()
        self.assertNotIn('hello_world', self.ids())
        self.assertEqual([j['job_id'] for j in ss.get_deleted_jobs()], ['hello_world'])

    def test_system_job_cannot_be_deleted(self):
        with self.assertRaises(ValueError) as ctx:
            ss.delete_job('category_tree_sync')
        self.assertIn('系统任务', str(ctx.exception))
        self.assertIn('category_tree_sync', self.ids())

    def test_unknown_job_delete_raises(self):
        with self.assertRaises(ValueError):
            ss.delete_job('not_exists')

    def test_restore_brings_job_back(self):
        ss.delete_job('hello_world')
        restored = ss.restore_jobs()
        self.assertEqual(restored, ['hello_world'])
        self.assertIn('hello_world', self.ids())
        self.assertEqual(ss.get_deleted_jobs(), [])
        # 恢复后要重新启用，否则用户还得再点一次「恢复」才会调度
        cfg = ss._get_config('hello_world')
        self.assertEqual(cfg['enabled'], 1)
        self.assertEqual(cfg['deleted'], 0)

    def test_delete_also_disables_job(self):
        ss.delete_job('hello_world')
        cfg = ss._get_config('hello_world')
        self.assertEqual(cfg['deleted'], 1)
        self.assertEqual(cfg['enabled'], 0)

    def test_deleted_job_rejects_operations(self):
        ss.delete_job('hello_world')
        for call in (
            lambda: ss.pause_job('hello_world'),
            lambda: ss.resume_job('hello_world'),
            lambda: ss.run_job_now('hello_world'),
            lambda: ss.update_schedule('hello_world', '0 3 * * *'),
            lambda: ss.get_logs('hello_world'),
        ):
            with self.assertRaises(ValueError):
                call()

    def test_registry_marks_only_demo_job_deletable(self):
        deletable = {jid for jid, spec in ss.JOB_REGISTRY.items() if spec.get('deletable')}
        self.assertEqual(deletable, {'hello_world'})


class JobDeleteApiTests(JobDeleteTestBase):
    def setUp(self):
        super().setUp()
        # 只用最小 Flask 应用挂载 jobs 蓝图：
        # 避免 create_app() 的后台线程/真实数据库文件干扰用例。
        from flask import Flask

        from routes.job_routes import job_bp

        app = Flask(__name__)
        app.register_blueprint(job_bp, url_prefix='/api')
        self.client = app.test_client()

    def test_api_delete_and_restore_flow(self):
        before = self.client.get('/api/jobs').get_json()['data']
        demo = [j for j in before if j['job_id'] == 'hello_world'][0]
        self.assertTrue(demo['deletable'])
        self.assertFalse([j for j in before if j['job_id'] == 'category_tree_sync'][0]['deletable'])

        r = self.client.delete('/api/jobs/hello_world').get_json()
        self.assertEqual(r['code'], 200)
        self.assertNotIn('hello_world', [j['job_id'] for j in self.client.get('/api/jobs').get_json()['data']])

        r = self.client.get('/api/jobs/deleted').get_json()
        self.assertEqual([j['job_id'] for j in r['data']], ['hello_world'])

        r = self.client.post('/api/jobs/restore', json={'jobIds': ['hello_world']}).get_json()
        self.assertEqual(r['code'], 200)
        self.assertIn('hello_world', [j['job_id'] for j in self.client.get('/api/jobs').get_json()['data']])

    def test_api_delete_system_job_returns_error(self):
        r = self.client.delete('/api/jobs/category_tree_sync').get_json()
        self.assertNotEqual(r['code'], 200)
        self.assertIn('系统任务', r['msg'])

    def test_api_restore_when_nothing_deleted(self):
        r = self.client.post('/api/jobs/restore', json={}).get_json()
        self.assertEqual(r['code'], 200)
        self.assertEqual(r['data'], [])


if __name__ == '__main__':
    unittest.main()
