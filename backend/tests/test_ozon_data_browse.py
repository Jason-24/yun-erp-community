"""类目数据浏览接口（/api/ozon-data/*）回归测试

前端「店铺管理 → 类目数据」页依赖这四个只读接口；
曾经因为后端缺少路由，页面直接显示「资源不存在: /api/ozon-data/categories」。
这里用临时 SQLite 库替身验证查询、筛选、分页与统计口径。
"""
import os
import sqlite3
import sys
import unittest
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from flask import Flask

import routes.ozon_data_routes as ozon_data_routes


SCHEMA = """
CREATE TABLE ozon_categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    description_category_id INTEGER,
    type_id INTEGER,
    parent_id INTEGER,
    level INTEGER NOT NULL,
    category_name TEXT NOT NULL DEFAULT '',
    category_name_zh TEXT NOT NULL DEFAULT '',
    category_name_ru TEXT NOT NULL DEFAULT '',
    disabled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE ozon_category_attributes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    description_category_id INTEGER NOT NULL,
    type_id INTEGER NOT NULL,
    attribute_id INTEGER NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    name_zh TEXT NOT NULL DEFAULT '',
    name_ru TEXT NOT NULL DEFAULT '',
    attr_type TEXT NOT NULL DEFAULT 'String',
    is_required INTEGER NOT NULL DEFAULT 0,
    group_name TEXT NOT NULL DEFAULT '',
    dictionary_id INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE ozon_attribute_dictionary_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dictionary_id INTEGER NOT NULL,
    attribute_id INTEGER NOT NULL,
    description_category_id INTEGER NOT NULL DEFAULT 0,
    type_id INTEGER NOT NULL DEFAULT 0,
    value_id INTEGER,
    value TEXT NOT NULL DEFAULT '',
    value_zh TEXT NOT NULL DEFAULT '',
    value_ru TEXT NOT NULL DEFAULT '',
    picture_url TEXT NOT NULL DEFAULT ''
);
CREATE TABLE ozon_category_sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sync_type TEXT NOT NULL DEFAULT 'category_tree',
    status TEXT NOT NULL DEFAULT 'running',
    total_count INTEGER NOT NULL DEFAULT 0,
    duration_seconds REAL NOT NULL DEFAULT 0,
    error_message TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at TEXT
);
"""

CATEGORIES = [
    (15621031, None, None, 1, '服装（Одежда）', '服装', 'Одежда', 0),
    (17028665, None, 15621031, 2, '模型（Модели）', '模型', 'Модели', 0),
    (None, 92937, 2, 3, '拼装模型（Сборная модель）', '拼装模型', 'Сборная модель', 0),
    (None, 95057, 2, 3, '花园秋千（Садовые качели）', '花园秋千', 'Садовые качели', 1),
]

ATTRIBUTES = [
    (17028665, 92937, 85, '品牌（Бренд）', '品牌', 'Бренд', 'String', 1, '基本信息', 28732849),
    (17028665, 92937, 10096, '商品颜色（Цвет товара）', '商品颜色', 'Цвет товара', 'String', 0, '外观', 1494),
    (17028665, 92937, 9048, '型号名称（Название модели）', '型号名称', 'Название модели', 'String', 0, '', 0),
    (18000000, 95057, 85, '品牌（Бренд）', '品牌', 'Бренд', 'String', 1, '基本信息', 28732849),
]

DICT_VALUES = [
    (1494, 10096, 17028665, 92937, 61571, '白色（белый）', '白色', 'белый', ''),
    (1494, 10096, 17028665, 92937, 61572, '透明（прозрачный）', '透明', 'прозрачный', ''),
    (1494, 10096, 17028665, 92937, 258411654, '卡其（хаки）', '卡其', 'хаки', 'https://img.example/haki.jpg'),
]

SYNC_LOGS = [
    ('category_tree', 'failed', 0, 0.0, '2026-10-20 18:00:00', '2026-10-20 18:00:01'),
    ('category_tree', 'success', 4, 4.99, '2026-10-20 18:44:44', '2026-10-20 18:44:49'),
    ('attributes', 'success', 4, 1.5, '2026-10-20 18:20:20', '2026-10-20 18:20:22'),
]


class OzonDataBrowseTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        handle, self.db_path = tempfile.mkstemp(suffix='.db')
        os.close(handle)
        conn = sqlite3.connect(self.db_path)
        conn.executescript(SCHEMA)
        conn.executemany(
            'INSERT INTO ozon_categories (description_category_id, type_id, parent_id, level,'
            ' category_name, category_name_zh, category_name_ru, disabled)'
            ' VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            CATEGORIES,
        )
        conn.executemany(
            'INSERT INTO ozon_category_attributes (description_category_id, type_id, attribute_id,'
            ' name, name_zh, name_ru, attr_type, is_required, group_name, dictionary_id)'
            ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            ATTRIBUTES,
        )
        conn.executemany(
            'INSERT INTO ozon_attribute_dictionary_values (dictionary_id, attribute_id,'
            ' description_category_id, type_id, value_id, value, value_zh, value_ru, picture_url)'
            ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            DICT_VALUES,
        )
        conn.executemany(
            'INSERT INTO ozon_category_sync_log (sync_type, status, total_count, duration_seconds,'
            ' created_at, finished_at) VALUES (?, ?, ?, ?, ?, ?)',
            SYNC_LOGS,
        )
        conn.commit()
        conn.close()

        self.app = Flask(__name__)
        self.app.register_blueprint(ozon_data_routes.ozon_data_bp, url_prefix='/api')
        self.client = self.app.test_client()

        def _connect():
            connection = sqlite3.connect(self.db_path)
            connection.row_factory = sqlite3.Row
            return connection

        # 路由模块里 get_connection 是按名字导入的，直接替换模块属性
        self._patcher = patch.object(ozon_data_routes, 'get_connection', _connect)
        self._patcher.start()

    def tearDown(self):
        self._patcher.stop()
        try:
            os.unlink(self.db_path)
        except OSError:
            pass

    def _data(self, path):
        resp = self.client.get(path)
        body = resp.get_json()
        self.assertEqual(200, resp.status_code, body)
        self.assertEqual(200, body['code'], body)
        return body['data']

    def test_categories_route_exists_and_pages(self):
        data = self._data('/api/ozon-data/categories?page=1&pageSize=2')

        self.assertEqual(4, data['total'])
        self.assertEqual(2, len(data['list']))
        self.assertEqual({'total': 4, 'l1': 1, 'l2': 1, 'l3': 2}, data['stats'])
        self.assertEqual(1, data['list'][0]['level'])

    def test_categories_stats_ignore_filters_but_total_does_not(self):
        data = self._data('/api/ozon-data/categories?level=3')

        self.assertEqual(2, data['total'])
        self.assertEqual(4, data['stats']['total'])

    def test_category_keyword_matches_id_and_escapes_wildcards(self):
        by_id = self._data('/api/ozon-data/categories?keyword=92937')
        self.assertEqual(1, by_id['total'])
        self.assertEqual('拼装模型', by_id['list'][0]['category_name_zh'])

        by_name = self._data('/api/ozon-data/categories?keyword=花园')
        self.assertEqual(1, by_name['total'])

        # 用户输入的 % 按字面匹配，不能变成 LIKE 通配符
        self.assertEqual(0, self._data('/api/ozon-data/categories?keyword=%25')['total'])
        self.assertEqual(0, self._data('/api/ozon-data/categories?keyword=_')['total'])

    def test_category_sync_bar_uses_last_successful_sync(self):
        data = self._data('/api/ozon-data/categories')

        self.assertEqual('2026-10-20 18:44:49', data['lastSyncAt'])
        self.assertEqual(4, data['lastSyncCount'])
        self.assertEqual(4.99, data['lastSyncDuration'])

    def test_attributes_route_joins_category_name(self):
        data = self._data('/api/ozon-data/attributes?page=1&pageSize=2')

        self.assertEqual(4, data['total'])
        self.assertEqual(2, len(data['list']))
        first = data['list'][0]
        self.assertEqual(92937, first['type_id'])
        self.assertEqual('拼装模型（Сборная модель）', first['category_name'])
        self.assertEqual('品牌', first['name_zh'])
        self.assertEqual(1, first['is_required'])

    def test_attributes_filters(self):
        self.assertEqual(2, self._data('/api/ozon-data/attributes?requiredOnly=1')['total'])
        self.assertEqual(3, self._data('/api/ozon-data/attributes?dictionaryOnly=1')['total'])
        self.assertEqual(3, self._data('/api/ozon-data/attributes?typeId=92937')['total'])
        self.assertEqual(
            4,
            self._data('/api/ozon-data/attributes')['stats']['total'],
            '统计条按全库统计，不受筛选项影响',
        )
        self.assertEqual(2, self._data('/api/ozon-data/attributes')['stats']['requiredCount'])
        self.assertEqual(2, self._data('/api/ozon-data/attributes')['stats']['syncedTypes'])

    def test_attribute_values_require_dictionary_id(self):
        resp = self.client.get('/api/ozon-data/attribute-values')
        body = resp.get_json()

        self.assertEqual(400, resp.status_code)
        self.assertEqual(400, body['code'])
        self.assertIn('dictionaryId', body['msg'])

    def test_attribute_values_are_scoped_by_dictionary_and_type(self):
        data = self._data('/api/ozon-data/attribute-values?dictionaryId=1494&typeId=92937')

        self.assertEqual(3, data['total'])
        self.assertEqual('白色', data['list'][0]['value_zh'])
        self.assertEqual('https://img.example/haki.jpg', data['list'][2]['picture_url'])

        self.assertEqual(
            0, self._data('/api/ozon-data/attribute-values?dictionaryId=1494&typeId=95057')['total']
        )

    def test_type_ids_are_grouped_with_attr_counts(self):
        rows = self._data('/api/ozon-data/type-ids')

        self.assertEqual(2, len(rows))
        by_type = {row['type_id']: row for row in rows}
        self.assertEqual(3, by_type[92937]['attr_count'])
        self.assertEqual('拼装模型', by_type[92937]['category_name'])
        self.assertEqual('花园秋千', by_type[95057]['category_name'])


if __name__ == '__main__':
    unittest.main()
