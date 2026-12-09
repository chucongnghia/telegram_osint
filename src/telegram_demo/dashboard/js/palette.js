import { $, $$, canAdmin, esc, toast } from './common.js';
import { fxCloseDialog, fxOn, fxOpenDialog } from './fx.js';
import { openMessage } from './messages.js';
import { navigate } from '../app.js';

export function paletteNormalize(value) {
  return String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/đ/g, 'd').replace(/Đ/g, 'D').toLowerCase();
}
export function paletteCommands(query, views, admin = false) {
  const text = String(query || '').trim();
  const commands = views.filter(view => admin || !view.admin).map(view => ({ label: `Đi tới ${view.label}`, view: view.id, params: {} }));
  if (admin) commands.push({ label: 'Thu thập dữ liệu', view: 'collection', params: {} });
  commands.push({ label: 'Mở hàng chờ duyệt', view: 'reviews', params: {} }, { label: 'Xem tác vụ đang chạy', view: 'jobs', params: {} });
  const filtered = commands.filter(command => paletteNormalize(command.label).includes(paletteNormalize(text)));
  if (/^#?[1-9][0-9]*$/.test(text) && Number.isSafeInteger(Number(text.replace('#', '')))) filtered.unshift({ label: `Mở tin #${text.replace('#', '')}`, message: Number(text.replace('#', '')) });
  // Matching commands come first (typing "duyet" should land on "Đi tới Duyệt"); full-text search is the fallback.
  else if (text) filtered.push({ label: `Tìm tin có “${text}”`, view: 'messages', params: { query: text } });
  return filtered;
}
export function paletteSelection(index, key, length) {
  if (!length) return -1;
  if (key === 'ArrowDown') return (index + 1 + length) % length;
  if (key === 'ArrowUp') return index < 0 ? length - 1 : (index - 1 + length) % length;
  if (key === 'Home') return 0;
  if (key === 'End') return length - 1;
  return Math.max(0, Math.min(length - 1, index));
}
let paletteItems = [];
let paletteIndex = -1;
let paletteRunning = false;
function paletteHighlight() {
  const dialog = $('#command-palette');
  const input = $('#palette-query');
  const options = $$('#palette-options [role="option"]');
  options.forEach((option, index) => option.setAttribute('aria-selected', String(index === paletteIndex)));
  const active = options[paletteIndex];
  if (!active) { input?.removeAttribute?.('aria-activedescendant'); return; }
  input?.setAttribute('aria-activedescendant', active.id);
  const highlight = $('#palette-highlight');
  if (highlight) {
    highlight.style.transition = fxOn() ? '' : 'none';
    highlight.style.transform = `translateY(${active.offsetTop || 0}px)`;
    highlight.style.height = `${active.offsetHeight || 44}px`;
    highlight.hidden = false;
  }
  if (dialog?.open) active.scrollIntoView?.({ block: 'nearest' });
}
function paletteRender() {
  const views = $$('.sidebar .nav-link[data-view]').map(node => ({ id: node.dataset.view, label: node.querySelector?.('span')?.textContent || node.textContent, admin: node.hasAttribute?.('data-admin-only') || Boolean(node.closest?.('[data-admin-only]')) }));
  paletteItems = paletteCommands($('#palette-query')?.value, views, canAdmin());
  paletteIndex = paletteSelection(0, '', paletteItems.length);
  $('#palette-options').innerHTML = '<span id="palette-highlight" class="palette-highlight" aria-hidden="true" hidden></span>' + paletteItems.map((item, index) => `<div id="palette-option-${index}" role="option" aria-selected="${index === 0}" data-palette-index="${index}">${esc(item.label)}</div>`).join('');
  paletteHighlight();
}
async function paletteRun() {
  const command = paletteItems[paletteIndex];
  if (!command || paletteRunning) return;
  paletteRunning = true;
  try {
    await fxCloseDialog($('#command-palette'));
    if (command.message) await openMessage(command.message);
    else await navigate(command.view, command.params);
  } catch (error) { toast(error.message, true); }
  finally { paletteRunning = false; }
}
function paletteOpen() {
  const dialog = $('#command-palette');
  if (!dialog || paletteRunning) return;
  document.body?.classList?.remove('nav-open'); // the mobile menu would otherwise stay open behind the palette
  $('#palette-query').value = '';
  paletteRender();
  fxOpenDialog(dialog);
  $('#palette-query')?.focus?.();
  paletteHighlight();
}
export function installPalette() {
  $('#palette-launch')?.addEventListener('click', paletteOpen);
  $('#palette-query')?.addEventListener('input', paletteRender);
  const dialog = $('#command-palette');
  dialog?.addEventListener('click', event => {
    const option = event.target.closest?.('[data-palette-index]');
    if (option) { paletteIndex = Number(option.dataset.paletteIndex); paletteRun(); return; }
    if (event.target !== dialog) return;
    if (!dialog.getBoundingClientRect) { fxCloseDialog(dialog); return; }
    const rect = dialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) fxCloseDialog(dialog);
  });
  dialog?.addEventListener('pointermove', event => {
    const option = event.target.closest?.('[data-palette-index]');
    if (option && paletteIndex !== Number(option.dataset.paletteIndex)) { paletteIndex = Number(option.dataset.paletteIndex); paletteHighlight(); }
  });
  document.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault(); event.stopImmediatePropagation?.();
      if (!event.repeat) paletteOpen();
      return;
    }
    if (!dialog?.open) return;
    if (event.key === 'Escape') { event.preventDefault(); event.stopImmediatePropagation?.(); fxCloseDialog(dialog); return; }
    if (event.isComposing) return;
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault(); event.stopImmediatePropagation?.();
      paletteIndex = paletteSelection(paletteIndex, event.key, paletteItems.length); paletteHighlight();
    } else if (event.key === 'Enter') { event.preventDefault(); event.stopImmediatePropagation?.(); paletteRun(); }
  }, true);
}
