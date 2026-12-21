"""Seed fictional local data exclusively in the isolated demo database."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import db
from config import DATA_ROOT, Config
from models.business_store import write_record


def seed_demo():
    expected = Path(DATA_ROOT).resolve() / 'demo' / 'yunerp.db'
    if not Config.DEMO_MODE or Path(db.DB_PATH).resolve() != expected:
        raise RuntimeError('演示数据仅可写入独立演示数据库')
    now = datetime.now(timezone.utc)
    catalog = [
        ('折叠收纳箱 · 雾蓝', '家居收纳', 1290, 360, 26),
        ('不锈钢随行杯 · 450 ml', '厨房用品', 890, 280, 45),
        ('帆布工具包 · 沙色', '户外用品', 1650, 520, 12),
        ('便携阅读灯 · 暖白', '桌面照明', 1190, 175, 8),
        ('旅行分装瓶 · 四件套', '旅行用品', 540, 130, 30),
    ]
    with closing(db.get_connection()) as conn, conn:
        for i, (title, category, price, weight, stock) in enumerate(catalog):
            product_id = f'demo-{i + 1}'
            if conn.execute('SELECT 1 FROM products WHERE id=?', (product_id,)).fetchone():
                continue
            created = (now - timedelta(minutes=20*i)).isoformat()
            sku = f'DEMO-{i+1:03d}'
            product = {
                'id': product_id, 'sku': sku, 'title': title, 'category': category,
                'images': [f'/assets/samples/{i+1}.svg'],
                'platform': 'manual', 'group': '演示商品', 'status': 'unpublished',
                'createdAt': created, 'updatedAt': created, 'price': price, 'stock': stock,
                'currency': 'RUB', 'weight': weight, 'description': '虚构样品，仅供本地演示。',
                'skus': [{'sku': sku, 'price': price, 'stock': stock, 'weight': weight}],
            }
            if i == 3:
                product['publishStatus'] = 'failed'
                write_record(conn, 'publish_records', {
                    'id': 'example-failed', 'productId': product_id, 'title': title,
                    'price': price, 'currency': 'RUB', 'image': product['images'][0],
                    'createdAt': created, 'status': 'failed', 'storeName': '模拟店铺',
                    'error': '模拟审核反馈：请补充商品的光源类型。未向平台发送请求。',
                }, insert=True)
            write_record(conn, 'products', product, insert=True)
