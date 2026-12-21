"""Background moderation checks use isolated SQLite tasks and mocked Ozon calls."""
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db
from models.product import Product, PublishTask
from services import publish_service as service
from services.ozon_api import OzonAPIError


class PublishVerificationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.path.dirname(__file__))
        self.addCleanup(temporary.cleanup)
        database = patch.object(db, 'DB_PATH', os.path.join(temporary.name, 'test.db'))
        database.start()
        self.addCleanup(database.stop)
        db.init_db()
        self.now = float(int(time.time()))
        clock = patch.object(service.time, 'time', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        service._recent_verify_at.clear()
        self.addCleanup(service._recent_verify_at.clear)

    def stamp(self, seconds=None):
        return datetime.fromtimestamp(self.now if seconds is None else seconds, timezone.utc).isoformat()

    def task(self, hours=1, **fields):
        task = PublishTask.create({'productId': '', 'status': 'published', 'ozonTaskId': 'remote-test'})
        return PublishTask.update(task['id'], {'createdAt': self.stamp(self.now - hours * 3600), **fields})

    def success(self, task):
        fields = {'lastCheckedAt': self.stamp(), 'lastCheckSucceeded': True, 'queryLastError': None}
        PublishTask.update(task['id'], fields)
        return {'status': task['status'], 'querySuccess': True, **fields}

    def failure(self, task):
        fields = {'lastCheckedAt': self.stamp(), 'lastCheckSucceeded': False, 'queryLastError': '连接超时'}
        PublishTask.update(task['id'], fields)
        return {'status': task['status'], 'querySuccess': False, **fields}

    def test_sql_candidates_exclude_old_and_nonpublished_records(self):
        recent = self.task(hours=1)
        warning = self.task(hours=47, status='published_with_errors')
        self.task(hours=49)
        self.task(hours=1, status='processing')
        # Old corrupt payloads must not be decoded just to scan recent tasks.
        db.execute('UPDATE publish_tasks SET data=? WHERE created_at<?',
                   ('not-json', self.stamp(self.now - 48 * 3600)))
        candidates = PublishTask.find_recent_published(self.stamp(self.now - 48 * 3600))
        self.assertEqual({recent['id'], warning['id']}, {task['id'] for task in candidates})

    def test_adaptive_intervals_keep_new_tasks_frequent(self):
        for hours, interval in [(1, 600), (2, 1800), (23, 1800), (24, 3600), (47, 3600)]:
            with self.subTest(hours=hours):
                self.assertEqual(interval, service._recent_verify_interval(self.task(hours), self.now))
        task = self.task(backgroundVerifyFailures='bad legacy value')
        self.assertEqual(600, service._recent_verify_interval(task, self.now))

    def test_persisted_check_time_survives_restart_and_manual_refresh(self):
        task = self.task(lastCheckedAt=self.stamp(self.now - 60))
        with patch.object(service.PublishService, 'check_status', side_effect=self.success) as query:
            self.assertEqual(0, service.PublishService.refresh_recent_published()['checked'])
            self.now += 540
            self.assertEqual(1, service.PublishService.refresh_recent_published()['succeeded'])
            service._recent_verify_at.clear()  # Simulate losing process memory.
            self.now += 60
            self.assertEqual(0, service.PublishService.refresh_recent_published()['checked'])
            # An explicit manual query has its own later persisted timestamp.
            PublishTask.update(task['id'], {'lastCheckedAt': self.stamp()})
            self.now += 599
            self.assertEqual(0, service.PublishService.refresh_recent_published()['checked'])
            self.now += 1
            self.assertEqual(1, service.PublishService.refresh_recent_published()['checked'])
            self.assertEqual(2, query.call_count)

    def test_unchanged_successes_are_silent_but_not_skipped(self):
        self.task()
        with patch.object(service.PublishService, 'check_status', side_effect=self.success) as query, \
                patch('builtins.print') as log:
            for _ in range(3):
                stats = service.PublishService.refresh_recent_published()
                self.assertEqual({'checked': 1, 'succeeded': 1, 'changed': 0, 'failed': 0, 'recovered': 0}, stats)
                self.now += 600
        self.assertEqual(3, query.call_count)
        log.assert_not_called()

    def test_changed_results_are_reported_once(self):
        self.task()

        def changed(task):
            fields = {'status': 'published_with_errors', 'error': 'DESCRIPTION_DECLINE',
                      'errors': ['DESCRIPTION_DECLINE'], 'lastCheckedAt': self.stamp(), 'lastCheckSucceeded': True}
            PublishTask.update(task['id'], fields)
            return {'querySuccess': True, **fields}

        with patch.object(service.PublishService, 'check_status', side_effect=changed), patch('builtins.print') as log:
            self.assertEqual(1, service.PublishService.refresh_recent_published()['changed'])
            self.now += 600
            self.assertEqual(0, service.PublishService.refresh_recent_published()['changed'])
        log.assert_called_once()
        self.assertIn('状态变化 1 个', log.call_args.args[0])

    def test_network_failures_back_off_and_recovery_resets_failures(self):
        task = self.task()
        with patch.object(service.PublishService, 'check_status', side_effect=self.failure) as query, \
                patch('builtins.print') as log:
            for failures, delay in enumerate([300, 600, 1200, 2400, 3600, 3600], 1):
                stats = service.PublishService.refresh_recent_published()
                self.assertEqual((1, 0, 1), (stats['checked'], stats['succeeded'], stats['failed']))
                saved = PublishTask.find_by_id(task['id'])
                self.assertEqual('published', saved['status'])
                self.assertEqual(failures, saved['backgroundVerifyFailures'])
                self.assertEqual(delay, service._recent_verify_interval(saved, self.now))
                service._recent_verify_at.clear()
                self.now += delay - 1
                self.assertEqual(0, service.PublishService.refresh_recent_published()['checked'])
                self.now += 1
            self.assertEqual(6, query.call_count)
            self.assertEqual(6, log.call_count)
        with patch.object(service.PublishService, 'check_status', side_effect=self.success), patch('builtins.print') as log:
            self.assertEqual(1, service.PublishService.refresh_recent_published()['recovered'])
        self.assertEqual(0, PublishTask.find_by_id(task['id'])['backgroundVerifyFailures'])
        self.assertIn('查询恢复 1 个', log.call_args.args[0])

    def test_real_status_query_failure_is_not_counted_as_success(self):
        task = self.task()
        with patch.object(service, 'get_import_info', side_effect=OzonAPIError('连接超时', 504)), \
                patch('builtins.print') as log:
            stats = service.PublishService.refresh_recent_published()
        self.assertEqual((1, 0, 1), (stats['checked'], stats['succeeded'], stats['failed']))
        saved = PublishTask.find_by_id(task['id'])
        self.assertEqual('published', saved['status'])
        self.assertFalse(saved['lastCheckSucceeded'])
        self.assertIn('连接超时', saved['queryLastError'])
        self.assertEqual(1, saved['backgroundVerifyFailures'])
        self.assertIn('查询失败 1/1', log.call_args.args[0])

    def test_unchanged_product_is_not_rewritten_by_successful_status_query(self):
        product = Product.create({'status': 'published', 'publishStatus': 'published',
                                  'ozonProductId': '42', 'ozonProductIds': ['42'], 'publishError': None})
        task = self.task(productId=product['id'], stockPushed=True)
        result = {'result': {'items': [{'status': 'imported', 'product_id': 42, 'offer_id': 'sku-1', 'errors': []}]}}
        with patch.object(service, 'get_import_info', return_value=result), \
                patch.object(service, '_get_store_currency', return_value='CNY'), patch('builtins.print'):
            stats = service.PublishService.refresh_recent_published()
        self.assertEqual(1, stats['succeeded'])
        self.assertEqual(product, Product.find_by_id(product['id']))
        self.assertTrue(PublishTask.find_by_id(task['id'])['lastCheckSucceeded'])

    def test_unexpected_errors_persist_cooldown_and_do_not_break_other_tasks(self):
        self.task()
        self.task()
        with patch.object(service.PublishService, 'check_status', side_effect=RuntimeError('test failure')), \
                patch('builtins.print'):
            stats = service.PublishService.refresh_recent_published()
            self.assertEqual((2, 2), (stats['checked'], stats['failed']))
            service._recent_verify_at.clear()
            self.assertEqual(0, service.PublishService.refresh_recent_published()['checked'])

    def test_invalid_result_is_a_query_failure_with_persisted_cooldown(self):
        task = self.task()
        with patch.object(service.PublishService, 'check_status', return_value=None), patch('builtins.print'):
            result = service.PublishService.refresh_recent_published()
            self.assertEqual((0, 1), (result['succeeded'], result['failed']))
            saved = PublishTask.find_by_id(task['id'])
            self.assertFalse(saved['lastCheckSucceeded'])
            self.assertEqual('published', saved['status'])
            self.assertEqual('复核未返回有效的查询结果', saved['queryLastError'])
            service._recent_verify_at.clear()
            self.assertEqual(0, service.PublishService.refresh_recent_published()['checked'])

    def test_batch_is_bounded_and_remaining_tasks_are_not_starved(self):
        tasks = [self.task() for _ in range(service.RECENT_VERIFY_BATCH_SIZE + 2)]
        with patch.object(service.PublishService, 'check_status', side_effect=self.success) as query:
            self.assertEqual(service.RECENT_VERIFY_BATCH_SIZE, service.PublishService.refresh_recent_published()['checked'])
            self.now += 60
            self.assertEqual(2, service.PublishService.refresh_recent_published()['checked'])
            self.assertEqual({task['id'] for task in tasks}, {call.args[0]['id'] for call in query.call_args_list})
            self.assertEqual(len(tasks), query.call_count)

    def test_overlapping_background_scans_do_not_query_twice(self):
        self.task()
        entered, release = threading.Event(), threading.Event()

        def blocked(task):
            entered.set()
            if not release.wait(3):
                raise AssertionError('test query was not released')
            return self.success(task)

        with patch.object(service.PublishService, 'check_status', side_effect=blocked) as query:
            worker = threading.Thread(target=service.PublishService.refresh_recent_published)
            worker.start()
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(0, service.PublishService.refresh_recent_published()['checked'])
            finally:
                release.set()
                worker.join(3)
            self.assertFalse(worker.is_alive())
            query.assert_called_once()

    def test_expired_and_missing_task_reservations_are_pruned(self):
        old = self.task(hours=49)
        service._recent_verify_at.update({old['id']: self.now, 'deleted': self.now})
        with patch.object(service.PublishService, 'check_status') as query:
            self.assertEqual(0, service.PublishService.refresh_recent_published()['checked'])
        self.assertEqual({}, service._recent_verify_at)
        query.assert_not_called()


if __name__ == '__main__':
    unittest.main()
