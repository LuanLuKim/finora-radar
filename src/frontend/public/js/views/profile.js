(function (Finora) {
'use strict';

// The owner opens the profile inside the account dialog, without the accountant router.
const { state = { role: Finora.identity.roleKey } } = Finora.state.store || {};
const { $, btn, head, ic, pill } = Finora.components.ui;
const { esc, fraction, money } = Finora.lib.format;
const { accessNames, groupStores, initials } = Finora.lib.stores;

const businessTypes = { company: 'Công ty', household: 'Hộ kinh doanh' };
const sizeBands = { micro: 'Siêu nhỏ', small: 'Nhỏ', medium: 'Vừa' };
const channelNames = { POS: 'Tại quầy (POS)', WEB: 'Website', GRAB: 'GrabFood', SFOOD: 'ShopeeFood', SHOPEE: 'Shopee', TIKTOK: 'TikTok Shop', LAZADA: 'Lazada' };
const railNames = { CASH: 'Tiền mặt', VIETQR: 'VietQR', MOMO: 'Ví MoMo', ZALOPAY: 'Ví ZaloPay', VNPAY: 'QR cổng VNPAY', CARD_DOM: 'Thẻ nội địa', CARD_INT: 'Thẻ quốc tế', TRANSFER: 'Chuyển khoản', COD: 'COD', SHOPEE: 'Shopee', TIKTOK: 'TikTok Shop', LAZADA: 'Lazada', GRAB: 'GrabFood', SFOOD: 'ShopeeFood' };

const view = { account: null, record: null, editing: false, ticket: 0, saved: false };
const owner = !Finora.state.store;

const selected = () => state.profileStore || state.store;
const day = iso => iso ? esc(iso.split('-').reverse().join('/')) : 'Chưa có';
const percent = bps => `${fraction(bps / 100, 2)}%`;
const value = v => v === null || v === undefined || v === '' ? 'Chưa có' : esc(v);
const badge = name => `<span class="store-badge" aria-hidden="true">${esc(initials(name))}</span>`;

const fields = rows => `<dl class="profile-fields">${rows.map(([name, text]) => `<div><dt>${name}</dt><dd>${text}</dd></div>`).join('')}</dl>`;
const section = (title, body, action = '', wide = false) => `<section class="card panel-pad profile-section ${wide ? 'wide' : ''}"><div class="panel-head"><h2>${title}</h2>${action}</div>${body}</section>`;

function fee(c) {
  const parts = [];
  if (c.percentBps) parts.push(percent(c.percentBps));
  if (c.fixedFee) parts.push(`${money(c.fixedFee)}/giao dịch`);
  if (c.commissionBps) parts.push(`hoa hồng ${percent(c.commissionBps)}`);
  if (c.paymentFeeBps) parts.push(`phí thanh toán ${percent(c.paymentFeeBps)}`);
  if (c.withholdingBps) parts.push(`khấu trừ mô phỏng ${percent(c.withholdingBps)}`);
  return parts.join(' + ') || 'Miễn phí';
}

function contracts(rows) {
  if (!rows.length) return '<p class="empty">Chưa có hợp đồng đang hiệu lực.</p>';
  const body = rows.map(c => {
    const provider = [c.rail, c.method].includes(c.provider) || c.provider === 'BANK_TRANSFER' ? '' : `<small>${esc(c.provider)}</small>`;
    return `<tr><th scope="row">${esc(railNames[c.rail] || c.rail)}${provider}</th><td data-label="Phí">${fee(c)}</td><td data-label="Tiền về">${c.slaDays ? `${c.slaDays} ngày làm việc` : 'Trong ngày'}</td><td data-label="Giờ chốt">${c.cutoffHour < 24 ? `${c.cutoffHour}:00` : '—'}</td><td data-label="Áp dụng từ">${day(c.from)}</td></tr>`;
  }).join('');
  return `<div class="profile-table" tabindex="0" role="region" aria-label="Hợp đồng phí theo phương thức"><table class="comparison"><thead><tr><th scope="col">Phương thức</th><th scope="col">Phí</th><th scope="col">Tiền về</th><th scope="col">Giờ chốt</th><th scope="col">Áp dụng từ</th></tr></thead><tbody>${body}</tbody></table></div><p class="profile-note">Biểu phí giả lập trong dữ liệu demo, không phải biểu phí chính thức.</p>`;
}

function contactSection({ profile, contactUpdatedAt, access }) {
  const canEdit = state.role === 'owner' && access === 'owner';
  if (view.editing && canEdit) {
    return section('Liên hệ', `<form class="profile-form" id="contact-form">
      <label>Email liên hệ<input type="email" name="contactEmail" required maxlength="254" autocomplete="email" value="${esc(profile.contactEmail || '')}"></label>
      <label>Địa chỉ<textarea name="address" required maxlength="200" rows="3">${esc(profile.address || '')}</textarea></label>
      <div class="profile-form-actions">${btn('Hủy', 'contact-cancel')}<button type="submit" class="btn primary">${ic('check')}Lưu thay đổi</button></div>
    </form>`);
  }
  const note = !canEdit ? 'Chỉ chủ cửa hàng có thể thay đổi thông tin liên hệ.' : contactUpdatedAt ? 'Đã cập nhật trong Finora. Dữ liệu nguồn giữ nguyên.' : '';
  const rows = [['Email', value(profile.contactEmail)], ['Địa chỉ', value(profile.address)], ['Tham gia Finora', day(profile.onboardedDate)], ['Kênh bán', profile.channels.map(c => esc(channelNames[c] || c)).join(', ') || 'Chưa có']];
  const message = view.saved ? `<p class="profile-note profile-saved" role="status">${ic('check')}Đã lưu thông tin liên hệ trong Finora.</p>`
    : note ? `<p class="profile-note">${note}</p>` : '';
  return section('Liên hệ', fields(rows) + message,
    canEdit ? btn('Chỉnh sửa', 'contact-edit', '', '', 'aria-label="Chỉnh sửa thông tin liên hệ"') : '');
}

function bankSection(bank) {
  const digits = bank.accountLast4 ? `•••• ${esc(bank.accountLast4)}` : 'Chưa có số tài khoản';
  const balance = Number.isSafeInteger(bank.openingBalance) ? money(bank.openingBalance) : 'Chưa có';
  return `<section class="card panel-pad profile-section profile-bank">
    <div class="panel-head"><h2>Tài khoản nhận tiền</h2>${ic('bank')}</div>
    <div class="profile-bank-id"><strong>${value(bank.name)}</strong><span aria-label="Số tài khoản">${digits}</span></div>
    <p class="profile-holder">${value(bank.accountName)}</p>
    <div class="profile-balance"><small>Số dư đầu kỳ${bank.openingDate ? ` · ${day(bank.openingDate)}` : ''}</small>
    <strong>${balance}</strong></div></section>`;
}

function storeTitle(store, open) {
  const drawing = `<svg class="profile-shop" aria-hidden="true" viewBox="0 0 98 74">
    <ellipse cx="49" cy="67" rx="43" ry="4" fill="var(--shop-shadow)" opacity=".12"/>
    <path fill="var(--shop-wall)" d="M16 23h66v44H16z"/>
    <path fill="var(--shop-shade)" d="M16 22h66v17H16z"/>
    <path fill="var(--shop-frame)" d="M23 40h28v19H23zm34-2h18v29H57z"/>
    <path fill="var(--shop-window)" d="M25 42h11v15H25zm13 0h11v15H38zm21-2h14v25H59z"/>
    <path fill="var(--shop-glint)" d="m25 54 11-11v5l-9 9h-2zm13 0 11-11v5l-9 9h-2zm21-1 13-13h-6l-7 7z"/>
    <path fill="var(--shop-handle)" d="M60 52h2v4h-2z"/>
    <path fill="var(--shop-canvas)" d="M14 7h70l6 18q0 14-16.4 6-8 7-16.4 0-8 7-16.4 0-8 7-16.4 0Q8 39 8 25z"/>
    <path fill="var(--shop-awning)" d="M14 7h14l-3.6 18q0 18-16.4 4v-4zM42 7h14l1.2 18q0 17-16.4 4v-4zM70 7h14l6 18q0 17-16.4 4v-4z"/>
    <path d="M8 25h82" stroke="var(--shop-trim)" opacity=".14" stroke-width="2"/>
    <path fill="var(--shop-pot)" d="M8 58h12l-2 9h-8z"/>
    <path fill="var(--shop-leaf)" d="M15 59Q5 53 5 46q6-1 9 8 0-12 8-13-1 12-7 18"/>
    <path fill="var(--shop-trim)" d="M14 4h70v4H14z"/>
  </svg>`;
  return `<header class="card panel-pad profile-title">${drawing}
    <div><h2>${esc(store.name)}</h2><p class="muted small">${[store.id, store.location].filter(Boolean).map(esc).join(' · ')}</p></div>
    ${open}</header>`;
}

function details(store, record) {
  const p = record.profile;
  const url = new URL(location.href);
  url.searchParams.set('shop', store.id);
  url.searchParams.delete('case');
  url.hash = owner ? 'owner' : 'overview';
  const open = store.id === state.store ? pill('Đang xem', 'good') : `<a class="btn" href="${esc(url.href)}">Mở cửa hàng này${ic('arrow')}</a>`;
  const title = storeTitle(store, open);
  if (record.sample) {
    const info = [['Vai trò', value(accessNames[store.access])], ['Số đơn', value(record.sample.orderCount)]];
    return title + section('Thông tin cửa hàng', fields(info) + '<p class="profile-note">Bản minh họa chỉ có thông tin cơ bản của cửa hàng.</p>');
  }
  const legal = [['Tên pháp lý', value(p.legalName)], ['Mã số thuế', value(p.taxId)], ['Loại hình', value(businessTypes[p.businessType] || p.businessType)], ['Ngành', value(p.industry)], ['Quy mô', value(sizeBands[p.sizeBand] || p.sizeBand)], ['Khu vực', value([p.district, p.city].filter(Boolean).join(', '))], ['Xuất hóa đơn GTGT', p.vatRegistered ? 'Có' : 'Không']];
  return `${title}${Finora.config.extendedTools ? '<section class="card panel-pad wm-box" data-store-memory>Đang tải tùy chọn…</section>' : ''}<div class="profile-sections">${contactSection(record)}${bankSection(p.bank)}
    ${section('Pháp lý', fields(legal), pill(accessNames[record.access], 'info'), true)}
    ${section('Hợp đồng phí', contracts(p.contracts), `<span class="count">${p.contracts.length}</span>`, true)}</div>`;
}

function paint() {
  const root = $('#profile-root');
  const { account, record } = view;
  if (!root || !account || !record) return;
  const stores = account.stores;
  const current = stores.find(s => s.id === record.merchant_id);
  const option = s => `<button type="button" class="store-option" data-action="profile-store:${esc(s.id)}" ${s.id === record.merchant_id ? 'aria-current="true"' : ''}>${badge(s.name)}<span class="store-copy"><strong>${esc(s.name)}</strong><small>${esc(s.location || s.id)}</small></span>${ic(s.id === record.merchant_id ? 'check' : 'chev')}</button>`;
  const groups = groupStores(stores);
  const list = groups.map(g => `<div class="store-group"><p>${g.label} <span class="count">${g.stores.length}</span></p>${g.stores.map(option).join('')}</div>`).join('');
  const mobile = groups.map(g => `<optgroup label="${g.label}">${g.stores.map(s =>
    `<option value="${esc(s.id)}" ${s === current ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</optgroup>`).join('');
  const [, role, initials] = Finora.config.people[state.role];
  root.innerHTML = `<div class="profile-side">
      <section class="card panel-pad profile-account">
        <div>${Finora.components.identity.avatar(initials)}<div><h2>${esc(account.account.name)}</h2><p class="muted small">${role}</p></div></div>
        ${account.account.email ? `<p class="small">${esc(account.account.email)}</p>` : ''}
        <button class="btn" type="button" ${owner ? 'data-owner-tool="account"' : 'data-action="panel:role"'}>${ic('person')}Đổi tài khoản${ic('arrow')}</button>
      </section>
      <nav class="card profile-stores" aria-label="Cửa hàng của bạn">${list}</nav>
      <label class="card profile-select">${ic('shop')}<select aria-label="Chọn hồ sơ cửa hàng">${mobile}</select></label>
    </div>
    <div class="profile-main">${details(current, record)}</div>`;
  const menu = root.querySelector('.profile-stores');
  root.querySelector('.profile-select select').addEventListener('change', event => selectStore(event.target.value));
  const active = menu.querySelector('[aria-current]');
  if (active && menu.scrollHeight > menu.clientHeight) {
    menu.scrollTop = active.offsetTop - (menu.clientHeight - active.offsetHeight) / 2;
  }
  root.removeAttribute('aria-busy');
  const memory = root.querySelector('[data-store-memory]');
  if (memory) Finora.components.storeMemory?.mount(memory, record, owner);
}

function openOwner(merchant, scope, directory) {
  state.store = scope;
  state.profileStore = merchant;
  view.editing = false;
  view.directory = directory;
  return initProfile();
}

async function initProfile() {
  const ticket = ++view.ticket;
  view.saved = false;
  const mid = selected();
  const root = $('#profile-root');
  root?.setAttribute('aria-busy', 'true');
  if (view.record?.merchant_id !== mid) view.editing = false;
  try {
    // The offline dataset has a store directory and transaction summaries only.
    const sample = Finora.accountantApi.isMock();
    const [account, record] = await Promise.all([
      Finora.api.account(),
      sample ? Finora.api.merchantView(mid).then(data => ({ merchant_id: mid, sample: data.stores[mid] })) : Finora.api.profile(mid),
    ]);
    if (ticket !== view.ticket || !root?.isConnected) return;
    if (sample) account.account = { name: Finora.config.people[state.role][0] };
    if (owner) account.stores = account.stores.filter(store => view.directory.some(item => item.id === store.id));
    if (!account.stores.some(store => store.id === record.merchant_id)) throw new Error('Bạn chưa được cấp quyền xem cửa hàng này.');
    Object.assign(view, { account, record });
    paint();
  } catch (error) {
    if (ticket === view.ticket && root?.isConnected) {
      root.removeAttribute('aria-busy');
      root.innerHTML = `<p class="callout" role="alert">Không tải được hồ sơ. ${esc(error.message)}</p>`;
    }
  }
}

async function selectStore(mid) {
  if (mid === selected() || !view.account?.stores.some(s => s.id === mid)) return;
  state.profileStore = mid;
  view.editing = false;
  await initProfile();
  const focus = matchMedia('(max-width: 900px)').matches ? '.profile-select select' : `[data-action="profile-store:${mid}"]`;
  $(focus)?.focus({ preventScroll: true });
}

function editContact(editing) {
  view.saved = false;
  view.editing = editing;
  paint();
  $(editing ? '#contact-form input' : '[data-action="contact-edit"]')?.focus();
}

function showError(form, message) {
  let alert = form.querySelector('[role=alert]');
  if (!alert) {
    alert = Object.assign(document.createElement('p'), { className: 'callout' });
    alert.setAttribute('role', 'alert');
    form.querySelector('.profile-form-actions').before(alert);
  }
  alert.textContent = message;
}

async function saveContact(form) {
  const mid = view.record.merchant_id;
  if (!owner || view.record.access !== 'owner' || selected() !== mid || !view.editing) return;
  const contact = { contactEmail: form.elements.contactEmail.value, address: form.elements.address.value };
  const submit = form.querySelector('[type=submit]');
  submit.disabled = true;
  try {
    const record = await Finora.api.saveContact(mid, contact);
    if (!form.isConnected || view.record.merchant_id !== mid || mid !== selected()) return;
    Object.assign(view, { record, editing: false, saved: true });
    paint();
    $('[data-action="contact-edit"]')?.focus();
  } catch (error) {
    // Giữ nội dung đang gõ, chỉ thêm thông báo lỗi.
    submit.disabled = false;
    showError(form, error.message);
  }
}

const layout = () => `<div class="profile-layout ${Finora.accountantApi.isMock() ? '' : 'profile-live'}" id="profile-root" aria-busy="true"><p class="empty">Đang tải hồ sơ…</p></div>`;
const profile = () => head('Hồ sơ &amp; cửa hàng', 'Thông tin liên hệ, tài khoản nhận tiền và biểu phí từng cửa hàng') + layout();

Finora.views.profile = { editContact, initProfile, layout, openOwner, profile, saveContact, selectStore };
})(window.Finora);
