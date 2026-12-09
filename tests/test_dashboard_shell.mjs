/** Sidebar interactions without a browser or network. */
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';

const source = await readFile(new URL('../src/telegram_demo/dashboard/shell.js', import.meta.url), 'utf8');
function setup(stored = '0', narrow = false) {
  const classes = new Set();
  const storage = new Map([['sidebar-collapsed', stored]]);
  const makeNode = () => ({
    attrs: new Map(), events: {},
    setAttribute(key, value) { this.attrs.set(key, value); },
    removeAttribute(key) { this.attrs.delete(key); },
    addEventListener(key, handler) { this.events[key] = handler; },
    focus() { this.focused = true; },
  });
  const nodes = Object.fromEntries(['mobile-menu', 'sidebar', 'sidebar-toggle', 'sidebar-scrim'].map(id => [id, makeNode()]));
  nodes.sidebar.contains = node => node === nodes['sidebar-toggle'];
  const link = makeNode();
  link.querySelector = () => ({ textContent: 'Tin nhắn' });
  const media = { matches: narrow, addEventListener(key, handler) { this[key] = handler; } };
  const document = {
    body: { classList: {
      contains: name => classes.has(name),
      remove: name => classes.delete(name),
      toggle(name, value) { const on = value ?? !classes.has(name); if (on) classes.add(name); else classes.delete(name); return on; },
    } },
    getElementById: id => nodes[id],
    querySelectorAll: () => [link],
    events: {}, addEventListener(key, handler) { this.events[key] = handler; },
  };
  const windowEvents = {};
  vm.runInNewContext(source, {
    document, window: { matchMedia: () => media, addEventListener(type, handler) { windowEvents[type] = handler; } },
    localStorage: { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value) },
    MutationObserver: class { observe() {} },
  });
  return { nodes, document, classes, storage, link, media, windowEvents };
}

const desktop = setup();
const toggle = desktop.nodes['sidebar-toggle'];
assert.equal(toggle.attrs.get('aria-expanded'), 'true');
toggle.events.click();
assert(desktop.classes.has('sidebar-collapsed'));
assert.equal(toggle.attrs.get('aria-expanded'), 'false');
assert.equal(toggle.attrs.get('aria-label'), 'Mở rộng thanh bên');
assert.equal(desktop.storage.get('sidebar-collapsed'), '1');
assert.equal(desktop.link.title, 'Tin nhắn');
toggle.events.click();
assert(!desktop.classes.has('sidebar-collapsed'));
assert.equal(toggle.attrs.get('aria-expanded'), 'true');
assert.equal(desktop.storage.get('sidebar-collapsed'), '0');
assert(setup('1').classes.has('sidebar-collapsed'), 'saved collapsed state is restored');
console.log('PASS sidebar collapse, expand, accessible labels and persistence');

const mobile = setup('1', true);
assert.equal(mobile.nodes.sidebar.inert, true, 'closed mobile sidebar is not focusable');
mobile.classes.add('nav-open');
mobile.media.change();
assert.equal(mobile.nodes.sidebar.inert, false);
mobile.document.activeElement = mobile.nodes['sidebar-toggle'];
mobile.document.events.keydown({ key: 'Escape' });
assert(!mobile.classes.has('nav-open'));
assert.equal(mobile.nodes.sidebar.inert, true);
assert(mobile.nodes['mobile-menu'].focused, 'closing returns focus to the inline menu button');
console.log('PASS mobile sidebar visibility, Escape and focus restoration');

for (const level of ['full', 'minimal', 'off']) {
  desktop.windowEvents['dashboard:fx-level']({ detail: level });
  assert.equal(desktop.storage.get('dashboard-fx'), level);
}
desktop.windowEvents['dashboard:fx-level']({ detail: 'invalid' });
assert.equal(desktop.storage.get('dashboard-fx'), 'off');
const entrance = await readFile(new URL('../src/telegram_demo/dashboard/entrance.js', import.meta.url), 'utf8');
for (const stored of ['full', 'minimal', 'off', 'invalid', null]) {
  for (const reduced of [false, true]) {
    const attrs = new Map(); const classes = new Set();
    vm.runInNewContext(entrance, {
      document: { documentElement: { setAttribute(key, value) { attrs.set(key, value); }, classList: { add(name) { classes.add(name); } } } },
      window: { matchMedia: () => ({ matches: reduced }) },
      localStorage: { getItem() { return stored; } }, setTimeout() {},
    });
    const expected = reduced ? 'off' : ['full', 'minimal', 'off'].includes(stored) ? stored : 'full';
    assert.equal(attrs.get('data-fx'), expected);
    assert.equal(attrs.get('data-motion'), expected === 'off' ? 'off' : '');
    assert.equal(classes.has('m-enter'), expected === 'full');
  }
}
console.log('PASS motion preference persistence, validation, prepaint levels and reduced motion entrance');
