/**
 * YunERP 扩展 - 利润计算器 + 定价工具抽屉
 * 两个 Tab：计算利润（给定售价算利润）/ 定价工具（反推建议售价）
 *
 * 入口：
 *   - window.__yunERPOpenProfitCalculator(params)  打开默认「计算利润」Tab
 *   - window.__yunERPOpenPricingTool(params)       打开默认「定价工具」Tab
 * 防重复注入标志：window.__yunERPProfitCalcLoaded
 */
;(function () {
  'use strict';

  const G = window.YunERP;
  if (!G) return;
  if (window.__yunERPProfitCalcLoaded) return;
  window.__yunERPProfitCalcLoaded = true;

  const Tokens = G.components.DesignTokens;
  const BaseComponent = G.components.BaseComponent;
  const ApiClient = G.core.ApiClient;
  const Config = G.core.Config;
  const utils = G.utils;

  /** localStorage 键 */
  const LS_PARAMS = 'yunERP-profit-calc-params';
  const LS_DRAWER_W = 'yunERP-drawer-width';

  /** 默认抽屉宽度 */
  const DEFAULT_WIDTH = 460;

  /** 物流模式 */
  const LOGISTICS_MODES = [
    { value: 'fbo',     label: 'FBO（ozon 仓）' },
    { value: 'fbs',     label: 'FBS（自配送）' },
    { value: 'realFBS', label: 'realFBS（真实 FBS）' },
  ];

  /** 默认参数 */
  const DEFAULT_PARAMS = {
    // 基础
    costCny: 0,
    weightG: 0,
    lengthMm: 0, widthMm: 0, heightMm: 0,
    logisticsMode: 'fbo',
    descriptionCategoryId: 0,
    typeId: 0,
    targetMargin: 25,           // 目标毛利率 %
    storeCurrency: 'RUB',
    displayCurrency: 'CNY',
    exchangeRate: null,         // CNY -> RUB
    // 跟卖价
    competitorPriceMin: 0,
    competitorPriceMax: 0,
    oldPriceRatio: 1.2,         // 划线价倍数
    competitorStrategy: 'in_range',
    // 计算利润 tab 专用
    sellPriceRub: 0,
    // 高级
    vatRate: 0,                 // VAT %
    incomeTaxRate: 0,           // 个税 %
    returnRate: 0,              // 退货率 %
    lossRate: 0,                // 损耗率 %
    packagingFee: 0,            // 包装费
    otherCost: 0,               // 其他成本
  };

  // Product values must never leak from a previous page through saved defaults.
  const PRODUCT_FIELDS = ['costCny', 'weightG', 'lengthMm', 'widthMm', 'heightMm',
    'descriptionCategoryId', 'typeId', 'sellPriceRub', 'competitorPriceMin', 'competitorPriceMax'];

  function productParams(product) {
    const p = product || {};
    const cny = String(p.currency || p.currencyCode || '').toUpperCase() === 'CNY';
    const weight = Number(p.weightValue || p.weight) || 0;
    return {
      costCny: Number(p.costCny) || (cny ? Number(p.sourcePrice || p.price) || 0 : 0),
      weightG: Number(p.weightG) || weight * (/^(kg|公斤|千克)$/i.test(p.weightUnit || '') ? 1000 : 1),
      lengthMm: Number(p.lengthMm || p.length) || 0,
      widthMm: Number(p.widthMm || p.width) || 0,
      heightMm: Number(p.heightMm || p.height) || 0,
      descriptionCategoryId: Number(p.descriptionCategoryId || p.description_category_id) || 0,
      typeId: Number(p.typeId || p.type_id) || 0,
      sellPriceRub: cny ? 0 : Number(p.price) || 0,
      competitorPriceMin: 0, competitorPriceMax: 0,
    };
  }

  /** 从 localStorage 读参数 */
  function loadParams() {
    try {
      const raw = localStorage.getItem(LS_PARAMS);
      if (!raw) return Object.assign({}, DEFAULT_PARAMS);
      const parsed = JSON.parse(raw);
      delete parsed.exchangeRate;
      PRODUCT_FIELDS.forEach(key => delete parsed[key]);
      if (!['CNY', 'RUB'].includes(parsed.displayCurrency)) delete parsed.displayCurrency;
      return Object.assign({}, DEFAULT_PARAMS, parsed);
    } catch (_) {
      return Object.assign({}, DEFAULT_PARAMS);
    }
  }

  /** 写参数到 localStorage */
  function saveParams(params) {
    try { const saved=Object.assign({},params);delete saved.exchangeRate;PRODUCT_FIELDS.forEach(key => delete saved[key]);localStorage.setItem(LS_PARAMS, JSON.stringify(saved)); }
    catch (_) {}
  }

  /** 读抽屉宽度 */
  function loadWidth() {
    try {
      const v = Number(localStorage.getItem(LS_DRAWER_W));
      return (v && v > 320 && v < 900) ? v : DEFAULT_WIDTH;
    } catch (_) { return DEFAULT_WIDTH; }
  }

  /** 写抽屉宽度 */
  function saveWidth(w) {
    try { localStorage.setItem(LS_DRAWER_W, String(w)); } catch (_) {}
  }

  /**
   * 利润计算器抽屉
   */
  class ProfitCalculator extends BaseComponent {
    constructor() {
      super();
      this.params = loadParams();
      this.activeTab = 'profit';  // 'profit' | 'pricing'
      this.advancedOpen = false;
      this.pricingConfig = null;
      this.drawerWidth = loadWidth();
      this.editedFields = new Set();
      this.calculationVersion = 0;
      this.lastCalculation = null;
      this.saving = false;
    }

    getHostId() { return 'yunerp-profit-calc-host'; }
    getHostPosition() { return { position: 'fixed', top: 0, right: 0, zIndex: Tokens.z.drawer }; }

    getStyles() {
      return `
        ${this.getCommonStyles()}
        .go-overlay {
          position: fixed; inset: 0; background: ${Tokens.color.bgOverlayLight};
          z-index: ${Tokens.z.drawer};
          animation: goFadeIn ${Tokens.animation.duration} ${Tokens.animation.easing};
        }
        .go-drawer {
          position: fixed; top: 0; right: 0;
          height: 100vh; height: 100dvh; width: ${this.drawerWidth}px; max-width: 100vw;
          background: ${Tokens.color.bgBase};
          box-shadow: ${Tokens.shadow.drawer};
          display: flex; flex-direction: column;
          z-index: ${Tokens.z.drawer};
          animation: goSlideIn ${Tokens.animation.duration} ${Tokens.animation.easing};
        }
        @keyframes goSlideIn { from { transform: translateX(60px); opacity: 0; } to { transform: translateX(0); opacity: 1; } }
        .go-resizer {
          position: absolute; top: 0; left: 0; width: 4px; height: 100%;
          background: ${Tokens.color.border};
          cursor: ew-resize;
        }
        .go-resizer:hover { background: ${Tokens.color.primary}; }
        .go-drawer-header {
          padding: ${Tokens.space.lg} ${Tokens.space.xl};
          display: flex; align-items: center; justify-content: space-between;
          background: ${Tokens.color.gradientYellowTop};
          border-bottom: 1px solid ${Tokens.color.border};
        }
        .go-drawer-title { font-size: ${Tokens.font.sizeTitle}; font-weight: ${Tokens.font.weightBold}; }
        .go-tabs { display: flex; padding: ${Tokens.space.sm} ${Tokens.space.xl} 0; gap: ${Tokens.space.sm}; border-bottom: 1px solid ${Tokens.color.border}; }
        .go-tab {
          padding: ${Tokens.space.sm} ${Tokens.space.base}; cursor: pointer;
          font-size: ${Tokens.font.sizeLg}; color: ${Tokens.color.textSecondary};
          border-bottom: 2px solid transparent;
        }
        .go-tab.active { color: ${Tokens.color.primaryActive}; border-bottom-color: ${Tokens.color.primary}; font-weight: ${Tokens.font.weightSemi}; }
        .go-drawer-body { padding: ${Tokens.space.lg} ${Tokens.space.xl}; overflow-y: auto; flex: 1; min-height: 0; }
        .go-drawer-footer {
          flex-shrink: 0;
          padding: ${Tokens.space.md} ${Tokens.space.xl};
          display: flex; gap: ${Tokens.space.md}; justify-content: flex-end;
          border-top: 1px solid ${Tokens.color.border}; background: ${Tokens.color.bgSubtle};
        }
        .go-section { margin-bottom: ${Tokens.space.lg}; }
        .go-section-title {
          font-size: ${Tokens.font.sizeLg}; font-weight: ${Tokens.font.weightSemi};
          color: ${Tokens.color.textPrimary}; margin-bottom: ${Tokens.space.md};
          padding-left: ${Tokens.space.sm}; border-left: 3px solid ${Tokens.color.primary};
        }
        .go-field { display: flex; flex-direction: column; gap: 4px; margin-bottom: ${Tokens.space.md}; }
        .go-field label { font-size: ${Tokens.font.sizeSm}; color: ${Tokens.color.textSecondary}; }
        .go-input, .go-select {
          min-width: 0; width: 100%; box-sizing: border-box;
          padding: 6px 8px; border: 1px solid ${Tokens.color.borderStrong};
          border-radius: ${Tokens.radius.base}; font-size: ${Tokens.font.sizeBase};
          background: ${Tokens.color.bgBase}; color: ${Tokens.color.textPrimary};
        }
        .go-input:focus, .go-select:focus { border-color: ${Tokens.color.borderFocus}; }
        .go-row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 ${Tokens.space.md}; }
        .go-row > .go-field { min-width: 0; }
        .go-category { padding: 12px; margin-bottom: 16px; border: 1px solid ${Tokens.color.border}; border-radius: 8px; background: ${Tokens.color.bgSubtle}; }
        .go-category-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 6px; }
        .go-category-label { font-weight: 600; line-height: 1.6; overflow-wrap: anywhere; }
        .go-category-results { max-height: 200px; overflow: auto; margin: 8px 0; }
        .go-category-option { display: block; width: 100%; text-align: left; padding: 8px; border: 0; border-bottom: 1px solid ${Tokens.color.border}; background: ${Tokens.color.bgBase}; color: ${Tokens.color.textPrimary}; cursor: pointer; }
        .go-category-option:hover { background: ${Tokens.color.bgSubtle}; }
        .go-category-option small { display: block; color: ${Tokens.color.textMuted}; margin-top: 4px; }
        .go-category-picker[hidden] { display: none; }
        .go-result {
          padding: ${Tokens.space.base}; border-radius: ${Tokens.radius.base};
          background: ${Tokens.color.gradientGreenTop}; margin-top: ${Tokens.space.md};
          font-size: ${Tokens.font.sizeLg};
        }
        .go-result-big { font-size: 22px; font-weight: ${Tokens.font.weightBold}; color: ${Tokens.color.success}; }
        .go-result-meta { color: ${Tokens.color.textSecondary}; font-size: ${Tokens.font.sizeSm}; margin-top: 4px; }
        .go-advanced-toggle {
          cursor: pointer; color: ${Tokens.color.info};
          font-size: ${Tokens.font.sizeBase}; margin-top: ${Tokens.space.sm};
          display: inline-block;
        }
        .go-advanced-panel {
          padding: ${Tokens.space.base}; margin-top: ${Tokens.space.sm};
          background: ${Tokens.color.bgSubtle}; border-radius: ${Tokens.radius.base};
          border: 1px solid ${Tokens.color.border};
        }
        .go-muted { color: ${Tokens.color.textMuted}; font-size: ${Tokens.font.sizeSm}; }
        .go-toast {
          position: fixed; top: 16px; left: 50%; transform: translateX(-50%);
          padding: ${Tokens.space.sm} ${Tokens.space.base}; border-radius: ${Tokens.radius.base};
          color: ${Tokens.color.textInverse}; font-size: ${Tokens.font.sizeBase}; z-index: ${Tokens.z.toast};
        }
        .go-toast-ok { background: ${Tokens.color.success}; }
        .go-toast-err { background: ${Tokens.color.danger}; }
      `;
    }

    /** 打开抽屉，可指定 tab 与初始参数 */
    open(opts) {
      opts = opts || {};
      this._invalidateCalculation();
      this.sourceProduct = opts.productData || (typeof window.__yunERPGetLastProduct === 'function'
        ? window.__yunERPGetLastProduct() : null);
      this.sourceUrl = location.href;
      this.editedFields.clear();
      this.params = Object.assign({}, this.params, productParams(this.sourceProduct), opts.params || {});
      this.collectionContext = G.features.getCollectionContext ? G.features.getCollectionContext() : {};
      const category = this.collectionContext.category;
      if (category) Object.assign(this.params, category);
      this.categoryLabel = category ? this.collectionContext.categoryLabel : '';
      this.categoryPickerOpen = false;
      this.categoryPath = [];
      this.categorySearchVersion = (this.categorySearchVersion || 0) + 1;
      if (opts.tab === 'pricing') this.activeTab = 'pricing';
      else if (opts.tab === 'profit') this.activeTab = 'profit';
      saveParams(this.params);
      this.mount();
      this.rerender();
      this.configReady = this._loadPricingConfig();
      this.show();
      return this;
    }

    /** 加载后端定价配置填充高级参数 */
    async _loadPricingConfig() {
      const before = Object.assign({}, this.params);
      let resp;
      try { resp = await ApiClient.fetchPricing(); }
      catch (_) { return; }
      if (ApiClient.isOk(resp) && resp.data) {
        this.pricingConfig = resp.data;
        const config = resp.data;
        this.params.exchangeRate = config.exchange_rate_cny_to_rub;
        const defaults = {
          targetMargin: config.profit_margin > 1 ? Math.round((1 - 1 / config.profit_margin) * 10000) / 100 : null,
          oldPriceRatio: config.old_price_ratio,
          vatRate: config.vat_rate == null ? null : config.vat_rate * 100,
          incomeTaxRate: config.individual_tax_rate == null ? null : config.individual_tax_rate * 100,
          returnRate: config.return_rate == null ? null : config.return_rate * 100,
          lossRate: config.loss_rate == null ? null : config.loss_rate * 100,
          packagingFee: config.packaging_fee,
          otherCost: config.other_cost,
        };
        Object.keys(defaults).forEach(key => {
          if (defaults[key] == null || this.editedFields.has(key) || before[key] !== DEFAULT_PARAMS[key] || this.params[key] !== before[key]) return;
          this.params[key] = defaults[key];
          this.$$('[data-p="' + key + '"]').forEach(input => {
            if (this.shadow.activeElement !== input) input.value = input.hasAttribute('data-money') ? this._moneyInput(defaults[key]) : defaults[key];
          });
        });
        this.$$('[data-money]').forEach(input => {
          input.disabled = !this._moneyRate();
          if (this.shadow.activeElement !== input) input.value = this._moneyInput(this.params[input.dataset.p]);
        });
        const exchangeInput = this.$('#goExchangeRate');
        if (exchangeInput) exchangeInput.value = this.params.exchangeRate || '未配置';
        saveParams(this.params);
      }
    }

    render() {
      const p = this.params;
      const tab = this.activeTab;
      const currencyLabel = p.displayCurrency === 'RUB' ? 'RUB ₽' : 'CNY ¥';
      const currencyField = `<div class="go-field"><label>售价币种</label><select data-p="displayCurrency" class="go-select"><option value="CNY"${p.displayCurrency === 'CNY' ? ' selected' : ''}>CNY（人民币）</option><option value="RUB"${p.displayCurrency === 'RUB' ? ' selected' : ''}>RUB（卢布）</option></select></div>`;
      const moneyInput = key => `type="number" data-p="${key}" data-money step="0.01" value="${this._moneyInput(p[key])}"${this._moneyRate() ? '' : ' disabled'} class="go-input"`;
      const modeOpts = LOGISTICS_MODES.map(function (m) {
        return `<option value="${m.value}"${p.logisticsMode === m.value ? ' selected' : ''}>${m.label}</option>`;
      }).join('');

      const commonFields = `
        <div class="go-category">
          <div class="go-category-head"><strong>Ozon 类目</strong><button type="button" class="go-btn go-btn-ghost" id="goChooseCategory">${p.descriptionCategoryId ? '更换类目' : '选择类目'}</button></div>
          <div class="go-category-label" id="goCategoryLabel">${utils.escapeHtml(this.categoryLabel || (p.descriptionCategoryId ? '已关联类目 ' + p.descriptionCategoryId + (p.typeId ? ' · 类型 ' + p.typeId : '') : '尚未选择类目'))}</div>
          <div class="go-muted" id="goCategoryHint">${p.descriptionCategoryId ? '定价与利润计算使用此类目；所选类目与左侧采集工具同步。' : '选择后按类目查询佣金；未选择时使用默认佣金估算。'}</div>
          <div class="go-category-picker" id="goCategoryPicker"${this.categoryPickerOpen ? '' : ' hidden'}>
            <input type="search" id="goCategorySearch" class="go-input" placeholder="搜索中文或俄文类目名称" aria-label="搜索 Ozon 类目" />
            <div class="go-category-head"><button type="button" id="goCategoryBack" class="go-btn go-btn-ghost">返回上一级</button><button type="button" id="goCategoryRetry" class="go-btn go-btn-ghost">刷新类目</button></div>
            <div class="go-muted" id="goCategoryStatus" role="status"></div>
            <div class="go-category-results" id="goCategoryResults"></div>
          </div>
        </div>
        <div class="go-row">
          <div class="go-field"><label>采购成本 CNY ¥</label><input type="number" data-p="costCny" step="0.01" min="0" placeholder="填写采购价" value="${p.costCny || ''}" class="go-input" /></div>
          <div class="go-field"><label>汇率 CNY→RUB</label><input id="goExchangeRate" type="text" readonly value="${p.exchangeRate || '读取系统配置中'}" class="go-input" /><button type="button" id="goExchangeSettings" class="go-btn">统一汇率设置 ↗</button></div>
        </div>
        <div class="go-row">
          <div class="go-field"><label>包装重量 g</label><input type="number" data-p="weightG" min="0" placeholder="填写克数" value="${p.weightG || ''}" class="go-input" /></div>
          <div class="go-field"><label>包装长 mm</label><input type="number" data-p="lengthMm" min="0" placeholder="填写毫米数" value="${p.lengthMm || ''}" class="go-input" /></div>
          <div class="go-field"><label>包装宽 mm</label><input type="number" data-p="widthMm" min="0" placeholder="填写毫米数" value="${p.widthMm || ''}" class="go-input" /></div>
          <div class="go-field"><label>包装高 mm</label><input type="number" data-p="heightMm" min="0" placeholder="填写毫米数" value="${p.heightMm || ''}" class="go-input" /></div>
        </div>
        <div class="go-row">
          <div class="go-field"><label>物流模式</label><select data-p="logisticsMode" class="go-select">${modeOpts}</select></div>
        </div>
      `;

      const advancedPanel = this.advancedOpen ? `
        <div class="go-advanced-panel">
        <div class="go-muted">关联 ID 自动填写，请通过类目选择器更换。</div>
        <div class="go-row">
          <div class="go-field"><label>类目 ID</label><input type="number" readonly data-p="descriptionCategoryId" value="${p.descriptionCategoryId}" class="go-input" /></div>
          <div class="go-field"><label>商品类型 ID</label><input type="number" readonly data-p="typeId" value="${p.typeId}" class="go-input" /></div>
        </div>
        <div class="go-row">
          <div class="go-field"><label>跟卖价最低 ${currencyLabel}</label><input ${moneyInput('competitorPriceMin')} /></div>
          <div class="go-field"><label>跟卖价最高 ${currencyLabel}</label><input ${moneyInput('competitorPriceMax')} /></div>
        </div>
        <div class="go-row">
          <div class="go-field"><label>划线价倍数</label><input type="number" data-p="oldPriceRatio" step="0.01" value="${p.oldPriceRatio}" class="go-input" /></div>
        </div>
          <div class="go-row">
            <div class="go-field"><label>VAT %</label><input type="number" data-p="vatRate" step="0.01" value="${p.vatRate}" class="go-input" /></div>
            <div class="go-field"><label>个税 %</label><input type="number" data-p="incomeTaxRate" step="0.01" value="${p.incomeTaxRate}" class="go-input" /></div>
            <div class="go-field"><label>退货率 %</label><input type="number" data-p="returnRate" step="0.01" value="${p.returnRate}" class="go-input" /></div>
            <div class="go-field"><label>损耗率 %</label><input type="number" data-p="lossRate" step="0.01" value="${p.lossRate}" class="go-input" /></div>
          </div>
          <div class="go-row">
            <div class="go-field"><label>包装费 ${currencyLabel}</label><input ${moneyInput('packagingFee')} /></div>
            <div class="go-field"><label>其他成本 ${currencyLabel}</label><input ${moneyInput('otherCost')} /></div>
          </div>
          <div style="display:flex; gap:${Tokens.space.md}; margin-top:${Tokens.space.sm};">
            <button class="go-btn go-btn-secondary" id="goSaveAdvanced" style="flex:0 0 auto;">保存到后端</button>
          </div>
        </div>
      ` : '';

      // Tab 内容
      let tabContent = '';
      if (tab === 'profit') {
        tabContent = `
          <div class="go-section">
            <div class="go-section-title">售价输入</div>
            <div class="go-row"><div class="go-field"><label>售价 ${currencyLabel}</label><input ${moneyInput('sellPriceRub')} /></div>${currencyField}</div>
          </div>
          ${commonFields}
          <div class="go-advanced-toggle" id="goAdvancedToggle">${this.advancedOpen ? '▾ 收起高级参数' : '▸ 展开高级参数'}</div>
          ${advancedPanel}
          <div class="go-section" id="goResultBox" style="display:none;"></div>
        `;
      } else {
        tabContent = `
          <div class="go-section">
            <div class="go-section-title">目标定价</div>
            <div class="go-row">
              <div class="go-field"><label>目标毛利率 %</label><input type="number" data-p="targetMargin" step="0.01" value="${p.targetMargin}" class="go-input" /></div>
              ${currencyField}
            </div>
          </div>
          ${commonFields}
          <div class="go-advanced-toggle" id="goAdvancedToggle">${this.advancedOpen ? '▾ 收起高级参数' : '▸ 展开高级参数'}</div>
          ${advancedPanel}
          <div class="go-section" id="goResultBox" style="display:none;"></div>
        `;
      }

      return `
        <div class="go-overlay" id="goOverlay"></div>
        <div class="go-drawer" id="goDrawer" style="width:${this.drawerWidth}px;">
          <div class="go-resizer" id="goResizer"></div>
          <div class="go-drawer-header">
            <div class="go-drawer-title">${tab === 'profit' ? '利润计算器' : '定价工具'}</div>
            ${this.renderCloseButton('goCloseBtn')}
          </div>
          <div class="go-tabs">
            <div class="go-tab${tab === 'profit' ? ' active' : ''}" data-tab="profit">计算利润</div>
            <div class="go-tab${tab === 'pricing' ? ' active' : ''}" data-tab="pricing">定价工具</div>
          </div>
          <div class="go-drawer-body">
            ${tabContent}
          </div>
          <div class="go-drawer-footer">
            <button class="go-btn go-btn-ghost" id="goCancel">关闭</button>
            <button class="go-btn go-btn-primary" id="${tab === 'profit' ? 'goCalcProfit' : 'goCalcPrice'}">${tab === 'profit' ? '计算利润' : '计算建议售价'}</button>
          </div>
        </div>
      `;
    }

    bindEvents() {
      const self = this;

      this.on(this.$('#goChooseCategory'), 'click', () => {
        this.categoryPickerOpen = !this.categoryPickerOpen;
        this.$('#goCategoryPicker').hidden = !this.categoryPickerOpen;
        if (this.categoryPickerOpen) {
          this._showCategories();
          this.$('#goCategorySearch').focus();
        }
      });
      this.on(this.$('#goCategorySearch'), 'input', () => this._showCategories());
      this.on(this.$('#goCategoryBack'), 'click', () => {
        if (this.$('#goCategorySearch').value) this.$('#goCategorySearch').value = '';
        else this.categoryPath.pop();
        this._showCategories();
      });
      this.on(this.$('#goCategoryRetry'), 'click', () => {
        this.categoryTree = null;
        this.categoryPath = [];
        this._showCategories();
      });
      this.on(window, 'yunerp:category-change', () => {
        const context = G.features.getCollectionContext();
        this.collectionContext = context;
        const fallback = productParams(this.sourceProduct);
        this._setCategory(context.category || fallback, context.categoryLabel || '', false);
      });

      this.on(this.$('#goExchangeSettings'), 'click', async function(){const settings=await Config.getSettings();const base=Config.normalizeApiBase(settings.apiBaseUrl);if(base)window.open(base+'/#/exchange-rate','_blank','noopener');});

      // 关闭/取消
      this.on(this.$('#goCloseBtn'), 'click', function () { self.hide(); });
      this.on(this.$('#goCancel'), 'click', function () { self.hide(); });
      this.on(this.$('#goOverlay'), 'click', function () { self.hide(); });

      // Tab 切换
      this.$$('.go-tab').forEach(function (t) {
        t.addEventListener('click', function () {
          self.activeTab = t.getAttribute('data-tab');
          self._invalidateCalculation();
          self.rerender();
        });
      });

      // 高级面板开关
      this.on(this.$('#goAdvancedToggle'), 'click', function () {
        const resultBox = self.$('#goResultBox');
        self.advancedOpen = !self.advancedOpen;
        self.rerender();
        self.$('#goResultBox').replaceWith(resultBox);
        self.on(self.$('#goApplyPricing'), 'click', self._savePricing);
        if (self.categoryPickerOpen) self._showCategories();
      });

      // 输入字段同步到 params
      this.on(this.$('[data-p="displayCurrency"]'), 'change', function (event) {
        self.params.displayCurrency = event.target.value;
        self._invalidateCalculation();
        saveParams(self.params);
        self.rerender();
        if (self.categoryPickerOpen) self._showCategories();
      });
      this.shadow.querySelectorAll('[data-p]:not([data-p="displayCurrency"])').forEach(function (inp) {
        inp.addEventListener('input', function () {
          const key = inp.getAttribute('data-p');
          let val = inp.type === 'number' ? Number(inp.value) || 0 : inp.value;
          if (inp.hasAttribute('data-money')) val = Number((val * self._moneyRate()).toFixed(10));
          self.editedFields.add(key);
          self.params[key] = val;
          self._invalidateCalculation();
          saveParams(self.params);
        });
      });

      // 保存高级参数到后端
      this.on(this.$('#goSaveAdvanced'), 'click', async function () {
        if (!(self.params.targetMargin > 0 && self.params.targetMargin < 100)) {
          self._toast('保存默认参数时，目标毛利率必须大于0且小于100%', 'err');
          return;
        }
        const body = {
          profitMargin: 1 / (1 - self.params.targetMargin / 100),
          vatRate: self.params.vatRate / 100,
          individualTaxRate: self.params.incomeTaxRate / 100,
          returnRate: self.params.returnRate / 100,
          lossRate: self.params.lossRate / 100,
          packagingFee: self.params.packagingFee,
          otherCost: self.params.otherCost,
        };
        const resp = await ApiClient.updatePricing(body);
        self._toast(ApiClient.isOk(resp) ? '已保存到后端' : '保存失败: ' + (resp.msg || ''), ApiClient.isOk(resp) ? 'ok' : 'err');
      });

      // 计算利润
      this.on(this.$('#goCalcProfit'), 'click', async function () { await self._calcProfit(); });
      // 计算建议售价
      this.on(this.$('#goCalcPrice'), 'click', async function () { await self._calcPrice(); });

      // 抽屉宽度拖拽
      this._bindResize();
    }

    _setCategory(category, label, sync) {
      this.params.descriptionCategoryId = Number(category.descriptionCategoryId) || 0;
      this.params.typeId = Number(category.typeId) || 0;
      this.categoryLabel = label;
      this._invalidateCalculation();
      const text = label || (this.params.descriptionCategoryId
        ? '已关联类目 ' + this.params.descriptionCategoryId + ' · 类型 ' + this.params.typeId : '尚未选择类目');
      this.$('#goCategoryLabel').textContent = text;
      this.$('#goChooseCategory').textContent = this.params.descriptionCategoryId ? '更换类目' : '选择类目';
      this.$('#goCategoryHint').textContent = this.params.descriptionCategoryId
        ? '定价与利润计算使用此类目。' : '未选择类目，使用默认佣金估算。';
      ['descriptionCategoryId', 'typeId'].forEach(key => this.$$('[data-p="' + key + '"]').forEach(input => { input.value = this.params[key]; }));
      if (sync) {
        this.collectionContext.category = { descriptionCategoryId: this.params.descriptionCategoryId, typeId: this.params.typeId };
        this.collectionContext.categoryLabel = label;
        if (G.features.selectCollectionCategory) G.features.selectCollectionCategory(this.collectionContext.category, label);
      }
    }

    async _showCategories() {
      const version = ++this.categorySearchVersion;
      const status = this.$('#goCategoryStatus');
      const results = this.$('#goCategoryResults');
      const keyword = this.$('#goCategorySearch').value.trim().toLowerCase();
      results.replaceChildren();
      status.textContent = '正在读取已同步类目…';
      try {
        if (!this.categoryTree) {
          if (!this.categoryTreeRequest) {
            this.categoryTreeRequest = ApiClient.get('/api/categories').then(response => {
              if (!ApiClient.isOk(response) || !Array.isArray(response.data) || !response.data.length) {
                throw new Error('暂无可用类目，请在 ERP 同步类目后点击刷新');
              }
              this.categoryTree = response.data;
            }).finally(() => { this.categoryTreeRequest = null; });
          }
          await this.categoryTreeRequest;
        }
        if (version !== this.categorySearchVersion || !results.isConnected) return;
        const name = node => node.type_name_zh || node.category_name_zh || node.type_name || node.category_name || node.type_name_ru || node.category_name_ru || '';
        let rows = [];
        const visit = (nodes, path) => nodes.forEach(node => {
          if (node.disabled) return;
          const fullPath = [...path, node];
          if (Number(node.type_id) > 0) {
            const parent = [...path].reverse().find(item => Number(item.description_category_id) > 0);
            const label = fullPath.map(name).join(' / ');
            const terms = fullPath.map(item => [name(item), item.type_name_ru, item.category_name_ru].join(' ')).join(' ').toLowerCase();
            if (parent && (!keyword || terms.includes(keyword))) rows.push({ node, path, label, descriptionCategoryId: Number(parent.description_category_id) });
          } else if (keyword) visit(node.children || [], fullPath);
          else rows.push({ node, path, label: fullPath.map(name).join(' / ') });
        });
        const path = keyword ? [] : this.categoryPath;
        visit(path.length ? path[path.length - 1].children || [] : this.categoryTree, path);
        this.$('#goCategoryBack').disabled = !keyword && !path.length;
        status.textContent = keyword ? (rows.length ? '找到 ' + rows.length + ' 项，点击选择' : '未找到类目，请换个关键词')
          : path.length ? path.map(name).join(' / ') : '可逐级选择，也可搜索中文或俄文名称';
        rows.slice(0, 50).forEach(row => {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'go-category-option';
          button.textContent = name(row.node) + (row.descriptionCategoryId ? '' : ' ›');
          if (keyword) {
            const context = document.createElement('small');
            context.textContent = row.path.map(name).join(' / ');
            button.appendChild(context);
          }
          button.addEventListener('click', () => {
            if (row.descriptionCategoryId) {
              this._setCategory({ descriptionCategoryId: row.descriptionCategoryId, typeId: row.node.type_id }, row.label, true);
              this.categoryPickerOpen = false;
              this.$('#goCategoryPicker').hidden = true;
            } else {
              this.categoryPath = [...row.path, row.node];
              this._showCategories();
            }
          });
          results.appendChild(button);
        });
      } catch (error) {
        if (version === this.categorySearchVersion && status.isConnected) status.textContent = error.message || '类目加载失败，请点击刷新重试';
      }
    }

    _commissionMessage(result) {
      const rate = result.commission_rate ?? (result.cost_breakdown || {}).est_commission_rate;
      const percentage = Number.isFinite(Number(rate)) && rate != null ? ' · ' + Math.round(Number(rate) * 10000) / 100 + '%' : '';
      return (result.commission_source === 'category' ? '佣金：使用类目费率' : '佣金：使用系统默认费率（该类目尚未配置佣金）') + percentage;
    }

    // Calculation and confirmation keep canonical RUB amounts. Currency choice
    // changes presentation/input units without changing commission thresholds.
    _moneyRate() {
      if (this.params.displayCurrency === 'RUB') return 1;
      const rate = Number(this.params.exchangeRate);
      return Number.isFinite(rate) && rate > 0 ? rate : 0;
    }

    _moneyInput(rubles) {
      const rate = this._moneyRate();
      return rate ? Number((Number(rubles || 0) / rate).toFixed(6)) : '';
    }

    _formatMoney(rubles, roundUp) {
      if (this.params.displayCurrency === 'RUB') return utils.formatRub(rubles);
      const rate = this._moneyRate();
      if (!rate) return '汇率未配置';
      const value = Number(rubles) / rate;
      const amount = roundUp ? Math.ceil(value * 100 - 1e-8) / 100 : value;
      return '¥' + amount.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }

    _invalidateCalculation() {
      this.calculationVersion++;
      this.lastCalculation = null;
      const apply = this.$('#goApplyPricing');
      if (apply) apply.disabled = true;
      const status = this.$('#goPricingSaveStatus');
      if (status) status.textContent = '参数已变化，请重新计算后再确认保存';
    }

    /** 抽屉宽度拖拽 */
    _bindResize() {
      const self = this;
      const resizer = this.$('#goResizer');
      const drawer = this.$('#goDrawer');
      if (!resizer || !drawer) return;
      let dragging = false;
      let startX = 0, startW = 0;

      this.on(resizer, 'mousedown', function (e) {
        dragging = true;
        startX = e.clientX;
        startW = drawer.offsetWidth;
        document.body.style.userSelect = 'none';
      });
      this.on(document, 'mousemove', function (e) {
        if (!dragging) return;
        // 向左拖 → 增加宽度
        const w = Math.min(900, Math.max(320, startW + (startX - e.clientX)));
        drawer.style.width = w + 'px';
        self.drawerWidth = w;
      });
      this.on(document, 'mouseup', function () {
        if (!dragging) return;
        dragging = false;
        document.body.style.userSelect = '';
        saveWidth(self.drawerWidth);
      });
    }

    /** UI 百分数与后端的小数费率、临时覆盖配置在此统一转换。 */
    _requestParams() {
      const p = this.params;
      if (!(p.targetMargin >= 0 && p.targetMargin < 100)) throw new Error('目标毛利率必须在0%到100%之间（不含100%）');
      if (!this._moneyRate()) throw new Error('人民币定价需要有效的系统汇率，请先配置统一汇率后重新打开工具');
      return {
        costCny: p.costCny, weightG: p.weightG,
        lengthMm: p.lengthMm, widthMm: p.widthMm, heightMm: p.heightMm,
        logisticsMode: p.logisticsMode,
        descriptionCategoryId: p.descriptionCategoryId, typeId: p.typeId,
        targetMargin: p.targetMargin / 100,
        exchangeRateRevision: this.pricingConfig && this.pricingConfig.exchangeRateSettings
          ? this.pricingConfig.exchangeRateSettings.revision : undefined,
        // 抽屉售价、运费与包装费统一以卢布测算。
        storeCurrency: 'RUB',
        sellPriceRub: p.sellPriceRub, oldPriceRatio: p.oldPriceRatio,
        competitorPriceMin: p.competitorPriceMin, competitorPriceMax: p.competitorPriceMax,
        overrides: {
          vat_rate: p.vatRate / 100, individual_tax_rate: p.incomeTaxRate / 100,
          return_rate: p.returnRate / 100, loss_rate: p.lossRate / 100,
          packaging_fee: p.packagingFee, other_cost: p.otherCost,
        },
      };
    }

    /** 计算利润 */
    async _calcProfit() {
      this._invalidateCalculation();
      const version = this.calculationVersion;
      const box = this.$('#goResultBox');
      if (!box) return;
      box.style.display = 'block';
      box.innerHTML = '<div class="go-muted">计算中…</div>';

      let result = null;
      let errorMsg = '计算失败，请检查后端服务';
      try {
        await this.configReady;
        const p = this._requestParams();
        const resp = await ApiClient.calculateProfit(p);
        if (ApiClient.isOk(resp) && resp.data) {
          result = resp.data;
        } else {
          errorMsg = (resp && resp.message) || (resp && resp.msg) || errorMsg;
        }
      } catch (e) {
        errorMsg = e.message || errorMsg;
      }
      if (version !== this.calculationVersion || !box.isConnected) return;
      if (!result) {
        box.innerHTML = '<div class="go-muted">' + G.components.Icon('warn', 13) + ' ' + utils.escapeHtml(errorMsg) + '</div>';
        return;
      }
      const profit = Number(result.profit);
      const margin = Math.round(Number(result.profit_rate) * 10000) / 100;
      box.innerHTML = `
        <div class="go-result">
          <div class="go-result-big">${this._formatMoney(profit)}</div>
          <div class="go-result-meta">毛利率 ${margin}%</div>
          <div class="go-result-meta">${utils.escapeHtml(this._commissionMessage(result))}</div>
        </div>
      `;
    }

    /** 计算建议售价 */
    async _calcPrice() {
      this._invalidateCalculation();
      const version = this.calculationVersion;
      const box = this.$('#goResultBox');
      if (!box) return;
      box.style.display = 'block';
      box.innerHTML = '<div class="go-muted">计算中…</div>';

      let result = null;
      let requestParams = null;
      let errorMsg = '计算失败，请检查后端服务';
      try {
        await this.configReady;
        requestParams = this._requestParams();
        const resp = await ApiClient.calculatePrice(requestParams);
        if (ApiClient.isOk(resp) && resp.data) {
          result = resp.data;
        } else {
          errorMsg = (resp && resp.message) || (resp && resp.msg) || errorMsg;
        }
      } catch (e) {
        errorMsg = e.message || errorMsg;
      }
      if (version !== this.calculationVersion || !box.isConnected) return;
      if (!result) {
        box.innerHTML = '<div class="go-muted">' + G.components.Icon('warn', 13) + ' ' + utils.escapeHtml(errorMsg) + '</div>';
        return;
      }
      const sell = Number(result.suggested_price);
      const profit = Number(result.profit);
      const margin = Math.round(Number(result.profit_rate) * 10000) / 100;
      const oldPrice = Number(result.old_price);
      this.lastCalculation = { params: requestParams, result: result, sourceUrl: this.sourceUrl };
      const packageComplete = ['weightG', 'lengthMm', 'widthMm', 'heightMm']
        .every(key => Number.isInteger(requestParams[key]) && requestParams[key] > 0);
      const product = this.sourceProduct || {};
      const skuRows = [product.skus, product.variants, product.skuList].find(rows => Array.isArray(rows) && rows.length) || [];
      const skuOptions = skuRows.filter(row => row && typeof row === 'object').map(row => {
        const key = row.sourceSku || row.source_sku || row.sku || row.skuId || row.id || row.skuCode || row.offerId;
        if (!key) return '';
        const label = row.title || row.name || Object.values(row.combo || {}).join(' / ') || key;
        return `<option value="sku:${utils.escapeHtml(key)}">仅 ${utils.escapeHtml(label)}</option>`;
      }).join('');
      box.innerHTML = `
        <div class="go-result">
          <div class="go-result-big">建议售价 ${this._formatMoney(sell, true)}</div>
          <div class="go-result-meta">划线价 ${this._formatMoney(oldPrice, true)} · 利润 ${this._formatMoney(profit)} · 毛利率 ${margin}%</div>
          <div class="go-result-meta">包装 ${requestParams.lengthMm} × ${requestParams.widthMm} × ${requestParams.heightMm} mm · ${requestParams.weightG} g</div>
          <div class="go-result-meta">${utils.escapeHtml(this._commissionMessage(result))}</div>
        </div>
        <div class="go-field" style="margin-top:12px"><label>保存范围</label>
          <select id="goPricingScope" class="go-select">
            ${skuRows.length > 1 ? '<option value="">请选择需要应用的 SKU 范围</option>' : ''}
            <option value="all">当前商品及全部 SKU（统一售价和包裹）</option>${skuOptions}
          </select>
        </div>
        <div class="go-muted">售价按商品店铺币种保存；未分配店铺时保存为人民币。</div>
        <button type="button" class="go-btn go-btn-primary" id="goApplyPricing" style="margin-top:10px"${packageComplete ? '' : ' disabled'}>确认并保存到采集箱</button>
        <div class="go-muted" id="goPricingSaveStatus" role="status" style="margin-top:8px">${packageComplete ? '' : '请补齐包装重量和长宽高（g / mm 正整数），重新计算后保存'}</div>
      `;
      this.on(this.$('#goApplyPricing'), 'click', this._savePricing);
    }

    async _savePricing() {
      if (this.saving || !this.lastCalculation) return;
      const snapshot = this.lastCalculation;
      const button = this.$('#goApplyPricing');
      const status = this.$('#goPricingSaveStatus');
      const scopeValue = this.$('#goPricingScope').value;
      if (!scopeValue) { status.textContent = '请选择需要应用的 SKU 范围'; return; }
      if (snapshot.sourceUrl !== location.href) { status.textContent = '当前商品页面已变化，请重新打开定价工具并计算'; return; }
      if (JSON.stringify(snapshot.params) !== JSON.stringify(this._requestParams())) {
        this._invalidateCalculation(); return;
      }
      this.saving = true;
      button.disabled = true;
      status.textContent = '正在保存到采集箱…';
      try {
        let product = this.sourceProduct;
        if (!product || !product.title) {
          product = typeof window.__yunERPGetLastProduct === 'function' ? window.__yunERPGetLastProduct() : null;
          if ((!product || !product.title) && typeof window.__yunERPScanAsync === 'function') product = await window.__yunERPScanAsync();
          if ((!product || !product.title) && typeof window.__yunERPScan === 'function') product = window.__yunERPScan();
        }
        if (!product || !product.title) throw new Error('未获取到当前商品，请在商品详情页重新打开定价工具');
        if (snapshot !== this.lastCalculation || snapshot.sourceUrl !== location.href) throw new Error('商品或参数已变化，请重新计算');
        const p = snapshot.params;
        const pricing = {
          sellPriceRub: snapshot.result.suggested_price, oldPriceRub: snapshot.result.old_price,
          weightG: p.weightG, lengthMm: p.lengthMm, widthMm: p.widthMm, heightMm: p.heightMm,
          exchangeRateRevision: p.exchangeRateRevision,
          scope: scopeValue === 'all' ? 'all' : 'sku',
          skuKey: scopeValue === 'all' ? '' : scopeValue.slice(4),
        };
        const options = { pricing: pricing };
        if (this.collectionContext.category) options.category = { ...this.collectionContext.category };
        if (this.collectionContext.note) options.note = this.collectionContext.note;
        const payload = Object.assign({}, product, {
          sourceUrl: snapshot.sourceUrl,
          collectionOptions: options,
        });
        const response = await ApiClient.collectProduct(payload);
        if (!ApiClient.isOk(response) || !response.data) throw new Error(response.msg || '保存失败，请稍后重试');
        if (!status.isConnected) return;
        if (snapshot !== this.lastCalculation) {
          status.textContent = '已保存此前确认的结果；参数已变化，请重新计算';
          return;
        }
        const currency = response.data.currency || 'CNY';
        const selectedSku = scopeValue === 'all' ? null : (response.data.skus || []).find(row =>
          ['sourceSku', 'source_sku', 'sku', 'skuId', 'skuCode', 'offerId', 'id'].some(key => String(row[key] || '') === pricing.skuKey));
        status.textContent = '已保存到采集箱 · 售价 ' + (selectedSku || response.data).price + ' ' + currency + ' · 包装尺寸和重量已保存';
        button.textContent = '已保存到采集箱';
      } catch (error) {
        if (status.isConnected) status.textContent = error.message || '保存失败，请稍后重试';
        if (snapshot === this.lastCalculation && button.isConnected) button.disabled = false;
      } finally {
        this.saving = false;
      }
    }

    _toast(msg, type) {
      const el = document.createElement('div');
      el.className = 'go-toast' + (type === 'ok' ? ' go-toast-ok' : type === 'err' ? ' go-toast-err' : '');
      el.textContent = msg;
      this.shadow.appendChild(el);
      setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 2000);
    }
  }

  /** 单例 */
  let _instance = null;
  function getInstance() {
    if (!_instance) _instance = new ProfitCalculator();
    return _instance;
  }

  /** 全局入口 */
  window.__yunERPOpenProfitCalculator = function (params, productData) {
    const inst = getInstance();
    inst.open({ tab: 'profit', params: params, productData: productData });
    return inst;
  };
  window.__yunERPOpenPricingTool = function (params, productData) {
    const inst = getInstance();
    inst.open({ tab: 'pricing', params: params, productData: productData });
    return inst;
  };

  // 挂到命名空间
  G.features.pricing = G.features.pricing || {};
  G.features.pricing.ProfitCalculator = ProfitCalculator;
  G.features.pricing.openProfitCalculator = window.__yunERPOpenProfitCalculator;
  G.features.pricing.openPricingTool = window.__yunERPOpenPricingTool;
  G.markLoaded('profit-calculator');
})();
