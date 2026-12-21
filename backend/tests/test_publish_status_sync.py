# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""发布状态同步回归测试

用户反馈：「采集箱状态是发布中，但上架记录里状态不是同步的」。
两边本来读的不是同一个字段：
- 采集箱徽章 = product.publishStatus
- 上架记录 = publish task.status

所以这里保证三件事：
1. 排队中（task pending）在记录里也显示“发布中”，不会一边“发布中”一边“待发布”；
2. 上架记录页能真正向 Ozon 复核状态（单条 / 批量），并清掉已消失的旧错误；
3. 卡在队列里没有 Ozon taskId 的任务会被恢复或标记失败，不会永远“发布中”。
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import services.publish_service as publish_service
from services.publish_service import PublishService, _sync_publish_record
from models.product import Product, PublishRecord, PublishTask
from flask import Flask
from routes.publish_record_routes import publish_record_bp
import db


def _iso(minutes_ago):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()


class SyncRecordStatusTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.path.dirname(__file__))
        self.addCleanup(temporary.cleanup)
        mocker = patch.object(db, 'DB_PATH', os.path.join(temporary.name, 'test.db'))
        mocker.start(); self.addCleanup(mocker.stop)
        db.init_db()

    def _sync(self, task_status):
        with patch('services.publish_service._get_store_currency', return_value='CNY'):
            created = _sync_publish_record(
                {'id': 'id_1', 'title': '苏57模型', 'price': 200},
                {'status': task_status, 'storeId': '9000001'},
            )
        return created

    def test_queued_task_shows_as_processing_in_records(self):
        # 采集箱此刻显示“发布中”，上架记录不能还是“待发布”
        self.assertEqual('processing', self._sync('pending')['status'])

    def test_other_statuses_are_kept(self):
        for status in ('processing', 'published', 'published_with_errors', 'failed', 'skipped'):
            self.assertEqual(status, self._sync(status)['status'], status)


class BatchRefreshRouteTests(unittest.TestCase):
    def setUp(self):
        # Route tests must not start background publishers or migrate the real data directory.
        self.app = Flask(__name__)
        self.app.register_blueprint(publish_record_bp, url_prefix='/api')
        self.client = self.app.test_client()

    def test_batch_refresh_pulls_ozon_status_for_in_flight_records(self):
        records = [
            {'id': 'r1', 'status': 'processing', 'ozonTaskId': '111', 'productId': 'p1'},
            {'id': 'r2', 'status': 'published', 'ozonTaskId': '222', 'productId': 'p2'},
            {'id': 'r3', 'status': 'pending', 'ozonTaskId': None, 'productId': 'p3'},
        ]
        statuses = {
            '111': {'status': 'published', 'ozonProductId': '9001', 'message': '发布成功'},
        }
        updates = []

        def fake_check(task):
            return statuses.get(str(task.get('ozonTaskId')), {'status': 'processing', 'message': '审核中'})

        def fake_update(record_id, data):
            updates.append((record_id, data))
            return {**next(r for r in records if r['id'] == record_id), **data}

        with patch.object(publish_service.PublishTask, 'find_all', return_value=[]), \
                patch.object(Product, 'find_by_id', return_value=None), \
                patch.object(PublishRecord, 'find_all', return_value=records), \
                patch.object(PublishRecord, 'find_by_id', side_effect=lambda rid: next((r for r in records if r['id'] == rid), None)), \
                patch.object(PublishRecord, 'update', side_effect=fake_update), \
                patch.object(PublishService, 'check_status', side_effect=fake_check):
            response = self.client.post('/api/publish-records/batch/refresh', json={})

        body = response.get_json()
        self.assertEqual(200, body['code'], body)
        # 只刷新在飞（pending / processing）且有 ozonTaskId 的记录：
        # r2 已发布、r3 没有 Ozon 任务 ID 都要跳过
        self.assertEqual(1, body['data']['total'], body['data'])
        self.assertEqual(1, body['data']['refreshed'], body['data'])
        by_id = dict(updates)
        self.assertEqual('published', by_id['r1']['status'])
        self.assertEqual('9001', by_id['r1']['ozonProductId'])

    def test_explicit_ids_are_used_when_provided(self):
        records = [
            {'id': 'r1', 'status': 'processing', 'ozonTaskId': '111', 'productId': 'p1'},
            {'id': 'r2', 'status': 'processing', 'ozonTaskId': '222', 'productId': 'p2'},
        ]
        touched = []

        with patch.object(publish_service.PublishTask, 'find_all', return_value=[]), \
                patch.object(Product, 'find_by_id', return_value=None), \
                patch.object(PublishRecord, 'find_all', return_value=records), \
                patch.object(PublishRecord, 'find_by_id', side_effect=lambda rid: next((r for r in records if r['id'] == rid), None)), \
                patch.object(PublishRecord, 'update', side_effect=lambda rid, data: touched.append(rid) or {}), \
                patch.object(PublishService, 'check_status', return_value={'status': 'processing'}):
            body = self.client.post('/api/publish-records/batch/refresh', json={'ids': ['r2']}).get_json()

        self.assertEqual(1, body['data']['total'], body['data'])
        self.assertEqual(['r2'], touched)

    def test_refresh_clears_stale_error_after_success(self):
        record = {'id': 'r1', 'status': 'published_with_errors', 'ozonTaskId': '111',
                  'productId': 'p1', 'error': '旧的拒审原因', 'errors': ['旧的拒审原因']}
        updates = {}

        with patch.object(publish_service.PublishTask, 'find_all', return_value=[]), \
                patch.object(Product, 'find_by_id', return_value=None), \
                patch.object(PublishRecord, 'find_by_id', return_value=record), \
                patch.object(PublishRecord, 'update', side_effect=lambda rid, data: updates.update(data) or {}), \
                patch.object(PublishService, 'check_status', return_value={'status': 'published'}):
            self.client.post('/api/publish-records/r1/refresh')

        self.assertEqual('published', updates['status'])
        self.assertIsNone(updates['error'])
        self.assertEqual([], updates['errors'])


class StaleTaskRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.submitted = []
        submitted = self.submitted

        class FakeExecutor:
            def submit(self, fn, *args, **kwargs):
                submitted.append((fn, args))

        self.executor = FakeExecutor()
        self.module = publish_service

    def test_old_queued_task_is_requeued(self):
        task = {'id': 't1', 'status': 'pending', 'productId': 'p1', 'storeId': '9000001',
                'createdAt': _iso(120), 'updatedAt': _iso(120)}
        with patch.object(self.module, '_executor', self.executor), \
                patch.object(PublishTask, 'find_all', return_value=[task]), \
                patch.object(PublishTask, 'update') as fake_update:
            result = PublishService.recover_stale_tasks()

        self.assertEqual({'recovered': 1, 'failed': 0}, result)
        self.assertEqual(1, len(self.submitted))
        self.assertEqual(1, fake_update.call_args[0][1]['recoverCount'])

    def test_fresh_task_is_left_alone(self):
        task = {'id': 't1', 'status': 'pending', 'productId': 'p1', 'updatedAt': _iso(2)}
        with patch.object(self.module, '_executor', self.executor), \
                patch.object(PublishTask, 'find_all', return_value=[task]), \
                patch.object(PublishTask, 'update') as fake_update:
            result = PublishService.recover_stale_tasks()

        self.assertEqual({'recovered': 0, 'failed': 0}, result)
        fake_update.assert_not_called()

    def test_task_already_submitted_or_too_many_attempts(self):
        submitted = {'id': 't1', 'status': 'processing', 'ozonTaskId': '999', 'productId': 'p1',
                     'updatedAt': _iso(120)}
        exhausted = {'id': 't2', 'status': 'pending', 'productId': 'p2', 'recoverCount': 2,
                     'updatedAt': _iso(120)}
        updates = []

        with patch.object(self.module, '_executor', self.executor), \
                patch.object(PublishTask, 'find_all', return_value=[submitted, exhausted]), \
                patch.object(PublishTask, 'find_by_id', return_value=None), \
                patch.object(PublishTask, 'update', side_effect=lambda tid, data: updates.append((tid, data))), \
                patch.object(Product, 'find_by_id', return_value=None), \
                patch.object(Product, 'update'):
            result = PublishService.recover_stale_tasks()

        self.assertEqual({'recovered': 0, 'failed': 1}, result)
        self.assertEqual('failed', updates[0][1]['status'])
        self.assertIn('重新发布', updates[0][1]['error'])


if __name__ == '__main__':
    unittest.main()
