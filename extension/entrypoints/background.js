// Modified by Yun-ERP maintainers for the local, authenticated community edition.
/**
 * YunERP 扩展 - Service Worker（消息中枢）
 * 职责：
 *  1. 跨 tab 借权：把 CROSS_TAB_OZON_REQUEST 转发给 seller.ozon.ru 标签页
 *  3. 标签页管理：CHECK_SELLER_TAB / REFRESH_SELLER_TAB
 *  4. 采集任务分发：COLLECT_PRODUCT（转发给当前 active tab）
 *  5. 命令快捷键：collect-product / quick-publish
 *
 * 不依赖任何毛子云端，直连本地 YunERP 后端
 */
;(function () {
  'use strict';

  // ===== 常量 =====
  const SELLER_OZON_URL = 'https://seller.ozon.ru/';
  const MSG = {
    CROSS_TAB_OZON_REQUEST: 'CROSS_TAB_OZON_REQUEST',
    CHECK_SELLER_TAB: 'CHECK_SELLER_TAB',
    TEST_SELLER_TAB_COMMUNICATION: 'TEST_SELLER_TAB_COMMUNICATION',
    REFRESH_SELLER_TAB: 'REFRESH_SELLER_TAB',
    OZON_SKU_API_REQUEST: 'OZON_SKU_API_REQUEST',
    COLLECT_PRODUCT: 'COLLECT_PRODUCT',
    PING_TEST: 'PING_TEST',
  };

  // ===== Tab 查询 =====

  /** 查找 seller.ozon.ru 标签页 */
  async function findSellerTab() {
    try {
      const tabs = await chrome.tabs.query({ url: 'https://seller.ozon.ru/*' });
      return tabs && tabs.length > 0 ? tabs[0] : null;
    } catch (e) {
      return null;
    }
  }

  /** 检查 seller.ozon.ru 是否打开 */
  async function checkSellerTab() {
    const tab = await findSellerTab();
    return { hasSellerTab: !!tab, tabId: tab ? tab.id : null };
  }

  // ===== 跨 tab 借权 =====

  /**
   * 向 seller.ozon.ru 标签页转发请求
   * seller-bridge.js 在 seller.ozon.ru 页面监听 SELLER_BRIDGE_REQUEST 消息
   */
  async function crossTabOzonRequest(message, sender) {
    const tab = await findSellerTab();
    if (!tab) {
      return {
        success: false,
        error: 'NO_SELLER_TAB',
        message: '未打开 seller.ozon.ru，请先打开并登录',
      };
    }
    try {
      const resp = await chrome.tabs.sendMessage(tab.id, {
        type: 'SELLER_BRIDGE_REQUEST',
        sku: message.sku,
        apiType: message.apiType,
        requestId: message.requestId,
      });
      return resp || { success: false, error: 'NO_RESPONSE' };
    } catch (e) {
      return { success: false, error: 'BRIDGE_INJECT_FAILED', message: e.message };
    }
  }

  // 不接受来自页面的服务地址、凭证或任意请求头。配对信息仅保存在浏览器会话中。
  const inflight = new Map();
  const routes = {
    GET: /^\/api\/(?:shops\/lists|watermark\/templates|exchange_rate|config\/pricing|categories|selection\/rules|publish\/[\w-]+\/status)$/,
    POST: /^\/api\/(?:products\/(?:collect|favorite\/toggle)|pricing\/(?:calculate|profit)|publish|ozon\/sku_data(?:\/batch_get)?|selection\/rules(?:\/[\w-]+\/toggle)?)$/,
    PUT: /^\/api\/(?:config\/pricing|selection\/rules\/[\w-]+)$/,
    DELETE: /^\/api\/selection\/rules\/[\w-]+$/,
  };

  async function erpRequest(message, key) {
    const { method, path, body } = message;
    if (!Object.hasOwn(routes, method) || typeof path !== 'string' || !routes[method].test(path)) {
      return { code: 403, msg: '不支持的扩展接口' };
    }
    const ctrl = new AbortController();
    inflight.set(key, ctrl);
    const timeout = Math.min(60000, Math.max(1000, Number(message.timeout) || 10000));
    const timer = setTimeout(() => ctrl.abort('timeout'), timeout);
    try {
      const { yunPair } = await chrome.storage.session.get('yunPair');
      if (!yunPair?.token) return { code: 401, msg: '请先在扩展选项中配对' };
      const base = new URL(yunPair.base);
      if (!['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname) ||
          !['http:', 'https:'].includes(base.protocol) || base.origin !== yunPair.base) {
        return { code: 403, msg: '仅支持本机 ERP 地址' };
      }
      const res = await fetch(base.origin + path, {
        method, credentials: 'omit', redirect: 'error', signal: ctrl.signal,
        headers: { 'Content-Type': 'application/json', 'X-API-Token': yunPair.token },
        body: body == null ? undefined : JSON.stringify(body),
      });
      return await res.json();
    } catch {
      if (ctrl.signal.aborted) {
        return ctrl.signal.reason === 'timeout'
          ? { code: -1, errorType: 'timeout', msg: '连接本机 ERP 超时' }
          : { code: -1, errorType: 'aborted', msg: '操作已取消' };
      }
      return { code: -1, errorType: 'network', msg: '请确认本机 ERP 已启动并检查扩展权限' };
    } finally {
      clearTimeout(timer);
      inflight.delete(key);
    }
  }

  // ===== 消息路由 =====

  chrome.runtime.onMessage.addListener(function (message, sender, sendResponse) {
    if (!message || !message.type) {
      sendResponse({ success: false, error: 'INVALID_MESSAGE' });
      return false;
    }

    const type = message.type;
    if (type === 'ERP_REQUEST' || type === 'ERP_CANCEL') {
      if (sender.id !== chrome.runtime.id || typeof message.id !== 'string') return false;
      const key = [sender.tab?.id, sender.frameId, message.id].join(':');
      if (type === 'ERP_CANCEL') {
        inflight.get(key)?.abort();
        sendResponse({ ok: true });
        return false;
      }
      erpRequest(message, key).then(sendResponse);
      return true;
    }

    if (type === MSG.CHECK_SELLER_TAB) {
      checkSellerTab().then(sendResponse);
      return true;
    }

    if (type === MSG.TEST_SELLER_TAB_COMMUNICATION) {
      findSellerTab().then(function (tab) {
        if (!tab) {
          sendResponse({ success: false, error: 'NO_SELLER_TAB' });
          return;
        }
        chrome.tabs.sendMessage(tab.id, { type: 'PING' }).then(function (resp) {
          sendResponse({ success: true, tabId: tab.id, pong: resp });
        }).catch(function (e) {
          sendResponse({ success: false, error: e.message });
        });
      });
      return true;
    }

    if (type === MSG.REFRESH_SELLER_TAB) {
      findSellerTab().then(function (tab) {
        if (tab) chrome.tabs.reload(tab.id);
        sendResponse({ success: !!tab });
      });
      return true;
    }

    if (type === MSG.CROSS_TAB_OZON_REQUEST) {
      crossTabOzonRequest(message, sender).then(sendResponse);
      return true;
    }

    if (type === MSG.OZON_SKU_API_REQUEST) {
      // 直接调用 seller.ozon.ru API（不需要跨 tab，但需要 cookie）
      // 当前未使用，保留通道
      sendResponse({ success: false, error: 'NOT_IMPLEMENTED' });
      return false;
    }

    if (type === MSG.COLLECT_PRODUCT) {
      // 转发给当前 active tab 的 scanner
      chrome.tabs.query({ active: true, currentWindow: true }, function (tabs) {
        if (tabs && tabs[0]) {
          chrome.tabs.sendMessage(tabs[0].id, {
            type: 'TRIGGER_COLLECT',
            payload: message.payload || {},
          }).then(function (resp) {
            sendResponse(resp || { success: false });
          }).catch(function (e) {
            sendResponse({ success: false, error: e.message });
          });
        } else {
          sendResponse({ success: false, error: 'NO_ACTIVE_TAB' });
        }
      });
      return true;
    }

    if (type === MSG.PING_TEST) {
      sendResponse({ success: true, pong: Date.now() });
      return false;
    }

    // 未知消息
    sendResponse({ success: false, error: 'UNKNOWN_TYPE', type: type });
    return false;
  });

  // ===== 快捷命令 =====

  chrome.commands.onCommand.addListener(function (command) {
    if (command === 'collect-product') {
      chrome.tabs.query({ active: true, currentWindow: true }, function (tabs) {
        if (tabs && tabs[0]) {
          chrome.tabs.sendMessage(tabs[0].id, { type: 'TRIGGER_COLLECT' });
        }
      });
    } else if (command === 'quick-publish') {
      chrome.tabs.query({ active: true, currentWindow: true }, function (tabs) {
        if (tabs && tabs[0]) {
          chrome.tabs.sendMessage(tabs[0].id, { type: 'TRIGGER_PUBLISH' });
        }
      });
    }
  });

  // ===== 安装/更新事件 =====

  chrome.runtime.onInstalled.addListener(function (details) {
    if (details.reason === 'install') {
      console.log('[YunERP] 扩展已安装 v3.0.0');
    } else if (details.reason === 'update') {
      console.log('[YunERP] 扩展已更新到 v3.0.0');
    }
  });

  console.log('[YunERP] Service Worker 已启动');
})();
