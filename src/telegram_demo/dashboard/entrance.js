(() => {
  let level = 'full';
  try { const stored = localStorage.getItem('dashboard-fx'); if (['full', 'minimal', 'off'].includes(stored)) level = stored; } catch { /* Browser storage may be unavailable. */ }
  const html = document.documentElement;
  html.setAttribute('data-fx-preference', level);
  const effective = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches ? 'off' : level;
  html.setAttribute('data-fx', effective);
  html.setAttribute('data-motion', effective === 'off' ? 'off' : '');
  if (effective !== 'full') return;
  html.classList.add('m-enter');
  setTimeout(() => html.classList.add('m-enter-done'), 700);
})();
// Pick the task theme before first paint; app.js keeps it in sync (VIEW_THEMES in js/common.js).
(() => {
  const themes = {
    messages: 'investigation', classify: 'investigation', reviews: 'investigation', profiles: 'investigation', cases: 'investigation',
    spread: 'advanced', image: 'advanced', video: 'advanced',
  };
  const view = window.location?.hash?.slice(1).split('?')[0] || '';
  document.documentElement.setAttribute('data-theme', Object.hasOwn(themes, view) ? themes[view] : 'foundation');
})();
