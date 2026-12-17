// Gợi ý điểm đến khi gõ vào ô "Bạn muốn đi đâu?" (trang chủ, Tạo chuyến đi, Khám phá). Lọc không dấu: gõ "da lat"
// ra "Đà Lạt". Chọn bằng chuột hoặc phím ↑ ↓ Enter, Esc để đóng. Danh sách lấy từ /api/v1/destinations.
(() => {
  'use strict';
  const plain = s => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[đĐ]/g, 'd').toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ').trim();
  let names = null, loading = null;
  const load = () => loading || (loading = fetch('/api/v1/destinations', {credentials: 'same-origin'})
    .then(r => { if (!r.ok) throw Error(String(r.status)); return r.json(); })
    .then(d => (names = d.destinations))
    .catch(error => { loading = null; throw error; }));
  // Tên bắt đầu bằng chữ đã gõ đứng trước, rồi tên chứa chữ đó; bỏ qua dấu và khoảng trắng ("dalat").
  const match = query => {
    const key = plain(query), tight = key.replace(/ /g, '');
    if (!key) return [];
    return names.map(n => {
      const p = plain(n), at = p.indexOf(key);
      return [at >= 0 ? at : p.replace(/ /g, '').indexOf(tight), n];
    }).filter(([at]) => at >= 0)
      .sort((a, b) => (a[0] > 0) - (b[0] > 0) || a[1].localeCompare(b[1], 'vi'))
      .slice(0, 8).map(([, n]) => n);
  };
  window.tmMatchDestinations = q => names ? match(q) : [];

  const style = document.createElement('style');
  style.textContent = '.tm-suggest{position:absolute;left:0;right:0;top:100%;z-index:40;margin:4px 0 0;padding:4px;list-style:none;'
    + 'background:#fff;color:#14171f;border:1px solid #d9dde5;border-radius:12px;box-shadow:0 12px 32px rgba(15,23,42,.16);'
    + 'max-height:280px;overflow:auto;font-size:15px;text-align:left}.tm-suggest[hidden]{display:none}'
    + '.tm-suggest li{padding:9px 12px;border-radius:8px;cursor:pointer}.tm-suggest li[aria-selected=true],'
    + '.tm-suggest li[role=option]:hover{background:#eef2ff}.tm-suggest .tm-suggest-note{cursor:default;color:#5b6474}'
    + '.tm-suggest li{font-weight:500;letter-spacing:0;text-transform:none}'
    // The home search bar sits under later hero content: lift the box holding an open list above it.
    + '.tm-hero-search:has(.tm-suggest:not([hidden])),.tm-quick:has(.tm-suggest:not([hidden])){position:relative;z-index:50}';
  document.head.append(style);

  let count = 0;
  const attach = input => {
    input.dataset.suggest = '1';
    const list = document.createElement('ul');
    list.id = `tm-suggest-${++count}`;
    list.className = 'tm-suggest';
    list.setAttribute('role', 'listbox');
    list.setAttribute('aria-label', 'Gợi ý điểm đến');
    list.hidden = true;
    const host = input.parentElement;
    if (getComputedStyle(host).position === 'static') host.style.position = 'relative';
    host.append(list);
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-controls', list.id);
    input.setAttribute('aria-expanded', 'false');
    let items = [], active = -1;
    const close = () => {
      list.hidden = true; items = []; active = -1;
      input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant');
    };
    const note = text => {
      items = []; active = -1;
      list.innerHTML = '';
      const li = document.createElement('li');
      li.className = 'tm-suggest-note'; li.setAttribute('role', 'status'); li.textContent = text;
      list.append(li); list.hidden = false; input.setAttribute('aria-expanded', 'false');
    };
    const highlight = i => {
      active = i;
      [...list.children].forEach((li, j) => li.setAttribute('aria-selected', String(j === i)));
      if (i >= 0) { input.setAttribute('aria-activedescendant', list.children[i].id); list.children[i].scrollIntoView({block: 'nearest'}); }
    };
    const choose = name => { input.value = name; close(); input.dispatchEvent(new Event('change', {bubbles: true})); };
    const show = () => {
      if (!input.value.trim()) return close();
      items = match(input.value);
      if (!items.length) return note('Không có gợi ý phù hợp. Bạn vẫn có thể dùng tên vừa gõ.');
      list.innerHTML = '';
      items.forEach((name, i) => {
        const li = document.createElement('li');
        li.id = `${list.id}-${i}`; li.setAttribute('role', 'option'); li.setAttribute('aria-selected', 'false');
        li.textContent = name;
        li.addEventListener('mousedown', e => { e.preventDefault(); choose(name); });  // keep focus in the box
        list.append(li);
      });
      list.hidden = false; input.setAttribute('aria-expanded', 'true'); active = -1;
    };
    const update = () => {
      if (names) return show();
      if (!input.value.trim()) return close();
      note('Đang tải gợi ý…');
      load().then(() => document.activeElement === input && show())
        .catch(() => note('Không tải được gợi ý. Bạn vẫn có thể gõ tên điểm đến.'));
    };
    input.addEventListener('input', update);
    input.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        if (!items.length) { update(); return; }
        e.preventDefault();
        highlight((active + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length);
      } else if (e.key === 'Enter' && !list.hidden && active >= 0) {
        e.preventDefault(); choose(items[active]);  // picks the suggestion; the next Enter submits the form
      } else if (e.key === 'Escape' && !list.hidden) {
        e.preventDefault(); close();
      }
    });
    input.addEventListener('blur', close);
  };
  // Ô điểm đến được vẽ sau khi trang chạy (Tạo chuyến đi, Khám phá): gắn khi người dùng bấm vào ô.
  document.addEventListener('focusin', e => {
    const input = e.target;
    if (input instanceof HTMLInputElement && input.name === 'destination' && !input.dataset.suggest) attach(input);
  });
})();
