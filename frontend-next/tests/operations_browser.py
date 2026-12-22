"""Test the new operational pages with an isolated ERP and mock upstream responses."""
import os
from pathlib import Path
import secrets
import sys
import tempfile
from threading import Thread
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server


def button(page, name):
    return page.get_by_role('button', name=name, exact=True)


def run(browser, origin):
    page = browser.new_page(viewport={'width': 1520, 'height': 960})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('response', lambda r: errors.append((r.url, r.status)) if r.status >= 400 else None)
    page.set_default_timeout(10000)
    page.goto(origin + '/#/home')
    password = secrets.token_urlsafe(16)
    page.get_by_label('密码', exact=True).fill(password)
    page.get_by_label('确认密码').fill(password)
    button(page, '创建管理员并进入').click()
    expect(page.locator('.account-menu')).to_be_visible()
    page.locator('.erp-store-select').click()
    page.get_by_role('option', name='示例店 (RUB)').click()

    def visit(path):
        page.goto(origin + '/#/' + path)

    visit('tasks')
    expect(page.get_by_text('模拟审核失败', exact=True)).to_be_visible()
    visit('orders')
    expect(page.get_by_text('包裹-01', exact=True)).to_be_visible()
    button(page, '备注').click()
    page.locator('textarea:visible').fill('待核对')
    button(page, '确认保存').click()
    expect(page.get_by_text('待核对', exact=True)).to_be_visible()
    visit('finance')
    button(page, '核对成本').click()
    dialog = page.get_by_role('dialog')
    for index, value in enumerate(['0.1', '2', '1', '0', '0']):
        dialog.get_by_role('spinbutton').nth(index).fill(value)
    dialog.locator('.el-checkbox').click()
    button(dialog, '确认保存').click()
    expect(page.locator('.kpis')).to_contain_text('7.00')

    visit('collect')
    button(page, '上架').first.click()
    expect(page.get_by_role('dialog')).to_contain_text('缺少类目')
    expect(button(page, '确认提交 1 件至 Ozon')).to_be_disabled()
    button(page, '取消').click()

    visit('online-products')
    page.locator('.el-table__body-wrapper .el-checkbox').first.click()
    button(page, '批量操作 (1)').click()
    dialog = page.get_by_role('dialog', name='批量操作 · 示例店')
    dialog.get_by_role('spinbutton').fill('22')
    button(dialog, '预览差异').click()
    expect(dialog).to_contain_text('待提交')
    button(dialog, '确认推送 1 件').click()
    page.locator('.el-message-box__btns .el-button--primary').click()
    expect(dialog).to_contain_text('回读已确认')
    button(dialog, '关闭').click()

    visit('backups')
    button(page, '创建备份').click()
    dialog = page.get_by_role('dialog')
    dialog.locator('input[type=password]').fill(password)
    button(dialog, '创建备份').click()
    button(page, '校验演练').click()
    dialog.locator('input[type=password]').fill(password)
    button(dialog, '校验演练').click()
    expect(page.get_by_text('临时恢复演练通过')).to_be_visible()
    assert not errors, errors


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from app import create_app
    from models.account import Store
    from models.online_product import OnlineProduct
    from models.product import Product, PublishTask
    from services.orders import synchronize
    with (patch('services.scheduler_service.init_scheduler'),
          patch('services.category_sync_service.init_sync_on_startup'),
          patch('app._start_publish_status_poller'),
          patch('services.publish_service.PublishService.recover_stuck_tasks')):
        app = create_app()
    shop = Store.create('201', '示例店', client_id='201', api_key=secrets.token_urlsafe())
    OnlineProduct.upsert({'store_id': shop['id'], 'ozon_product_id': '77', 'ozon_offer_id': 'cup',
                          'price': 20, 'title': '在线测试杯'})
    product = Product.create({'storeId': '201', 'title': '草稿测试杯'})
    PublishTask.create(dict(productId=product['id'], storeId='201', status='failed', error='模拟审核失败'))
    posting = dict(posting_number='包裹-01', order_number='NO1', status='delivered',
                   created_at='2026-12-01T01:00:00Z', products=[{'sku': 42, 'quantity': 2}])
    tx = dict(posting={'posting_number': '包裹-01'}, operation_id=1, amount='100', operation_date='2026-12-02')
    with patch('services.orders._call_ozon_api', side_effect=[
            {'result': [posting]}, {'result': {'operations': [tx], 'page_count': 1}}]):
        for mode in ['FBO', 'finance']:
            synchronize(shop['id'], '', '', '2026-12-01', '2026-12-02', mode, 'RUB')
    with (make_server('127.0.0.1', 0, app, threaded=True) as server, sync_playwright() as pw,
          patch('routes.online_product_routes.update_prices', return_value={'result': [{'offer_id': 'cup', 'updated': True}]}),
          patch('services.ozon_api.read_offer_price', return_value={'price': '22.00'})):
        Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
        try:
            run(browser, f'http://127.0.0.1:{server.server_port}')
        finally:
            browser.close()
            server.shutdown()
    print('Operations browser checks passed')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as data:
        os.environ.update(YUN_ERP_DEMO='0', YUN_ERP_DATA_DIR=data)
        main()
