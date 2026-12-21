// Modified by Yun-ERP maintainers for the local, authenticated community edition.
/**
 * YunERP 扩展 - 悬浮折叠工具栏（v3）
 * 左侧悬浮 FAB 按钮，点击展开操作面板
 * 收起态：44px 黑底白 Y 品牌入口
 * 展开态：FAB（chevron-left 图标）+ 胶囊面板 [采集 / ERP / 设置]
 * 状态持久化到 localStorage
 */
;(function () {
  'use strict';

  const G = window.YunERP;
  if (!G || G.isLoaded('floating-bar')) return;

  const DomUtils = G.core.DomUtils;
  const Tokens = G.components && G.components.DesignTokens;
  const ApiClient = G.core && G.core.ApiClient;

  /** ERP 后端地址 */
  const ERP_URL = 'http://localhost:5000/';

  /** 宿主元素 ID */
  const HOST_ID = 'yunerp-floating-bar-host';

  /** 折叠状态持久化键 */
  const LS_COLLAPSED_KEY = 'yunERP-fb-collapsed';

  /** 位置持久化键 */
  const LS_POSITION_KEY = 'yunERP-fb-position';

  /** 拖动阈值（移动超过此距离才视为拖动，避免误触发点击） */
  const DRAG_THRESHOLD = 5;

  /** FAB 尺寸（用于边界保护） */
  const FAB_SIZE = 44;

  /** 浮动栏实例（单例） */
  let instance = null;

  /**
   * 悬浮折叠工具栏
   */
  class FloatingBar {
    constructor() {
      this.host = null;
      this.shadow = null;
      this.container = null;
      this.collapsed = this._loadState();
      this.collecting = false;
      this.collectCategory = null;
      this._categorySearchTimer = null;
      this._categorySearchVersion = 0;
      this._categoryTree = null;
      this._categoryTreeRequest = null;
      this._categoryPath = [];
      this._unsubRouter = null;
      this._outsideClickHandler = null;
      // 拖动相关状态
      this._dragging = false;
      this._dragStartX = 0;
      this._dragStartY = 0;
      this._hostStartX = 0;
      this._hostStartY = 0;
      this._suppressClick = false;
      this._dragMoveHandler = null;
      this._dragEndHandler = null;
    }

    /** 读取持久化折叠状态 */
    _loadState() {
      try {
        return localStorage.getItem(LS_COLLAPSED_KEY) !== 'expanded';
      } catch (_) {
        return true;
      }
    }

    /** 保存折叠状态 */
    _saveState() {
      try {
        localStorage.setItem(LS_COLLAPSED_KEY, this.collapsed ? 'collapsed' : 'expanded');
      } catch (_) {}
    }

    /** 读取持久化位置 */
    _loadPosition() {
      try {
        const raw = localStorage.getItem(LS_POSITION_KEY);
        if (!raw) return null;
        const p = JSON.parse(raw);
        if (p && typeof p.x === 'number' && typeof p.y === 'number') return p;
      } catch (_) {}
      return null;
    }

    /** 保存位置到 localStorage */
    _savePosition(x, y) {
      try {
        localStorage.setItem(LS_POSITION_KEY, JSON.stringify({ x: x, y: y }));
      } catch (_) {}
    }

    /** 应用初始位置（持久化优先，否则左侧垂直居中） */
    _applyInitialPosition() {
      const saved = this._loadPosition();
      if (saved) {
        this._setHostPosition(saved.x, saved.y);
      } else {
        const vh = window.innerHeight || document.documentElement.clientHeight;
        const top = Math.max(8, Math.round(vh / 2 - FAB_SIZE / 2));
        this._setHostPosition(8, top);
      }
    }

    /** 设置 host 位置（带边界保护） */
    _setHostPosition(x, y) {
      if (!this.host) return;
      const vw = window.innerWidth || document.documentElement.clientWidth;
      const vh = window.innerHeight || document.documentElement.clientHeight;
      const maxX = Math.max(0, vw - FAB_SIZE - 4);
      const maxY = Math.max(0, vh - FAB_SIZE - 4);
      x = Math.max(4, Math.min(x, maxX));
      y = Math.max(4, Math.min(y, maxY));
      this.host.style.left = x + 'px';
      this.host.style.top = y + 'px';
    }

    /** 获取 host 当前位置（像素） */
    _getHostPosition() {
      if (!this.host) return { x: 0, y: 0 };
      return {
        x: this.host.offsetLeft || 0,
        y: this.host.offsetTop || 0,
      };
    }

    /** 设置 FAB 拖动监听 */
    _setupDrag() {
      const fab = this.shadow.getElementById('goFbToggle');
      if (!fab) return;
      const self = this;
      fab.addEventListener('mousedown', function (e) {
        if (e.button !== 0) return; // 仅左键
        self._dragging = true;
        self._suppressClick = false;
        const pos = self._getHostPosition();
        self._dragStartX = e.clientX;
        self._dragStartY = e.clientY;
        self._hostStartX = pos.x;
        self._hostStartY = pos.y;
        if (self.container) {
          self.container.setAttribute('data-dragging', 'true');
        }
        e.preventDefault();

        function onMove(ev) {
          if (!self._dragging) return;
          const dx = ev.clientX - self._dragStartX;
          const dy = ev.clientY - self._dragStartY;
          if (!self._suppressClick && Math.abs(dx) + Math.abs(dy) > DRAG_THRESHOLD) {
            self._suppressClick = true;
          }
          self._setHostPosition(self._hostStartX + dx, self._hostStartY + dy);
        }
        function onUp() {
          self._dragging = false;
          if (self.container) {
            self.container.removeAttribute('data-dragging');
          }
          document.removeEventListener('mousemove', onMove);
          document.removeEventListener('mouseup', onUp);
          self._dragMoveHandler = null;
          self._dragEndHandler = null;
          if (self._suppressClick) {
            const finalPos = self._getHostPosition();
            self._savePosition(finalPos.x, finalPos.y);
          }
        }
        self._dragMoveHandler = onMove;
        self._dragEndHandler = onUp;
        document.addEventListener('mousemove', onMove);
        document.addEventListener('mouseup', onUp);
      });
    }

    /** 展开/收起 */
    toggle() {
      this.collapsed = !this.collapsed;
      if (this.container) {
        this.container.setAttribute('data-state', this.collapsed ? 'collapsed' : 'expanded');
      }
      this._saveState();
      // 展开时注册外部点击监听（点击面板外自动收起）
      if (!this.collapsed) {
        this._registerOutsideClick();
        requestAnimationFrame(() => this._fitExpandedPanel());
      } else {
        this._unregisterOutsideClick();
      }
    }

    /** Keep the expanded command panel inside the visible viewport. */
    _fitExpandedPanel() {
      const panel = this.shadow && this.shadow.querySelector('.go-fb-panel');
      if (!panel || this.collapsed) return;
      const margin = 8;
      // Layout dimensions are independent of the opening transform transition.
      // Measuring an animated rect caused repeated form resizes to drift offscreen.
      const host = this.host.getBoundingClientRect();
      const width = panel.offsetWidth;
      const height = panel.offsetHeight;
      const flip = host.left + 38 + width > window.innerWidth - margin;
      const preferredLeft = flip ? host.left + FAB_SIZE - 38 - width : host.left + 38;
      const left = Math.max(margin, Math.min(preferredLeft, window.innerWidth - margin - width));
      const top = Math.max(margin, Math.min(host.top + 22 - height / 2, window.innerHeight - margin - height));
      panel.classList.toggle('is-left', flip);
      panel.style.left = (left - host.left) + 'px';
      panel.style.right = 'auto';
      panel.style.top = (top - host.top) + 'px';
      panel.style.transform = 'none';
    }

    /** 注册外部点击监听 */
    _registerOutsideClick() {
      this._unregisterOutsideClick();
      const self = this;
      this._outsideClickHandler = function (e) {
        if (self.host && !self.host.contains(e.target)) {
          self.collapsed = true;
          if (self.container) {
            self.container.setAttribute('data-state', 'collapsed');
          }
          self._saveState();
          self._unregisterOutsideClick();
        }
      };
      setTimeout(function () {
        document.addEventListener('click', self._outsideClickHandler, true);
      }, 100);
    }

    /** 移除外部点击监听 */
    _unregisterOutsideClick() {
      if (this._outsideClickHandler) {
        document.removeEventListener('click', this._outsideClickHandler, true);
        this._outsideClickHandler = null;
      }
    }

    /** 挂载到 DOM */
    mount() {
      if (this.host) return this;

      const result = DomUtils.createShadowHost(HOST_ID, '', {
        position: 'fixed',
        left: 0,
        top: 0,
        zIndex: Tokens ? Tokens.z.base : 2147483600,
      });
      this.host = result.host;
      this.shadow = result.shadow;
      // 应用初始位置（持久化优先，否则左侧垂直居中）
      this._applyInitialPosition();

      const styleEl = document.createElement('style');
      styleEl.textContent = this.getStyles();
      this.shadow.appendChild(styleEl);

      const container = document.createElement('div');
      container.className = 'go-fb';
      container.setAttribute('data-state', this.collapsed ? 'collapsed' : 'expanded');
      container.innerHTML = this.render();
      this.shadow.appendChild(container);
      this.container = container;

      this.bindEvents();
      this._resizeHandler = () => this._fitExpandedPanel();
      window.addEventListener('resize', this._resizeHandler);
      if (typeof ResizeObserver !== 'undefined') {
        this._panelResizeObserver = new ResizeObserver(this._resizeHandler);
        this._panelResizeObserver.observe(this.shadow.querySelector('.go-fb-panel'));
      }

      if (!this.collapsed) {
        this._registerOutsideClick();
        requestAnimationFrame(() => this._fitExpandedPanel());
      }
      return this;
    }

    /** CSS 样式 */
    getStyles() {
      const base = Tokens ? Tokens.baseStyles : '';
      const T = Tokens || {};
      const C = T.color || {};
      const R = T.radius || {};
      const S = T.space || {};
      const SH = T.shadow || {};
      const A = T.animation || {};
      const primary = C.primary || '#6366f1';
      const primaryHover = C.primaryHover || '#4f46e5';
      const textPrimary = C.textPrimary || '#0f172a';
      const textSecondary = C.textSecondary || '#475569';
      const textInverse = C.textInverse || '#ffffff';
      const bgBase = C.bgBase || '#ffffff';
      const bgMuted = C.bgMuted || '#f1f5f9';
      const border = C.border || '#e2e8f0';
      const radiusMd = R.md || '10px';
      const radiusLg = R.lg || '14px';
      const spaceXs = S.xs || '4px';
      const spaceSm = S.sm || '8px';
      const easing = A.easing || 'cubic-bezier(0.4, 0, 0.2, 1)';
      const easingOut = A.easingOut || 'cubic-bezier(0.16, 1, 0.3, 1)';
      const dur = A.duration || '0.2s';
      const durFast = A.durationFast || '0.15s';

      return base + `
        .go-fb {
          position: relative;
          width: 44px;
          height: 44px;
          font-family: inherit;
        }

        /* ===== FAB 品牌按钮 ===== */
        .go-fb-fab {
          width: 44px; height: 44px;
          border: none;
          border-radius: 9px;
          background: #111111;
          color: ${textInverse};
          cursor: grab;
          display: flex; align-items: center; justify-content: center;
          flex-shrink: 0;
          position: relative;
          z-index: 2;
          box-shadow: 0 3px 10px rgba(15,23,42,.18);
          transition: background ${durFast} ${easing}, box-shadow ${dur} ${easing};
          user-select: none;
          -webkit-user-select: none;
          will-change: background;
        }
        .go-fb-fab:hover {
          background: #262626;
          box-shadow: 0 5px 14px rgba(15,23,42,.24);
        }
        .go-fb-fab svg { transition: none; }
        .go-fb-fab-logo { display: block; width: 44px; height: 44px; border-radius: 9px; pointer-events: none; }

        /* 拖动态：禁用所有过渡，改 grabbing 光标 */
        .go-fb[data-dragging="true"] .go-fb-fab,
        .go-fb[data-dragging="true"] .go-fb-fab:hover,
        .go-fb[data-dragging="true"] .go-fb-panel,
        .go-fb[data-dragging="true"] .go-fb-fab svg {
          transition: none !important;
        }
        .go-fb[data-dragging="true"] .go-fb-fab {
          cursor: grabbing;
          box-shadow: ${SH.lg || '0 10px 15px -3px rgba(99,102,241,0.4)'} !important;
        }

        /* FAB 内双图标：收起态显示品牌 Y，展开态显示 chevron-left */
        .go-fb-fab-icon { display: none; align-items: center; justify-content: center; }
        .go-fb[data-state="collapsed"] .go-fb-fab-icon--collapsed { display: flex; }
        .go-fb[data-state="expanded"] .go-fb-fab-icon--expanded { display: flex; }

        /* ===== 展开面板（纯色背景，禁用 backdrop-filter 提升性能） ===== */
        .go-fb-panel {
          position: absolute;
          left: 38px;
          top: 22px;
          transform: translateY(-50%) translateX(-8px) scale(.98);
          transform-origin: left center;
          display: flex;
          flex-direction: column;
          width: 248px;
          max-width: calc(100vw - 60px);
          max-height: calc(100vh - 16px);
          padding: 0;
          background: ${bgBase};
          border: 1px solid ${border};
          border-radius: ${radiusMd};
          box-shadow: ${SH.lg || '0 10px 15px -3px rgba(15,23,42,0.08)'};
          overflow-x: hidden;
          overflow-y: auto;
          opacity: 0;
          visibility: hidden;
          pointer-events: none;
          transition: opacity ${durFast} ${easing}, transform ${dur} ${easingOut}, visibility ${durFast};
        }
        .go-fb-panel.is-left { left:auto; right:38px; transform-origin:right center; }
        .go-fb[data-state="expanded"] .go-fb-panel {
          opacity: 1;
          visibility: visible;
          pointer-events: auto;
          transform: translateY(-50%) translateX(0) scale(1);
        }

        .go-fb-panel-head {
          position: sticky;
          top: 0;
          z-index: 2;
          min-height: 54px;
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 10px;
          padding: 9px 11px;
          border-bottom: 1px solid ${border};
          background: ${C.bgSubtle || '#f8fafc'};
        }
        .go-fb-brand { min-width: 0; }
        .go-fb-brand strong { display:block; font-size:12px; line-height:1.3; color:${textPrimary}; }
        .go-fb-brand span { display:block; margin-top:2px; max-width:155px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:9px; color:${textSecondary}; }
        .go-fb-live { flex:0 0 auto; display:inline-flex; align-items:center; gap:4px; font-size:9px; color:${C.success || '#15805d'}; }
        .go-fb-live::before { content:''; width:6px; height:6px; border-radius:50%; background:currentColor; }
        .go-fb-section-label { padding:8px 11px 5px; font-size:9px; font-weight:600; color:${C.textMuted || '#94a3b8'}; }
        .go-fb-actions { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:6px; padding:0 9px 10px; }
        .go-fb-actions--main { grid-template-columns:repeat(2,minmax(0,1fr)); padding-top:9px; }
        .go-fb-actions--footer { grid-template-columns:repeat(2,minmax(0,1fr)); padding-bottom:9px; }
        .go-fb-divider { height:1px; background:${border}; }
        .go-fb-collect-options { margin:0 9px 9px; border:1px solid ${border}; border-radius:7px; background:${C.bgSubtle || '#f8fafc'}; }
        .go-fb-collect-options summary { display:flex; align-items:center; gap:5px; padding:9px; cursor:pointer; list-style:none; color:${textSecondary}; font-size:10px; }
        .go-fb-collect-options summary::-webkit-details-marker { display:none; }
        .go-fb-collect-options summary::before { content:'+'; font-size:14px; line-height:1; color:${primary}; }
        .go-fb-collect-options[open] summary::before { content:'−'; }
        .go-fb-options-summary { margin-left:auto; font-size:9px; color:${C.textMuted || '#94a3b8'}; }
        .go-fb-options-summary.has-value { color:${primary}; }
        .go-fb-options-body { padding:0 9px 9px; display:grid; gap:6px; }
        .go-fb-options-body label { font-size:10px; font-weight:600; color:${textPrimary}; }
        .go-fb-options-body input,.go-fb-options-body textarea { box-sizing:border-box; width:100%; min-width:0; padding:7px 8px; border:1px solid ${border}; border-radius:5px; background:${bgBase}; color:${textPrimary}; font-family:inherit; font-size:10px; line-height:1.5; }
        .go-fb-options-body textarea { resize:vertical; min-height:54px; max-height:120px; }
        .go-fb-options-body :is(input,textarea,button):focus-visible,.go-fb-collect-options summary:focus-visible { outline:2px solid ${primary}; outline-offset:2px; }
        .go-fb-options-hint { margin:0; color:${C.textMuted || '#94a3b8'}; font-size:9px; line-height:1.5; }
        .go-fb-category-results { display:grid; gap:3px; max-height:124px; overflow-y:auto; scrollbar-width:thin; }
        .go-fb-category-results:empty { display:none; }
        .go-fb-category-nav { display:flex; align-items:center; gap:5px; color:${textSecondary}; font-size:9px; line-height:1.5; }
        .go-fb-category-nav[hidden] { display:none; }
        .go-fb-category-nav span { flex:1; min-width:0; overflow-wrap:anywhere; }
        .go-fb-category-nav button { flex-shrink:0; padding:3px; border:0; background:transparent; color:${primary}; font:inherit; cursor:pointer; }
        .go-fb-category-result.is-branch { display:flex; align-items:center; justify-content:space-between; gap:5px; }
        .go-fb-category-result.is-branch::after { content:'›'; color:${textSecondary}; font-size:14px; }
        .go-fb-category-result { display:block; width:100%; padding:6px 7px; text-align:left; border:1px solid ${border}; border-radius:5px; background:${bgBase}; color:${textPrimary}; cursor:pointer; font:inherit; font-size:10px; line-height:1.5; overflow-wrap:anywhere; }
        .go-fb-category-result:hover { background:${C.primarySubtle || '#eff6ff'}; border-color:${primary}; }
        .go-fb-category-result small { display:block; color:${textSecondary}; font-size:9px; }
        .go-fb-category-selected { display:flex; align-items:center; gap:6px; padding:6px 7px; border-radius:5px; background:${C.primarySubtle || '#eff6ff'}; font-size:10px; line-height:1.5; color:${primary}; }
        .go-fb-category-selected[hidden] { display:none; }
        .go-fb-category-selected span { flex:1; overflow-wrap:anywhere; }
        .go-fb-category-selected button { border:0; background:transparent; color:inherit; cursor:pointer; font:inherit; font-size:9px; padding:3px; white-space:nowrap; }
        .go-fb-options-body :disabled { opacity:.65; cursor:wait; }

        /* ===== 操作按钮 ===== */
        .go-fb-btn {
          width: 100%; height: 54px;
          border: 1px solid ${border};
          border-radius: ${R.sm || '6px'};
          background: ${bgBase};
          color: ${textSecondary};
          cursor: pointer;
          display: inline-flex;
          align-items: center;
          justify-content: center;
          flex-direction: column;
          gap: 3px;
          position: relative;
          flex-shrink: 0;
          transition: background ${durFast} ${easing}, color ${durFast} ${easing}, border-color ${durFast} ${easing}, transform ${durFast} ${easing};
        }
        .go-fb-btn:hover {
          background: ${bgMuted};
          color: ${textPrimary};
          border-color: ${C.borderStrong || '#cbd5e1'};
        }
        .go-fb-btn .go-fb-icon {
          display: inline-flex;
          pointer-events: none;
        }

        /* 采集按钮：主色强调 */
        .go-fb-btn--primary {
          background: ${primary};
          color: ${textInverse};
          box-shadow: ${SH.xs || '0 1px 2px 0 rgba(15,23,42,0.05)'};
        }
        .go-fb-btn--wide { height:44px; flex-direction:row; gap:7px; }
        .go-fb-btn--wide .go-fb-tip { width:auto; font-size:10px; }
        .go-fb-btn--primary:hover {
          background: ${primaryHover};
          color: ${textInverse};
          box-shadow: ${SH.md || '0 4px 6px -1px rgba(99,102,241,0.28)'};
        }

        /* loading 状态 */
        .go-fb-btn.is-loading {
          pointer-events: none;
          cursor: wait;
        }
        .go-fb-btn.is-loading .go-fb-icon { display: none; }
        .go-fb-btn.is-loading::after {
          content: '';
          position: absolute;
          width: 16px; height: 16px;
          border: 2px solid currentColor;
          border-top-color: transparent;
          border-radius: 50%;
          opacity: 0.7;
          animation: goFbSpin 0.7s linear infinite;
        }
        .go-fb-btn.is-loading.go-fb-btn--primary::after {
          border-color: rgba(255,255,255,0.4);
          border-top-color: transparent;
          opacity: 1;
        }

        /* ===== Tooltip ===== */
        .go-fb-tip {
          position: static;
          display: block;
          width: 100%;
          overflow: hidden;
          text-overflow: ellipsis;
          background: transparent;
          color: inherit;
          font-size: 9px;
          font-weight: 500;
          line-height: 1.2;
          padding: 0;
          white-space: nowrap;
          opacity: 1;
          pointer-events: none;
          font-family: inherit;
          text-align: center;
        }
        .go-fb-tip-kbd { display:none; }

        @keyframes goFbSpin { to { transform: rotate(360deg); } }
        @media (max-width: 420px) {
          .go-fb-panel { width: min(232px, calc(100vw - 56px)); }
          .go-fb-actions { grid-template-columns:repeat(2,minmax(0,1fr)); }
          .go-fb-btn { height:48px; }
          .go-fb-brand span { max-width:135px; }
        }
      `;
    }

    /** SVG 图标字符串（Lucide 风格） */
    iconSvg(name) {
      const paths = {
        collect: '<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5"/><path d="M12 22V12"/>',
        copy: '<rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
        erp: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/>',
        settings: '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>',
        publish: '<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>',
        profit: '<rect x="4" y="2" width="16" height="20" rx="2"/><line x1="8" x2="16" y1="6" y2="6"/><line x1="8" x2="8" y1="14" y2="18"/><line x1="12" x2="12" y1="14" y2="18"/><line x1="16" x2="16" y1="14" y2="18"/>',
        pricing: '<path d="M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z"/><circle cx="7.5" cy="7.5" r=".5" fill="currentColor"/>',
        shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1Z"/><path d="m9 12 2 2 4-4"/>',
      };
      const p = paths[name] || '';
      return '<span class="go-fb-icon"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + p + '</svg></span>';
    }

    /** 是否在 seller.ozon.ru 页面（对齐 maozi seller tab 注入） */
    isSellerPage() {
      try {
        return location.hostname === 'seller.ozon.ru';
      } catch (_) {
        return false;
      }
    }

    /** HTML 模板 */
    render() {
      // seller.ozon.ru 上下文：渲染卖家中心专用按钮（对齐 maozi seller tab 注入）
      // maozi 在 seller.ozon.ru 显示：计算利润 / 定价工具 / 进入ERP
      // YunERP 额外增加：检查桥接（验证 seller-bridge 是否就绪）
      if (this.isSellerPage()) {
        return this._renderSellerPanel();
      }
      return this._renderNormalPanel();
    }

    /** 商品页/列表页标准按钮组 */
    _renderNormalPanel() {
      return `
        <button class="go-fb-fab" id="goFbToggle" aria-label="展开/收起工具栏">
          <span class="go-fb-fab-icon go-fb-fab-icon--collapsed">
            <img class="go-fb-fab-logo" src="${chrome.runtime.getURL('assets/yunerp.svg')}" alt="" aria-hidden="true">
          </span>
          <span class="go-fb-fab-icon go-fb-fab-icon--expanded">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="m15 18-6-6 6-6"/>
            </svg>
          </span>
        </button>
        <div class="go-fb-panel">
          <div class="go-fb-panel-head">
            <div class="go-fb-brand"><strong>YunERP 工具</strong><span>${G.utils.escapeHtml(document.title || location.hostname)}</span></div>
            <span class="go-fb-live">已就绪</span>
          </div>
          <div class="go-fb-actions go-fb-actions--main">
            <button class="go-fb-btn go-fb-btn--primary go-fb-btn--wide" id="goFbCollect" aria-label="采集商品">
              ${this.iconSvg('collect')}<span class="go-fb-tip">采集商品</span>
            </button>
            <button class="go-fb-btn go-fb-btn--wide" id="goFbPublish" aria-label="一键上架">
              ${this.iconSvg('publish')}<span class="go-fb-tip">一键上架</span>
            </button>
          </div>
          <details class="go-fb-collect-options" id="goFbCollectOptions">
            <summary>备注与类目<span class="go-fb-options-summary" id="goFbOptionsSummary">选填</span></summary>
            <div class="go-fb-options-body">
              <label for="goFbCollectNote">内部备注</label>
              <textarea id="goFbCollectNote" rows="2" maxlength="500" placeholder="如：先拿样、主推粉色、待核实尺寸"></textarea>
              <label for="goFbCategorySearch">Ozon 类目</label>
              <div class="go-fb-category-selected" id="goFbCategorySelected" hidden><span id="goFbCategoryLabel"></span><button type="button" id="goFbCategoryClear" aria-label="清除已选类目">清除</button></div>
              <input type="search" id="goFbCategorySearch" placeholder="搜索类目，如：玩具、收纳" autocomplete="off" aria-describedby="goFbCategoryStatus">
              <div class="go-fb-category-nav" id="goFbCategoryNav"><button type="button" id="goFbCategoryBack" hidden>返回</button><span id="goFbCategoryBreadcrumb">已同步类目</span><button type="button" id="goFbCategoryReload">刷新</button></div>
              <div class="go-fb-category-results" id="goFbCategoryResults" role="group" aria-label="类目搜索结果"></div>
              <p class="go-fb-options-hint" id="goFbCategoryStatus" role="status" aria-live="polite">不选则自动匹配，之后也可在采集箱修改</p>
            </div>
          </details>
          <div class="go-fb-divider"></div>
          <div class="go-fb-section-label">商品工具</div>
          <div class="go-fb-actions">
          ${location.hostname.indexOf('ozon.') === -1 ? `
          <button class="go-fb-btn" id="goFbCopyImages" aria-label="复制图片">
            ${this.iconSvg('copy')}
            <span class="go-fb-tip">图片</span>
          </button>` : ''}
          <button class="go-fb-btn" id="goFbProfit" aria-label="计算利润">
            ${this.iconSvg('profit')}
            <span class="go-fb-tip">利润</span>
          </button>
          <button class="go-fb-btn" id="goFbPricing" aria-label="定价工具">
            ${this.iconSvg('pricing')}
            <span class="go-fb-tip">定价</span>
          </button>
          </div>
          <div class="go-fb-divider"></div>
          <div class="go-fb-actions go-fb-actions--footer">
            <button class="go-fb-btn go-fb-btn--wide" id="goFbErp" aria-label="打开 ERP">${this.iconSvg('erp')}<span class="go-fb-tip">打开 ERP</span></button>
            <button class="go-fb-btn go-fb-btn--wide" id="goFbSettings" aria-label="设置">${this.iconSvg('settings')}<span class="go-fb-tip">设置</span></button>
          </div>
        </div>
      `;
    }

    /**
     * seller.ozon.ru 卖家中心专用按钮组（对齐 maozi）
     * 按钮：检查桥接 / 计算利润 / 定价工具 / 进入ERP
     */
    _renderSellerPanel() {
      return `
        <button class="go-fb-fab" id="goFbToggle" aria-label="展开/收起工具栏">
          <span class="go-fb-fab-icon go-fb-fab-icon--collapsed">
            <img class="go-fb-fab-logo" src="${chrome.runtime.getURL('assets/yunerp.svg')}" alt="" aria-hidden="true">
          </span>
          <span class="go-fb-fab-icon go-fb-fab-icon--expanded">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="m15 18-6-6 6-6"/>
            </svg>
          </span>
        </button>
        <div class="go-fb-panel">
          <div class="go-fb-panel-head"><div class="go-fb-brand"><strong>Ozon Seller 工具</strong><span>卖家中心桥接与刊登辅助</span></div><span class="go-fb-live">已注入</span></div>
          <div class="go-fb-section-label">连接</div>
          <div class="go-fb-actions go-fb-actions--main">
          <button class="go-fb-btn" id="goFbCheckBridge" aria-label="检查桥接">
            ${this.iconSvg('shield')}
            <span class="go-fb-tip">检查桥接状态</span>
          </button>
          </div>
          <div class="go-fb-section-label">工具</div>
          <div class="go-fb-actions">
          <button class="go-fb-btn" id="goFbProfit" aria-label="计算利润">
            ${this.iconSvg('profit')}
            <span class="go-fb-tip">计算利润</span>
          </button>
          <button class="go-fb-btn" id="goFbPricing" aria-label="定价工具">
            ${this.iconSvg('pricing')}
            <span class="go-fb-tip">定价工具</span>
          </button>
          <button class="go-fb-btn" id="goFbErp" aria-label="进入ERP">
            ${this.iconSvg('erp')}
            <span class="go-fb-tip">进入 ERP 后台</span>
          </button>
          </div>
        </div>
      `;
    }

    /** 绑定事件 */
    bindEvents() {
      const toggleBtn = this.shadow.getElementById('goFbToggle');
      const collectBtn = this.shadow.getElementById('goFbCollect');
      const copyImagesBtn = this.shadow.getElementById('goFbCopyImages');
      const publishBtn = this.shadow.getElementById('goFbPublish');
      const profitBtn = this.shadow.getElementById('goFbProfit');
      const pricingBtn = this.shadow.getElementById('goFbPricing');
      const erpBtn = this.shadow.getElementById('goFbErp');
      const settingsBtn = this.shadow.getElementById('goFbSettings');
      // seller.ozon.ru 专用按钮
      const checkBridgeBtn = this.shadow.getElementById('goFbCheckBridge');

      if (toggleBtn) {
        toggleBtn.addEventListener('click', this.onToggleClick.bind(this));
      }
      if (collectBtn) {
        collectBtn.addEventListener('click', this.onCollectClick.bind(this));
        const options = this.shadow.getElementById('goFbCollectOptions');
        options.addEventListener('toggle', () => {
          requestAnimationFrame(() => this._fitExpandedPanel());
          if (options.open && !this.collectCategory) {
            const keyword = this.shadow.getElementById('goFbCategorySearch').value.trim();
            if (keyword) this._searchCollectCategories(keyword, ++this._categorySearchVersion);
            else this._showCollectCategories();
          }
        });
        this.shadow.getElementById('goFbCollectNote').addEventListener('input', () => this._updateCollectSummary());
        this.shadow.getElementById('goFbCategorySearch').addEventListener('input', () => {
          clearTimeout(this._categorySearchTimer);
          const version = ++this._categorySearchVersion;
          const keyword = this.shadow.getElementById('goFbCategorySearch').value.trim();
          if (keyword) {
            this.shadow.getElementById('goFbCategoryResults').replaceChildren();
            this.shadow.getElementById('goFbCategoryBack').hidden = false;
            this.shadow.getElementById('goFbCategoryBreadcrumb').textContent = '搜索已同步类目';
            this.shadow.getElementById('goFbCategoryStatus').textContent = '正在搜索…';
            this._categorySearchTimer = setTimeout(() => this._searchCollectCategories(keyword, version), 250);
          } else {
            this._showCollectCategories();
          }
        });
        this.shadow.getElementById('goFbCategoryClear').addEventListener('click', () => this._clearCollectCategory());
        this.shadow.getElementById('goFbCategoryBack').addEventListener('click', () => {
          const search = this.shadow.getElementById('goFbCategorySearch');
          if (search.value.trim()) search.value = '';
          else this._categoryPath.pop();
          clearTimeout(this._categorySearchTimer);
          ++this._categorySearchVersion;
          this._showCollectCategories();
        });
        this.shadow.getElementById('goFbCategoryReload').addEventListener('click', () => {
          this._categoryTree = null;
          this._categoryPath = [];
          this.shadow.getElementById('goFbCategorySearch').value = '';
          ++this._categorySearchVersion;
          this._showCollectCategories();
        });
      }
      if (copyImagesBtn) {
        copyImagesBtn.addEventListener('click', this.onCopyImagesClick.bind(this));
      }
      if (publishBtn) {
        publishBtn.addEventListener('click', this.onPublishClick.bind(this));
      }
      if (profitBtn) {
        profitBtn.addEventListener('click', this.onProfitClick.bind(this));
      }
      if (pricingBtn) {
        pricingBtn.addEventListener('click', this.onPricingClick.bind(this));
      }
      if (erpBtn) {
        erpBtn.addEventListener('click', this.onErpClick.bind(this));
      }
      if (settingsBtn) {
        settingsBtn.addEventListener('click', this.onSettingsClick.bind(this));
      }
      if (checkBridgeBtn) {
        checkBridgeBtn.addEventListener('click', this.onCheckBridgeClick.bind(this));
      }

      // 启用 FAB 拖动
      this._setupDrag();
    }

    /** FAB 点击：展开/收起（拖动后抑制一次点击） */
    onToggleClick() {
      if (this._suppressClick) {
        this._suppressClick = false;
        return;
      }
      this.toggle();
    }

    _updateCollectSummary() {
      const note = this.shadow.getElementById('goFbCollectNote').value.trim();
      const summary = this.shadow.getElementById('goFbOptionsSummary');
      summary.textContent = [note ? '已加备注' : '', this.collectCategory ? '已选类目' : ''].filter(Boolean).join(' · ') || '选填';
      summary.classList.toggle('has-value', !!(note || this.collectCategory));
    }

    _clearCollectCategory() {
      this.collectCategory = null;
      this.collectCategoryLabel = '';
      this._categoryPath = [];
      this.shadow.getElementById('goFbCategorySelected').hidden = true;
      const search = this.shadow.getElementById('goFbCategorySearch');
      search.hidden = false;
      search.value = '';
      this.shadow.getElementById('goFbCategoryNav').hidden = false;
      this.shadow.getElementById('goFbCategoryResults').replaceChildren();
      this.shadow.getElementById('goFbCategoryStatus').textContent = '不选则自动匹配，之后也可在采集箱修改';
      this._updateCollectSummary();
      window.dispatchEvent(new CustomEvent('yunerp:category-change'));
      if (this.shadow.getElementById('goFbCollectOptions').open) this._showCollectCategories();
    }

    _collectCategoryName(node) {
      return node.type_name_zh || node.category_name_zh || node.type_name || node.category_name || '';
    }

    async _loadCollectCategoryTree() {
      if (this._categoryTree) return this._categoryTree;
      if (!this._categoryTreeRequest) {
        this._categoryTreeRequest = (async () => {
          // The same endpoint as ERP's category picker; it reads the synced
          // database first. L3 inherits its description category from L2.
          const response = await ApiClient.get('/api/categories');
          if (!response || response.code !== 200 || !Array.isArray(response.data)) {
            throw new Error('类目暂时无法加载，点击刷新重试');
          }
          if (!response.data.length) throw new Error('暂无已同步类目，请在 ERP 同步后点击刷新');
          this._categoryTree = response.data;
          return this._categoryTree;
        })().finally(() => { this._categoryTreeRequest = null; });
      }
      return this._categoryTreeRequest;
    }

    _chooseCollectCategory(descriptionCategoryId, typeId, label) {
      if (this.collecting) return;
      this.collectCategory = { descriptionCategoryId: Number(descriptionCategoryId), typeId: Number(typeId) };
      this.collectCategoryLabel = label;
      clearTimeout(this._categorySearchTimer);
      ++this._categorySearchVersion;
      this.shadow.getElementById('goFbCategoryLabel').textContent = label;
      this.shadow.getElementById('goFbCategorySelected').hidden = false;
      this.shadow.getElementById('goFbCategorySearch').hidden = true;
      this.shadow.getElementById('goFbCategoryNav').hidden = true;
      this.shadow.getElementById('goFbCategoryResults').replaceChildren();
      this.shadow.getElementById('goFbCategoryStatus').textContent = '本次采集使用所选类目';
      this._updateCollectSummary();
      window.dispatchEvent(new CustomEvent('yunerp:category-change'));
    }

    async _showCollectCategories() {
      const version = ++this._categorySearchVersion;
      const status = this.shadow.getElementById('goFbCategoryStatus');
      status.textContent = this._categoryTree ? '可逐级点选，或输入名称搜索' : '正在读取已同步类目…';
      try {
        const tree = await this._loadCollectCategoryTree();
        if (!this.shadow || this.collectCategory || version !== this._categorySearchVersion) return;
        const path = this._categoryPath;
        const nodes = path.length ? path[path.length - 1].children || [] : tree;
        const results = this.shadow.getElementById('goFbCategoryResults');
        results.replaceChildren();
        this.shadow.getElementById('goFbCategoryNav').hidden = false;
        this.shadow.getElementById('goFbCategoryBack').hidden = !path.length;
        this.shadow.getElementById('goFbCategoryBreadcrumb').textContent = path.map(node => this._collectCategoryName(node)).join(' / ') || '全部已同步类目';
        nodes.filter(node => !node.disabled).forEach(node => {
          const isLeaf = Number(node.type_id) > 0;
          const descId = path.length ? Number(path[path.length - 1].description_category_id) : 0;
          if (isLeaf && !descId) return;
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'go-fb-category-result' + (isLeaf ? '' : ' is-branch');
          button.textContent = this._collectCategoryName(node);
          button.setAttribute('aria-label', this._collectCategoryName(node));
          button.disabled = this.collecting;
          button.addEventListener('click', () => {
            if (this.collecting) return;
            if (isLeaf) {
              this._chooseCollectCategory(descId, node.type_id, [...path, node].map(item => this._collectCategoryName(item)).join(' / '));
            } else {
              this._categoryPath.push(node);
              this._showCollectCategories();
            }
          });
          results.appendChild(button);
        });
        status.textContent = results.childElementCount ? '可逐级点选，或输入名称搜索；不选则自动匹配' : '此类目暂无可选类型，请返回选择其他类目';
      } catch (error) {
        if (this.shadow && version === this._categorySearchVersion) status.textContent = error.message;
      }
    }

    async _searchCollectCategories(keyword, version) {
      try {
        const tree = await this._loadCollectCategoryTree();
        if (!this.shadow || version !== this._categorySearchVersion) return;
        const status = this.shadow.getElementById('goFbCategoryStatus');
        const rows = [];
        const needle = keyword.toLocaleLowerCase();
        for (const root of tree) {
          if (root.disabled) continue;
          for (const parent of root.children || []) {
            if (parent.disabled || !Number(parent.description_category_id)) continue;
            for (const leaf of parent.children || []) {
              if (leaf.disabled || !Number(leaf.type_id)) continue;
              const path = [root, parent, leaf];
              const terms = path.map(node => [node.category_name, node.category_name_zh, node.category_name_ru,
                node.type_name, node.type_name_zh, node.type_name_ru].filter(Boolean).join(' ')).join(' ').toLocaleLowerCase();
              if (terms.includes(needle)) rows.push({ type_id: leaf.type_id,
                description_category_id: parent.description_category_id,
                name: this._collectCategoryName(leaf),
                parent: [root, parent].map(node => this._collectCategoryName(node)).join(' / ') });
            }
          }
        }
        const results = this.shadow.getElementById('goFbCategoryResults');
        results.replaceChildren();
        rows.slice(0, 50).forEach(row => {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'go-fb-category-result';
          button.textContent = row.name;
          const context = document.createElement('small');
          context.textContent = row.parent;
          button.appendChild(context);
          button.disabled = this.collecting;
          button.addEventListener('click', () => {
            this._chooseCollectCategory(row.description_category_id, row.type_id, row.parent + ' / ' + row.name);
          });
          results.appendChild(button);
        });
        status.textContent = rows.length ? '找到 ' + rows.length + ' 项' + (rows.length > 50 ? '，显示前 50 项，请细化关键词' : '，点击选择') : '未找到可用类目，请换个词或返回逐级选择';
        requestAnimationFrame(() => this._fitExpandedPanel());
      } catch (_) {
        if (this.shadow && version === this._categorySearchVersion) {
          this.shadow.getElementById('goFbCategoryStatus').textContent = '类目暂时无法加载，点击刷新重试；仍可直接采集';
        }
      }
    }

    /** 采集按钮点击：只提交用户明确填写的本次选项。 */
    async onCollectClick() {
      if (this.collecting) return { code: -1, msg: '正在采集中，请勿重复提交' };
      this.collecting = true;
      const btn = this.shadow.getElementById('goFbCollect');
      if (btn) { btn.classList.add('is-loading'); btn.disabled = true; }
      const fields = this.shadow.querySelectorAll('.go-fb-options-body input, .go-fb-options-body textarea, .go-fb-options-body button');
      fields.forEach(field => { field.disabled = true; });
      const noteInput = this.shadow.getElementById('goFbCollectNote');
      const options = {};
      if (noteInput && noteInput.value.trim()) options.note = noteInput.value.trim();
      if (this.collectCategory) options.category = { ...this.collectCategory };

      try {
        const result = await this.doCollect(Object.keys(options).length ? { collectionOptions: options } : undefined);
        const msg = (result && result.msg) ? result.msg : '';
        if (result && result.code === 200) {
          this.toast(msg || '已采集到采集箱', 'success');
          if (noteInput) {
            noteInput.value = '';
            this._clearCollectCategory();
            clearTimeout(this._categorySearchTimer);
            ++this._categorySearchVersion;
            this.shadow.getElementById('goFbCollectOptions').open = false;
          }
        } else {
          // 显示具体错误码和消息，便于诊断
          const errCode = (result && result.code) ? result.code : '无响应';
          const errMsg = msg || '未检测到商品或后端未响应';
          console.error('[YunERP] 采集失败详情:', result);
          this.toast('采集失败（' + errCode + '）：' + errMsg, 'error');
        }
        return result || { code: -1, msg: '后端未响应' };
      } catch (e) {
        this.toast('采集异常：' + e.message, 'error');
        return { code: -1, msg: e.message };
      } finally {
        this.collecting = false;
        if (btn) { btn.classList.remove('is-loading'); btn.disabled = false; }
        if (this.shadow) this.shadow.querySelectorAll('.go-fb-options-body :disabled').forEach(field => { field.disabled = false; });
      }
    }

    async onCopyImagesClick() {
      const productData = await this._getCurrentProductData();
      const images = Array.from(new Set([].concat(
        productData.images || [], productData.detailImages || []
      ).filter(Boolean)));
      if (!images.length) {
        this.toast('未采集到可复制的图片', 'error');
        return;
      }
      try {
        await navigator.clipboard.writeText(images.join('\n'));
        this.toast('已复制 ' + images.length + ' 张图片链接', 'success');
      } catch (error) {
        this.toast('复制图片失败: ' + error.message, 'error');
      }
    }

    /**
     * 执行采集：优先用页面注入的 scanner
     * 1. window.__yunERPCollect（完整采集，含后端提交）
     * 2. window.__yunERPScanAsync / __yunERPScan（仅提取）+ 手动提交
     * @returns {Promise<object>}
     */
    async doCollect(extra) {
      // 优先：完整采集入口
      if (typeof window.__yunERPCollect === 'function') {
        return await window.__yunERPCollect(extra);
      }

      // 次选：异步提取 + 手动提交
      let productData = null;
      if (typeof window.__yunERPScanAsync === 'function') {
        try { productData = await window.__yunERPScanAsync(); }
        catch (_) { productData = null; }
      }
      if (!productData && typeof window.__yunERPScan === 'function') {
        try { productData = window.__yunERPScan(); }
        catch (_) { productData = null; }
      }

      if (productData && ApiClient) {
        // 补全通用字段
        productData.sourceUrl = location.href;
        productData.collectedAt = new Date().toISOString();
        if (extra) Object.assign(productData, extra);
        return await ApiClient.collectProduct(productData);
      }

      return { code: -1, msg: '当前页面未注入采集器' };
    }

    /**
     * 获取当前页面商品数据
     * 优先使用同步扫描结果，次选异步扫描，兜底空对象
     */
    async _getCurrentProductData() {
      // 1) 同步扫描结果（ozon-scanner / alibaba-scanner 等已注入 lastProduct）
      if (typeof window.__yunERPGetLastProduct === 'function') {
        const last = window.__yunERPGetLastProduct();
        if (last && (last.sku || last.id || last.title)) return last;
      }
      // 2) 异步扫描当前页
      if (typeof window.__yunERPScanAsync === 'function') {
        try {
          const data = await window.__yunERPScanAsync();
          if (data && (data.sku || data.id || data.title)) return data;
        } catch (_) {}
      }
      // 3) 同步扫描兜底
      if (typeof window.__yunERPScan === 'function') {
        try {
          const data = window.__yunERPScan();
          if (data && (data.sku || data.id || data.title)) return data;
        } catch (_) {}
      }
      return {};
    }

    /** 一键上架按钮 */
    async onPublishClick() {
      if (typeof window.__yunERPOpenPublishModal !== 'function') {
        this.toast('上架模块未加载', 'error');
        return;
      }
      this.toast('正在获取商品数据…', 'info');
      const productData = await this._getCurrentProductData();
      if (!productData || (!productData.sku && !productData.id && !productData.title)) {
        this.toast('请在商品详情页使用上架功能', 'error');
        return;
      }
      try {
        window.__yunERPOpenPublishModal(productData);
      } catch (e) {
        this.toast('打开上架弹窗失败：' + e.message, 'error');
      }
    }

    /** 计算利润按钮 */
    async onProfitClick() {
      if (typeof window.__yunERPOpenProfitCalculator !== 'function') {
        this.toast('利润计算器未加载', 'error');
        return;
      }
      const productData = await this._getCurrentProductData();
      try {
        window.__yunERPOpenProfitCalculator(undefined, productData);
      } catch (e) {
        this.toast('打开利润计算器失败：' + e.message, 'error');
      }
    }

    /** 定价工具按钮 */
    async onPricingClick() {
      if (typeof window.__yunERPOpenPricingTool !== 'function') {
        this.toast('定价工具未加载', 'error');
        return;
      }
      const productData = await this._getCurrentProductData();
      try {
        window.__yunERPOpenPricingTool(undefined, productData);
      } catch (e) {
        this.toast('打开定价工具失败：' + e.message, 'error');
      }
    }

    /** 打开 ERP 按钮 */
    onErpClick() {
      try {
        window.open(ERP_URL, '_blank');
      } catch (e) {
        this.toast('打开 ERP 失败：' + e.message, 'error');
      }
    }

    /** 设置按钮 */
    onSettingsClick() {
      try {
        if (chrome && chrome.runtime && chrome.runtime.sendMessage) {
          chrome.runtime.sendMessage({ type: 'OPEN_OPTIONS' }, function () {
            if (chrome.runtime.lastError) { /* noop */ }
          });
          this.toast('已请求打开扩展设置页', 'info');
        } else {
          this.toast('请在扩展管理页配置', 'info');
        }
      } catch (e) {
        this.toast('打开设置失败：' + e.message, 'error');
      }
    }

    /**
     * 检查桥接状态（对齐 maozi PING_TEST）
     * 向 seller-bridge.js 发送 PING，验证跨 tab 借权是否就绪
     */
    async onCheckBridgeClick() {
      const btn = this.shadow.getElementById('goFbCheckBridge');
      if (btn) btn.classList.add('is-loading');
      this.toast('正在检查桥接状态...', 'info');
      try {
        const result = await this._pingSellerBridge();
        if (result && result.success && result.pong) {
          const cidStatus = result.hasCompanyId
            ? '已获取（' + result.companyId + '****）'
            : '未获取（请先登录卖家中心）';
          this.toast('桥接就绪 ✓ | 公司ID: ' + cidStatus, 'success');
        } else {
          const err = (result && result.error) || '未知错误';
          this.toast('桥接异常：' + err, 'error');
        }
      } catch (e) {
        this.toast('检查桥接异常：' + e.message, 'error');
      } finally {
        if (btn) btn.classList.remove('is-loading');
      }
    }

    /**
     * PING seller-bridge.js（同 tab 内直接调 chrome.runtime.sendMessage）
     * seller-bridge.js 已监听 PING 消息并返回 {pong, hasCompanyId, companyId}
     * @returns {Promise<object>}
     */
    _pingSellerBridge() {
      return new Promise(function (resolve) {
        try {
          const timer = setTimeout(function () {
            resolve({ success: false, error: 'TIMEOUT' });
          }, 5000);
          chrome.runtime.sendMessage({ type: 'PING' }, function (resp) {
            clearTimeout(timer);
            if (chrome.runtime.lastError) {
              resolve({ success: false, error: chrome.runtime.lastError.message });
              return;
            }
            resolve(resp || { success: false, error: 'NO_RESPONSE' });
          });
        } catch (e) {
          resolve({ success: false, error: e.message });
        }
      });
    }

    /**
     * 轻量 Toast 提示（自包含，不依赖 Toast 组件）
     * @param {string} text
     * @param {string} type - success / error / info
     */
    toast(text, type) {
      if (G.components && G.components.Toast && typeof G.components.Toast.show === 'function') {
        try {
          G.components.Toast.show(text, type);
          return;
        } catch (_) { /* 降级 */ }
      }

      try {
        const t = document.createElement('div');
        t.textContent = text;
        const bg = type === 'success' ? '#10b981' : (type === 'error' ? '#ef4444' : '#0f172a');
        t.style.cssText =
          'position:fixed;top:20px;left:50%;transform:translateX(-50%);' +
          'background:' + bg + ';color:#fff;padding:8px 16px;border-radius:8px;' +
          'font-size:13px;font-family:system-ui,sans-serif;z-index:2147483647;' +
          'box-shadow:0 4px 12px rgba(0,0,0,0.2);opacity:0;transition:opacity 0.2s;';
        (document.body || document.documentElement).appendChild(t);
        requestAnimationFrame(function () { t.style.opacity = '1'; });
        setTimeout(function () {
          t.style.opacity = '0';
          setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 250);
        }, 2400);
      } catch (_) { /* 静默 */ }
    }

    /** 销毁 */
    destroy() {
      clearTimeout(this._categorySearchTimer);
      ++this._categorySearchVersion;
      if (this._panelResizeObserver) this._panelResizeObserver.disconnect();
      if (this._resizeHandler) window.removeEventListener('resize', this._resizeHandler);
      this._unregisterOutsideClick();
      // 清理拖动监听
      if (this._dragMoveHandler) {
        document.removeEventListener('mousemove', this._dragMoveHandler);
        this._dragMoveHandler = null;
      }
      if (this._dragEndHandler) {
        document.removeEventListener('mouseup', this._dragEndHandler);
        this._dragEndHandler = null;
      }
      if (this._unsubRouter) {
        try { this._unsubRouter(); } catch (_) {}
        this._unsubRouter = null;
      }
      if (this.host && this.host.parentNode) {
        this.host.parentNode.removeChild(this.host);
      }
      this.host = null;
      this.shadow = null;
      this.container = null;
    }
  }

  /** 监听 chrome.runtime.onMessage 的 TRIGGER_COLLECT，触发采集 */
  function setupMessageListener() {
    if (!chrome || !chrome.runtime || !chrome.runtime.onMessage) return;
    chrome.runtime.onMessage.addListener(function (message, sender, sendResponse) {
      if (!message || (message.type !== 'TRIGGER_COLLECT' && message.type !== 'TRIGGER_PUBLISH')) return false;
      if (instance) {
        const action = message.type === 'TRIGGER_PUBLISH'
          ? instance.onPublishClick.bind(instance)
          : instance.onCollectClick.bind(instance);
        action().then(function (result) {
          const success = message.type === 'TRIGGER_PUBLISH' || !!(result && result.code === 200);
          sendResponse({ success: success, error: success ? undefined : (result && result.msg) || '采集失败' });
        }).catch(function (e) {
          sendResponse({ success: false, error: e.message });
        });
        return true;
      }
      sendResponse({ success: false, error: 'FLOATING_BAR_NOT_READY' });
      return false;
    });
  }

  /**
   * 初始化浮动栏
   * - body 就绪后立即挂载，使用 requestIdleCallback 不阻塞首屏
   * - 所有错误被 safeRun 捕获，防止单点故障扩散
   */
  function init() {
    if (window.__yunERPFloatingBarLoaded) return;
    window.__yunERPFloatingBarLoaded = true;

    if (instance) return;

    instance = new FloatingBar();

    const start = function () {
      if (!document.body) {
        // body 尚未就绪：等 DOMContentLoaded，否则轮询
        if (document.readyState === 'loading') {
          document.addEventListener('DOMContentLoaded', start, { once: true });
        } else {
          setTimeout(start, 50);
        }
        return;
      }
      // body 就绪，在空闲时挂载（避免抢占首屏渲染资源）
      G.utils.idleRun(function () {
        G.utils.safeRun(function () { instance.mount(); }, null, 'floating-bar.mount');
        G.utils.safeRun(function () { setupMessageListener(); }, null, 'floating-bar.message');
      }, 800);
    };
    start();
  }

  /**
   * 刷新浮动栏（销毁后重建）
   */
  window.__yunERPRefreshFloatingBar = function () {
    if (instance) {
      instance.destroy();
      instance = null;
    }
    window.__yunERPFloatingBarLoaded = false;
    init();
  };

  G.features = G.features || {};
  G.features.FloatingBar = FloatingBar;
  G.features.getCollectionContext = function () {
    return {
      category: instance && instance.collectCategory ? { ...instance.collectCategory } : null,
      categoryLabel: instance && instance.collectCategoryLabel || '',
      note: instance && instance.shadow && instance.shadow.getElementById('goFbCollectNote')
        ? instance.shadow.getElementById('goFbCollectNote').value.trim() : '',
    };
  };
  G.features.selectCollectionCategory = function (category, label) {
    if (!instance || !instance.shadow || instance.collecting
        || !instance.shadow.getElementById('goFbCategorySelected')) return false;
    instance._chooseCollectCategory(category.descriptionCategoryId, category.typeId, label);
    return true;
  };

  // 启动
  init();

  G.markLoaded('floating-bar');
  console.log('[YunERP] 悬浮折叠工具栏已加载');
})();
