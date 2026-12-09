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
  const candidates = [...(root.querySelectorAll?.('.panel, .stat-card, .job-card, .review-card, .message-card, tbody > tr') || [])];
  const elements = options.children ? [...(root.children || [])] : candidates.filter(el => !candidates.some(parent => parent !== el && parent.contains?.(el)));
  (elements.length ? elements : [root]).slice(0, options.limit || 10).forEach((el, i) => fxAnimate(el, [{ opacity: 0, transform: 'translateY(10px)' }, { opacity: 1, transform: 'translateY(0)' }], { duration: fxTime('page-enter', 320), delay: i * fxTime('stagger', 45), easing: fxEase('decel') }));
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
  const account = dialog.classList?.contains?.('account-dialog');
  // Drawers slide as a solid sheet; fading them would show the page through the panel mid-slide.
  const start = account ? { transform: 'scale(.96)', opacity: 0 } : { transform: 'translateX(100%)' };
  const end = account ? { transform: 'scale(1)', opacity: 1 } : { transform: 'translateX(0)' };
  return closing ? [end, start] : [start, end];
}
function fxBindDialog(dialog) {
  if (fxDialogs.has(dialog)) return fxDialogs.get(dialog);
  const control = { token: 0, closing: false, animation: null, backdrop: null };
  fxDialogs.set(dialog, control);
  dialog.addEventListener?.('cancel', event => { if (fxOn('minimal') && dialog.animate) { event.preventDefault(); fxCloseDialog(dialog); } });
  dialog.addEventListener?.('close', () => { ++control.token; control.closing = false; control.animation?.cancel?.(); control.backdrop?.cancel?.(); });
  return control;
}
export function fxOpenDialog(dialog) {
  if (!dialog?.showModal) return;
  const control = fxBindDialog(dialog);
  const reopening = control.closing;
  ++control.token; control.closing = false; control.animation?.cancel?.(); control.backdrop?.cancel?.();
  if (dialog.open && !reopening) { if (dialog.id === 'drawer') fxEnter(dialog.querySelector?.('#drawer-content'), { children: true, limit: 6 }); return; }
  if (!dialog.open) dialog.showModal();
  control.animation = fxAnimate(dialog, fxDialogFrames(dialog, false), { duration: fxTime('slow', 380), easing: fxEase('decel') }, 'minimal');
  control.backdrop = fxAnimate(dialog, [{ opacity: 0 }, { opacity: 1 }], { duration: fxTime('slow', 380), pseudoElement: '::backdrop', easing: fxEase('decel') }, 'minimal');
  if (dialog.id === 'drawer') fxEnter(dialog.querySelector?.('#drawer-content'), { children: true, limit: 6 });
}
export function fxCloseDialog(dialog, { instant = false } = {}) {
  if (!dialog?.open || !dialog.close) return;
  const control = fxBindDialog(dialog);
  if (control.closing && !instant) return control.pending;
  const token = ++control.token; control.closing = true;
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
  const instant = () => fxNavPill(true);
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
  document.querySelectorAll?.('dialog.detail-drawer, dialog.account-dialog').forEach(fxBindDialog);
  instant();
}
