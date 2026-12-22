"""本机工作台的功能权限。白名单匹配 Flask 实际选中的路由和请求方法。"""

ROLES = ('admin', 'operator', 'viewer')


# 只有此清单内的业务能力可分配。管理、配对、日志和配置始终保留给内置管理员。
LABELS = {'admin': '管理员', 'operator': '运营', 'viewer': '只读'}
CATALOG = {
    'products.read': '查看采集箱', 'products.write': '新增与编辑商品', 'products.delete': '删除商品',
    'publish.read': '查看上架记录', 'publish.submit': '上架、重提与复核', 'publish.delete': '删除上架记录',
    'online.read': '查看在线商品', 'online.sync': '同步在线商品', 'online.price': '修改售价',
    'online.stock': '修改库存', 'online.delete': '移除在线商品',
    'warehouses.read': '查看仓库', 'warehouses.sync': '同步仓库',
    'sales.read': '查看销售统计', 'sales.sync': '同步销量',
    'orders.read': '查看订单', 'orders.sync': '同步订单', 'orders.write': '维护订单备注',
    'finance.read': '查看结算与利润', 'finance.write': '同步流水与维护订单成本',
}
REQUIRES = {key: [key.split('.')[0] + '.read'] for key in CATALOG if not key.endswith('.read')}
REQUIRES['publish.submit'].append('products.read')
REQUIRES['finance.read'] = ['orders.read']
REQUIRES['finance.write'].append('orders.read')


def permissions_for(role, demo, custom=None):
    if role not in ROLES:
        return ()
    grants = ['workspace.read']
    if not demo:
        grants.append('password.change')
    if demo or (custom is None and role == 'viewer'):
        grants.extend(key for key in CATALOG if key.endswith('.read') and not (demo and key == 'sales.read'))
    elif custom is not None:
        grants.extend(key for key in CATALOG if key in custom)
    else:
        grants.extend(CATALOG)
        if role == 'admin':
            grants.append('admin.manage')
    if demo or (custom is None and role != 'admin'):
        grants = [key for key in grants if not key.startswith('finance.') and not (demo and key.startswith('orders.'))]
    if not demo and set(grants).intersection({'products.read', 'publish.read', 'online.read'}):
        grants.append('media.read')
    return tuple(grants)


# 每项能力显式绑定到方法和路由，新增接口默认仅管理员可用。
RULES = {
    'workspace.read': ['GET /api/dashboard/stats', 'GET /api/notices', 'GET /api/stores', 'POST /api/auth/logout',
                       'GET /api/tasks', 'GET /api/tasks/batches/<batch_id>',
                       'GET /api/messages', 'POST /api/messages',
                       'POST /api/tasks/batches/<batch_id>/<action>'],
    'orders.read': ['GET /api/orders'],
    'orders.sync': ['POST /api/orders/sync', 'POST /api/orders/batches'],
    'orders.write': ['PUT /api/orders/<int:order_id>/note'],
    'finance.read': ['GET /api/finance'],
    'finance.write': ['POST /api/finance/sync', 'PUT /api/orders/<int:order_id>/cost',
                      'POST /api/finance/batches', 'POST /api/finance/reconcile', 'POST /api/finance/assign', 'PUT /api/finance/sku-costs',
                      'PUT /api/orders/<int:order_id>/actuals'],
    'password.change': ['PUT /api/auth/password'],
    'media.read': ['GET /api/image_proxy', 'GET /uploads/<path:filename>', 'GET /api/gallery/files/<path:filename>'],
    'products.read': ['GET /api/products', 'GET /api/products/stats', 'GET /api/products/<product_id>'],
    'products.write': [
        'GET /api/categories', 'GET /api/categories/attributes', 'GET /api/categories/attribute-values/options',
        'GET /api/rich_content/editor', 'GET /api/rich_content/template/<template_type>',
        'POST /api/products/collect', 'POST /api/images/upload', 'POST /api/categories/ai-match',
        'POST /api/ai/generate', 'PUT /api/products/<product_id>',
    ],
    'products.delete': ['POST /api/products/batch/delete', 'DELETE /api/products/<product_id>'],
    'publish.read': ['GET /api/publish-records', 'GET /api/publish-records/stats'],
    'publish.submit': [
        'POST /api/publish/preflight', 'POST /api/publish/<task_id>/retry',
        'GET /api/publish/<task_id>/status', 'POST /api/publish', 'POST /api/publish-records/<record_id>/submit',
        'POST /api/publish-records/<record_id>/refresh', 'POST /api/publish-records/batch/submit',
    ],
    'publish.delete': ['POST /api/publish-records/batch/delete', 'DELETE /api/publish-records/<record_id>'],
    'online.read': ['GET /api/online-products', 'GET /api/online-products/stats'],
    'online.sync': ['POST /api/online-products/sync', 'POST /api/online-products/<int:item_id>/sync'],
    'online.price': ['PUT /api/online-products/<int:item_id>/price', 'POST /api/online-products/batches/price',
                     'GET /api/online-products/price-limits'],
    'online.stock': ['GET /api/online-products/<int:item_id>/warehouse-stocks',
                     'PUT /api/online-products/<int:item_id>/stock', 'POST /api/online-products/batches/stock'],
    'online.delete': ['DELETE /api/online-products/<int:item_id>'],
    'warehouses.read': ['GET /api/warehouses'],
    'warehouses.sync': ['POST /api/warehouses/sync'],
    'sales.read': ['GET /api/sales/stats'],
    'sales.sync': ['POST /api/sales/sync'],
}
_REQUIRED = {rule: grant for grant, rules in RULES.items() for rule in rules}

_EXTENSION = {
    'GET': {
        '/api/config/pricing', '/api/categories', '/api/shops/lists', '/api/publish/<task_id>/status',
        '/api/selection/rules', '/api/watermark/templates', '/api/exchange_rate',
    },
    'POST': {
        '/api/pricing/calculate', '/api/pricing/profit', '/api/products/collect',
        '/api/products/favorite/toggle', '/api/publish', '/api/ozon/sku_data',
        '/api/ozon/sku_data/batch_get', '/api/selection/rules', '/api/selection/rules/<int:rule_id>/toggle',
    },
    'PUT': {'/api/config/pricing', '/api/selection/rules/<int:rule_id>'},
    'DELETE': {'/api/selection/rules/<int:rule_id>'},
}


def allows(grants, scope, method, rule):
    if method == 'HEAD':
        method = 'GET'
    if scope == 'extension':
        return 'admin.manage' in grants and rule in _EXTENSION.get(method, ())
    if scope != 'web':
        return False
    return 'admin.manage' in grants or _REQUIRED.get(f'{method} {rule}') in grants
