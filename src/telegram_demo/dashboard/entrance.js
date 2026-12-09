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
