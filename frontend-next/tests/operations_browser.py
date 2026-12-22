"""Test the new operational pages with an isolated ERP and mock upstream responses."""
import os
import json
from pathlib import Path
import secrets
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from threading import Thread
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server


def button(page, name):
    return page.get_by_role('button', name=name, exact=True)


def add_history():
    """Only the temporary test database. Cover both signs and the links on a populated home."""
    from db import execute, query
    from models.online_product import OnlineProduct
    shop = query("SELECT id FROM stores WHERE store_id='201'", one=True)['id']
    now = datetime.now(timezone.utc)
    for i, net in enumerate([65, 104, 52, 147, 12, 91], 1):
        day = (now - timedelta(days=i)).isoformat()
        code = 'H-' + str(i)
        amount = f'{net}.00'
        costs = dict(ledger=[[code, 'CNY', amount]], orderStatus='delivered', purchase='33.00',
                     freight='4.00', ads='0.00', other='0.00', rate='1')
        execute('''INSERT INTO seller_postings(store_id,posting,order_no,scheme,status,placed,products,synced,costs)
                   VALUES(?,?,?,'FBS','delivered',?,?,?,?)''',
                (shop, code, code, day, json.dumps([dict(offer_id='cup', quantity=1)]), day, json.dumps(costs)))
        execute("INSERT INTO seller_transactions VALUES (?,?,?,?,?,?,'CNY')",
                (shop, code, code, day, '销售', amount))
    for i, (status, title, stock) in enumerate([('awaiting_packaging','便携旅行收纳袋',0),
                                                ('awaiting_deliver','胡桃木桌面置物架',1),
                                                ('awaiting_verification','磨砂玻璃花瓶',5)]):
        code = 'ERP-240' + str(i)
        deadline = (now + timedelta(hours=10*i-2)).isoformat()
        execute('''INSERT INTO seller_postings(store_id,posting,order_no,scheme,status,placed,products,synced,deadline)
                   VALUES(?,?,?,'FBS',?,?,?,?,?)''', (shop, code, 'NO-'+code, status, now.isoformat(),
                   json.dumps([dict(name=title, offer_id=code, quantity=1)]), now.isoformat(), deadline))
        OnlineProduct.upsert(dict(store_id=shop, ozon_product_id=code, ozon_offer_id=code,
                                  title=title, status='onsale', stock=stock))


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

    button(page, '消息中心').click()
    drawer = page.locator('.el-drawer:visible')
    expect(drawer).to_contain_text('在线测试杯')
    button(drawer, '标为已读').click()
    button(drawer, '标为未读').click()
    expect(button(drawer, '标为已读')).to_be_visible()
    button(drawer, '归档').click()
    expect(drawer).to_contain_text('暂无匹配的消息')
    drawer.get_by_text('已归档', exact=True).click()
    button(drawer, '移回收件箱').click()
    expect(drawer).to_contain_text('暂无匹配的消息')
    page.keyboard.press('Escape')
    expect(drawer).not_to_be_visible()
    visit('merchant')
    expect(page.get_by_text('经营日报', exact=False).first).to_be_visible()
    page.get_by_role('tab', name='补货与定价').click()
    button(page, '设置规则').click()
    rule = page.get_by_role('dialog')
    expect(rule).to_contain_text('最低利润率')
    rule.get_by_role('spinbutton').first.fill('6')
    button(rule, '保存').click()
    expect(rule).not_to_be_visible()
    page.get_by_role('tab', name='采购管理').click()
    button(page, '维护供应商').click()
    supplier = page.get_by_role('dialog')
    supplier.get_by_role('textbox').first.fill('虚构供应商')
    button(supplier, '保存').click()
    expect(page.get_by_text('虚构供应商', exact=True)).to_be_visible()
    page.get_by_role('tab', name='退货退款').click()
    expect(page.get_by_text('退款流水', exact=True)).to_be_visible()
    page.get_by_role('tab', name='同步与通知').click()
    expect(page.get_by_text('间隔（分钟）', exact=True)).to_be_visible()
    visit('collect')
    button(page, '商品工具').click()
    expect(button(page, '下载模板')).to_be_visible()
    page.keyboard.press('Escape')
    visit('tasks')
    expect(page.get_by_text('模拟审核失败', exact=True)).to_be_visible()
    visit('orders')
    expect(page.get_by_text('包裹-01', exact=True)).to_be_visible()
    button(page, '自动同步').click()
    dialog = page.get_by_role('dialog', name='订单自动同步 · 示例店')
    expect(dialog).to_contain_text('已暂停')
    dialog.locator('.el-checkbox-group .el-checkbox').first.click()
    dialog.get_by_text('同时启用全局订单计划', exact=False).click()
    button(dialog, '保存同步设置').click()
    expect(dialog).not_to_be_visible()
    button(page, '自动同步').click()
    expect(dialog).to_contain_text('已启用')
    expect(dialog.locator('section')).to_contain_text('FBS')
    button(dialog, '取消').click()
    button(page, '备注').click()
    page.locator('textarea:visible').fill('待核对')
    button(page, '确认保存').click()
    expect(page.get_by_text('待核对', exact=True)).to_be_visible()
    visit('finance')
    button(page, '成本档案').click()
    dialog = page.get_by_role('dialog')
    for index, value in enumerate(['1','0.5','1','0.5']):
        dialog.get_by_role('spinbutton').nth(index).fill(value)
    button(dialog, '保存单价').click()
    expect(page.get_by_text('单价齐全')).to_be_visible()
    button(page, '核对成本').click()
    dialog = page.get_by_role('dialog')
    expect(dialog).to_contain_text('采购 ¥2.00')
    for index, value in [(0,'0.1'), (3,'0'), (4,'0')]:
        dialog.get_by_role('spinbutton').nth(index).fill(value)
    dialog.locator('.el-checkbox').click()
    button(dialog, '确认保存').click()
    expect(page.locator('.kpis')).to_contain_text('7.00')
    page.locator('.el-table__expand-icon').first.click()
    button(page, '逐项核对').click()
    dialog = page.get_by_role('dialog', name='逐项核对 · 包裹-01')
    expect(button(dialog, '保存实际金额')).to_be_disabled()
    for index, value in enumerate(['4.20','1','5.80','2']):
        dialog.get_by_role('spinbutton').nth(index).fill(value)
    dialog.get_by_role('spinbutton').last.blur()
    button(dialog, '保存实际金额').click()
    expect(dialog).not_to_be_visible()
    button(page, 'SKU 盈亏').click()
    expect(page.get_by_role('dialog', name='SKU 盈亏 · 人民币')).to_contain_text('3.20')
    page.keyboard.press('Escape')
    visit('home')
    expect(page.locator('.business .amount')).to_contain_text('7.00')
    expect(page.locator('.business')).to_contain_text('在线测试杯')
    page.locator('.business .series button').last.click()
    expect(page.get_by_text('末笔入账日（北京）', exact=False)).to_be_visible()
    expect(page.locator('.kpis')).to_contain_text('7.00')

    visit('collect')
    button(page, '上架').first.click()
    expect(page.get_by_role('dialog')).to_contain_text('缺少类目')
    expect(button(page, '确认提交 1 件至 Ozon')).to_be_disabled()
    button(page, '取消').click()

    visit('online-products')
    button(page, '调价保护').click()
    dialog = page.get_by_role('dialog', name='调价保护 · 示例店')
    dialog.get_by_role('spinbutton').first.fill('17')
    dialog.get_by_role('spinbutton').last.fill('10')
    button(dialog, '保存保护规则').click()
    expect(dialog).not_to_be_visible()
    page.locator('.el-table__body-wrapper .el-checkbox').first.click()
    button(page, '批量操作 (1)').click()
    dialog = page.get_by_role('dialog', name='批量操作 · 示例店')
    dialog.get_by_role('spinbutton').fill('16')
    button(dialog, '预览差异').click()
    expect(dialog).to_contain_text('低于最低售价')
    expect(button(dialog, '确认推送 0 件')).to_be_disabled()
    dialog.get_by_role('spinbutton').fill('22')
    button(dialog, '预览差异').click()
    expect(dialog).to_contain_text('待提交')
    button(dialog, '确认推送 1 件').click()
    page.locator('.el-message-box__btns .el-button--primary').click()
    expect(dialog).to_contain_text('回读已确认')
    button(dialog, '查看后台任务').click()
    button(page, '明细').click()
    expect(page.get_by_role('dialog')).to_contain_text('回读已确认')
    button(page.get_by_role('dialog'), '关闭').click()

    button(page, '消息中心').click()
    drawer.locator('.entry').filter(has_text='点击查看处理结果').click()
    expect(drawer).not_to_be_visible()
    expect(page.get_by_role('dialog')).to_contain_text('回读已确认')
    button(page.get_by_role('dialog'), '关闭').click()
    visit('backups')
    button(page, '创建备份').click()
    dialog = page.get_by_role('dialog')
    dialog.locator('input[type=password]').fill(password)
    button(dialog, '创建备份').click()
    button(page, '校验演练').click()
    dialog.locator('input[type=password]').fill(password)
    button(dialog, '校验演练').click()
    expect(page.get_by_text('临时恢复演练通过')).to_be_visible()
    add_history()
    visit('home')
    expect(page.locator('.business .series i')).to_have_count(7)
    expect(page.locator('.business .series i.loss')).to_have_count(1)
    expect(page.locator('.business')).to_contain_text('1 个已逾期')
    expect(page.locator('.business')).to_contain_text('1 个缺货')
    if os.getenv('WORKBENCH_SCREENSHOT'):
        page.locator('.el-message').first.wait_for(state='hidden')
        page.screenshot(path=os.environ['WORKBENCH_SCREENSHOT'])
        button(page, '消息中心').click()
        expect(drawer).to_contain_text('ERP-2400')
        drawer.evaluate('el => Promise.all(el.getAnimations().map(a => a.finished))')
        page.screenshot(path=str(Path(os.environ['WORKBENCH_SCREENSHOT']).with_name('automation-center.png')))
        page.keyboard.press('Escape')
        expect(drawer).not_to_be_visible()
    page.locator('.business').get_by_text('查看全部', exact=True).first.click()
    expect(page.get_by_text('仅待处理订单')).to_be_visible()
    expect(page.get_by_role('cell').get_by_text('ERP-2400', exact=True)).to_be_visible()
    visit('home')
    page.locator('.business').get_by_text('查看全部', exact=True).last.click()
    expect(page.get_by_text('磨砂玻璃花瓶', exact=True).first).to_be_visible()
    assert not errors, errors


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from app import create_app
    from models.account import Store
    from models.online_product import OnlineProduct
    from models.product import Product, PublishTask
    from services.orders import synchronize
    from services.scheduler_service import _ensure_config_rows
    with (patch('services.scheduler_service.init_scheduler'),
          patch('services.category_sync_service.init_sync_on_startup'),
          patch('app._start_publish_status_poller'),
          patch('services.publish_service.PublishService.recover_stuck_tasks')):
        app = create_app()
    _ensure_config_rows()
    shop = Store.create('201', '示例店', client_id='201', api_key=secrets.token_urlsafe())
    OnlineProduct.upsert({'store_id': shop['id'], 'ozon_product_id': '77', 'ozon_offer_id': 'cup',
                          'price': 20, 'title': '在线测试杯', 'status': 'onsale', 'stock': 2})
    product = Product.create({'storeId': '201', 'title': '草稿测试杯'})
    PublishTask.create(dict(productId=product['id'], storeId='201', status='failed', error='模拟审核失败'))
    posting = dict(posting_number='包裹-01', order_number='NO1', status='delivered',
                   created_at='2026-12-01T01:00:00Z', products=[{'sku': 42, 'quantity': 1}, {'sku': 43, 'quantity': 1}])
    today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    tx = dict(posting={'posting_number': '包裹-01'}, operation_id=1, amount='100', operation_date=today)
    with patch('services.orders._call_ozon_api', side_effect=[
            {'result': [posting]}, {'result': {'operations': [tx], 'page_count': 1}}]):
        for mode in ['FBO', 'finance']:
            synchronize(shop['id'], '', '', '2026-12-01', '2026-12-02', mode, 'RUB')
    with (make_server('127.0.0.1', 0, app, threaded=True) as server, sync_playwright() as pw,
          patch('routes.online_product_routes.update_prices', return_value={'result': [{'offer_id': 'cup', 'updated': True}]}),
          patch('services.ozon_api.read_offer_price', side_effect=[{'price': '20.00'}, {'price': '22.00'}])):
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
