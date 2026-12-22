# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""Exercise the built Vue UI offline. All API requests are intercepted before transmission."""
from collections import Counter
import os
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from playwright.sync_api import expect, sync_playwright

DIST = Path(__file__).resolve().parents[1] / 'dist'
ORIGIN = 'http://erp.test'


def run(page):
    calls = Counter()
    queries = {}
    writes = []
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.add_init_script("localStorage.setItem('yunerp_next_store', 'demo')")
    fixtures = {
        '/api/user/info': {'isLoggedIn': True, 'demo': False, 'needsSetup': False,
                           'user': {'id': 1, 'username': 'admin', 'role': 'admin'},
                           'permissions': ['workspace.read', 'sales.read', 'media.read', 'password.change',
                                           'products.read', 'products.write', 'products.delete', 'publish.read',
                                           'publish.submit', 'publish.delete', 'online.read', 'online.price',
                                           'online.stock', 'online.sync', 'online.delete', 'warehouses.read',
                                           'warehouses.sync', 'sales.sync', 'admin.manage']},
        '/api/stores': {'list': [{'id': 42, 'store_id': 'demo', 'alias': 'Demo'}]},
        '/api/messages': {'list': [], 'unread': 0, 'total': 0, 'runningTasks': 2},
        '/api/sales/stats': {'snapshot': {
            'orderedUnits': 0, 'revenue': 0, 'exchangeRateCnyToRub': 12.5,
            'daily': [{'date': '2026-12-01', 'revenue': None, 'orderedUnits': None, 'saved': False},
                      {'date': '2026-12-02', 'revenue': 0, 'orderedUnits': 0, 'saved': True}],
        }, 'coverage': {'savedDays': 1, 'totalDays': 2}},
        '/api/dashboard/stats': {
            'metrics': [{'key': 'failedPublish', 'label': '发布异常', 'value': 1},
                        {'key': 'todayCollected', 'label': '今日采集', 'value': 1},
                        {'key': 'pendingPublish', 'label': '待上架', 'value': 1}],
            'activities': [{'type': 'publish', 'id': 'r1', 'name': 'Book'}],
        },
        '/api/products': {'list': [{'id': 'A', 'title': 'Cup'}], 'total': 1},
        '/api/products/stats': {'stats': {'unpublished': 1}, 'total': 1},
        '/api/products/A': {'id': 'A', 'title': 'Cup', 'skus': [{'price': 10}] * 100},
        '/api/products/B': {'id': 'B', 'title': 'Bag', 'stock': 0},
        '/api/publish-records': {'list': [], 'total': 0, 'stats': {}},
        '/api/online-products': {'list': [{'id': 1, 'title': 'Book', 'stock': 65}], 'total': 1},
        '/api/online-products/stats': {'stats': {'onsale': 1}, 'total': 1},
        '/api/online-products/1/warehouse-stocks': {'warehouses': [
            {'name': 'North', 'warehouseId': '91', 'present': 40},
            {'name': 'South', 'warehouseId': '92', 'present': 25},
        ]},
        '/api/exchange_rate': {'rate': 12.5, 'revision': 3},
        '/api/cel/versions': [],
    }

    def respond(route):
        req = route.request
        url = urlsplit(req.url)
        path = url.path
        if url.hostname != 'erp.test':
            errors.append('external request')
            return route.abort()
        if not path.startswith('/api/'):
            asset = DIST / (path[1:] or 'index.html')
            return route.fulfill(path=asset)
        calls[path] += 1
        queries[path] = parse_qs(url.query)
        if path in ('/api/online-products', '/api/online-products/stats'):
            assert parse_qs(url.query)['storeId'] == ['42']
        if path == '/api/categories':
            # A legacy backend can return Ozon's 401 even when the ERP session is valid.
            return route.fulfill(status=401, json={'code': 401, 'msg': '未配置 Ozon API 凭证'})
        if req.method == 'GET':
            data = fixtures[path]
        else:
            body = req.post_data_json
            writes.append((path, body))
            data = body
            if path == '/api/products/collect':
                product_id = 'C' if calls[path] == 1 else 'D'
                data = fixtures['/api/products/' + product_id] = dict(body, id=product_id)
            if path == '/api/products/C':
                fixtures[path] = body
            if path == '/api/publish/preflight':
                data = dict(store='Demo', currency='RUB', authorized=True,
                            rows=[dict(id='D', count=1, errors=[], warnings=[])])
            if path.endswith('/stock'):
                if calls[path] == 1:
                    data = {'stockUpdate': {'status': 'submitted', 'message': '等待平台回读'}}
                else:
                    data = {'stockUpdate': {'status': 'verified', 'totalPresent': 40}}
            if path.startswith('/api/pricing/'):
                data = dict(exchange_rate=12.5, suggested_price=1000, sell_price=1299,
                            commission_fee=150, shipping_fee=24, acquisition_fee=50,
                            domestic_fee=62.5, profit=250, profit_rate=0.25)
        return route.fulfill(json={'code': 200, 'data': data})

    page.route('**/*', respond)

    def visit(path):
        page.evaluate('p => { location.hash = p }', path)
        page.wait_for_load_state('networkidle')

    def switch_language(name, code):
        page.locator('.language-switch').click()
        page.get_by_role('menuitem', name=name, exact=True).click()
        expect(page.locator('html')).to_have_attribute('lang', code)

    page.goto(ORIGIN + '/#/home')
    expect(page.locator('.quick-grid')).to_be_visible()
    expect(page.locator('.header-tasks .task-badge')).to_have_text('2')
    visit('/collect')
    expect(page.locator('.erp-prod-title')).to_have_text('Cup')
    switch_language('English', 'en')
    expect(page.locator('.erp-tag-tab.is-active')).to_contain_text('Collected products')
    expect(page.locator('.el-pagination')).to_contain_text('Go to')
    expect(page.locator('.erp-prod-title')).to_have_text('Cup')
    switch_language('简体中文', 'zh-CN')
    visit('/publish')
    expect(page.get_by_text('刷新列表', exact=True)).to_be_visible()
    visit('/online-products')
    expect(page.locator('.erp-prod-title')).to_have_text('Book')
    page.get_by_role('button', name='65', exact=True).click()
    dialog = page.get_by_role('dialog')
    submit = dialog.get_by_role('button', name='推送到所选仓库')
    expect(submit).to_be_disabled()
    dialog.locator('.el-select').click()
    page.get_by_text('South (#92)', exact=True).click()
    expect(dialog.get_by_role('spinbutton')).to_have_value('')
    dialog.get_by_role('spinbutton').fill('12')
    submit.click()
    expect(dialog.get_by_text('等待平台回读')).to_be_visible()
    expect(submit).to_be_disabled()
    expect(page.get_by_role('button', name='65', exact=True)).to_be_visible()
    assert writes.pop() == ('/api/online-products/1/stock', {'warehouseId': '92', 'stock': 12})
    dialog.get_by_role('spinbutton').fill('0')
    submit.click()
    expect(page.get_by_role('button', name='40', exact=True)).to_be_visible()
    assert writes.pop() == ('/api/online-products/1/stock', {'warehouseId': '92', 'stock': 0})
    visit('/collect?keyword=Cup&_t=1')
    expect(page.locator('.erp-toolbar input').first).to_have_value('Cup')
    page.wait_for_timeout(200)
    for path in ('products', 'products/stats', 'publish-records', 'online-products', 'online-products/stats'):
        assert calls['/api/' + path] == (2 if path.startswith('products') else 1), calls
    visit('/collect/edit/A')
    expect(page.locator('.editor-head-title')).to_have_text('Cup')
    expect(page.locator('.sku-cover-box')).to_have_count(0)
    page.locator('.title-input-row input').fill('Updated')
    switch_language('Русский', 'ru')
    expect(page.locator('.erp-tag-tab.is-active')).to_contain_text('Изменить · Cup')
    expect(page.get_by_role('button', name='В черновик', exact=True)).to_be_visible()
    expect(page.locator('.title-input-row input')).to_have_value('Updated')
    expect(page.locator('.erp-tag-dirty-dot')).to_be_visible()
    switch_language('简体中文', 'zh-CN')
    assert calls['/api/products/A'] == 1
    assert not writes
    with page.expect_response(lambda res: urlsplit(res.url).path == '/api/user/info'):
        page.get_by_role('button', name='选择类目', exact=True).click()
    expect(page.get_by_text('未配置 Ozon API 凭证', exact=True)).to_be_visible()
    expect(page.get_by_role('button', name='前往店铺管理')).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.locator('.title-input-row input')).to_have_value('Updated')
    expect(page.get_by_text('登录工作台', exact=True)).to_have_count(0)
    visit('/collect/edit/B')
    expect(page.locator('.editor-head-title')).to_have_text('Bag')
    page.get_by_role('tab', name='描述与图文').click()
    page.get_by_placeholder('保存在本地草稿，供撰写标题和简介时参考').fill('сумка')
    page.keyboard.press('Control+s')
    expect(page.get_by_text('草稿已暂存', exact=True)).to_be_visible()
    visit('/home')
    page.evaluate("window.dispatchEvent(new KeyboardEvent('keydown', {ctrlKey:true, key:'s'}))")
    visit('/collect/edit/A')
    expect(page.locator('.editor-head-title')).to_have_text('Updated')
    assert [(path, body['id'], body['title']) for path, body in writes] == [('/api/products/B', 'B', 'Bag')]
    assert writes[0][1]['skus'][0]['stock'] == 0
    assert writes[0][1]['keywords'] == 'сумка'
    page.get_by_text('返回采集箱', exact=True).click()
    confirm_box = page.locator('.el-message-box:visible')
    expect(confirm_box).to_be_visible()
    confirm_box.get_by_role('button', name='继续编辑', exact=True).click()
    expect(confirm_box).not_to_be_visible()
    expect(page.locator('.editor-head-title')).to_have_text('Updated')
    page.get_by_text('100 个 SKU 未填重量', exact=True).click()
    expect(page.locator('[data-field="sku-weight"] input').first).to_be_focused()
    visit('/collect/new')
    expect(page.get_by_text('未保存草稿', exact=True)).to_be_visible()
    page.locator('.title-input-row input').fill('Notebook')
    visit('/home')
    visit('/collect/new')
    expect(page.locator('.title-input-row input')).to_have_value('Notebook')
    assert calls['/api/products/collect'] == 0
    # Edit during the first save. The second save must update the created record.
    pending = []
    page.route('**/api/products/collect', lambda route: pending.append(route), times=1)
    with page.expect_request('**/api/products/collect'):
        page.keyboard.press('Control+s')
    page.locator('.title-input-row input').fill('Notebook revised')
    respond(pending.pop())
    expect(page.get_by_text('保存期间有新修改，请再次保存', exact=True)).to_be_visible()
    path, body = writes.pop()
    assert path == '/api/products/collect' and body['title'] == 'Notebook'
    assert body['storeId'] == 'demo' and body['skus'][0]['manual']
    assert body['skus'][0]['stock'] is None and len(body['draftRequest']) >= 16
    page.keyboard.press('Control+s')
    expect(page).to_have_url(ORIGIN + '/#/collect/edit/C')
    expect(page.locator('.editor-head-title')).to_have_text('Notebook revised')
    assert calls['/api/products/collect'] == 1
    assert writes.pop()[0] == '/api/products/C'
    visit('/collect/new')
    page.locator('.title-input-row input').fill('Pen')
    page.get_by_role('button', name='保存并上架', exact=True).click()
    expect(page).to_have_url(ORIGIN + '/#/collect/edit/D')
    check = page.get_by_role('dialog', name='上架前检查')
    expect(check).to_contain_text('本地检查通过')
    assert writes.pop() == ('/api/publish/preflight', dict(storeId='demo', productIds=['D'], estimate=False))
    assert writes.pop()[0] == '/api/products/collect' and calls['/api/publish'] == 0
    check.get_by_role('button', name='取消', exact=True).click()
    expect(check).not_to_be_visible()
    page.set_viewport_size({'width': 390, 'height': 844})
    visit('/collect')
    expect(page.locator('.mobile-product-ops')).to_contain_text('上架')
    visit('/online-products')
    expect(page.locator('.mobile-card-actions')).to_contain_text('改库存')
    page.set_viewport_size({'width': 1460, 'height': 864})
    visit('/sales')
    expect(page.locator('.trend-col').first).to_have_attribute('title', '2026-12-01 · 未同步')
    expect(page.locator('.trend-col').last).to_have_attribute('title', '2026-12-02 · 0 件 · ₽0')
    visit('/calculator')
    calc = page.get_by_role('button', name='立即测算')
    calc.click()
    expect(page.get_by_text('25.00%', exact=True)).to_be_visible()
    path, body = writes.pop()
    assert path == '/api/pricing/calculate' and body['targetMargin'] == 0.25
    assert body['costCny'] == 35 and body['weightG'] == 300 and body['storeCurrency'] == 'RUB'
    assert body['exchangeRateRevision'] == 3
    assert body['overrides'] == dict(commission_rate=0.15, acquisition_rate=0.05, domestic_shipping_cny=5)
    page.get_by_text('按给定售价核算利润').click()
    calc.click()
    expect(page.get_by_text('25.00%', exact=True)).to_be_visible()
    path, body = writes.pop()
    assert path == '/api/pricing/profit' and body['sellPriceRub'] == 1299
    cost = page.get_by_role('spinbutton').first
    cost.fill('0')
    cost.blur()
    expect(page.locator('.calc-live-badge')).not_to_be_visible()
    expect(calc).to_be_enabled()
    cost.fill('40')
    cost.blur()
    expect(page.locator('.calc-live-badge')).to_be_visible()
    assert writes.pop()[1]['costCny'] == 40
    for label, endpoint, key, value in [
        ('今日采集', 'products', 'createdDate', 'today'),
        ('待上架', 'products', 'view', 'pending'),
        ('发布异常', 'publish-records', 'status', 'attention'),
        ('Book', 'publish-records', 'keyword', 'r1'),
    ]:
        visit('/home')
        path = '/api/' + endpoint
        with page.expect_response(lambda res: urlsplit(res.url).path == path):
            page.get_by_text(label, exact=True).click()
        assert queries[path].get(key) == [value], queries[path]
    assert 'status' not in queries['/api/publish-records']
    # A revoked ERP session must still return to login on the next protected request.
    fixtures['/api/user/info'] = {'isLoggedIn': False, 'user': None, 'permissions': []}
    page.route('**/api/publish-records?*', lambda route: route.fulfill(
        status=401, json={'code': 401, 'msg': '请登录或重新配对扩展'}))
    page.get_by_role('button', name='刷新列表', exact=True).click()
    expect(page.get_by_text('会话已过期，请重新登录', exact=True)).to_be_visible()
    expect(page.get_by_text('登录工作台', exact=True)).to_be_visible()
    page.get_by_label('账号', exact=True).fill('test-user')
    switch_language('English', 'en')
    expect(page.get_by_label('Username', exact=True)).to_have_value('test-user')
    page.reload()
    expect(page.get_by_role('heading', name='Sign in to your workspace')).to_be_visible()
    page.evaluate("localStorage.setItem('yunerp_next_locale', 'unsupported')")
    page.reload()
    expect(page.get_by_role('heading', name='登录工作台')).to_be_visible()
    assert not errors, errors


if __name__ == '__main__':
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
        try:
            run(browser.new_page(viewport={'width': 1460, 'height': 864}, service_workers='block'))
            print('ERP browser checks passed')
        finally:
            browser.close()
