/* AnyList dashboard card. All AnyList communication stays in Home Assistant. */
class AnyListCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'});
    this.data = {lists: []};
    this.selected = '';
    this.error = '';
    this.busy = false;
    this.requests = 0;
    this.pending = Promise.resolve();
  }
  setConfig(config) {
    if (!config.entry_id) throw new Error('AnyList card requires entry_id');
    this.config = config;
    if (this._hass && this.isConnected && !this.started) this.start();
  }
  set hass(value) {
    this._hass = value;
    if (!this.started && this.isConnected && this.config) this.start();
  }
  connectedCallback() { if (this._hass && this.config && !this.started) this.start(); }
  disconnectedCallback() { clearInterval(this.timer); this.started = false; }
  start() {
    this.started = true;
    this.render();
    this.call('read');
    this.timer = setInterval(() => {
      if (!this.busy && !this.shadowRoot.activeElement) this.call('read');
    }, 30000);
  }
  async call(action, fields = {}) {
    if (action === 'read' && this.busy) return;
    if (!this.busy) this.error = '';
    this.busy = true;
    this.requests++;
    this.showBusy();
    const request = this.pending.then(async () => {
      try {
        this.data = await this._hass.callWS({type: 'anylist/dashboard', entry_id: this.config.entry_id, action, ...fields});
        if (!this.data.lists.some(l => l.id === this.selected)) this.selected = this.data.lists[0]?.id || '';
      } catch (e) {
        this.error = e.message || 'Request failed';
      } finally {
        this.requests--;
        if (!this.requests) {
          this.busy = false;
          this.render();
        }
      }
    });
    this.pending = request;
    return request;
  }
  showBusy() {
    const status = this.shadowRoot.querySelector('.status');
    if (status) status.textContent = 'Updating AnyList…';
    this.shadowRoot.querySelectorAll('button, input, select').forEach(control => { control.disabled = true; });
    this.shadowRoot.querySelectorAll('.drag').forEach(handle => { handle.draggable = false; });
  }
  escape(s) { return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c])); }
  button(label, fn, title = label) {
    const button = document.createElement('button');
    button.textContent = label;
    button.title = title;
    button.setAttribute('aria-label', title);
    button.addEventListener('click', fn);
    return button;
  }
  async promptName(message, value = '') {
    return window.prompt(message, value);
  }
  render() {
    const root = this.shadowRoot;
    root.innerHTML = `<style>
      ha-card { padding: 16px; } .toolbar,.row,.category-head { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
      .toolbar { margin-bottom:12px; } select,input,button { font:inherit; min-height:44px; max-width:100%; box-sizing:border-box; }
      button { cursor:pointer; padding: 6px 10px; } select,input { padding: 6px; }
      .category { border-top: 1px solid var(--divider-color, #ccc); margin-top:8px; }
      .category-head h3 { flex:1; min-width:90px; margin:8px 0; } .row { padding:3px 0; }
      .row .name { flex:1; min-width:80px; overflow-wrap:anywhere; } .checked { text-decoration:line-through; opacity:.7; }
      .error { color:var(--error-color, #b00020); } .drag { cursor:grab; touch-action:auto; }
      label { display:inline-flex; align-items:center; gap:4px; } input[type=checkbox] { width:24px; height:24px; }
    </style><ha-card><div class="toolbar"></div><div class="status" role="status" aria-live="polite"></div><div class="error" role="alert"></div><div class="body"></div></ha-card>`;
    root.querySelector('.error').textContent = this.error;
    const toolbar = root.querySelector('.toolbar');
    const select = document.createElement('select');
    select.setAttribute('aria-label', 'Shopping list');
    select.innerHTML = this.data.lists.map(l => `<option value="${this.escape(l.id)}">${this.escape(l.name)}</option>`).join('');
    select.value = this.selected;
    select.onchange = () => { this.selected = select.value; this.render(); };
    toolbar.append(select, this.button('Refresh', () => this.call('read')));
    if (this._hass?.user?.is_admin) toolbar.append(this.button('New list', async () => {
      const name = await this.promptName('New list name'); if (name?.trim()) this.call('list_create', {name});
    }));
    const list = this.data.lists.find(l => l.id === this.selected);
    if (!list) { root.querySelector('.body').textContent = 'No lists available.'; return; }
    const admin = this._hass?.user?.is_admin;
    const list_id = list.id;
    if (admin) {
      toolbar.append(this.button('Rename list', async () => { const name = await this.promptName('List name', list.name); if (name?.trim()) this.call('list_rename', {list_id, name}); }));
      toolbar.append(this.button('Delete list', () => { if (window.confirm(`Delete list "${list.name}"?`)) this.call('list_delete', {list_id}); }));
    }
    const body = root.querySelector('.body');
    if (admin && list.group_id) {
      const form = document.createElement('form');
      form.className = 'toolbar';
      form.innerHTML = `<input name="name" aria-label="Item name" placeholder="Item name" required><input name="quantity" aria-label="Quantity" placeholder="Quantity"><select name="category" aria-label="Category"><option value="">Automatic category</option>${list.categories.map(c => `<option value="${this.escape(c.id)}">${this.escape(c.name)}</option>`).join('')}</select><button type="submit">Add item</button>`;
      form.onsubmit = e => { e.preventDefault(); const f = new FormData(form); this.call('item_create', {list_id, name:f.get('name'), quantity:f.get('quantity'), category_id:f.get('category')}); };
      body.append(form, this.button('New category', async () => { const name = await this.promptName('New category name'); if (name?.trim()) this.call('category_create', {list_id, name}); }));
    }
    const reorder = (from, to) => {
      if (from === to || from < 0 || to < 0 || to >= list.categories.length) return;
      const ids = list.categories.map(c => c.id); ids.splice(to, 0, ids.splice(from, 1)[0]);
      this.call('category_reorder', {list_id, category_ids: ids});
    };
    const renderItems = (container, items) => items.forEach(item => {
      const row = document.createElement('div'); row.className = 'row';
      const label = document.createElement('label');
      const check = document.createElement('input'); check.type = 'checkbox'; check.checked = item.checked; check.disabled = !admin;
      check.setAttribute('aria-label', `Mark ${item.name} ${item.checked ? 'not purchased' : 'purchased'}`);
      check.onchange = () => this.call('item_check', {list_id, item_id:item.id, checked:check.checked});
      label.append(check); row.append(label);
      const name = document.createElement('span'); name.className = `name ${item.checked ? 'checked' : ''}`;
      name.textContent = item.name + (item.quantity ? ` — ${item.quantity}` : ''); row.append(name);
      if (admin) {
        row.append(this.button('Edit', async () => {
          const name = await this.promptName('Item name', item.name); if (name === null || !name.trim()) return;
          const quantity = window.prompt('Quantity (leave empty to clear)', item.quantity); if (quantity === null) return;
          const options = list.categories.map((c, i) => `${i + 1}: ${c.name}`).join('\n');
          const answer = window.prompt(`Category number (leave blank to keep current):\n${options}`, '');
          if (answer === null) return;
          const fields = {list_id, item_id:item.id, name, quantity};
          if (answer.trim()) {
            const index = Number(answer.trim()) - 1;
            if (!/^[1-9]\d*$/.test(answer.trim()) || index >= list.categories.length) { this.error = 'Choose a valid category number or leave it blank.'; this.render(); return; }
            fields.category_id = list.categories[index].id;
          }
          this.call('item_update', fields);
        }, `Edit ${item.name}`));
        row.append(this.button('Delete', () => { if (window.confirm(`Delete "${item.name}"?`)) this.call('item_delete', {list_id, item_id:item.id}); }, `Delete ${item.name}`));
      }
      container.append(row);
    });
    list.categories.forEach((category, index) => {
      const section = document.createElement('section'); section.className = 'category';
      const head = document.createElement('div'); head.className = 'category-head';
      const heading = document.createElement('h3'); heading.textContent = category.name; head.append(heading);
      if (admin) {
        const drag = document.createElement('span'); drag.className = 'drag'; drag.textContent = '☰'; drag.draggable = true;
        drag.title = 'Drag to reorder category; alternatively use the move buttons'; drag.setAttribute('aria-hidden', 'true');
        drag.addEventListener('dragstart', e => { e.dataTransfer.setData('text/plain', String(index)); e.dataTransfer.effectAllowed = 'move'; });
        head.addEventListener('dragover', e => e.preventDefault());
        head.addEventListener('drop', e => { e.preventDefault(); if (this.busy) return; const source = e.dataTransfer.getData('text/plain'); if (/^\d+$/.test(source)) reorder(Number(source), index); });
        head.append(drag, this.button('↑', () => reorder(index, index - 1), `Move ${category.name} up`), this.button('↓', () => reorder(index, index + 1), `Move ${category.name} down`), this.button('Rename', async () => { const name = await this.promptName('Category name', category.name); if (name?.trim()) this.call('category_rename', {list_id, category_id:category.id, name}); }, `Rename ${category.name}`));
      }
      section.append(head); renderItems(section, list.items.filter(i => i.category_id === category.id)); body.append(section);
    });
    const uncategorized = list.items.filter(i => !list.categories.some(c => c.id === i.category_id));
    if (uncategorized.length) { const section = document.createElement('section'); section.className = 'category'; const h = document.createElement('h3'); h.textContent = 'Uncategorized'; section.append(h); renderItems(section, uncategorized); body.append(section); }
    if (!list.group_id) { const note = document.createElement('p'); note.textContent = 'No category group is available for this list.'; body.append(note); }
  }
  getCardSize() { return 6; }
}
customElements.define('anylist-dashboard-card', AnyListCard);
window.customCards = window.customCards || [];
window.customCards.push({type:'anylist-dashboard-card', name:'AnyList Dashboard', description:'Manage AnyList shopping lists'});
