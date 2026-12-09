// Progressive enhancement only: importing this module never reads the DOM.
const fxAnimations = new Set();
const fxDialogs = new WeakMap();
const fxRippleHosts = new WeakMap();
let fxNavState = null;
let fxInstalled = false;
let fxPreference = null;
const fxEasings = { ease: 'cubic-bezier(.2,0,0,1)', decel: 'cubic-bezier(.05,.7,.1,1)', accel: 'cubic-bezier(.3,0,.8,.15)' };
export function fxLevel() {
  if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches) return 'off';
  const level = typeof document !== 'undefined' ? document.documentElement?.getAttribute?.('data-fx') : null;
  return ['full', 'minimal', 'off'].includes(level) ? level : 'full';
}
export function fxPreferenceLevel() {
  const stored = typeof document !== 'undefined' ? document.documentElement?.getAttribute?.('data-fx-preference') : null;
  return ['full', 'minimal', 'off'].includes(stored) ? stored : fxLevel();
}
export function fxSetLevel(level) {
  fxPreference = ['full', 'minimal', 'off'].includes(level) ? level : 'full';
  const reduced = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
  const effective = reduced ? 'off' : fxPreference;
  const html = typeof document !== 'undefined' ? document.documentElement : null;
  html?.setAttribute('data-fx-preference', fxPreference);
  html?.setAttribute('data-fx', effective);
  html?.setAttribute('data-motion', effective === 'off' ? 'off' : '');
  if (effective !== 'full') html?.classList?.remove('m-enter');
  if (effective !== 'full') fxAnimations.forEach(animation => animation.cancel?.());
  if (typeof window !== 'undefined' && typeof window.CustomEvent === 'function') window.dispatchEvent?.(new window.CustomEvent('dashboard:fx-level', { detail: fxPreference }));
  fxNavPill(true);
  fxTabs(typeof document !== 'undefined' ? document : null, true);
  return effective;
}
export function fxOn(tier = 'full') { const level = fxLevel(); return level !== 'off' && (tier !== 'full' || level === 'full'); }
function fxToken(name) {
  const html = typeof document !== 'undefined' ? document.documentElement : null;
  if (!html || typeof window === 'undefined' || typeof window.getComputedStyle !== 'function') return '';
  return window.getComputedStyle(html).getPropertyValue(`--fx-${name}`).trim();
}
export function fxEase(name = 'ease') { return fxToken(name) || fxEasings[name] || fxEasings.ease; }
export function fxTime(name, fallback) {
  const value = fxToken(name);
  const number = parseFloat(value);
  return Number.isFinite(number) ? number * (value.endsWith('ms') ? 1 : 1000) : fallback;
}
export function fxAnimate(el, keyframes, options = {}, tier = 'full') {
  if (!fxOn(tier) || typeof el?.animate !== 'function') return null;
  try {
    const animation = el.animate(keyframes, { fill: 'backwards', easing: fxEase(), ...options });
    fxAnimations.add(animation);
    fxDone(animation).then(() => fxAnimations.delete(animation));
    return animation;
  } catch { return null; }
}
export function fxDone(animation) { return Promise.resolve(animation?.finished).catch(() => {}); }
export function fxRipple(target, x, y) {
  if (!fxOn() || !target?.animate || !target.getBoundingClientRect || !document.createElement || target.disabled || target.getAttribute?.('aria-disabled') === 'true') return null;
  const rect = target.getBoundingClientRect();
  const size = Math.hypot(rect.width, rect.height) * 2;
  const ripple = document.createElement('span');
  ripple.className = 'fx-ripple'; ripple.setAttribute('aria-hidden', 'true');
  Object.assign(ripple.style, { width: `${size}px`, height: `${size}px`, left: `${x - rect.left - size / 2}px`, top: `${y - rect.top - size / 2}px` });
  fxRippleHosts.set(target, (fxRippleHosts.get(target) || 0) + 1);
  target.classList.add('fx-ripple-host'); target.appendChild(ripple);
  // Grow fast, hold the tint while the finger is down, then fade.
  const animation = fxAnimate(ripple, [{ transform: 'scale(0)', opacity: .3, easing: fxEase('decel') }, { transform: 'scale(.85)', opacity: .22, offset: .5 }, { transform: 'scale(1)', opacity: 0 }], { duration: fxTime('ripple', 560), easing: 'linear' });
  fxDone(animation).then(() => {
    ripple.remove();
    const count = (fxRippleHosts.get(target) || 1) - 1;
    fxRippleHosts.set(target, count);
    if (!count) target.classList.remove('fx-ripple-host');
  });
  return animation;
}
export function fxFlip(getElements, mutate) {
  const elements = typeof getElements === 'function' ? [...getElements()] : [];
  const before = new Map();
  if (fxOn('minimal')) elements.forEach(el => { if (el?.animate && el.getBoundingClientRect) before.set(el, el.getBoundingClientRect().top); });
  mutate?.();
  before.forEach((top, el) => {
    if (el.isConnected === false) return;
    const dy = top - el.getBoundingClientRect().top;
    if (dy) fxAnimate(el, [{ transform: `translateY(${dy}px)` }, { transform: 'translateY(0)' }], { duration: fxTime('med', 240) }, 'minimal');
  });
}
export function fxEnter(root, options = {}) {
  if (!root || !fxOn('minimal')) return;
  if (!fxOn()) return fxAnimate(root, [{ opacity: 0 }, { opacity: 1 }], { duration: fxTime('minimal', 200), easing: fxEase('decel') }, 'minimal');
  const fxItems = '.message-table tbody tr, .jobs-table tbody tr, .source-row, .sources-table tbody tr, .overview-source-table tbody tr, .case-card, .review-card, .job-card, .watch-card, .spread-card, .analysis-card, .media-card, .media-evidence-card';
  const fxLeaves = [...(root.querySelectorAll?.(fxItems) || [])];
  const candidates = [...(root.querySelectorAll?.('.panel, .stat-card, .message-card') || [])];
  const elements = (options.children ? [...(root.children || [])] : candidates.filter(el => !candidates.some(parent => parent !== el && parent.contains?.(el)))).filter(el => !fxLeaves.some(item => item === el || item.contains?.(el)));
  const fxRun = (el, i, fade = false) => fxAnimate(el, fade ? [{ opacity: 0 }, { opacity: 1 }] : [{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'translateY(0)' }], { duration: fxTime('page-enter', 320), delay: i * fxTime('stagger', 45), easing: fxEase('decel') });
  (elements.length || fxLeaves.length ? elements : [root]).slice(0, options.limit || 10).forEach((el, i) => fxRun(el, i, fxLeaves.some(child => el.contains?.(child))));
  // Stagger independently within each list; a containing panel only fades.
  const fxGroups = new Map();
  fxLeaves.filter(el => !fxLeaves.some(parent => parent !== el && parent.contains?.(el))).forEach(el => {
    const count = fxGroups.get(el.parentNode) || 0;
    if (count < 10) fxRun(el, count);
    fxGroups.set(el.parentNode, count + 1);
  });
}
export function fxSkeleton(view) {
  const block = (kind) => `<div class="skeleton fx-skeleton-${kind}" aria-hidden="true"></div>`;
  let content;
  if (view === 'overview') content = `<div class="stats-grid">${block('stat').repeat(4)}</div><div class="split-grid">${block('panel').repeat(2)}</div>`;
  else if (view === 'messages') content = block('toolbar') + block('row').repeat(8);
  else if (view === 'reviews') content = block('card').repeat(4);
  else if (view === 'jobs') content = block('card').repeat(3);
  else content = block('short') + block('panel');
  return `<div class="section-stack fx-skeleton" role="status" aria-label="Đang tải dữ liệu">${content}</div>`;
}
export function fxNavPill(instant = false) {
  // One pill for the whole sidebar, so it can glide between both navs and the settings link.
  const host = typeof document !== 'undefined' ? document.querySelector?.('.sidebar') : null;
  if (!host?.getBoundingClientRect || !document.createElement) return;
  if (!fxOn('minimal')) { fxNavState?.pill.remove(); host.classList.remove('fx-has-pill'); fxNavState = null; return; }
  if (!fxNavState || fxNavState.host !== host) {
    const pill = document.createElement('span'); pill.className = 'fx-nav-pill'; pill.setAttribute('aria-hidden', 'true');
    host.prepend(pill); host.classList.add('fx-has-pill'); fxNavState = { host, pill, x: null, y: null, visible: false }; instant = true;
  }
  const active = host.querySelector('.nav-link.active');
  const { pill } = fxNavState;
  fxNavState.animation?.cancel?.();
  const rect = active?.getBoundingClientRect();
  if (!rect?.width || !rect.height) {
    pill.style.opacity = '0';
    if (fxNavState.visible && !instant) fxNavState.animation = fxAnimate(pill, [{ opacity: 1 }, { opacity: 0 }], { duration: fxTime('fast', 150) }, 'minimal');
    fxNavState.visible = false; return;
  }
  const bounds = host.getBoundingClientRect();
  const x = rect.left - bounds.left - (host.clientLeft || 0) + (host.scrollLeft || 0);
  const y = rect.top - bounds.top - (host.clientTop || 0) + (host.scrollTop || 0);
  const radius = typeof window !== 'undefined' && window.getComputedStyle ? window.getComputedStyle(active).borderRadius : '';
  Object.assign(pill.style, { width: `${rect.width}px`, height: `${rect.height}px`, borderRadius: radius || '', transform: `translate(${x}px, ${y}px)`, opacity: '1' });
  if (!instant && fxNavState.y !== null && (fxNavState.x !== x || fxNavState.y !== y)) {
    fxNavState.animation = fxAnimate(pill, [{ transform: `translate(${fxNavState.x}px, ${fxNavState.y}px)`, opacity: fxNavState.visible ? 1 : 0 }, { transform: `translate(${x}px, ${y}px)`, opacity: 1 }], { duration: fxTime('nav', 340), easing: fxEase('decel') }, 'minimal');
  }
  fxNavState.x = x; fxNavState.y = y; fxNavState.visible = true;
}
function fxDialogFrames(dialog, closing) {
  if (dialog.classList?.contains?.('command-palette')) return closing ? [{ opacity: 1 }, { opacity: 0 }] : [{ transform: 'translateY(-10px) scale(.96)', opacity: 0 }, { transform: 'none', opacity: 1 }];
  const account = dialog.classList?.contains?.('account-dialog');
  // Drawers slide as a solid sheet; fading them would show the page through the panel mid-slide.
  const start = account ? { transform: 'scale(.96)', opacity: 0 } : { transform: 'translateX(100%)' };
  const end = account ? { transform: 'scale(1)', opacity: 1 } : { transform: 'translateX(0)' };
  return closing ? [end, start] : [start, end];
}
// A modal dialog makes the rest of the page inert, which would leave toast actions unclickable
// and hide the live region from screen readers. Once a drawer has settled (no transform, so the
// fixed toast stack keeps viewport coordinates) the stack moves into it, and back out before it leaves.
// Drawers only: their own markup is never replaced (content lives in #…-content), unlike .account-dialog.
function fxToastsInto(dialog) {
  const host = typeof document !== 'undefined' ? document.querySelector?.('#toast') : null;
  if (host && dialog?.open && dialog.classList?.contains?.('detail-drawer') && host.parentNode !== dialog && dialog.appendChild) dialog.appendChild(host);
}
function fxToastsOut(dialog) {
  const host = typeof document !== 'undefined' ? document.querySelector?.('#toast') : null;
  if (host && host.parentNode === dialog && document.body?.appendChild) document.body.appendChild(host);
}
function fxBindDialog(dialog) {
  if (fxDialogs.has(dialog)) return fxDialogs.get(dialog);
  const control = { token: 0, closing: false, animation: null, backdrop: null };
  fxDialogs.set(dialog, control);
  dialog.addEventListener?.('cancel', event => { if (fxOn('minimal') && dialog.animate) { event.preventDefault(); fxCloseDialog(dialog); } });
  dialog.addEventListener?.('close', () => { ++control.token; control.closing = false; control.animation?.cancel?.(); control.backdrop?.cancel?.(); fxToastsOut(dialog); });
  return control;
}
export function fxOpenDialog(dialog) {
  if (!dialog?.showModal) return;
  const control = fxBindDialog(dialog);
  const reopening = control.closing;
  ++control.token; control.closing = false; control.animation?.cancel?.(); control.backdrop?.cancel?.();
  if (dialog.open && !reopening) { if (dialog.id === 'drawer') fxEnter(dialog.querySelector?.('#drawer-content'), { children: true, limit: 6 }); fxToastsInto(dialog); return; }
  if (!dialog.open) dialog.showModal();
  control.animation = fxAnimate(dialog, fxDialogFrames(dialog, false), { duration: dialog.classList?.contains?.('command-palette') ? 320 : fxTime('slow', 380), easing: dialog.classList?.contains?.('command-palette') ? fxEase('spring') : fxEase('decel') }, 'minimal');
  control.backdrop = fxAnimate(dialog, [{ opacity: 0 }, { opacity: 1 }], { duration: fxTime('slow', 380), pseudoElement: '::backdrop', easing: fxEase('decel') }, 'minimal');
  if (dialog.id === 'drawer') fxEnter(dialog.querySelector?.('#drawer-content'), { children: true, limit: 6 });
  const token = control.token;
  if (!control.animation) fxToastsInto(dialog);
  else fxDone(control.animation).then(() => { if (control.token === token && dialog.open) fxToastsInto(dialog); });
}
export function fxCloseDialog(dialog, { instant = false } = {}) {
  if (!dialog?.open || !dialog.close) return;
  const control = fxBindDialog(dialog);
  if (control.closing && !instant) return control.pending;
  const token = ++control.token; control.closing = true;
  fxToastsOut(dialog);
  control.animation?.cancel?.(); control.backdrop?.cancel?.();
  control.animation = instant ? null : fxAnimate(dialog, fxDialogFrames(dialog, true), { duration: fxTime('dialog-exit', 220), easing: fxEase('accel'), fill: 'forwards' }, 'minimal');
  control.backdrop = instant ? null : fxAnimate(dialog, [{ opacity: 1 }, { opacity: 0 }], { duration: fxTime('dialog-exit', 220), pseudoElement: '::backdrop', fill: 'forwards', easing: fxEase('accel') }, 'minimal');
  const finish = () => {
    if (control.token !== token) return;
    control.closing = false;
    if (dialog.open) dialog.close();
    control.animation?.cancel?.(); control.backdrop?.cancel?.();
  };
  if (!control.animation) { finish(); return; }
  control.pending = fxDone(control.animation).then(finish);
  return control.pending;
}
export function fxInstall() {
  if (fxInstalled || typeof document === 'undefined') return;
  fxInstalled = true;
  fxPreference = document.documentElement?.getAttribute?.('data-fx-preference') || fxLevel();
  document.addEventListener?.('pointerdown', event => {
    const target = event.target?.closest?.('.btn, .nav-link, .filter-tab, .collection-tab, .icon-button, .row-button');
    if (target && event.button !== 2) fxRipple(target, event.clientX, event.clientY);
  });
  const instant = () => { fxNavPill(true); fxTabs(document, true); };
  window.addEventListener?.('resize', instant);
  if (typeof window.ResizeObserver === 'function') {
    const sidebar = document.querySelector('.sidebar');
    if (sidebar?.getBoundingClientRect) new window.ResizeObserver(instant).observe(sidebar);
  }
  if (typeof window.MutationObserver === 'function' && document.body) {
    const layout = () => `${document.body.classList?.contains?.('sidebar-collapsed')}:${document.body.classList?.contains?.('nav-open')}`;
    let previous = layout();
    new window.MutationObserver(() => { const next = layout(); if (next !== previous) { previous = next; instant(); } }).observe(document.body, { attributes: true, attributeFilter: ['class'] });
  }
  const media = window.matchMedia?.('(prefers-reduced-motion: reduce)');
  media?.addEventListener?.('change', () => fxSetLevel(fxPreference));
  document.fonts?.ready?.then(instant);
  document.querySelectorAll?.('dialog.detail-drawer, dialog.account-dialog, dialog.command-palette').forEach(fxBindDialog);
  instant();
}

