"""Batch connection reuse and resume planning; no live network or business database."""
import sys
from pathlib import Path
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from services import ozon_api as api, category_sync_service as sync
from services.task_cancellation import TaskCancelled


class AttributeSyncSpeedTests(unittest.TestCase):
    def test_sessions_are_reused_per_worker_and_each_request_still_acquires_a_token(self):
        sessions=[];barrier=threading.Barrier(2);guard=threading.Lock();first=set()
        def session_factory():
            session=Mock();session.post.return_value=Mock(status_code=200,json=Mock(return_value={'result':[]}))
            sessions.append(session);return session
        def work(index):
            identity=threading.get_ident()
            with guard:
                initial=identity not in first;first.add(identity)
            if initial:barrier.wait(timeout=3)
            for language in ('ZH_HANS','DEFAULT'):
                api._call_ozon_api('/v1/description-category/attribute',{'type_id':index,'language':language},'test-client','test-key')
        limiter=Mock()
        with patch.object(api.requests,'Session',side_effect=session_factory),patch.object(api,'_get_rate_limiter',return_value=limiter),patch.object(api.requests,'post') as unpooled:
            with api.reuse_api_connections(work) as pooled:
                with ThreadPoolExecutor(max_workers=2) as executor:list(executor.map(pooled,range(8)))
            self.assertEqual(2,len(sessions))
            self.assertEqual(16,sum(session.post.call_count for session in sessions))
            self.assertEqual(16,limiter.acquire.call_count)
            unpooled.assert_not_called()
            for session in sessions:session.close.assert_called_once()

    def test_rate_limit_error_is_not_retried_or_bypassed_and_session_is_closed(self):
        session=Mock();session.post.return_value=Mock(status_code=429,headers={'Retry-After':'5'},json=Mock(return_value={'message':'rate limit'}))
        with patch.object(api.requests,'Session',return_value=session),patch.object(api,'_get_rate_limiter',return_value=Mock()) as limiter:
            with self.assertRaises(api.OzonAPIError) as error:
                with api.reuse_api_connections(lambda:api._call_ozon_api('/v1/description-category/attribute',{},'client','key')) as call:call()
            self.assertEqual(429,error.exception.status_code)
            self.assertEqual('5',error.exception.retry_after)
            session.post.assert_called_once();session.close.assert_called_once()
            limiter.return_value.acquire.assert_called_once()

    def test_cancellation_closes_session_and_restores_default_transport(self):
        session=Mock()
        def cancelled():raise TaskCancelled('stop')
        with patch.object(api.requests,'Session',return_value=session):
            with self.assertRaises(TaskCancelled):
                with api.reuse_api_connections(cancelled) as call:call()
        session.close.assert_called_once()
        self.assertIsNone(getattr(api._api_observer,'http_session',None))

    def test_resume_plan_compares_full_category_context_and_deduplicates(self):
        rows=[{'description_category_id':1,'type_id':9},{'description_category_id':2,'type_id':9},{'description_category_id':2,'type_id':9},{'description_category_id':3,'type_id':10}]
        with patch.object(sync,'query_l3_categories',return_value=rows),patch.object(sync,'get_synced_category_keys',return_value={(1,9),(99,9)}),patch.dict('os.environ',OZON_API_RPS='1'):
            result=sync._attribute_workload()
        self.assertEqual(3,result['total_category_count']);self.assertEqual(1,result['cached_category_count'])
        self.assertEqual(2,result['missing_category_count']);self.assertEqual(4,result['missing_requests_estimate'])
        self.assertEqual(2,result['avoided_requests_estimate']);self.assertEqual(4,result['missing_min_seconds'])


if __name__=='__main__':unittest.main()
