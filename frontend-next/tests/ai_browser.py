"""Check AI tools against a temporary ERP with local provider fixtures."""
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
from threading import Thread
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server


def run(page, origin, product_id, chat, images):
    errors = []
    page.set_default_timeout(7000)
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('response', lambda r: errors.append((r.url, r.status)) if r.status >= 400 else None)

    def button(scope, name):
        return scope.get_by_role('button', name=name, exact=True)

    def visit(path):
        page.evaluate('path => { location.hash = path }', '/' + path)

    def language(name):
        page.locator('.language-switch').click()
        page.get_by_role('menuitem', name=name, exact=True).click()

    page.goto(origin + '/#/home')
    secret = secrets.token_urlsafe(18)
    page.get_by_label('密码', exact=True).fill(secret)
    page.get_by_label('确认密码').fill(secret)
    button(page, '创建管理员并进入').click()
    expect(page.locator('.account-menu')).to_be_visible()

    visit('model-manage')
    title_template = page.get_by_role('tabpanel', name='商品标题').locator('textarea').last
    title_template.fill('Write {language}: {text}')
    button(page, '本地预览').click()
    preview = page.get_by_role('dialog', name='本地预览')
    expect(preview.locator('pre').last).to_contain_text('Write ru: ')
    chat.assert_not_called()
    page.keyboard.press('Escape')
    expect(preview).not_to_be_visible()
    provider = page.locator('.provider-card').filter(has_text='自定义')
    button(provider, '配置密钥').click()
    dialog = page.get_by_role('dialog')
    for i, value in enumerate(['https://mock.invalid/v1', 'test-chat', 'test-secret']):
        dialog.locator('input').nth(i).fill(value)
    button(dialog, '测试连接').click()
    expect(page.locator('.el-message--success')).to_contain_text('连接测试成功')
    button(dialog, '保存配置').click()
    expect(provider).to_contain_text('当前使用')
    expect(title_template).to_have_value('Write {language}: {text}')
    page.get_by_role('tab', name='商品描述', exact=True).click()
    button(page, '重置当前模板').click()
    with page.expect_response('**/api/ai/prompts/reset'):
        page.locator('.el-message-box:visible .el-button--primary').click()
    expect(page.locator('.prompt-actions')).to_contain_text('有未保存修改')
    page.get_by_role('tab', name='商品标题', exact=True).click()
    expect(title_template).to_have_value('Write {language}: {text}')
    with page.expect_response('**/api/ai/prompts'):
        button(page, '保存全部提示词').click()
    expect(page.locator('.prompt-actions')).not_to_contain_text('有未保存修改')

    visit('ai-write')
    expect(page.locator('.provider-status')).to_contain_text('test-chat')
    page.get_by_text('自定义', exact=True).last.click()
    page.get_by_label('自定义指令').fill('List three features')
    page.get_by_label('源商品信息').fill('Cup 500 ml')
    button(page, '开始生成').click()
    expect(page.locator('.ai-grid textarea').last).to_have_value('Кружка 500 мл')
    user = json.loads(chat.call_args.args[0].data)['messages'][1]['content']
    assert 'List three features' in user and 'Cup 500 ml' in user
    language('English')
    expect(page.locator('.ai-grid textarea').last).to_have_value('Кружка 500 мл')
    language('简体中文')

    visit('collect/edit/' + product_id)
    title = page.locator('.title-input-row input')
    expect(title).to_have_value('Cup 500 ml')
    for apply in (False, True):
        button(page, 'AI 生成').click()
        draft = page.get_by_role('dialog', name='商品标题')
        button(draft, '开始生成').click()
        suggestion = draft.locator('textarea').last
        expect(suggestion).to_have_value('Кружка 500 мл')
        assert json.loads(chat.call_args.args[0].data)['messages'][1]['content'] == 'Write ru: Cup 500 ml'
        if apply:
            suggestion.fill('x' * 201)
            expect(button(draft, '应用到草稿')).to_be_disabled()
            suggestion.fill('Кружка 500 мл')
        button(draft, '应用到草稿' if apply else '取消').click()
        expect(draft).not_to_be_visible()
        expect(title).to_have_value('Кружка 500 мл' if apply else 'Cup 500 ml')
    assert page.request.get(origin + '/api/products/' + product_id).json()['data']['title'] == 'Cup 500 ml'

    # A category suggestion must be accepted and saved explicitly.
    tree = [{'category_name': 'Home', 'children': [{
        'category_name': 'Kitchen', 'description_category_id': 7,
        'children': [{'type_id': 9, 'type_name': 'Cups'}],
    }]}]
    match = {'matched': True, 'confidence': 'high', 'description_category_id': 7, 'type_id': 9}
    chat.return_value.__enter__.return_value.read.return_value = json.dumps({
        'choices': [{'message': {'content': json.dumps(match)}}],
    }).encode()
    page.route('**/api/categories/attributes?*', lambda route: route.fulfill(json={'code': 200, 'data': []}))
    with patch('services.ozon_api.get_category_tree_bilingual', return_value=tree):
        button(page, 'AI 智能匹配').click()
        prompt = page.locator('.el-message-box:visible')
        prompt.locator('input').fill('Kitchen > Cups')
        prompt.locator('.el-button--primary').click()
        confirm = prompt.filter(has_text='确认使用推荐类目')
        expect(confirm).to_contain_text('Home > Kitchen > Cups')
        expect(page.locator('.cat-selector-row')).not_to_contain_text('Home > Kitchen > Cups')
        with page.expect_response('**/api/categories/attributes?*'):
            button(confirm, '应用到草稿').click()
    expect(page.locator('.cat-selector-row')).to_contain_text('Home > Kitchen > Cups')
    with page.expect_response('**/api/products/' + product_id):
        page.keyboard.press('Control+s')
    saved = page.request.get(origin + '/api/products/' + product_id).json()['data']
    assert saved['categoryMatch']['sourceCategory'] == 'Kitchen > Cups'
    assert saved['categoryMatch']['type_id'] == saved['typeId'] == 9

    visit('ai-image')
    page.get_by_label('画面提示词').fill('White background')
    language('Русский')
    button(page, 'Создать и сохранить в галерею').click()
    expect(page.locator('.gen-card img')).to_be_visible()
    assert images.call_args.kwargs['json']['prompt'] == 'White background'
    link = page.locator('.gen-card a').get_attribute('href')
    assert link.startswith('/api/gallery/files/') and page.request.get(origin + link).ok
    assert not errors, errors


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from app import create_app
    from models.product import Product
    with (patch('services.scheduler_service.init_scheduler'),
          patch('services.category_sync_service.init_sync_on_startup'),
          patch('app._start_publish_status_poller'),
          patch('services.publish_service.PublishService.recover_stuck_tasks')):
        app = create_app()
    product = Product.create({'title': 'Cup 500 ml', 'platform': 'manual'})
    with (make_server('127.0.0.1', 0, app, threaded=True) as server, sync_playwright() as pw,
          patch('urllib.request.urlopen') as chat, patch('routes.gallery_routes.requests.post') as images):
        chat.return_value.__enter__.return_value.read.return_value = json.dumps({
            'choices': [{'message': {'content': 'Кружка 500 мл'}}],
        }).encode()
        images.return_value.status_code = 200
        images.return_value.json.return_value = {'data': [{
            'b64_json': 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
        }]}
        Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
        try:
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            run(page, f'http://127.0.0.1:{server.server_port}', product['id'], chat, images)
        finally:
            browser.close()
            server.shutdown()
    print('AI browser checks passed')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as data:
        os.environ.update(YUN_ERP_DEMO='0', YUN_ERP_DATA_DIR=data,
                          AI_PROVIDER='', DEEPSEEK_API_KEY='', QWEN_API_KEY='')
        main()
