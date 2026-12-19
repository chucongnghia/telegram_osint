import { fxTabs } from './fx.js';
import { $, $$, VIEWS, WORKSPACE_TABS, canAdmin, esc, state } from './common.js';
import { scheduleWatchPoll } from './watches.js';

export function workspaceTab(view, params = state.params) {
  const tabs = (WORKSPACE_TABS[view] || []).filter(([, , options]) => !options?.admin || canAdmin());
  const tab = params.get('tab');
  if (tabs.some(([id]) => id === tab)) return tab;
  return ['image', 'video'].includes(view) && params.has('analysis') && !params.has('tab') ? 'results' : tabs[0]?.[0];
}
export function workspaceTabs(view) {
  const active = workspaceTab(view);
  return `<div class="collection-tabs" role="tablist" aria-label="${esc(VIEWS[view][0])}">${WORKSPACE_TABS[view].map(([id, label, options]) => `<button type="button" class="collection-tab" id="${view}-tab-${id}" role="tab" aria-controls="${view}-panel-${id}" aria-selected="${active === id}" tabindex="${active === id ? 0 : -1}" data-action="${view === 'collection' ? 'collection-tab' : 'workspace-tab'}" data-workspace="${view}" data-tab="${id}"${options?.admin === true ? ' data-admin-only' : ''}>${esc(label)}</button>`).join('')}</div>`;
}
export function workspaceTabPanel(view, id, content, { admin = false } = {}) {
  return `<div class="collection-tab-panel" id="${view}-panel-${id}" role="tabpanel" aria-labelledby="${view}-tab-${id}" tabindex="0"${admin ? ' data-admin-only' : ''}${workspaceTab(view) === id ? '' : ' hidden'}><div class="section-stack">${content}</div></div>`;
}
export function collectionTab() { return workspaceTab('collection'); }
export function collectionTabs() { return workspaceTabs('collection'); }
export function collectionTabPanel(id, content) { return workspaceTabPanel('collection', id, content); }
export function activateWorkspaceTab(view, value, { focus = false, updateUrl = true, instant = false } = {}) {
  const tabs = WORKSPACE_TABS[view];
  if (!tabs) return;
  const available = tabs.filter(([, , options]) => !options?.admin || canAdmin());
  const tab = available.some(([id]) => id === value) ? value : available[0]?.[0];
  if (!tab) return;
  state.params.set('tab', tab);
  if (updateUrl) {
    const hash = `#${view}?${state.params.toString()}`;
    if (location.hash !== hash) window.history.pushState(null, '', hash);
  }
  for (const [id] of tabs) {
    const active = id === tab;
    const control = $(`#${view}-tab-${id}`);
    control?.setAttribute('aria-selected', String(active));
    control?.setAttribute('tabindex', active ? '0' : '-1');
    const pane = $(`#${view}-panel-${id}`);
    if (pane) pane.hidden = !active;
  }
  const control = $(`#${view}-tab-${tab}`);
  const strip = $('.collection-tabs');
  // Reveal a linked/keyboard-selected tab without moving the page vertically.
  if (strip && control) {
    if (control.offsetLeft < strip.scrollLeft) strip.scrollLeft = control.offsetLeft;
    else if (control.offsetLeft + control.offsetWidth > strip.scrollLeft + strip.clientWidth) {
      strip.scrollLeft = control.offsetLeft + control.offsetWidth - strip.clientWidth;
    }
  }
  if (focus) control?.focus({ preventScroll: true });
  fxTabs($('#view-root'), instant);
  scheduleWatchPoll();
}
export function activateCollectionTab(value, options) { activateWorkspaceTab('collection', value, options); }
export function handleWorkspaceTabKeydown(event) {
  const control = event.target.closest('[role="tab"][data-workspace]');
  if (!control || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
  const view = control.dataset.workspace || 'collection';
  const tabs = WORKSPACE_TABS[view]?.filter(([id]) => {
    const control = $(`#${view}-tab-${id}`);
    return control && !control.hidden;
  });
  if (!tabs?.length) return;
  const index = tabs.findIndex(([id]) => id === control.dataset.tab);
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
    : (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
  event.preventDefault();
  activateWorkspaceTab(view, tabs[next][0], { focus: true });
}
function handleCollectionTabKeydown(event) { handleWorkspaceTabKeydown(event); }
export function rememberCollectionDrafts() {
  const root = $('#view-root');
  if (root?.dataset.view !== 'collection') return;
  const fields = $$('#collect-search-form input, #watch-form input, #watch-form textarea, #watch-form select, #collect-manual-source, #collect-global-limit, #collect-linked-groups', root);
  for (const input of fields) {
    if (input.id) state.collectionDrafts.set(input.id, { value: input.value, checked: input.checked });
  }
}
export function restoreCollectionDrafts() {
  for (const [id, draft] of state.collectionDrafts) {
    const input = $(`#${id}`);
    if (!input) continue;
    input.value = draft.value;
    if (typeof draft.checked === 'boolean') input.checked = draft.checked;
  }
}
export function mediaDraftKey(view, db = state.db) { return `${db}:${view}`; }
export function rememberMediaDrafts() {
  const root = $('#view-root');
  const view = root?.dataset.view;
  if (!['image', 'video'].includes(view)) return;
  const fields = new Map();
  for (const input of $$('form input, form textarea, form select', root)) {
    // Consent belongs to one submission, never to a restored form snapshot.
    if (input.id && input.name !== 'allow_remote') fields.set(input.id, { value: input.value, checked: input.checked });
  }
  if (!fields.size) return; // A loading skeleton must not erase the last real form snapshot.
  state.mediaDrafts.set(mediaDraftKey(view, root.dataset.db ?? state.db), { fields, analysis: root.dataset.analysis ?? (state.params.get('analysis') || '') });
}
export function restoreMediaDrafts() {
  const draft = state.mediaDrafts.get(mediaDraftKey(state.view));
  if (!draft) return;
  for (const [id, saved] of draft.fields) {
    const input = $(`#${id}`);
    if (!input || input.name === 'allow_remote') continue;
    if (id === `${state.view}-classify-id` && draft.analysis !== (state.params.get('analysis') || '')) continue;
    // Do not resurrect a deleted file/result, or enable an unavailable provider.
    if (input.options && ![...input.options].some((option) => option.value === saved.value)) continue;
    input.value = saved.value;
    if (typeof saved.checked === 'boolean') input.checked = !input.disabled && saved.checked;
  }
}
