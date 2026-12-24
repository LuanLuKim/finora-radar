(function (Finora) {
'use strict';

const { demoCashOrders } = Finora.data.demo;
const { getCase, ownsCase, state } = Finora.state.store;
const { caseAmount, money, esc } = Finora.lib.format;
const { types } = Finora.config;
const { flows } = Finora.data.fixtures;
const { flowBlock } = Finora.components.caseControls;
const { $, canHover, ic, iconBox } = Finora.components.ui;

const cashRowsById = {};
function cashPanel(id) {
  const orders = demoCashOrders(state.store, id, state.cases);
  orders.forEach(o => { cashRowsById[o.id] = o; });
  const list = orders.map(o => {
    const info = Finora.views.orderStatus.fact(o.id);
    const issue = info?.book_issues?.length ? 'Lệch sổ' : info?.refund_due_vnd ? 'Phải hoàn khách' : o.note;
    const action = !info && ownsCase(o.id) ? 'case' : 'order-info';
    return `<li data-order="${esc(o.id)}" class="has-case"><button type="button" data-action="${action}:${esc(o.id)}"><span class="cash-pop-main"><b>${esc(o.summary)}</b><small>${[[o.date, o.time].filter(Boolean).join(' · '), info?.method || o.method, o.id, issue].filter(Boolean).map(part => `<span>${esc(part)}</span>`).join(' · ')}</small></span><span class="cash-pop-amount num">${money(o.amount)}</span></button></li>`;
  }).join('');
  return `<div class="cash-pop-head"><span>${types[id][0]}</span><span>${orders.length} đơn</span></div>
    <ul class="cash-pop-list" tabindex="0" aria-label="Các đơn ${types[id][0].toLowerCase()}">${list || '<li class="cash-pop-empty">Không có đơn nào.</li>'}</ul>`;
}

/* Bảng tóm tắt khi rê chuột vào một vấn đề: chỉ tóm tắt và chỉ ra đơn kẹt ở bước nào. Xử lý sâu (AI) nằm trong panel chi tiết. */
const peekEl = document.createElement('div');
peekEl.id = 'peek';
peekEl.className = 'peek';
peekEl.setAttribute('aria-hidden', 'true');
const veilEl = document.createElement('div');
veilEl.id = 'peek-veil';
veilEl.setAttribute('aria-hidden', 'true');
document.body.append(veilEl, peekEl);

let peekRow = null, peekShowTimer, peekHideTimer;

function peekHtml(c) {
  const info = Finora.views.orderStatus.fact(c.id);
  if (info) return Finora.views.orderStatus.peek(info);
  const [typeName, tone] = types[c.type];
  const trail = flows[c.id] ? `<section class="peek-sec"><h4>Trạng thái đơn</h4>${flowBlock(c)}</section>` : '';
  return `<div class="peek-head">${iconBox(c.icon, tone)}<div><strong>${esc(c.title)}</strong><small>${esc(c.party)} · ${esc(c.id)}</small></div></div>
    <div class="peek-amount"><span>${typeName}</span><strong class="num">${caseAmount(c)}</strong></div>
    <section class="peek-sec"><h4>Tóm tắt</h4><p class="peek-text">${esc(c.description)}</p></section>
    ${trail}
    <button type="button" class="btn dark" tabindex="-1" data-action="case:${c.id}">Mở hồ sơ đối soát${ic('arrow')}</button>`;
}

function roundedRect({ left: x, top: y, width: w, height: h }, r = 22) {
  return `M${x + r} ${y}H${x + w - r}A${r} ${r} 0 0 1 ${x + w} ${y + r}V${y + h - r}A${r} ${r} 0 0 1 ${x + w - r} ${y + h}H${x + r}A${r} ${r} 0 0 1 ${x} ${y + h - r}V${y + r}A${r} ${r} 0 0 1 ${x + r} ${y}Z`;
}

function placePeek(row, card) {
  const rect = row.getBoundingClientRect();
  const width = peekEl.offsetWidth, height = peekEl.offsetHeight, gap = 16, edge = 12;
  let left = card.right + gap;
  if (left + width > innerWidth - edge) left = card.left - gap - width;
  if (left < edge) left = Math.min(Math.max(edge, rect.left + 24), innerWidth - width - edge);
  const top = Math.min(Math.max(edge + 72, rect.top + rect.height / 2 - height / 2), innerHeight - height - edge);
  peekEl.style.left = `${left}px`;
  peekEl.style.top = `${Math.max(edge, top)}px`;
}

function showPeek(row) {
  const id = row.dataset.action.split(':')[1];
  if (!ownsCase(id) || $('#drawer').open) return;
  peekRow?.classList.remove('peek-active');
  for (const card of document.querySelectorAll('.card.peek-focus')) card.classList.remove('peek-focus');
  peekRow = row;
  const cardEl = row.closest('.card');
  const card = (cardEl || row).getBoundingClientRect();
  peekEl.innerHTML = peekHtml(getCase(id));
  peekEl.classList.add('on');
  placePeek(row, card);
  row.classList.add('peek-active');
  cardEl?.classList.add('peek-focus');
  // Một lớp phủ duy nhất có khoét lỗ quanh thẻ đang xem: chỉ làm mờ nền một lần, không đụng tới từng thẻ.
  veilEl.style.clipPath = `path(evenodd, 'M0 0H${innerWidth}V${innerHeight}H0Z ${roundedRect(card)}')`;
  veilEl.classList.add('on');
  document.body.classList.add('peek-on');
}

function hidePeek() {
  clearTimeout(peekShowTimer);
  peekEl.classList.remove('on');
  if (!cashActive) veilEl.classList.remove('on');
  document.body.classList.remove('peek-on');
  peekRow?.classList.remove('peek-active');
  for (const card of document.querySelectorAll('.card.peek-focus')) card.classList.remove('peek-focus');
  peekRow = null;
}

const peekTarget = target => { const el = target?.closest?.('.content [data-action^="case:"]'); return el && !el.closest('.rv-main, .rv-side-foot') ? el : null; };

const closeFilter = () => { const box = $('.rv-filter.open'); if (box) { box.classList.remove('open'); $('.rv-filter-btn', box).setAttribute('aria-expanded', 'false'); } };

function bindPeek() {
  document.addEventListener('pointerover', event => {
    if (!canHover.matches) return;
    if (peekEl.contains(event.target)) { clearTimeout(peekHideTimer); return; }
    const row = peekTarget(event.target);
    if (!row || row === peekRow) { if (row) clearTimeout(peekHideTimer); return; }
    clearTimeout(peekHideTimer);
    clearTimeout(peekShowTimer);
    peekShowTimer = setTimeout(() => requestAnimationFrame(() => showPeek(row)), peekRow ? 65 : 260);
  });
  document.addEventListener('pointerout', event => {
    if (!canHover.matches) return;
    const leaving = peekTarget(event.target) || (peekEl.contains(event.target) ? peekEl : null);
    if (!leaving || leaving.contains(event.relatedTarget) || peekEl.contains(event.relatedTarget) || peekTarget(event.relatedTarget) === leaving) return;
    clearTimeout(peekShowTimer);
    clearTimeout(peekHideTimer);
    peekHideTimer = setTimeout(hidePeek, 120);
  });

  document.addEventListener('click', event => { if (!event.target.closest('.rv-filter')) closeFilter(); });
  document.addEventListener('keydown', event => { if (event.key === 'Escape') { hidePeek(); closeFilter(); } });
  document.addEventListener('click', event => { if (event.target.closest('[data-action]')) hidePeek(); }, true);
  window.addEventListener('scroll', hidePeek, { passive: true });
  window.addEventListener('hashchange', hidePeek);
}

// Bảng danh sách đơn của thẻ tiền: bật ngay cạnh thẻ đang rê chuột, dùng chung lớp mờ khoét lỗ với bảng xem nhanh.
const cashPopEl = document.createElement('div');
cashPopEl.id = 'cash-pop';
cashPopEl.className = 'cash-pop';
cashPopEl.setAttribute('role', 'region');
cashPopEl.setAttribute('aria-label', 'Danh sách đơn trong nhóm');
document.body.append(cashPopEl);
let cashTimer, cashOpenTimer, cashActive = null;
function placeCash(rect) {
  const width = cashPopEl.offsetWidth, height = cashPopEl.offsetHeight, gap = 8, edge = 12;
  // Keep neighbouring metrics accessible, including when the page is scrolled.
  const left = Math.max(edge, Math.min(rect.left + (rect.width - width) / 2, innerWidth - width - edge));
  const below = rect.bottom + gap;
  const above = rect.top - height - gap;
  const top = below + height <= innerHeight - edge ? below : above >= edge + 64 ? above : innerHeight - height - edge;
  cashPopEl.style.left = `${left}px`;
  cashPopEl.style.top = `${Math.max(edge, top)}px`;
}
function openCash(item) {
  clearTimeout(cashOpenTimer);
  clearTimeout(cashTimer);
  if (!item.isConnected || $('#drawer').open) return;
  if (cashActive === item) return;
  hidePeek();
  cashActive?.classList.remove('is-open');
  cashActive = item;
  const id = item.dataset.cash;
  cashPopEl.className = `cash-pop ${id}`;
  cashPopEl.innerHTML = cashPanel(id);
  const rect = item.getBoundingClientRect();
  placeCash(rect);
  cashPopEl.classList.add('on');
  item.classList.add('is-open');
  veilEl.style.clipPath = `path(evenodd, 'M0 0H${innerWidth}V${innerHeight}H0Z ${roundedRect(rect, 16)}')`;
  veilEl.classList.add('on');
}
function closeCash(delay = 160) {
  clearTimeout(cashOpenTimer);
  clearTimeout(cashTimer);
  cashTimer = setTimeout(() => {
    if (!cashActive) return;
    hideCashPeek();
    cashPopEl.classList.remove('on');
    veilEl.classList.remove('on');
    cashActive.classList.remove('is-open');
    cashActive = null;
  }, delay);
}
const inCash = node => node?.closest?.('.cash-item[data-cash], #cash-pop, #peek.on');

let cashPeekTimer;
function hideCashPeek() {
  clearTimeout(cashPeekTimer);
  if (!peekRow || !cashPopEl.contains(peekRow)) return;
  peekEl.classList.remove('on');
  peekRow.classList.remove('peek-active');
  peekRow = null;
}
function showCashPeek(li) {
  const id = li.dataset.order;
  const isCase = ownsCase(id);
  if ((!isCase && !cashRowsById[id]) || $('#drawer').open) return;
  peekRow?.classList.remove('peek-active');
  peekRow = li;
  const info = Finora.views.orderStatus.fact(id);
  peekEl.innerHTML = info ? Finora.views.orderStatus.peek(info) : isCase ? peekHtml(getCase(id)) :
    `<p>${esc(id)} · Chưa có đủ dữ liệu chi tiết.</p>`;
  peekEl.classList.add('on');
  li.classList.add('peek-active');
  const pop = cashPopEl.getBoundingClientRect(), row = li.getBoundingClientRect();
  const width = peekEl.offsetWidth, height = peekEl.offsetHeight, gap = 12, edge = 12;
  let left = pop.right + gap;
  if (left + width > innerWidth - edge) left = pop.left - gap - width;
  left = Math.max(edge, left);
  const top = Math.min(Math.max(edge + 72, row.top + row.height / 2 - height / 2), innerHeight - height - edge);
  peekEl.style.left = `${left}px`;
  peekEl.style.top = `${Math.max(edge, top)}px`;
}
const caseRow = node => node?.closest?.('#cash-pop li[data-order]');

function bindCash() {
  document.addEventListener('pointerover', event => {
    if (!canHover.matches) return;
    const item = event.target.closest?.('.cash-item[data-cash]');
    if (item) {
      if (item.contains(event.relatedTarget)) return;
      clearTimeout(cashOpenTimer);
      hideCashPeek();
      cashOpenTimer = setTimeout(() => openCash(item), cashActive ? 85 : 250);
      return;
    }
    if (!inCash(event.target)) return;
    clearTimeout(cashTimer);
    const row = caseRow(event.target);
    if (row && row !== peekRow) { clearTimeout(cashPeekTimer); cashPeekTimer = setTimeout(() => showCashPeek(row), peekRow ? 0 : 120); }
    else if (!row && !event.target.closest('#peek')) { clearTimeout(cashPeekTimer); cashPeekTimer = setTimeout(hideCashPeek, 120); }
  });
  document.addEventListener('pointerout', event => {
    if (!canHover.matches || !inCash(event.target)) return;
    const item = event.target.closest?.('.cash-item[data-cash]');
    if (item && !item.contains(event.relatedTarget)) clearTimeout(cashOpenTimer);
    if (!inCash(event.relatedTarget)) closeCash();
  });
  document.addEventListener('focusin', event => {
    const item = event.target.closest?.('.cash-item[data-cash]');
    if (item && canHover.matches && item.matches(':focus-visible')) openCash(item);
    else if (inCash(event.target)) clearTimeout(cashTimer);
  });
  document.addEventListener('focusout', event => { if (inCash(event.target) && !inCash(event.relatedTarget)) closeCash(0); });
  document.addEventListener('keydown', event => { if (event.key === 'Escape') closeCash(0); });
  document.addEventListener('click', event => { if (event.target.closest('.cash-item[data-cash], #cash-pop [data-action], #peek [data-action]')) closeCash(0); }, true);
  window.addEventListener('scroll', () => closeCash(0), { passive: true });
  window.addEventListener('hashchange', () => closeCash(0));
}

Finora.components.overlays = { bindPeek, bindCash };
})(window.Finora);