// The accessible final text never changes. Its transparent grid cell reserves the
// exact final width; only the aria-hidden overlay is updated on animation frames.
export function fxCountMarkup(value, format) {
  const fxValue = Number(value);
  const fxText = format(value);
  if (!Number.isFinite(fxValue) || !fxOn()) return fxText;
  return `<span class="fx-count" data-fx-count="${fxValue}"><span class="fx-count-final">${fxText}</span><span class="fx-count-twin" aria-hidden="true">${fxText}</span></span>`;
}
export function fxCounts(root, format) {
  if (!fxOn() || typeof window === 'undefined' || !window.requestAnimationFrame) return;
  root?.querySelectorAll?.('[data-fx-count]').forEach(el => {
    const fxTwin = el.querySelector('.fx-count-twin');
    const fxValue = Number(el.dataset.fxCount);
    if (!fxTwin || !el.animate || !Number.isFinite(fxValue)) return;
    let fxStart;
    const fxFrame = time => {
      if (el.isConnected === false || !fxOn()) { fxTwin.textContent = format(fxValue); return; }
      fxStart ??= time;
      const fxProgress = Math.min(1, (time - fxStart) / 900);
      fxTwin.textContent = format(Math.round(fxValue * (1 - Math.pow(1 - fxProgress, 3))));
      if (fxProgress < 1) window.requestAnimationFrame(fxFrame);
    };
    window.requestAnimationFrame(fxFrame);
  });
}
export function fxCharts(root) {
  if (!fxOn()) return;
  const fxGrow = (selector, start, style) => root?.querySelectorAll?.(selector).forEach((el, i) => {
    if (!el.animate) return;
    Object.assign(el.style, style);
    fxAnimate(el, [{ transform: start, opacity: 0 }, { transform: 'scale(1)', opacity: 1 }], { duration: 700, delay: i * 40, easing: fxEase('decel') });
  });
  fxGrow('svg.overview-bar g[data-label] rect', 'scaleY(0)', { transformBox: 'fill-box', transformOrigin: 'bottom' });
  fxGrow('svg.overview-pie g[data-label]', 'scale(.85)', { transformBox: 'view-box', transformOrigin: 'center' });
  fxGrow('.source-bar-fill, .label-bar-fill, .meter-fill, [data-fx-meter]', 'scaleX(0)', { transformOrigin: 'left' });
  root?.querySelectorAll?.('.trends-chart polyline, .trends-chart path, .overview-line path, .overview-area path').forEach(el => {
    if (!el.animate || !el.getTotalLength) return;
    try {
      const fxLength = el.getTotalLength();
      const fxOld = el.style.strokeDasharray;
      el.style.strokeDasharray = String(fxLength);
      const fxDrawing = fxAnimate(el, [{ strokeDashoffset: fxLength }, { strokeDashoffset: 0 }], { duration: 900, easing: fxEase('decel') });
      fxDone(fxDrawing).then(() => { el.style.strokeDasharray = fxOld; });
    } catch { /* Hidden or unsupported SVG geometry keeps the final drawing. */ }
  });
}
export function fxBadge(el, value) {
  if (!el?.dataset) return null;
  const fxPrevious = el.dataset.fxCount;
  el.dataset.fxCount = String(value);
  if (fxPrevious === undefined || Number(value) <= Number(fxPrevious) || !fxOn() || !el.animate) return null;
  const fxPop = fxAnimate(el, [{ transform: 'scale(1)' }, { transform: 'scale(1.35)' }, { transform: 'scale(1)' }], { duration: 420 });
  el.classList.add('fx-badge-ring');
  const fxRing = fxAnimate(el, [{ transform: 'scale(1)', opacity: .7 }, { transform: 'scale(1.9)', opacity: 0 }], { duration: 650, pseudoElement: '::after' });
  fxDone(fxRing).then(() => el.classList.remove('fx-badge-ring'));
  return fxPop;
}
export function fxReviewPositions(root) {
  const fxPositions = new Map();
  if (fxOn()) root?.querySelectorAll?.('[data-review-card]').forEach(el => {
    if (el.animate && el.getBoundingClientRect) fxPositions.set(el.dataset.reviewCard, el.getBoundingClientRect());
  });
  return fxPositions;
}
export function fxReviewFlip(root, positions) {
  if (!fxOn()) return;
  root?.querySelectorAll?.('[data-review-card]').forEach(el => {
    const fxOld = positions.get(el.dataset.reviewCard);
    if (!fxOld || !el.getBoundingClientRect) return;
    const fxNew = el.getBoundingClientRect();
    fxAnimate(el, [{ transform: `translate(${fxOld.left - fxNew.left}px, ${fxOld.top - fxNew.top}px)` }, { transform: 'translate(0, 0)' }], { duration: 300 });
  });
}
const fxTabStates = new WeakMap();
const fxTabHistory = new Map();
export function fxTabInk(host, instant = false, key = host) {
  if (!host?.getBoundingClientRect || typeof document === 'undefined' || !document.createElement) return null;
  let fxState = fxTabStates.get(host);
  if (!fxOn('minimal')) {
    fxState?.animation?.cancel?.(); fxState?.ink.remove();
    host.classList?.remove('fx-has-ink'); fxTabStates.delete(host); fxTabHistory.delete(key); return null;
  }
  const fxActive = host.querySelector?.('[aria-selected="true"], .active, [aria-current]:not([aria-current="false"])');
  if (!fxActive?.getBoundingClientRect) return null;
  const fxRect = fxActive.getBoundingClientRect(), fxBounds = host.getBoundingClientRect();
  if (!fxRect.width || !fxRect.height) return null;
  if (!fxState) {
    const fxInk = document.createElement('span'); fxInk.className = 'fx-tab-ink'; fxInk.setAttribute('aria-hidden', 'true');
    host.appendChild(fxInk); host.classList?.add('fx-has-ink');
    fxState = { ink: fxInk, position: fxTabHistory.get(key) }; fxTabStates.set(host, fxState);
  }
  const fxPosition = { x: fxRect.left - fxBounds.left - (host.clientLeft || 0) + (host.scrollLeft || 0), y: fxRect.bottom - fxBounds.top - (host.clientTop || 0) + (host.scrollTop || 0) - 2, width: fxRect.width };
  const fxTransform = p => `translate(${p.x}px, ${p.y}px) scaleX(${p.width})`;
  fxState.animation?.cancel?.();
  fxState.ink.style.transform = fxTransform(fxPosition);
  if (!instant && fxState.position && fxTransform(fxState.position) !== fxTransform(fxPosition)) fxState.animation = fxAnimate(fxState.ink, [{ transform: fxTransform(fxState.position) }, { transform: fxTransform(fxPosition) }], { duration: 300 }, 'minimal');
  fxState.position = fxPosition; fxTabHistory.set(key, fxPosition);
  return fxState.ink;
}
export function fxTabs(root, instant = false) {
  root?.querySelectorAll?.('.filter-tabs, .collection-tabs').forEach((host, i) => fxTabInk(host, instant, `${host.getAttribute?.('aria-label') || 'tabs'}:${i}`));
}
