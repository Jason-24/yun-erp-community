import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from models.online_product import from_ozon_info
from services.ozon_api import list_products


class OnlineStatusTests(unittest.TestCase):
    def test_v3_statuses_classify_all_tabs_without_defaulting_to_onsale(self):
        cases = [
            ({'statuses': {'status': 'price_sent', 'status_name': 'Продается', 'moderate_status': 'approved', 'validation_status': 'success'}}, 'onsale'),
            ({'statuses': {'status': 'processed', 'status_name': 'Готов к продаже', 'moderate_status': 'approved', 'validation_status': 'success'}}, 'ready'),
            ({'statuses': {'moderate_status': 'pending', 'validation_status': 'success'}, 'is_fbs_visible': True}, 'reviewing'),
            ({'statuses': {'moderate_status': 'declined'}, 'is_fbo_visible': True}, 'rejected'),
            ({'statuses': {'validation_status': 'failed'}}, 'rejected'),
            ({'statuses': {'status_failed': 'moderation_failed'}}, 'rejected'),
            ({'statuses': {'status': 'new', 'status_failed': 'imported', 'moderate_status': 'approved',
                           'validation_status': 'success', 'is_created': True, 'status_name': 'Не продается'}}, 'update_failed'),
            ({'statuses': {'status_name': 'Снят с продажи'}}, 'offline'),
            ({'statuses': {'status_name': 'В архиве'}, 'is_fbs_visible': True}, 'archived'),
            ({'is_autoarchived': True}, 'archived'),
            ({'visibility_details': {'state': 'invisible'}}, 'offline'),
            ({'status': 'active'}, 'onsale'),
            ({}, 'unknown'),
        ]
        for fields, expected in cases:
            with self.subTest(fields=fields):
                data = from_ozon_info({'id': 1, 'name': '商品', **fields})
                self.assertEqual(expected, data['status'])
                self.assertTrue(data['ozon_status'])

    def test_v3_listing_filters_use_visibility_not_unsupported_status(self):
        with patch('services.ozon_api._call_ozon_api', return_value={}) as upstream:
            for requested, expected in [('archived', 'ARCHIVED'), ('reviewing', 'NOT_MODERATED'), ('active', 'IN_SALE')]:
                list_products(status_filter=requested)
                self.assertEqual({'visibility': expected}, upstream.call_args.args[1]['filter'])


if __name__ == '__main__':
    unittest.main()
