"""
插入 Ozon 类目示例数据（mock）

数据来源：Ozon 官方 Seller API 文档公开示例
  /v1/description-category/tree 的返回结构：
    服装(description_category_id=17028922)
      └─ 配饰(description_category_id=17028932)
           └─ 帽子(type_id=92851)  ← 叶子
  /v1/description-category/attribute 的常见属性（品牌 85、颜色 10096 等）

用途：仅用于预览「类目数据」页面的展示效果。
清理：python insert_sample_ozon_data.py --clean
"""
import os
import sqlite3
import sys

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'yunerp.db')

# ===== 类目树（L1 → L2 → L3）=====
CATEGORIES = [
    {
        'description_category_id': 17028922,
        'type_id': None,
        'level': 1,
        'zh': '服装',
        'ru': 'Одежда',
    },
    {
        'description_category_id': 17028932,
        'type_id': None,
        'level': 2,
        'zh': '配饰',
        'ru': 'Аксессуары',
    },
    {
        'description_category_id': None,
        'type_id': 92851,
        'level': 3,
        'zh': '帽子',
        'ru': 'Головные уборы',
    },
]

# ===== 叶子类目（帽子）的属性 =====
# 字段体现 Ozon 真实语义：is_aspect（SKU 维度）、dictionary_id（需查字典值）
ATTRIBUTES = [
    # attribute_id, 中文名, 俄语名, 类型, 必填, SKU维度, 字典ID, 最大可选值数, 分组
    (8229,  '商品类型', 'Тип',       'String', 1, 1, 0,        0, '基础属性'),
    (85,    '品牌',     'Бренд',     'String', 1, 0, 28732849, 1, '基础属性'),
    (10096, '颜色',     'Цвет',      'String', 1, 1, 1000,     1, '基础属性'),
    (9048,  '型号',     'Модель',    'String', 0, 0, 0,        1, '基础属性'),
    (9533,  '尺寸',     'Размер',    'String', 0, 1, 9999,     1, '规格'),
    (4383,  '季节',     'Сезон',     'String', 0, 0, 3055,     1, '特性'),
    (7375,  '材质',     'Материал',  'String', 0, 0, 3050,     3, '特性'),
    (11650, '商品详情', 'Описание',  'Text',   0, 0, 0,        0, '描述'),
]

# ===== 字典可选值 =====
DICT_VALUES = [
    # dictionary_id, value_id, 中文值, 俄语值
    (1000, 61571, '黑色', 'Чёрный'),
    (1000, 61574, '白色', 'Белый'),
    (1000, 61576, '灰色', 'Серый'),
    (1000, 61580, '米色', 'Бежевый'),
    (1000, 61592, '深蓝色', 'Тёмно-синий'),
    (28732849, 5060050, '无品牌', 'NoName'),
    (28732849, 5060051, '自有品牌', 'Собственный бренд'),
    (9999, 100, '均码', 'One Size'),
    (9999, 101, 'S', 'S'),
    (9999, 102, 'M', 'M'),
    (3055, 501, '冬季', 'Зима'),
    (3055, 502, '春秋', 'Демисезон'),
    (3055, 503, '夏季', 'Лето'),
    (3050, 601, '棉', 'Хлопок'),
    (3050, 602, '羊毛', 'Шерсть'),
    (3050, 603, '腈纶', 'Акрил'),
]


def clean(conn):
    """删除示例数据（按 ID 精确匹配，避免误删真实同步数据）"""
    conn.execute(
        "DELETE FROM ozon_categories WHERE "
        "description_category_id IN (17028922, 17028932) OR type_id = 92851"
    )
    conn.execute(
        "DELETE FROM ozon_category_attributes WHERE type_id = 92851"
    )
    conn.execute(
        "DELETE FROM ozon_attribute_dictionary_values WHERE "
        "dictionary_id IN (1000, 28732849, 9999, 3055, 3050)"
    )
    conn.commit()


def insert(conn):
    # --- 类目树 ---
    parent_id = None
    for item in CATEGORIES:
        desc_id = item['description_category_id']
        type_id = item['type_id']
        zh, ru = item['zh'], item['ru']

        # 已存在则跳过（按 Ozon ID 判定）
        if type_id:
            exists = conn.execute(
                "SELECT id FROM ozon_categories WHERE type_id = ?", (type_id,)
            ).fetchone()
        else:
            exists = conn.execute(
                "SELECT id FROM ozon_categories WHERE description_category_id = ? AND level = ?",
                (desc_id, item['level']),
            ).fetchone()

        if exists:
            row_id = exists[0]
            print(f"  跳过已存在: L{item['level']} {zh}")
        else:
            cur = conn.execute(
                "INSERT INTO ozon_categories "
                "(description_category_id, type_id, parent_id, level, category_name, category_name_zh, category_name_ru, disabled) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                (desc_id, type_id, parent_id, item['level'], f'{zh}（{ru}）', zh, ru),
            )
            row_id = cur.lastrowid
            print(f"  插入类目: L{item['level']} {zh}（{ru}）")

        parent_id = row_id

    # --- 属性 ---
    inserted = 0
    for (attr_id, zh, ru, atype, req, aspect, dict_id, max_cnt, group) in ATTRIBUTES:
        exists = conn.execute(
            "SELECT id FROM ozon_category_attributes "
            "WHERE description_category_id = ? AND type_id = ? AND attribute_id = ?",
            (17028932, 92851, attr_id),
        ).fetchone()
        if exists:
            continue
        conn.execute(
            "INSERT INTO ozon_category_attributes "
            "(description_category_id, type_id, attribute_id, name, name_zh, name_ru, description, "
            " attr_type, is_required, is_aspect, dictionary_id, max_value_count, group_name) "
            "VALUES (?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?)",
            (17028932, 92851, attr_id, f'{zh}（{ru}）', zh, ru, atype, req, aspect, dict_id, max_cnt, group),
        )
        inserted += 1
    print(f"  插入属性: {inserted} 条")

    # --- 字典值 ---
    v_inserted = 0
    for (dict_id, value_id, zh, ru) in DICT_VALUES:
        exists = conn.execute(
            "SELECT id FROM ozon_attribute_dictionary_values "
            "WHERE dictionary_id = ? AND value_id = ? AND type_id = ?",
            (dict_id, value_id, 92851),
        ).fetchone()
        if exists:
            continue
        conn.execute(
            "INSERT INTO ozon_attribute_dictionary_values "
            "(dictionary_id, attribute_id, description_category_id, type_id, value_id, value, value_zh, value_ru) "
            "VALUES (?, 0, ?, ?, ?, ?, ?, ?)",
            (dict_id, 17028932, 92851, value_id, f'{zh}（{ru}）', zh, ru),
        )
        v_inserted += 1
    print(f"  插入字典值: {v_inserted} 条")

    conn.commit()


def main():
    if not os.path.exists(DB_PATH):
        print(f'数据库不存在: {DB_PATH}')
        return 1

    conn = sqlite3.connect(DB_PATH)
    try:
        if '--clean' in sys.argv:
            clean(conn)
            print('已清理示例数据')
        else:
            print('插入 Ozon 类目示例数据（mock，来源：Ozon 官方 API 文档示例）')
            insert(conn)
            print('完成')

        for table in ('ozon_categories', 'ozon_category_attributes', 'ozon_attribute_dictionary_values'):
            n = conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
            print(f'  {table}: {n} 行')
    finally:
        conn.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
