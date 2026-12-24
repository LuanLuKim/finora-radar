import { date, empty, esc, money, icon, row } from './owner-ui.js';
import { channels, copyRequest } from './owner-position.js';
import { mountStoreAccess } from './owner-access.js';

const time = new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', hour: '2-digit', minute: '2-digit', second: '2-digit' });

function orderResult(item, expanded, context) {
  const states = {
    received: 'Đã nhận', in_transit: 'Đang trong hạn', excess: 'Thu thừa',
    short: 'Cần kiểm tra', refund: 'Phải hoàn khách',
  };
  const refund = ['DUPLICATE_CAPTURE','CANCEL_NOT_REFUNDED'].includes(item.primaryCode);
  const status = refund ? 'Cần kiểm tra hoàn khách' : states[item.moneyState] || 'Chưa xác minh';
  const tone = refund ? 'danger' : ({ received: 'good', in_transit: 'info', refund: 'danger' }[item.moneyState] || 'warn');
  const request = `${context} · ${item.id} · Giá trị đơn ${money(item.payable)}. Nhờ kế toán đối chiếu chứng từ và báo lại tình trạng xử lý đơn này.`;
  return `<li><details${expanded ? ' open' : ''}>
    <summary><span><strong>${esc(item.id)}</strong><small>${esc(item.summary)}</small>
      <small>${esc(item.date)} · ${esc(item.method)}</small></span>
      <b>${money(item.payable)}<small class="pill ${tone}">${esc(status)}</small></b>${icon('down')}</summary>
    <div>${row('Giá trị đơn hàng',money(item.payable))}${row('Phải nhận sau phí',money(item.contractual_net_vnd))}
      ${row('Đã ghi nhận theo đơn',money(item.received))}
      ${row('Ngày dự kiến nhận',item.expected_payout_date ? date(item.expected_payout_date) : 'Chưa có lịch')}
      <button type="button" class="ow-link" data-copy-request="${esc(request)}">Sao chép yêu cầu đối soát đơn</button>
      <small role="status"></small></div>
  </details></li>`;
}

