// Modified by Yun-ERP maintainers for the local, authenticated community edition.
/**
 * YunERP 扩展 - options 设置页逻辑
 */
;(function () {
  'use strict';

  const G = window.YunERP;
  const Config = G.core.Config;
  const ApiClient = G.core.ApiClient;

  const DEFAULTS = {
    apiBaseUrl: 'http://localhost:5000',
    blackPriceRatio: 0.95,
    profitMargin: 1.3,
    oldPriceRatio: 1.2,
    defaultCurrency: 'CNY',
    shippingRate: 80,
    volumetricDivisor: 5000,
    returnRate: 0,
    lossRate: 0,
    packagingFee: 0,
  };

  const FIELDS = ['apiBaseUrl', 'blackPriceRatio', 'profitMargin',
    'oldPriceRatio', 'defaultCurrency', 'shippingRate', 'volumetricDivisor',
    'returnRate', 'lossRate', 'packagingFee'];

  /** 加载设置 */
  async function loadSettings() {
    const settings = await Config.getSettings();
    FIELDS.forEach(function (key) {
      const el = document.getElementById(key);
      if (el) {
        const val = settings[key] !== undefined ? settings[key] : DEFAULTS[key];
        el.value = val;
      }
    });
    const { yunPair } = await chrome.storage.session.get('yunPair');
    if (yunPair && yunPair.base === Config.normalizeApiBase(settings.apiBaseUrl)) {
      document.getElementById('pairToken').value = yunPair.token;
    }
    await loadSystemRate();
  }

  function pairedGet(base, path) {
    if (!base) throw new Error('请先设置本机地址');
    const token = document.getElementById('pairToken').value.trim();
    return fetch(base + path, {
      headers: { 'X-API-Token': token }, credentials: 'omit', redirect: 'error'
    });
  }

  async function loadSystemRate() {
    const base = Config.normalizeApiBase(document.getElementById('apiBaseUrl').value);
    document.getElementById('exchangeSettingsLink').href = base ? base + '/#/exchange-rate' : '#';
    const input = document.getElementById('exchangeRate');
    input.value = '';
    if (!document.getElementById('pairToken').value.trim()) {
      input.placeholder = '请先配对本机 ERP';
      return;
    }
    try {
      const response = await pairedGet(base, '/api/exchange_rate');
      const json = await response.json();
      if (json.code !== 200 || !(json.data?.rate > 0)) throw new Error('汇率不可用');
      input.value = json.data.rate;
    } catch {
      input.placeholder = '请检查系统连接或重新配对';
    }
  }

  /** 保存设置 */
  async function saveSettings() {
    const patch = {};
    // 只允许连接本机服务
    const baseEl = document.getElementById('apiBaseUrl');
    if (baseEl) {
      const normalized = Config.normalizeApiBase(baseEl.value);
      if (!normalized) {
        showToast('后端地址不合法：只支持本机 HTTP 或 HTTPS 地址', 'error');
        return;
      }
      baseEl.value = normalized;
    }
    FIELDS.forEach(function (key) {
      const el = document.getElementById(key);
      if (el) {
        let val = el.value;
        if (el.type === 'number') {
          val = parseFloat(val) || 0;
        }
        patch[key] = val;
      }
    });
    const token = document.getElementById('pairToken').value.trim();
    if (token) await chrome.storage.session.set({ yunPair: { base: patch.apiBaseUrl, token } });
    else await chrome.storage.session.remove('yunPair');
    await Config.setSettings(patch);
    Config.invalidateCache();
    showToast('设置已保存', 'success');
    await loadSystemRate();
  }

  /** 测试连接 */
  async function testConnection() {
    const normalized = Config.normalizeApiBase(document.getElementById('apiBaseUrl').value);
    if (!normalized) {
      showToast('后端地址不合法：只支持本机 HTTP 或 HTTPS 地址', 'error');
      return;
    }
    const base = normalized;
    try {
      const resp = await pairedGet(base, '/api/config/pricing');
      if (resp.ok) {
        const json = await resp.json();
        showToast('连接成功', 'success');
        // 同步后端定价配置到表单
        if (json && json.data) {
          const d = json.data;
          if (d.exchange_rate_cny_to_rub != null) document.getElementById('exchangeRate').value = d.exchange_rate_cny_to_rub;
          if (d.profitMargin != null) document.getElementById('profitMargin').value = d.profitMargin;
          if (d.oldPriceRatio != null) document.getElementById('oldPriceRatio').value = d.oldPriceRatio;
          if (d.defaultCurrency) document.getElementById('defaultCurrency').value = d.defaultCurrency;
          if (d.shipping_rate_per_kg != null) document.getElementById('shippingRate').value = d.shipping_rate_per_kg;
          if (d.volumetric_divisor != null) document.getElementById('volumetricDivisor').value = d.volumetric_divisor;
          if (d.return_rate != null) document.getElementById('returnRate').value = d.return_rate;
          if (d.loss_rate != null) document.getElementById('lossRate').value = d.loss_rate;
          if (d.packaging_fee != null) document.getElementById('packagingFee').value = d.packaging_fee;
        }
      } else {
        showToast('连接失败：HTTP ' + resp.status, 'error');
      }
    } catch (e) {
      showToast('连接失败：' + e.message, 'error');
    }
  }

  /** 重置默认 */
  function resetDefaults() {
    if (!confirm('确定重置为默认设置？')) return;
    FIELDS.forEach(function (key) {
      const el = document.getElementById(key);
      if (el) el.value = DEFAULTS[key];
    });
    document.getElementById('pairToken').value = '';
    showToast('已重置为默认（需点保存生效）', 'success');
  }

  function showToast(msg, type) {
    const el = document.getElementById('toast');
    el.textContent = msg;
    el.className = 'toast show ' + (type || 'success');
    setTimeout(function () { el.className = 'toast'; }, 2500);
  }

  // 初始化
  loadSettings();
  document.getElementById('btnSave').addEventListener('click', saveSettings);
  document.getElementById('apiBaseUrl').addEventListener('change', function () {
    document.getElementById('pairToken').value = '';
    loadSystemRate();
  });
  document.getElementById('btnTest').addEventListener('click', testConnection);
  document.getElementById('btnReset').addEventListener('click', resetDefaults);
})();
