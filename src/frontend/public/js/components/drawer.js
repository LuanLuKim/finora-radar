(function (Finora) {
'use strict';

const { $, btn, compactCase, ic, linkBtn, pill } = Finora.components.ui;
const { countPriority, log, reportState, shop, shopCases, state, storeName } = Finora.state.store;
const { branchCopy, flow } = Finora.components.cashFlow;
const { esc, fraction, money } = Finora.lib.format;
const { types } = Finora.config;
const { outcomeSamples, release } = Finora.data.fixtures;
const { eligibleExample, planStatus } = Finora.state.scenario;

function drawerFrame(title, subtitle, body, actions = '', label = '') {
  return `<header class="drawer-head"><div>${label}<h2 id="drawer-title">${title}</h2><p class="muted small">${subtitle}</p></div><button type="button" class="icon-btn" data-action="close" aria-label="Đóng">${ic('close')}</button></header><div class="drawer-body">${body}</div>${actions ? `<footer class="drawer-actions">${actions}</footer>` : ''}`;
}

function timeline(entries) {
  return `<ol class="timeline">${entries.map(([time, label, note, icon = 'check']) => `<li><span class="step">${ic(icon)}</span><div><b>${esc(label)}</b><small>${esc(note)}</small></div><span class="stamp">${esc(time)}</span></li>`).join('')}</ol>`;
}


function basicPanel(title, subtitle, body, actions = '') {
  return drawerFrame(title, subtitle, body, actions);
}


function renderPanel(type, key) {
  const s = shop();
  switch (type) {
    case 'flow': return basicPanel('Dòng tiền theo trạng thái', storeName(), flow(s));
    case 'channel': {
      const [name, sales, fees] = s.channels[key];
      return basicPanel(name, 'Ảnh dữ liệu chốt 02/12/2026', `<div class="drawer-box"><div class="metric-line"><span>Giá trị giao dịch</span><b class="num">${money(sales)}</b></div><div class="metric-line"><span>Phí ghi nhận</span><b class="num">${money(fees)}</b></div><div class="metric-line"><span>Phí hiệu dụng</span><b class="num">${fraction(fees / sales * 100, 2)}%</b></div></div>`);
    }
    case 'order-info': {
      const o = Finora.views.orderStatus.fact(key);
      if (!o) return basicPanel(esc(key), storeName(), '<p class="empty">Chưa có dữ liệu chi tiết cho đơn này.</p>');
      const actions = o.case_keys.map(id => btn(id.startsWith('BOOKS-') ? 'Mở hồ sơ sổ' : 'Mở hồ sơ đối soát', 'case:' + esc(id), 'arrow', 'primary')).join('');
      return basicPanel(esc(o.id), esc(s.name) + ' · ' + esc(o.channel) + ' · ' + esc(o.method),
        Finora.views.orderStatus.full(o), linkBtn('Tra cứu đơn', 'orders-filter:back') + actions);
    }
    case 'metric': {
      if (key === 'received' && s.orderFacts) {
        const all = s.receivedRows || [];
        const breakdown = (id, name, match) => {
          const rows = all.filter(([oid]) => match(s.orderFacts[oid]));
          return `<button type="button" class="os-breakdown" data-action="orders-filter:${id}"><span>${name} · ${rows.length} đơn</span><b class="num">${money(rows.reduce((acc,r) => acc + r[5], 0))}</b>${ic('chev')}</button>`;
        };
        return basicPanel('Đã nhận', storeName(), `<section class="drawer-box"><h3>${money(s.received)} · ${all.length} đơn</h3>
          ${breakdown('bank', 'Qua ngân hàng', o => o?.method_code !== 'CASH')}
          ${breakdown('cash', 'Tiền mặt', o => o?.method_code === 'CASH')}
          <p class="result-text">Các đơn phải hoàn đã được tính trong số nhận ở trên. Số phải hoàn là nghĩa vụ với khách, tính trước phí.</p>
          ${breakdown('refund_credited', 'Đã nhận từ đơn cần hoàn', o => o?.refund_due_vnd)}
          <p>Phải hoàn khách <b>${money(s.refund)}</b></p></section>
          <section class="drawer-box"><h3>Phân bổ theo đơn</h3>${all.map(([id,,,summary,,value]) =>
            `<button type="button" class="os-breakdown" data-action="order-info:${esc(id)}"><span>${esc(id)}<small>${esc(summary)}</small></span><b class="num">${money(value)}</b>${ic('chev')}</button>`).join('')}</section>`,
          btn(`Tra cứu ${all.length} đơn đã nhận`, 'orders-filter:credited', 'search', 'primary'));
      }
      const [label, tone] = types[key];
      const entries = shopCases().filter(c => c.type === key || (key === 'short' && c.type === 'loss'));
      const descriptions = { loss: 'Các khoản đã xác nhận mất được hiển thị riêng với khoản đang thiếu.', unknown: 'Các khoản thiếu dữ liệu được giữ riêng cho đến khi có đủ căn cứ.', books: 'Sai lệch ghi sổ được theo dõi riêng với trạng thái tiền.', refund: 'Khoản thuộc về khách được hiển thị riêng với số tiền phải nhận của cửa hàng.' };
      const total = typeof s[key] === 'number' ? money(s[key]) : key === 'unknown' && entries.length ? 'Chưa rõ số tiền' : entries.length ? `${entries.length} ca` : 'Chưa có ca trong mẫu';
      return basicPanel(label, storeName(), `<div class="drawer-box"><div class="inline">${pill(label, tone)}<strong class="num">${total}</strong></div><p class="result-text">${branchCopy[key] || descriptions[key]}</p></div>
        ${entries.length ? `<section class="drawer-box"><h3>Các ca liên quan</h3>${entries.map(c => compactCase(c)).join('')}</section>` : `<p class="callout">${key === 'received' ? 'Tổng tiền đã về và gắn được vào đơn theo ảnh dữ liệu chốt.' : 'Ảnh chốt demo không có ca thuộc nhóm này.'}</p>`}`, linkBtn('Tra cứu đơn', 'panel:orders'));
    }
    case 'orders': {
      if (key !== 'back') Object.assign(orderQuery, { q: '', state: key || '', page: 1 });
      const sample = Finora.accountantApi.isMock();
      const detailed = sample ? {} : {
        credited: ['Có tiền đã nhận'], cash: ['Đã nhận tiền mặt'], bank: ['Đã nhận qua ngân hàng'],
        refund_credited: ['Đã nhận và phải hoàn'], books: ['Lệch sổ'],
      };
      const filter = Object.entries({ ...detailed, ...moneyStates }).map(([id, [label]]) =>
        `<option value="${id}" ${id === orderQuery.state ? 'selected' : ''}>${label}</option>`).join('');
      return basicPanel('Tra cứu đơn', esc(storeName()), `<div class="drawer-box order-filters">
        <label for="order-query">${sample ? 'Mã đơn, sản phẩm hoặc phương thức' : 'Mã đơn, giao dịch, vận đơn, lô, sao kê hoặc sản phẩm'}</label>
        <label class="searchbox">${ic('search')}<input type="search" id="order-query" value="${esc(orderQuery.q)}" placeholder="Ví dụ ORD-510001" autocomplete="off"></label>
        <label class="sr-only" for="order-state">Trạng thái tiền</label>
        <select id="order-state"><option value="">Tất cả đơn</option><option value="case" ${orderQuery.state === 'case' ? 'selected' : ''}>Có ca cần xử lý</option>${filter}</select>
        <p class="result-text" id="order-total" role="status">Toàn bộ ${shop().orderCount ?? ''} đơn trong dữ liệu đã đối soát.</p></div>
        <div id="order-rows"><p class="empty">Đang tải…</p></div><div class="inline" id="order-pager"></div>`);
    }
    case 'data': {
      const sources = s.sourceSummary || [];
      const status = {complete: 'Đủ nguồn', not_applicable: 'Không áp dụng', missing: 'Thiếu nguồn', partial: 'Thiếu một phần'};
      const when = Finora.views.orderStatus.when;
      return basicPanel('Nguồn dữ liệu', storeName(), `<div class="drawer-box">
        <h3>Chốt đối soát ${when(release.asOf)}</h3><p class="result-text">Mỗi khoảng ngày dưới đây là ngày nghiệp vụ đầu và cuối trong dữ liệu. Chưa có thời điểm đồng bộ của từng nguồn.</p>
        ${sources.map(r => `<div class="os-breakdown os-source-row"><span>${esc(r.label)} · ${r.count} dòng
          <small>${r.earliest ? when(r.earliest) + ' – ' + when(r.latest) : 'Chưa có ngày nghiệp vụ'}</small></span>
          ${pill(r.available ? 'Đủ nguồn' : r.status === 'complete' ? 'Cần kiểm tra' : status[r.status] || 'Chưa rõ', r.available ? 'good' : r.status === 'not_applicable' ? 'neutral' : 'warn')}</div>`).join('') || '<p>Chưa có thông tin nguồn.</p>'}
        <small>Kỳ dữ liệu ${esc(s.releaseId || 'Chưa có')}</small></div>`, Finora.accountantApi.explicit
          ? btn('Chạy đối soát demo', 'panel:run', 'spark', 'primary') + btn('Mô phỏng AI gián đoạn', 'degraded', 'warning')
          : (Finora.config.extendedTools ? btn('Nhập Excel hoặc CSV', 'import-sources', 'data', 'primary') : '') + btn('Đối soát', 'go:workspace', 'arrow'));
    }
    case 'audit': {
      const entries = state.audit.filter(entry => entry.shop === state.store);
      return basicPanel('Nhật ký trên trình duyệt', esc(storeName()), entries.length
        ? `<section class="drawer-box">${timeline(entries.map(entry => [entry.at, entry.message, `${entry.actor}${entry.reference ? ` · ${entry.reference}` : ''}`, 'audit']))}</section>`
        : `<section class="tool-empty">${ic('audit')}<h3>Chưa có thao tác lưu cục bộ</h3>
          <p>Xem tiến trình xử lý trong từng hồ sơ đối soát.</p>${btn('Mở Đối soát', 'go:workspace', 'recovery', 'primary')}</section>`);
    }
    case 'role': return basicPanel('Tài khoản demo', '', Finora.components.identity.switcher(storeName(), false));
    case 'run': return runPanel();
    case 'assumptions': return basicPanel('Giả định mô phỏng', storeName(), `<section class="drawer-box"><h3>Phạm vi mô phỏng</h3><p class="small muted">Chuyển một phần giao dịch đủ điều kiện từ ${s.expensive} sang QR. Doanh số giữ nguyên. Phí lấy theo tỷ lệ trên mẫu hiện tại. Thời gian tiền về, phụ phí trong phương án nhận sớm và trần tỷ trọng là giả định demo.</p></section><div class="callout">Kết quả mô phỏng sẽ được so lại với dữ liệu triển khai khi có ảnh chốt mới.</div>`);
    case 'vpbank': {
      const [current, sales, fees, days] = s.channels[0];
      return basicPanel(s.provider, 'Phương án đối chiếu dịch vụ', `<section class="drawer-box"><h3>So với kênh hiện tại</h3><table class="comparison"><thead><tr><th>Tiêu chí</th><th>${current}</th><th>VPBank</th></tr></thead><tbody><tr><td>Phí hiệu dụng</td><td>${fraction(fees / sales * 100, 2)}%</td><td>Chưa có báo giá</td></tr><tr><td>Tiền về</td><td>${days} ngày (demo)</td><td>Chưa có SLA</td></tr></tbody></table></section><p class="callout">Kiểm tra liệu báo giá thấp hơn phí hiện tại, thời gian tiền về phù hợp và dịch vụ hỗ trợ gắn thanh toán theo mã đơn.</p>`);
    }
    case 'plan': {
      const plan = state.goals[state.store];
      if (!plan) return basicPanel('Kế hoạch cải thiện', storeName(), '<p class="empty">Chưa có kế hoạch đã lưu.</p>');
      const evaluated = plan.status === 'evaluated' && outcomeSamples[state.store];
      const sample = outcomeSamples[state.store];
      const next = plan.status === 'saved' ? btn('Đánh dấu đã triển khai demo', 'start-tracking', 'check', 'primary') : !evaluated && eligibleExample(plan) ? btn('Nạp ảnh kết quả demo', 'evaluate-plan', 'data', 'primary') : '';
      const observation = evaluated ? `<section class="drawer-box"><h3>Ảnh kết quả mô phỏng</h3><div class="metric-line"><span>Phí theo mốc đã lưu</span><b class="num">${money(plan.baselineFee)}</b></div><div class="metric-line"><span>Phí trong ảnh kết quả</span><b class="num">${money(sample.fees)}</b></div><div class="metric-line"><span>Thời gian nhận trong ảnh kết quả</span><b>${sample.days} ngày</b></div></section>` : `<p class="callout">${eligibleExample(plan) ? 'Có ảnh kết quả demo cho kịch bản giảm phí và chuyển 20%.' : 'Khi có dữ liệu phù hợp sau triển khai, Finora sẽ so với mốc đã lưu.'}</p>`;
      return basicPanel('Kế hoạch cải thiện', storeName(), `<section class="drawer-box"><div class="metric-line"><span>Mục tiêu</span><b>${plan.goal === 'fees' ? 'Giảm phí' : 'Nhận tiền sớm'}</b></div><div class="metric-line"><span>Tỷ trọng chuyển</span><b>${plan.share}%</b></div><div class="metric-line"><span>Chi phí có thể giảm</span><b class="num">${money(plan.saving)}</b></div><div class="metric-line"><span>Trạng thái</span>${pill(planStatus(plan), 'info')}</div><div class="metric-line"><span>Hiệu quả quan sát</span>${pill(evaluated ? 'Có ảnh kết quả demo' : 'Chưa đo được', evaluated ? 'good' : 'neutral')}</div></section>${observation}`, next);
    }
    case 'consent': {
      const active = state.consent[state.store];
      return basicPanel('Quản lý đồng ý', storeName(), `<section class="drawer-box"><h3>Mục đích sử dụng</h3><p class="result-text">Ghi nhận lựa chọn dùng doanh thu đã xác minh để xem phương án dịch vụ tài chính phù hợp.</p><div class="metric-line"><span>Trạng thái</span>${pill(active ? 'Đã đồng ý trong demo' : 'Chưa đồng ý', active ? 'good' : 'neutral')}</div></section><p class="callout">Bản mẫu ghi nhận và cho phép thu hồi lựa chọn theo mục đích. Thao tác lưu vào nhật ký demo.</p>`, btn(active ? 'Thu hồi đồng ý' : 'Đồng ý cho mục đích này', 'toggle-consent', 'shield', active ? '' : 'primary'));
    }
  }
}

const runSteps = ['Nạp ảnh dữ liệu demo', 'Đối chiếu tiền theo chứng từ', 'Kiểm tra khoản còn mơ hồ', 'Tổng hợp việc cần xem'];
// Tra cứu toàn bộ đơn qua backend API (phân trang ở server).
const moneyStates = {
  received: ['Đã nhận', 'good'], in_transit: ['Đang về', 'info'], short: ['Đang thiếu', 'warn'],
  excess: ['Thừa tiền của khách', 'danger'], realized_loss: ['Đã mất', 'danger'], misallocated: ['Gắn nhầm đơn', 'warn'],
  unapplied: ['Chưa gắn vào đơn', 'warn'], no_capture: ['Chưa thu tiền', 'neutral'], unknown: ['Chưa xác định', 'neutral'],
};
const orderQuery = { q: '', state: '', page: 1 };
let orderRequest = 0;

function orderRow(o) {
  const info = Finora.views.orderStatus.fact(o.id);
  if (info) return Finora.views.orderStatus.lookup(info, o.summary);
  const [label, tone] = moneyStates[o.moneyState] || [o.moneyState, 'neutral'];
  const copy = `<span class="row-copy"><strong>${esc(o.id)} · ${esc(o.summary)}</strong><small>${esc(o.date)} ${esc(o.time)} · ${esc(o.method)}</small><small>Phải nhận sau phí: ${Number.isSafeInteger(o.contractual_net_vnd) ? money(o.contractual_net_vnd) : 'Chưa có số liệu'} · Dự kiến: ${o.expected_payout_date ? esc(o.expected_payout_date.slice(0,10).split('-').reverse().join('/')) : 'Chưa có ngày'}</small></span><span class="row-meta"><span class="row-amount num">Khách phải trả ${Finora.views.orderStatus.money(o.payable)}</span>${o.booksState === 'mismatch' ? pill('Lệch sổ', 'warn') : ''}${pill(label, tone)}</span>`;
  return o.caseId ? `<button type="button" class="row" data-action="case:${esc(o.caseId)}">${copy}${ic('chev')}</button>` : `<div class="row static">${copy}</div>`;
}

async function loadOrders(patch = {}) {
  const rows = $('#order-rows');
  if (!rows || !$('#drawer').open || ('q' in patch && patch.q !== $('#order-query').value)) return;
  Object.assign(orderQuery, patch);
  rows.setAttribute('aria-busy', 'true');
  const ticket = ++orderRequest;
  try {
    const page = await Finora.api.orders(state.store, { ...orderQuery, size: 20 });
    if (ticket !== orderRequest || !$('#order-rows')) return;
    orderQuery.page = page.page;
    $('#order-total').textContent = `${page.total} đơn phù hợp · trang ${page.page}/${page.pages}`;
    rows.innerHTML = page.rows.map(orderRow).join('') || `<section class="tool-empty">${ic('search')}<h3>Không có đơn phù hợp</h3><p>Thử một từ khóa khác hoặc chọn tất cả đơn.</p>${btn('Xóa bộ lọc', 'panel:orders')}</section>`;
    $('#order-pager').innerHTML = page.pages > 1
      ? (page.page > 1 ? btn('Trang trước', `orders-page:${page.page - 1}`, 'chev', 'page-prev') : '') +
        (page.page < page.pages ? btn('Trang sau', `orders-page:${page.page + 1}`, 'chev', 'page-next') : '')
      : '';
    if (patch.page && !('q' in patch || 'state' in patch)) {
      rows.closest('.drawer-body').scrollTop = 0;
      rows.querySelector('button')?.focus({ preventScroll: true });
    }
  } catch (error) {
    if (ticket === orderRequest && rows.isConnected) {
      $('#order-total').textContent = '';
      $('#order-pager').innerHTML = '';
      rows.innerHTML = `<p class="callout" role="alert">Không tải được danh sách đơn. ${esc(error.message)}</p>`;
    }
  } finally {
    if (ticket === orderRequest) rows.removeAttribute('aria-busy');
  }
}

function runPanel() {
  const step = state.progress;
  const complete = step === runSteps.length;
  const body = `<div class="drawer-box"><h3>${complete ? 'Đã đối soát ảnh dữ liệu demo' : 'Tiến trình đối soát'}</h3><div class="progress" role="progressbar" aria-label="Tiến độ đối soát" aria-valuenow="${step || 0}" aria-valuemax="${runSteps.length}"><i style="width:${(step || 0) / runSteps.length * 100}%"></i></div>
    ${runSteps.map((label, index) => `<div class="metric-line"><span>${label}</span>${index === 2 && state.degraded && step > index ? pill('Chờ xác minh thủ công', 'warn') : pill(index < step ? 'Hoàn tất' : index === step ? 'Đang chạy' : 'Đang chờ', index < step ? 'good' : 'neutral')}</div>`).join('')}</div>${complete ? `<p class="callout">${state.degraded ? 'AI tạm gián đoạn trong demo. Kết quả đã có chứng từ vẫn hiển thị. Khoản mơ hồ chờ người dùng xác minh.' : `${countPriority()} việc cần xem. Bạn có thể mở từng ca từ Đối soát.`}</p>` : ''}`;
  return basicPanel('Chạy đối soát', storeName(), body, complete ? btn('Xem việc cần xử lý', 'go:workspace', 'arrow', 'primary') : btn('Hủy đối soát', 'close'));
}

let initiator = null;
let runTimer;
function openPanel(type, key = '', refresh = false) {
  const drawer = $('#drawer');
  const wasOpen = drawer.open;
  if (!wasOpen) initiator = document.activeElement;
  state.dialog = { type, key };
  reportState(refresh ? 'panel-refresh' : 'panel-open');
  const selectedControl = drawer.contains(document.activeElement) ? document.activeElement.dataset.action : '';
  drawer.dataset.panel = type;
  drawer.classList.toggle('identity-dialog', type === 'role');
  drawer.innerHTML = renderPanel(type, key);
  if (!wasOpen) drawer.showModal();
  if (type === 'orders') loadOrders();
  const matchingControl = refresh && type === 'run' && selectedControl ? [...drawer.querySelectorAll('[data-action]')].find(control => control.dataset.action === selectedControl) : null;
  (matchingControl || $('#order-query', drawer) || $('[data-action="close"]', drawer)).focus();
}

function closePanel() {
  const drawer = $('#drawer');
  if (drawer.open) drawer.close();
}

function beginRun(degraded = false) {
  if (state.progress !== null) clearInterval(runTimer);
  state.progress = 0;
  state.degraded = degraded;
  openPanel('run');
  const delay = matchMedia('(prefers-reduced-motion: reduce)').matches ? 130 : 420;
  runTimer = setInterval(() => {
    state.progress++;
    if (state.progress === runSteps.length) {
      clearInterval(runTimer);
      log(degraded ? 'Đã đối soát với xác minh thủ công (demo)' : 'Đã đối soát ảnh dữ liệu demo', '', 'Finora');
    }
    openPanel('run', '', true);
  }, delay);
}


function bindDrawer() {
  $('#drawer').addEventListener('click', event => {
    if (event.target !== event.currentTarget) return;
    const { left, right, top, bottom } = event.target.getBoundingClientRect();
    if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) closePanel();
  });
  $('#drawer').addEventListener('close', () => {
    if ($('#drawer').open) return;
    if (state.dialog?.type === 'run') clearInterval(runTimer);
    state.progress = null;
    state.dialog = null;
    reportState('panel-close');
    if (!initiator) return;
    const key = initiator.dataset.action;
    const fallback = key ? [...document.querySelectorAll('.shell [data-action]')].find(button => button.dataset.action === key) : null;
    const target = initiator.isConnected ? initiator : fallback || $('#content');
    target.focus({ preventScroll: true });
    initiator = null;
  });
}

Finora.components.drawer = { loadOrders, moneyStates, openPanel, closePanel, beginRun, bindDrawer };
})(window.Finora);
