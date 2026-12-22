"""Run the built UI against a real, isolated demo server. No store access required."""
import os
from pathlib import Path
import secrets
import sys
import tempfile
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

def run(page, origin):
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('response', lambda r: errors.append((r.url, r.status)) if r.status >= 400 else None)
    page.goto(origin + '/#/home')
    expect(page.get_by_role('heading', name='设置管理员密码')).to_be_visible()
    password = secrets.token_urlsafe(18)
    page.get_by_label('密码', exact=True).fill(password)
    page.get_by_label('确认密码', exact=True).fill(password)
    page.get_by_role('button', name='创建管理员并进入').click()
    expect(page.get_by_text('只读演示', exact=True)).to_be_visible()
    expect(page.get_by_role('button', name='新建商品')).to_have_count(0)
    pending_group = page.get_by_role('button', name='待跟进')
    pending_group.click()
    expect(page.locator('.task')).to_have_count(1)
    pending_group.click()
    expect(page.locator('.task')).to_have_count(5)
    page.keyboard.press('Control+k')
    menu = page.get_by_role('dialog', name='搜索与快捷操作')
    expect(menu.get_by_role('combobox')).to_be_focused()
    page.keyboard.press('ArrowDown')
    expect(menu.get_by_role('option', selected=True)).to_contain_text('系统公告')
    page.keyboard.press('Escape')
    expect(menu).not_to_be_visible()
    page.get_by_role('button', name='仅看异常').click()
    expect(page.locator('.task')).to_have_count(1)
    page.locator('.task').click()
    expect(page.get_by_text('模拟审核反馈', exact=False)).to_be_visible()
    page.get_by_role('menuitem', name='工作台').click()
    page.get_by_role('button', name='全部', exact=True).click()
    page.locator('.task').nth(1).click()
    expect(page.locator('.detail-summary')).to_contain_text('DEMO-001')
    page.keyboard.press('Escape')
    expect(page.locator('.detail-summary')).not_to_be_visible()
    page.get_by_role('button', name='待上架', exact=True).click()
    expect(page.locator('.erp-prod-title')).to_have_count(4)
    page.get_by_role('button', name='全部商品').click()
    page.get_by_role('menuitem', name='采集箱').click()
    expect(page.locator('.erp-prod-title')).to_have_count(5)
    expect(page.get_by_role('button', name='删除')).to_have_count(0)
    page.keyboard.press('Control+k')
    page.locator('.erp-global-search input').fill('DEMO-004')
    page.keyboard.press('Enter')
    expect(page.locator('.erp-prod-title')).to_have_count(1)
    page.get_by_role('button', name='重置').click()
    expect(page.locator('.erp-prod-title')).to_have_count(5)
    page.get_by_role('button', name='显示设置').click()
    page.get_by_role('button', name='紧凑').click()
    page.locator('.display-settings .el-switch:visible').click()
    expect(page.locator('.erp-prod-cell .thumbnail')).to_have_count(0)
    page.reload()
    expect(page.locator('.record-list.is-compact .erp-prod-title').first).to_be_visible()
    expect(page.locator('.erp-prod-cell .thumbnail')).to_have_count(0)
    page.get_by_role('button', name='显示设置').click()
    page.get_by_role('button', name='标准').click()
    page.locator('.display-settings .el-switch:visible').click()
    page.get_by_role('button', name='显示设置').click()
    expect(page.locator('.product-filter input')).to_have_value('')
    expect(page.locator('.erp-prod-cell .thumbnail')).to_have_count(5)
    page.set_viewport_size({'width': 390, 'height': 844})
    expect(page.locator('.mobile-product')).to_have_count(5)
    assert page.locator('.erp-workspace').evaluate('(el) => el.scrollWidth <= el.clientWidth')
    page.locator('.language-switch').click()
    page.get_by_role('menuitem', name='Русский', exact=True).click()
    expect(page.locator('.erp-status-tab').first).to_contain_text('Все товары')
    assert page.locator('.erp-header').evaluate('(el) => el.scrollWidth <= el.clientWidth')
    page.keyboard.press('Control+k')
    page.get_by_role('combobox', name='Найти товар или перейти на страницу').fill('главная')
    page.keyboard.press('Enter')
    expect(page.get_by_role('heading', name='Обзор')).to_be_visible()
    expect(page.get_by_role('button', name='Новый товар')).to_have_count(0)
    page.locator('.language-switch').click()
    page.get_by_role('menuitem', name='简体中文', exact=True).click()
    page.set_viewport_size({'width': 1460, 'height': 864})
    page.get_by_role('menuitem', name='上架记录').click()
    expect(page.get_by_text('便携阅读灯', exact=False).first).to_be_visible()
    expect(page.get_by_role('button', name='重提')).to_have_count(0)
    page.set_viewport_size({'width': 390, 'height': 844})
    expect(page.locator('.mobile-reports article')).to_contain_text('模拟审核反馈')
    page.set_viewport_size({'width': 1460, 'height': 864})
    page.keyboard.press('Control+k')
    page.get_by_role('combobox', name='搜索商品或跳转页面').fill('在线商品')
    page.keyboard.press('Enter')
    expect(page.locator('.erp-status-tab').first).to_contain_text('全部在线')
    expect(page.get_by_role('button', name='同步店铺商品')).to_have_count(0)
    expect(page.get_by_text('售价（点击快改）')).to_have_count(0)
    page.get_by_role('menuitem', name='店铺管理').click()
    expect(page.get_by_text('Ozon 店铺列表')).to_be_visible()
    expect(page.get_by_role('button', name='添加店铺')).to_have_count(0)
    page.get_by_role('menuitem', name='仓库管理').click()
    expect(page.get_by_text('Ozon 店铺仓库')).to_be_visible()
    expect(page.get_by_role('button', name='从 Ozon 同步仓库')).to_have_count(0)
    page.goto(origin + '/#/accounts')
    expect(page).to_have_url(origin + '/#/home')
    assert page.request.post(origin + '/api/auth/extension').status == 403
    assert page.request.post(origin + '/api/publish', data={}).status == 403
    assert not errors, errors


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from app import create_app

    with make_server('127.0.0.1', 0, create_app(), threaded=True) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
        try:
            run(browser.new_page(viewport={'width': 1460, 'height': 864}), f'http://127.0.0.1:{server.server_port}')
        finally:
            browser.close()
            server.shutdown()
    print('Demo browser checks passed')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as data:
        os.environ.update(YUN_ERP_DEMO='1', YUN_ERP_DATA_DIR=data)
        main()
        assert (Path(data) / 'demo' / 'yunerp.db').exists()
        assert not (Path(data) / 'yunerp.db').exists()
