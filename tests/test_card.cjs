const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

class Element {
  constructor(tag = '') { this.tagName = tag; this.children = []; this.attributes = {}; this.handlers = {}; }
  set innerHTML(value) {
    this.html = value;
    if (this.tagName === 'shadow') {
      this.children = ['toolbar', 'status', 'error', 'body'].map(name => {
        const node = new Element('div'); node.className = name; return node;
      });
    }
  }
  append(...children) { this.children.push(...children); }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, fn) { this.handlers[name] = fn; }
  all() { return this.children.flatMap(child => [child, ...child.all()]); }
  querySelector(selector) { return this.all().find(child => child.className === selector.slice(1)); }
  querySelectorAll(selector) {
    return this.all().filter(child => selector === '.drag' ? child.className === 'drag' : ['button', 'input', 'select'].includes(child.tagName));
  }
}
class HTMLElement {
  attachShadow() { this.shadowRoot = new Element('shadow'); }
}
let Card;
const prompts = [];
const context = {
  HTMLElement, document: {createElement: tag => new Element(tag)},
  customElements: {define: (_name, card) => { Card = card; }},
  window: {prompt: () => prompts.shift(), confirm: () => true},
  setInterval, clearInterval,
};
vm.runInNewContext(fs.readFileSync('www/anylist-card.js', 'utf8'), context);

function fixture(categoryId = '') {
  const data = {lists: [{id: 'list', name: 'Groceries', group_id: 'group',
    categories: [{id: 'a', name: 'Produce'}, {id: 'b', name: 'Pantry'}],
    items: [{id: 'item', name: 'Milk', quantity: '2', checked: false, category_id: categoryId}]}]};
  const card = new Card();
  card.setConfig({entry_id: 'entry'});
  card._hass = {user: {is_admin: true}, callWS: async () => data};
  card.data = data;
  card.selected = 'list';
  card.render();
  return {card, data};
}
function editButton(card) {
  return card.shadowRoot.all().find(el => el.attributes['aria-label'] === 'Edit Milk');
}

test('mutation during read waits, with controls disabled and status shown', async () => {
  const {card, data} = fixture();
  let finishRead;
  const calls = [];
  card._hass.callWS = msg => {
    calls.push(msg.action);
    if (msg.action === 'read') return new Promise(resolve => { finishRead = resolve; });
    return Promise.resolve(data);
  };
  const read = card.call('read');
  await Promise.resolve();
  assert.equal(card.shadowRoot.querySelector('.status').textContent, 'Updating AnyList…');
  assert.ok(card.shadowRoot.querySelectorAll('button, input, select').every(el => el.disabled));
  assert.ok(card.shadowRoot.querySelectorAll('.drag').every(el => !el.draggable));
  const write = card.call('item_check', {list_id: 'list', item_id: 'item', checked: true});
  assert.deepEqual(calls, ['read']);
  finishRead(data);
  await Promise.all([read, write]);
  assert.deepEqual(calls, ['read', 'item_check']);
  assert.equal(card.busy, false);
  assert.equal(card.shadowRoot.querySelector('.status').textContent, undefined);
});

test('a failed queued request stays visible after a later success', async () => {
  const {card, data} = fixture();
  let count = 0;
  card._hass.callWS = async () => { if (!count++) throw new Error('Read failed'); return data; };
  await Promise.all([card.call('read'), card.call('item_delete')]);
  assert.equal(count, 2);
  assert.equal(card.shadowRoot.querySelector('.error').textContent, 'Read failed');
});

test('editing an uncategorized item can keep its category', async () => {
  const {card, data} = fixture();
  let sent;
  card._hass.callWS = async msg => { sent = msg; return data; };
  prompts.push('Oat milk', '3', '');
  await editButton(card).handlers.click();
  await card.pending;
  assert.equal(sent.action, 'item_update');
  assert.equal(sent.name, 'Oat milk');
  assert.equal(sent.quantity, '3');
  assert.equal(Object.hasOwn(sent, 'category_id'), false);
});

test('editing can choose a category or reject an invalid category', async () => {
  const {card, data} = fixture();
  let sent;
  card._hass.callWS = async msg => { sent = msg; return data; };
  prompts.push('Milk', '2', '2');
  await editButton(card).handlers.click();
  await card.pending;
  assert.equal(sent.category_id, 'b');
  sent = null;
  prompts.push('Milk', '2', '0');
  await editButton(card).handlers.click();
  assert.equal(sent, null);
  assert.match(card.error, /valid category/);
});
