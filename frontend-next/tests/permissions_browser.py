"""Exercise store scope, roles and audit history in isolated browser contexts and a temporary ERP."""
import os
from pathlib import Path
import secrets
import sys
import tempfile
from threading import Thread
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server


def run(browser, origin):
    errors = []

    def open_workspace(path):
        page = browser.new_page(viewport={'width': 1440, 'height': 900})
        page.set_default_timeout(7000)
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('response', lambda r: errors.append((r.url, r.status)) if r.status >= 400 else None)
        page.goto(origin + '/#/' + path)
        return page

    def button(scope, name):
        return scope.get_by_role('button', name=name, exact=True)

    def login(page, password):
        page.get_by_label('账号', exact=True).fill('staff')
        page.get_by_label('密码', exact=True).fill(password)
        button(page, '登录').click()
        expect(page.locator('.account-menu')).to_be_visible()

    admin = open_workspace('home')
    secret = secrets.token_urlsafe(18)
    admin.get_by_label('密码', exact=True).fill(secret)
    admin.get_by_label('确认密码').fill(secret)
    button(admin, '创建管理员并进入').click()
    button(admin, '扩展配对').click()
    pairing = admin.get_by_role('dialog', name='连接采集扩展')
    button(pairing, '生成新配对码').click()
    expect(button(pairing, '复制配对码')).to_be_visible()
    button(pairing, '撤销配对').click()
    admin.locator('.el-message-box__btns .el-button--primary').click()
    expect(pairing).not_to_be_visible()
    admin.get_by_text('系统设置', exact=True).click()
    admin.get_by_role('menuitem', name='账号与权限').click()
    expect(admin.get_by_text('当前账号', exact=True)).to_be_visible()
    expect(button(admin, '停用')).to_have_count(0)
    button(admin, '新增账号').click()
    form = admin.get_by_role('dialog', name='新增账号')
    password = secrets.token_urlsafe(18)
    form.get_by_label('账号', exact=True).fill('staff')
    expect(form).to_contain_text('未选择店铺')
    form.locator('.shop-picker').click()
    admin.get_by_role('option', name='东店 · 201').click()
    admin.keyboard.press('Escape')
    form.get_by_label('初始密码').fill(password)
    form.get_by_label('确认密码').fill(password)
    button(form, '创建账号').click()
    row = admin.get_by_role('row').filter(has_text='staff')
    expect(row).to_contain_text('只读')
    expect(row).to_contain_text('东店')
    expect(row).not_to_contain_text('西店')
    admin.set_viewport_size({'width': 390, 'height': 844})
    expect(button(row, '重置密码')).to_be_visible()
    assert admin.locator('.erp-workspace').evaluate('(el) => el.scrollWidth <= el.clientWidth')
    admin.set_viewport_size({'width': 1440, 'height': 900})
    assert admin.request.post(origin + '/api/products/collect',
                              data={'platform': 'manual', 'title': '虚构商品'}).status == 200

    admin.get_by_role('menuitem', name='采集箱').click()
    admin.locator('.el-table__row').filter(has_text='虚构商品').locator('.el-checkbox').click()
    button(admin, '分配店铺').click()
    assign = admin.get_by_role('dialog', name='分配店铺')
    assign.locator('.el-select').click()
    admin.get_by_role('option', name='东店 · 201').click()
    button(assign, '确认分配').click()
    expect(assign).not_to_be_visible()
    assert admin.request.post(origin + '/api/products/collect',
                              data={'platform': 'manual', 'title': '其他店铺商品', 'storeId': '202'}).status == 200
    admin.get_by_role('menuitem', name='账号与权限').click()

    staff = open_workspace('accounts')
    login(staff, password)
    expect(staff).to_have_url(origin + '/#/home')
    expect(staff.get_by_text('系统设置', exact=True)).to_have_count(0)
    expect(button(staff, '扩展配对')).to_have_count(0)
    staff.keyboard.press('Control+k')
    expect(staff.get_by_role('option', name='账号与权限')).to_have_count(0)
    staff.keyboard.press('Escape')
    staff.get_by_role('menuitem', name='采集箱').click()
    expect(button(staff, '新建商品')).to_have_count(0)
    button(staff, '查看详情').click()
    expect(staff.locator('.detail-summary')).to_contain_text('虚构商品')
    staff.keyboard.press('Escape')
    staff.goto(origin + '/#/collect/edit/denied')
    expect(staff).to_have_url(origin + '/#/home')
    staff.get_by_role('menuitem', name='仓库管理').click()
    expect(staff.get_by_text('Ozon 店铺仓库')).to_be_visible()
    expect(button(staff, '从 Ozon 同步仓库')).to_have_count(0)

    button(row, '编辑').click()
    form = admin.get_by_role('dialog', name='编辑账号')
    form.locator('.el-select').first.click()
    admin.get_by_role('option', name='运营', exact=True).click()
    button(form, '保存').click()
    expect(row).to_contain_text('运营')
    staff.reload()
    login(staff, password)
    expect(button(staff, '从 Ozon 同步仓库')).to_be_visible()
    staff.get_by_role('menuitem', name='店铺管理').click()
    expect(staff.get_by_text('Ozon 店铺列表')).to_be_visible()
    expect(button(staff, '添加店铺')).to_have_count(0)
    staff.get_by_role('menuitem', name='采集箱').click()
    expect(button(staff, '编辑')).to_be_visible()
    expect(button(staff, '新建商品')).to_be_visible()
    staff.locator('.account-menu').click()
    staff.get_by_text('修改密码', exact=True).click()
    form = staff.get_by_role('dialog', name='修改密码')
    form.get_by_label('当前密码').fill(password)
    password = secrets.token_urlsafe(18)
    form.get_by_label('新密码', exact=True).fill(password)
    form.get_by_label('确认新密码').fill(password)
    button(form, '保存并重新登录').click()
    login(staff, password)
    button(row, '停用').click()
    admin.locator('.el-message-box__btns .el-button--primary').click()
    expect(row).to_contain_text('已停用')
    staff.reload()
    expect(button(staff, '登录')).to_be_visible()
    button(row, '重置密码').click()
    form = admin.get_by_role('dialog', name='重置密码 · staff')
    password = secrets.token_urlsafe(18)
    form.get_by_label('新密码', exact=True).fill(password)
    form.get_by_label('确认新密码').fill(password)
    button(form, '确认重置').click()
    expect(form).not_to_be_visible()
    button(row, '启用').click()
    admin.locator('.el-message-box__btns .el-button--primary').click()
    expect(row).to_contain_text('正常')
    login(staff, password)
    button(admin, '角色管理').click()
    button(admin, '新增角色').click()
    form = admin.get_by_role('dialog', name='新增角色')
    form.get_by_label('角色名称').fill('调价专员')
    form.get_by_text('修改售价', exact=True).click()
    expect(form.get_by_role('checkbox', name='查看在线商品')).to_be_checked()
    button(form, '保存角色').click()
    expect(admin.locator('.role-list')).to_contain_text('调价专员')
    button(admin.locator('.roles'), '账号与权限').click()
    button(row, '编辑').click()
    form = admin.get_by_role('dialog', name='编辑账号')
    form.locator('.el-select').first.click()
    admin.get_by_role('option', name='调价专员').click()
    button(form, '保存').click()
    expect(row).to_contain_text('调价专员')
    staff.reload()
    login(staff, password)
    expect(staff.locator('.account-menu')).to_contain_text('调价专员')
    expect(staff.get_by_role('menuitem', name='采集箱')).to_have_count(0)
    expect(staff.get_by_role('menuitem', name='销售统计')).to_have_count(0)
    staff.get_by_role('menuitem', name='在线商品').click()
    expect(staff.get_by_text('售价（点击快改）', exact=True)).to_be_visible()
    expect(staff.get_by_text('库存（点击快改）', exact=True)).to_have_count(0)
    expect(button(staff, '单条同步')).to_have_count(0)
    expect(staff.get_by_text('西店商品')).to_have_count(0)
    expect(staff.get_by_text('东店商品')).to_be_visible()
    button(admin, '操作日志').click()
    expect(admin.locator('.logs')).to_contain_text('保存角色')
    admin.get_by_placeholder('搜索账号、操作、对象或路径').fill('调价专员')
    button(admin, '查询').click()
    expect(admin.locator('.logs')).to_contain_text('调整账号')
    expect(admin.locator('.logs')).not_to_contain_text('重置密码')
    assert not errors, errors


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from app import create_app
    with (patch('services.scheduler_service.init_scheduler'),
          patch('services.category_sync_service.init_sync_on_startup'),
          patch('app._start_publish_status_poller'),
          patch('services.publish_service.PublishService.recover_stuck_tasks')):
        app = create_app()
    from models.account import Store
    from models.online_product import OnlineProduct
    for remote, name in [('201', '东店'), ('202', '西店')]:
        shop = Store.create(remote, name)
        OnlineProduct.upsert({'store_id': shop['id'], 'ozon_product_id': '77', 'title': name + '商品'})
    with make_server('127.0.0.1', 0, app, threaded=True) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
        try:
            run(browser, f'http://127.0.0.1:{server.server_port}')
        finally:
            browser.close()
            server.shutdown()
    print('Permissions browser checks passed')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as data:
        os.environ.update(YUN_ERP_DEMO='0', YUN_ERP_DATA_DIR=data)
        main()
