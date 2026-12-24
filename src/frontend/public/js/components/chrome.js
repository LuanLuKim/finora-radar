(function (Finora) {
'use strict';

const { $, ic, toast } = Finora.components.ui;
const { avatar } = Finora.components.identity;
const { esc } = Finora.lib.format;
const nav = $('#nav');
const guide = $('#guide');
const tools = $('#top-actions');
const shortcut = navigator.platform.startsWith('Mac') ? '⌘ K' : 'Ctrl K';

// The indicator stays mounted. A second navigation redirects an in-flight transition.
function positionIndicator() {
  const selected = $('[aria-current]', nav);
  nav.classList.toggle('has-current', !!selected);
  if (!selected) return;
  nav.style.setProperty('--active-x', selected.offsetLeft + 'px');
  nav.style.setProperty('--active-y', selected.offsetTop + 'px');
  nav.style.setProperty('--active-width', selected.offsetWidth + 'px');
  nav.style.setProperty('--active-height', selected.offsetHeight + 'px');
}
new ResizeObserver(positionIndicator).observe(nav);

function quickLinks(owner) {
  const items = owner ? [
    ['Hồ sơ cửa hàng', 'shop', 'data-owner-tool="profile" aria-haspopup="dialog"'],
  ] : [
    ['Dòng tiền sau phí', 'wallet', 'data-action="panel:flow" aria-haspopup="dialog"'],
  ];
  return items.map(([label, symbol, attributes]) => `
    <button type="button" class="nav-link tool" aria-label="${label}" data-tip="${label}" ${attributes}>
      ${ic(symbol)}<span>${label}</span>
    </button>`).join('');
}

const guidance = {
  owner: 'Xem khoản đã ghi có, tiền đang về và khoản cần kiểm tra. Trong Hồ sơ cửa hàng, đặt ngưỡng báo chênh lệch theo cửa hàng.',
  'owner-approvals': 'Đọc căn cứ và chữ ký của kế toán trước khi duyệt hoặc trả lại hồ sơ.',
  'owner-progress': 'Xem kế toán xử lý đến đâu ở từng cửa hàng, kế toán nào phụ trách.',
  'owner-stores': 'Xếp hạng các cửa hàng, xem doanh thu, tiền đã về và các đơn cần kiểm tra hoặc hoàn khách.',
  'owner-prevention': 'Xem đề xuất của kế toán, rủi ro dòng tiền và những thay đổi cần bạn quyết định.',
  'owner-consent': 'Chọn một cửa hàng để xem, cấp hoặc thu hồi quyền theo từng mục đích.',
  'owner-sources': 'Lưu hợp đồng, tải bảng tính và kiểm tra từng đơn của cửa hàng.',
  'policy-sources': 'Lưu hợp đồng, tải bảng tính và kiểm tra từng đơn của cửa hàng.',
  overview: 'Mở Nguồn dữ liệu để kiểm tra kỳ đối soát. Chọn một khoản cần kiểm tra để mở hồ sơ liên quan.',
  workspace: 'Nhấn / để tìm, Alt + ↑ hoặc ↓ để chuyển dòng. Xem chứng từ, hợp đồng và xuất hồ sơ. Lưu bản sửa trước khi rời màn hình.',
  followup: 'Theo dõi lịch tiền về, hoàn khách và đối soát theo lô.',
  improvements: 'Kiểm tra sai lệch lặp lại, phòng ngừa ở kỳ tới và gửi đề xuất cho chủ cửa hàng.',
  profile: 'Xem thông tin liên hệ, tài khoản ngân hàng và hợp đồng phí.',
  assurance: 'Giải thích chênh lệch giữa bán hàng và tiền về, lập hồ sơ và thử thay đổi luật ghép.',
};

function setupGuide(entries) {
  guide.innerHTML = `<form method="dialog"><h2 id="guide-title">Hướng dẫn nhanh</h2>
      <button class="tool" aria-label="Đóng">${ic('close')}</button></form>
    <div class="guide-routes">${entries.map(([id, [label, symbol]]) => `
      <a href="#${id}">${ic(symbol)}<span><strong>${label}</strong><small>${guidance[id]}</small></span>${ic('chev')}</a>`).join('')}
    </div><footer><span>Tra cứu đơn <kbd>${shortcut}</kbd></span><span>Hướng dẫn <kbd>?</kbd></span><span>Đóng <kbd>Esc</kbd></span></footer>`;
}
guide.addEventListener('click', event => {
  if (event.target.closest('a') || event.target === guide && !guide.matches(':hover')) guide.close();
});
nav.addEventListener('click', event => {
  if (event.target.closest('.nav-help')) guide.showModal();
});
document.addEventListener('keydown', event => {
  if (event.defaultPrevented || event.isComposing || event.altKey || $('dialog[open]')) return;
  if (event.key === '?' && !event.ctrlKey && !event.metaKey &&
      !event.target.closest('input, select, textarea, [contenteditable]')) {
    event.preventDefault();
    guide.showModal();
  }
  if (event.shiftKey || !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'k') return;
  const search = $('.quick-search:not(:disabled)');
  if (search) {
    event.preventDefault();
    search.click();
  }
});

function fullscreenButton() {
  if (!document.fullscreenEnabled) return '';
  const active = !!document.fullscreenElement;
  const label = active ? 'Thoát toàn màn hình' : 'Toàn màn hình';
  return `<button type="button" class="tool screen-tool" aria-label="${label}" data-tip="${label}">${ic(active ? 'shrink' : 'fullscreen')}</button>`;
}
tools.addEventListener('click', async event => {
  if (!event.target.closest('.screen-tool')) return;
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch { toast('Không thể thay đổi chế độ toàn màn hình trên thiết bị này.'); }
});
document.addEventListener('fullscreenchange', () => {
  const button = $('.screen-tool');
  if (!button) return;
  const restore = document.activeElement === button;
  button.outerHTML = fullscreenButton();
  if (restore) $('.screen-tool')?.focus();
});

let lastHeader;
function renderShell({ routes, current, stores, name, role, initials, owner = false, preview = false, disabled = false }) {
  if (!nav.childElementCount) {
    const link = ([id, [label, symbol]]) => {
      const title = id === 'owner-consent' ? 'Cài đặt quyền dữ liệu' : label;
      const short = { followup: 'Theo dõi', improvements: 'Cải tiến', profile: 'Hồ sơ', assurance: 'Radar',
        'policy-sources': 'Dữ liệu', 'owner-sources': 'Nguồn',
        'owner-stores': 'Cửa hàng', 'owner-progress': 'Tiến độ', 'owner-prevention': 'Cải tiến', 'owner-consent': 'Chia sẻ' }[id];
      return `<a class="nav-link tool" href="#${id}" aria-label="${title}" data-tip="${label}">${ic(symbol)}<span${short ? ` data-short="${short}"` : ''}>${label}</span></a>`;
    };
    const settings = owner ? ['owner-consent', routes['owner-consent']] : ['profile', ['Hồ sơ cửa hàng', 'settings']];
    const primary = Object.entries(routes).filter(([id]) => id !== settings[0]);
    const analysis = ([id]) => id === 'owner-stores' || id === 'owner-prevention' || id === 'owner-sources';
    nav.innerHTML = `<div class="nav-main"><div class="nav-group" role="group" aria-label="Công việc">${primary.filter(entry => !analysis(entry)).map(link).join('')}</div>
      <div class="nav-group ${owner ? 'nav-business' : 'nav-quick'}" role="group" aria-label="${owner ? 'Kinh doanh' : 'Lối tắt'}">
        ${primary.filter(analysis).map(link).join('')}${quickLinks(owner)}
      </div></div>
      <div class="nav-group nav-preferences" role="group" aria-label="Thiết lập và hỗ trợ">
        ${owner && !preview ? `<button type="button" class="tool nav-link" data-owner-tool="access" aria-label="Phân quyền" data-tip="Phân quyền kế toán" aria-haspopup="dialog">${ic('person')}<span data-short="Quyền">Phân quyền</span></button>` : ''}
        ${link(settings)}
        <button type="button" class="tool nav-link nav-help" aria-label="Hướng dẫn nhanh" data-tip="Hướng dẫn nhanh" aria-haspopup="dialog" aria-keyshortcuts="?">${ic('help')}<span>Hướng dẫn</span></button>
      </div>`;
    setupGuide([...primary, settings]);
    $('.brand').href = owner ? '#owner' : '#overview';
  }
  for (const shortcut of nav.querySelectorAll('.nav-quick button, .nav-business button')) shortcut.disabled = disabled;
  if (nav.dataset.route !== current) {
    $('[aria-current]', nav)?.removeAttribute('aria-current');
    $(`[href="#${current}"]`, nav)?.setAttribute('aria-current', 'page');
    nav.dataset.route = current;
    positionIndicator();
    document.title = `${routes[current]?.[0] || guidanceTitle(current)} · Finora`;
  }
  const action = (key, panel) => owner ? `data-owner-tool="${key}"` : `data-action="panel:${panel}"`;
  const greeting = `Chào ${esc(name.trim().split(/\s+/).at(-1))}!`;
  const header = `<div class="workspace-label">
      <div class="welcome"><span title="${esc(name)}">${greeting}</span>${preview ? '<small class="demo-flag">Dữ liệu minh họa</small>' : ''}</div>
      <div class="scope"><span>${esc(role)}</span>${stores}</div>
    </div>
    <div class="top-tools">
      <button type="button" class="tool quick-search" ${action('orders', 'orders')} aria-label="Tra cứu đơn" aria-keyshortcuts="Control+k Meta+k" aria-haspopup="dialog" ${disabled ? 'disabled' : ''}>
        <span>Tra cứu đơn hàng</span><kbd>${shortcut}</kbd>${ic('search')}
      </button>
      <button type="button" class="tool history-tool" ${action('history', 'audit')} aria-label="Nhật ký kiểm soát" data-tip="Nhật ký kiểm soát" aria-haspopup="dialog" ${disabled ? 'disabled' : ''}>${ic('audit')}</button>
      ${fullscreenButton()}
    </div>
    <button class="account" ${owner ? 'id="ow-account"' : ''} type="button" ${action('account', 'role')} aria-haspopup="dialog" data-tip="${esc(name)} · Tài khoản" aria-label="Tài khoản ${esc(name)} · ${esc(role)}. Hồ sơ và đăng xuất">
      <span class="avatar">${avatar(initials)}</span><span class="account-copy"><strong>${esc(name)}</strong><small>${esc(role)}</small></span>
    </button>`;
  if (header !== lastHeader) {
    tools.innerHTML = header;
    lastHeader = header;
  }
}
function guidanceTitle(current) {
  return { improvements: 'Cải tiến vận hành', profile: 'Hồ sơ cửa hàng', prevention: 'Cải tiến vận hành', recovery: 'Xử lý hồ sơ' }[current] || 'Tổng quan';
}

function renderChrome() {
  const { state } = Finora.state.store;
  const [fallback, role, initials] = Finora.config.people[state.role];
  const name = Finora.demoPrincipals.find(person => person.account_id === Finora.identity.id)?.name || fallback;
  renderShell({ routes: Finora.config.nav, current: state.view, stores: Finora.components.storePicker.storePicker(),
    name, role, initials, preview: Finora.accountantApi.isMock() });
}

Finora.components.chrome = { renderChrome, renderShell };
})(window.Finora);