export function mountOwnerToolbar({ container, api, actor, getDirectory, merchant, onError }) {
  const { config, identity, components } = window.Finora;
  const { ic } = components.ui;
  const people = Object.entries(config.people).map(([key, [name, role, initials]]) => ({
    id: identity.ids[key], name: identity.ids[key] === actor ? identity.name : name, role, initials,
  }));
  const person = people.find((item) => item.id === actor) || people[0];
  const personName = (id) => people.find((item) => item.id === id || item.name === id)?.name || 'Finora';
  const dialog = document.createElement('dialog');
  dialog.className = 'ow-dialog ow-tool-dialog';
  dialog.setAttribute('aria-labelledby', 'ow-tool-title');
  document.body.append(dialog);
  let request = 0;
  let scope;

  function render(stores, route, routes, preview) {
    scope = ['owner', 'owner-approvals', 'owner-progress'].includes(route) ? new URLSearchParams(location.search).get('shop') : merchant();
    components.chrome.renderShell({
      routes, current: route, stores, owner: true, preview, disabled: !getDirectory().length, ...person,
    });
  }

  function show(title, body, type) {
    dialog.dataset.panel = type;
    dialog.classList.toggle('identity-dialog', type === 'account');
    dialog.innerHTML = `<header class="ow-section"><h2 id="ow-tool-title">${title}</h2><form method="dialog"><button class="tool ow-close-tool" aria-label="Đóng">${ic('close')}</button></form></header>${body}`;
    if (!dialog.open) dialog.showModal();
    else dialog.querySelector('.ow-close-tool').focus({ preventScroll: true });
    dialog.scrollTop = 0;
  }

  function storeField(selected = merchant()) {
    return `<label class="ow-field">Cửa hàng<select name="shop">${getDirectory().map((shop) => `<option value="${esc(shop.id)}" ${shop.id === selected ? 'selected' : ''}>${esc(shop.name)}</option>`).join('')}</select></label>`;
  }

  async function readResults(read) {
    const token = ++request;
    const results = dialog.querySelector('.ow-tool-results');
    const stillOpen = () => token === request && dialog.open && results.isConnected;
    results.textContent = 'Đang tải dữ liệu…';
    results.setAttribute('aria-busy', 'true');
    try {
      const html = await read();
      if (stillOpen()) {
        results.innerHTML = html;
        results.scrollTop = 0;
      }
    } catch (error) {
      if (stillOpen()) results.innerHTML = `<p role="alert">${esc(onError(error))}</p>`;
    } finally {
      if (stillOpen()) results.removeAttribute('aria-busy');
    }
  }

  function readHistory(form) {
    readResults(async () => {
      const { items } = await api.history(form.elements.shop.value);
      return items.length
        ? `<ul class="ow-tool-list ow-log">${items.map((item) => {
          const author = personName(item.actor);
          const initials = people.find(person => person.name === author)?.initials;
          return `<li>${initials ? components.identity.avatar(initials) : `<span class="tone-icon">${ic('audit')}</span>`}
            <div><strong>${esc(item.title)}</strong><small>${esc(author)} · ${date(item.at)} ${time.format(new Date(item.at))}</small></div></li>`;
        }).join('')}</ul>`
        : `<section class="tool-empty">${ic('audit')}<h3>Chưa có thay đổi nào</h3><p>Nhật ký sẽ hiển thị các thao tác được ghi nhận tại cửa hàng này.</p></section>`;
    });
  }

  function findOrders(form, page = 1) {
    readResults(async () => {
      const shop = form.elements.shop.value;
      const context = [getDirectory().find(item => item.id === shop)?.name || shop,
        channels[form.dataset.channel] || form.dataset.channel, form.dataset.title].filter(Boolean).join(' · ');
      const { rows, total, pages, page: current } = await api.orders(shop, form.elements.q.value.trim(), page, form.dataset);
      if (!rows.length) return empty(form.dataset.cause ? 'Chưa tìm thấy đơn phù hợp với nhóm này.' : 'Không tìm thấy đơn phù hợp. Thử mã đơn khác hoặc kiểm tra lại cửa hàng.');
      return `<p class="ow-tool-count">${total} đơn phù hợp${pages > 1 ? ` · Trang ${current}/${pages}` : ''} · Số tiền hiển thị là giá trị đơn</p>
        <ul class="ow-tool-list ow-order-results">${rows.map(item => orderResult(item, total === 1, context)).join('')}</ul>
        <div class="ow-actions">${current > 1 ? `<button type="button" class="ow-btn" data-order-page="${current - 1}">Trang trước</button>` : ''}${current < pages ? `<button type="button" class="ow-btn" data-order-page="${current + 1}">Trang sau</button>` : ''}</div>`;
    });
  }

  function relatedOrders(shopId = merchant(), group, orderId = '') {
    const shop = getDirectory().find(item => item.id === shopId);
    if (!shop) return;
    const context = group ? `<div class="ow-order-scope"><strong>${esc(group.title)}</strong>
      <span>${esc(shop.name)} · ${esc(channels[group.channel] || group.channel)}</span>
      <small>Các đơn cùng nguyên nhân và kênh ở mọi kỳ, kể cả đơn đã xử lý.</small>
      <input type="hidden" name="shop" value="${esc(shopId)}"></div>` : storeField(shopId);
    show(group ? 'Đơn liên quan' : 'Tra cứu đơn', `<form class="ow-tool-form" id="ow-orders-form">
      ${context}<label class="ow-field">Mã đơn hoặc sản phẩm<input name="q" type="search" placeholder="Ví dụ ORD-510001" autocomplete="off"></label>
      <button class="ow-btn primary">Tìm đơn</button></form><div class="ow-tool-results" aria-live="polite"></div>`, 'orders');
    const form = dialog.querySelector('#ow-orders-form');
    if (group) {
      form.dataset.channel = group.channel;
      form.dataset.cause = group.cause;
      form.dataset.title = group.title;
    } else {
      form.elements.q.value = orderId;
      form.elements.q.focus();
    }
    findOrders(form);
  }

  function openProfile() {
    if (!getDirectory().length || actor !== identity.ids.owner) return;
    show('Hồ sơ &amp; cửa hàng', window.Finora.views.profile.layout(), 'profile');
    window.Finora.views.profile.openOwner(merchant(), scope, getDirectory());
  }

  function openAccount() {
    const shop = getDirectory().find(store => store.id === scope);
    const context = shop ? `${shop.name} · ${shop.id}` : getDirectory().length ? `${getDirectory().length} cửa hàng` : '';
    show('Tài khoản demo', components.identity.switcher(context, true), 'account');
  }

  container.closest('.topbar').addEventListener('click', (event) => {
    const trigger = event.target.closest('[data-owner-tool]');
    if (!trigger) return;
    const action = trigger.dataset.ownerTool;
    if (action === 'account') return openAccount();
    if (action === 'access') {
      show('Phân quyền kế toán', '<div class="ow-access"></div>', 'access');
      return mountStoreAccess(dialog.querySelector('.ow-access'), api);
    }
    if (action === 'profile') return openProfile();
    if (action === 'orders') return relatedOrders();
    show('Nhật ký kiểm soát', `<form class="ow-tool-form" id="ow-history-form">${storeField()}</form>
      <div class="ow-tool-results" aria-live="polite"></div>`, action);
    readHistory(dialog.querySelector('#ow-history-form'));
  });

  dialog.addEventListener('submit', (event) => {
    const form = event.target;
    if (form.method === 'dialog') return;
    event.preventDefault();
    if (form.id === 'contact-form') window.Finora.views.profile.saveContact(form);
    if (form.id === 'ow-orders-form') findOrders(form);
  });
  dialog.addEventListener('change', (event) => {
    if (event.target.form?.id === 'ow-history-form') readHistory(event.target.form);
    if (event.target.name === 'shop' && event.target.form?.id === 'ow-orders-form') findOrders(event.target.form);
  });
  dialog.addEventListener('click', (event) => {
    const copy = event.target.closest('.ow-order-results [data-copy-request]');
    if (copy) return copyRequest(copy);
    const tool = event.target.closest('[data-owner-tool]');
    if (tool?.dataset.ownerTool === 'profile') return openProfile();
    if (tool?.dataset.ownerTool === 'account') return openAccount();
    const [action, id] = event.target.closest('[data-action]')?.dataset.action.split(':') || [];
    if (action === 'profile-store') window.Finora.views.profile.selectStore(id);
    if (action === 'contact-edit' || action === 'contact-cancel') window.Finora.views.profile.editContact(action === 'contact-edit');
    if (event.target === dialog && !dialog.querySelector('#contact-form')) {
      const { left, right, top, bottom } = dialog.getBoundingClientRect();
      if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) dialog.close();
    }
    const page = event.target.closest('[data-order-page]');
    if (page) findOrders(dialog.querySelector('#ow-orders-form'), Number(page.dataset.orderPage));
  });

  return { render, relatedOrders, close: () => { if (dialog.open) dialog.close(); } };
}
