(function (Finora) {
'use strict';

const { totalDue } = Finora.data.demo;
const { types } = Finora.config;
const { esc, fraction, money } = Finora.lib.format;
const { btn, pill, ic, iconBox, linkBtn } = Finora.components.ui;
const { cashNotes, channelColors, release } = Finora.data.fixtures;
const { shop, state } = Finora.state.store;

function cashSummary(s) {
  const total = totalDue(s);
  const groups = [['received', 'check'], ['transit', 'clock'], ['short', 'warning']];
  const items = groups.map(([id, icon]) => {
    const [name, tone] = types[id];
    const share = total > 0 ? `<span class="cash-share">${fraction(s[id] / total * 100)}%<span class="sr-only"> tổng theo dõi</span></span>` : '';
    return `<button type="button" class="metric-card cash-item ${id} ${tone}" data-action="${id === 'short' ? 'work-filter:owed' : id === 'transit' ? 'work-filter:pending' : 'metric:received'}" data-cash="${id}">
      <span class="metric-caption">${iconBox(icon, tone)}${id === 'short' && s.loss ? 'Thiếu và đã mất' : name}${ic('arrow')}</span>
      <span class="cash-balance"><strong class="metric-value">${money(s[id])}</strong>${share}</span>
      <span class="sr-only">${cashNotes[id]}</span></button>`;
  }).join('');
  const orders = Object.values(s.orderFacts || {}).filter(row => row.refund_due_vnd > 0);
  const pending = orders.filter(row => row.refund_balance?.pending_vnd > 0).length;
  const refund = s.refund ? `<button type="button" class="refund-alert" data-action="work-filter:customer">${ic('refund')}<span>
    <strong>Còn phải hoàn khách ${money(s.refund)}</strong>
    <small>${orders.length ? orders.length + ' đơn · ' : ''}${pending ? pending + ' đơn chờ kết quả hoàn' : 'Kiểm tra chứng từ trước khi hoàn'}</small>
    </span><b>Xem hồ sơ</b>${ic('chev')}</button>` : '';
  return `<section class="metric-grid hero-cash" aria-label="Dòng tiền sau phí">${items}</section>${refund}`;
}

// Tiền theo ảnh chốt. Trạng thái công việc phải đọc lại từ cùng hàng đợi với Đối soát.
const phases = [
  ['todo', 'Cần bạn xử lý'],
  ['owner', 'Chờ chủ duyệt'],
  ['follow', 'Theo dõi'],
  ['closed', 'Đã kết thúc'],
  ['unknown', 'Chưa xác minh'],
];

function dueInfo(row) {
  // Keep a case deadline distinct from the last day a partner can still pay.
  const order = shop().orderFacts?.[row.case_key];
  const payout = row.money_state === 'short' && ['COD_NOT_REMITTED', 'SETTLEMENT_LATE', 'PROVIDER_HOLD'].includes(row.primary_code);
  const cutoff = release.asOf?.slice(0, 10);
  const grace = payout && order?.due_with_grace?.slice(0, 10);
  if (grace && grace < cutoff) return { date: grace, label: 'Hết ân hạn', late: true };
  const date = row.deadline?.slice(0, 10);
  return { date, label: 'Hạn đối chiếu', late: date < cutoff };
}

function caseRow(row) {
  const { caseName, toneIcon, date } = Finora.views.accountantCase;
  const phase = Finora.views.accountant.phase(row);
  const step = Finora.views.accountant.statusText(row) || 'Chưa xác minh';
  const partner = row.partner_name || row.partner;
  const due = dueInfo(row);
  const caption = [partner && esc(partner), caseName(row.case_key), due.date &&
    `<span${due.late ? ' class="overdue"' : ''}>${due.label} ${date(due.date)}</span>`].filter(Boolean).join(' · ');
  const value = row.money_state === 'books_only' && row.amount_at_stake_vnd == null ? 'Lệch sổ' : Number.isSafeInteger(row.amount_at_stake_vnd) ? money(row.amount_at_stake_vnd) : 'Chưa rõ';
  return `<button type="button" class="row" data-action="case:${esc(row.case_key)}">
    ${iconBox(...toneIcon(row))}<span class="row-copy"><strong>${esc(row.title)}</strong><small>${caption}</small></span>
    <span class="row-meta"><span class="row-amount num">${value}</span>${pill(step, phase === 'owner' ? 'warn' : phase !== 'todo' ? 'neutral' : ['awaiting_confirmation', 'awaiting_approval'].includes(row.status) ? 'info' : 'good')}</span>${ic('chev')}
  </button>`;
}

function priorityList({ todo }) {
  const byPriority = [...todo].sort((a, b) =>
    Number(Boolean(b.customer_money)) - Number(Boolean(a.customer_money)) ||
    (dueInfo(a).date || '9999').localeCompare(dueInfo(b).date || '9999') ||
    (b.amount_at_stake_vnd ?? 0) - (a.amount_at_stake_vnd ?? 0));
  return `<div class="panel-head"><div class="inline"><h2>Cần bạn xử lý</h2><span class="count">${todo.length}</span></div>
    <button type="button" class="text-btn" data-action="go:workspace">Mở Đối soát ${ic('arrow')}</button></div>
    <div class="priority-list">${byPriority.slice(0, 3).map(caseRow).join('') ||
      '<p class="empty">Hiện chưa có hồ sơ cần bạn xử lý.</p>'}</div>`;
}

function progress(groups, alerts) {
  const states = phases.filter(([key]) => groups[key].length || ['todo', 'owner', 'follow'].includes(key));
  const total = groups.all.length;
  let offset = 0;
  const segments = states.filter(([id]) => groups[id].length).map(([id]) => {
    const share = groups[id].length * 100 / total;
    const gap = share === 100 ? 0 : Math.min(1.25, share / 8);
    const arc = `<circle class="work-${id}" cx="100" cy="100" r="78" pathLength="100" data-action="work-filter:${id}"
      stroke-dasharray="${share-gap} 100" stroke-dashoffset="${-offset-gap/2}"/>`;
    offset += share;
    return arc;
  }).join('');
  const links = states.map(([id, label]) => `<button type="button" class="work-state work-${id}" data-action="work-filter:${id}"
    data-count="${groups[id].length}" data-share="${total ? fraction(groups[id].length * 100 / total) + '%' : 'hồ sơ'}">
    <i></i><span>${label}</span><b class="num">${groups[id].length}</b>${ic('chev')}</button>`).join('');
  const alert = alerts.length ? `<div class="action-foot"><button class="btn" type="button" data-action="work-alerts">
    ${ic('warning')}<span><strong>${alerts.length} cảnh báo đầu ca</strong><small>${esc(alerts[0].title || 'Xem các vấn đề cần rà soát')}</small></span>${ic('chev')}</button></div>` : '';
  return `<div class="panel-head"><h2>Trạng thái hồ sơ</h2>${linkBtn('Tất cả', 'work-filter:all')}</div>
    <div class="work-share">
      <div class="work-wheel" aria-hidden="true"><svg viewBox="0 0 200 200" fill="none">
        ${segments || '<circle cx="100" cy="100" r="78" stroke="var(--surface)"/>'}</svg>
        <div><strong>${total}</strong><small>hồ sơ</small></div>
      </div>
      <div class="work-states">${links}</div>
    </div>${alert}`;
}

function bindProgress(card, total) {
  const count = card.querySelector('.work-wheel strong');
  const sub = card.querySelector('.work-wheel small');
  const marks = card.querySelectorAll('.work-share [data-action]');
  const show = item => {
    const key = item?.dataset.action;
    const label = item && card.querySelector(`.work-state[data-action="${key}"]`);
    for (const mark of marks) mark.classList.toggle('is-active', Boolean(key && mark.dataset.action === key));
    count.textContent = label?.dataset.count || total;
    sub.textContent = label?.dataset.share || 'hồ sơ';
  };
  const group = card.querySelector('.work-share');
  for (const name of ['pointerover', 'focusin']) {
    group.addEventListener(name, event => show(event.target.closest('[data-action]')));
  }
  group.addEventListener('pointerleave', () => show(group.querySelector(':focus-visible')));
  group.addEventListener('focusout', () => show(group.querySelector('[data-action]:hover')));
}

let current;
async function mount(root) {
  const mid = state.store;
  current = null;
  const active = () => root.isConnected && mid === state.store;
  const list = root.querySelector('.activity-card');
  const status = root.querySelector('.action-card');
  const selector = root.querySelector('[data-chart-mode]');
  selector?.addEventListener('change', () => {
    root.querySelector('.channel-plot').innerHTML = channelPlot(shop(), selector.value);
  });
  try {
    const data = await Finora.accountantApi.request(`/api/merchants/${encodeURIComponent(mid)}/workspace`);
    if (!active()) return;
    if (data.merchant_id !== mid || !Array.isArray(data.queue)) throw new Error('Invalid queue');
    if (data.release_id !== release.releases[mid]) throw new Error('release_changed');
    const groups = await Finora.views.accountant.classify([...data.queue, ...(data.closed || [])]);
    if (!active()) return;
    list.innerHTML = priorityList(groups);
    status.innerHTML = progress(groups, data.alerts || []);
    bindProgress(status, groups.all.length);
    current = { mid, groups };
    if (data.degraded === true || data.degraded?.length) list.insertAdjacentHTML('afterbegin', '<p class="muted">Một số tính năng đang bị giới hạn.</p>');
  } catch (error) {
    if (!active()) return;
    current = { mid, error };
    const changed = error.message === 'release_changed';
    list.innerHTML = `<p role="alert">${changed ? 'Đã có kỳ đối soát mới. Tải lại để đồng bộ số tiền và hồ sơ.' : 'Chưa tải được trạng thái hồ sơ. Số tiền phía trên lấy từ kỳ chốt.'}</p>`;
    status.innerHTML = btn('Tải lại', 'reload-overview', 'reset');
  } finally {
    if (active()) {
      root.querySelector('#payment-status').innerHTML = paymentStatus(shop());
      for (const card of [list, status]) card.removeAttribute('aria-busy');
    }
  }
}

function channelChart(s) {
  if (!s.channels.some(([, sales]) => sales > 0)) return '<section class="card channel-card"><h2>Giao dịch theo kênh</h2><p class="empty">Chưa có giao dịch trong kỳ.</p></section>';
  return `<section class="card channel-card" aria-labelledby="channel-label">
    <div class="panel-head"><h2 id="channel-label">Giao dịch theo kênh</h2>
      <label class="channel-mode">${ic('channels')}<select aria-label="Chỉ số theo kênh" data-chart-mode>
        <option value="sales">Giá trị</option><option value="fee">Chi phí</option><option value="share">Tỷ trọng</option>
      </select>${ic('down')}</label>
    </div>
    <div class="channel-plot">${channelPlot(s, 'sales')}</div>
  </section>`;
}

// A contract may supply a fee for a channel without any payments in this release.
// Keep the original index for the detail panel, omit unused channels from the graph.
function channelPlot(s, mode) {
  const rows = s.channels.map(([name, sales, fees], index) => ({ name, sales, fees, index })).filter(c => c.sales > 0);
  const fee = mode === 'fee';
  const value = row => fee ? row.fees : row.sales;
  const total = rows.reduce((sum, row) => sum + value(row), 0);
  if (mode === 'share') return channelShare(rows, total);
  if (!rows.every(row => Number.isSafeInteger(value(row)) && value(row) >= 0)) return '<p class="empty">Chưa đủ dữ liệu để so sánh.</p>';
  if (!total) return '<p class="empty">Không ghi nhận chi phí trong kỳ.</p>';
  const peak = Math.max(...rows.map(value));
  const unit = 10 ** Math.floor(Math.log10(peak / 4));
  const step = Math.max(1, Math.ceil(peak / (4 * unit)) * unit);
  const tick = x => x >= 1e6 ? fraction(x / 1e6, 2) + ' tr' : x >= 1e3 ? fraction(x / 1e3, 2) + 'k' : String(x);
  const lines = [4, 3, 2, 1, 0].map(i => `<span>${tick(i * step)}</span>`).join('');
  const highlight = rows.find(row => value(row) === peak);
  const bars = rows.map((row, i) => {
    const amount = money(value(row));
    const share = fraction(value(row) / total * 100) + '%';
    return `<button type="button" class="channel-bar${row === highlight ? ' peak' : ''}" data-action="channel:${row.index}"
      aria-label="${esc(row.name)}, ${amount}, ${share}. Xem chi tiết" aria-haspopup="dialog"
      style="--size:${value(row) / step * 25}%;--offset:${Math.round(32 * Math.sqrt(i))}ms">
      <span class="channel-col"></span>
      <span class="bar-value"><b>${amount}</b> · ${share}</span>
      <span class="bar-name">${esc(row.name)}</span>
    </button>`;
  }).join('');
  return `<div class="channel-total">${rows.length} kênh <span>·</span> ${fee ? 'Tổng chi phí' : 'Tổng giao dịch'} <strong>${money(total)}</strong></div>
    <div class="channel-canvas">
      <div class="channel-ticks" aria-hidden="true">${lines}</div>
      <div class="channel-bars" role="group" aria-label="${fee ? 'Chi phí' : 'Giá trị giao dịch'} theo kênh, đồng">${bars}</div>
    </div>`;
}

function channelShare(rows, total) {
  let offset = 0;
  const channels = rows.sort((a, b) => b.sales - a.sales).map((channel, rank) => {
    const percent = channel.sales / total * 100;
    const position = offset;
    offset += percent;
    return { ...channel, percent, position, color: channelColors[rank % channelColors.length] };
  });
  const slices = channels.map(({ index, percent, position, color }) => `<circle class="donut-slice" cx="110" cy="110" r="86" pathLength="100" stroke="${color}" stroke-dasharray="${channels.length === 1 ? 100 : percent - Math.min(.7, percent / 6)} 100" stroke-dashoffset="${-position}" data-chart-index="${index}" data-action="channel:${index}"></circle>`).join('');
  const maxShare = Math.max(...channels.map(c => c.percent));
  const legend = channels.map(({ name, sales, index, percent, color }) => `<button type="button" class="channel-legend-row" style="--channel-color:${color}" data-chart-index="${index}" data-action="channel:${index}"><span class="legend-name"><i aria-hidden="true"></i>${esc(name)}</span><span class="legend-bar" aria-hidden="true"><b style="width:${percent / maxShare * 100}%"></b></span><strong class="num">${money(sales)}</strong><span class="legend-share num">${fraction(percent)}%</span></button>`).join('');
  return `<div class="channel-breakdown" data-total="${total}"><div class="donut"><svg viewBox="0 0 220 220" aria-hidden="true"><circle class="donut-track" cx="110" cy="110" r="86"></circle>${slices}</svg><div class="donut-label"><span>Tổng giao dịch</span><strong class="num">${money(total)}</strong></div></div><div class="channel-legend" aria-label="Giá trị và tỷ trọng theo kênh">${legend}</div></div>`;
}

const paymentCopy = { transit: 'Theo ngày dự kiến', short: 'Hồ sơ đang thiếu' };
function transitRow(s, [id, label, amount, iso]) {
  const order = s.orderFacts?.[id];
  const { date } = Finora.views.accountantCase;
  const grace = iso && iso < release.asOf && order?.due_with_grace >= release.asOf;
  const timing = grace ? `Trong ân hạn · ${order.recheck_on ? 'Kiểm tra lại ' + date(order.recheck_on) : 'Đến ' + date(order.due_with_grace)}`
    : iso ? `Dự kiến ${date(iso)}` : 'Chưa có ngày dự kiến';
  const key = order?.case_key || id;
  const action = current?.groups?.all.some(row => row.case_key === key) ? 'case:' + key : 'order-info:' + id;
  return `<button type="button" class="row payment-row" data-action="${esc(action)}">${iconBox('calendar', grace ? 'warn' : 'info')}
    <span class="row-copy"><strong>${esc(order?.partner_name || label)} · ${esc(id)}</strong><small>${timing}</small></span>
    <span class="row-amount num">${money(amount)}</span>${ic('chev')}</button>`;
}
function paymentStatus(s) {
  const transit = state.paymentStatus === 'transit';
  if (!transit && current?.mid !== state.store) return '<p class="empty">Đang tải hồ sơ…</p>';
  if (!transit && !current?.groups) return '<p class="empty">Chưa tải được danh sách hồ sơ.</p>';
  const rows = transit ? [...s.waits].sort((a, b) => (a[3] || '9999').localeCompare(b[3] || '9999'))
    .map(row => transitRow(s, row)).join('') : current.groups.owed.map(caseRow).join('');
  return `<div class="payment-rows">${rows || '<p class="empty">Không có khoản nào trong kỳ.</p>'}</div>`;
}

function incomingPayments(s) {
  const toggles = [['transit', 'Đang về', 'clock'], ['short', 'Đang thiếu', 'warning']].map(([id, label, icon]) => `<button type="button" class="payment-tab ${id}" data-action="payment-status:${id}" aria-pressed="${id === state.paymentStatus}" aria-controls="payment-status" aria-label="${label}" data-label="${label}">${ic(icon)}<span>${label}</span></button>`).join('');
  return `<section class="card panel-pad incoming-card"><div class="panel-head"><div><h2>Theo dõi dòng tiền</h2><small id="payment-sub">${paymentCopy[state.paymentStatus]}</small></div><div class="payment-tabs" role="group" aria-label="Trạng thái dòng tiền">${toggles}</div></div>
    <div id="payment-status" aria-live="polite">${paymentStatus(s)}</div>
    <div class="incoming-link">${linkBtn('Mở lịch tiền về', 'go:followup')}</div>
  </section>`;
}

function overview() {
  current = null;
  const s = shop();
  const sources = s.sourceSummary || [];
  const missing = sources.filter(r => !r.available && r.status !== 'not_applicable');
  const start = sources.find(r => r.key === 'sales_orders')?.earliest;
  const cutoff = release.asOf?.split('-').reverse().join('/');
  const range = cutoff ? `${start ? Finora.views.orderStatus.when(start) + ' – ' : 'Chốt '}${esc(cutoff)}` : 'Nguồn dữ liệu';
  return `<div class="overview-head">
      <div class="overview-heading"><h1>Tổng quan đối soát</h1>
        <button type="button" class="os-source${missing.length ? ' warn' : ''}" data-action="panel:data" title="Kiểm tra nguồn dữ liệu">
          ${ic(missing.length ? 'warning' : 'calendar')}<span>${range}${missing.length ? ' · Cần kiểm tra ' + missing.map(item => esc(item.label)).join(', ') : ''}<span class="sr-only">. Kiểm tra nguồn dữ liệu</span></span>${ic('chev')}
        </button>
      </div>
      <div class="overview-links">
        <button type="button" class="cash-total" data-action="panel:flow" aria-haspopup="dialog">${ic('wallet')}Tổng theo dõi <strong>${money(totalDue(s))}</strong>${ic('chev')}</button>
        ${btn('Mở đối soát', 'work-filter:all', 'recovery', 'run-reconcile')}
      </div>
    </div>
    <div class="bento">
      ${cashSummary(s)}
      <section class="card activity-card" aria-busy="true"><p class="empty" role="status">Đang tải hồ sơ…</p></section>
      <section class="card action-card" aria-busy="true"></section>
      ${channelChart(s)}
      ${incomingPayments(s)}
    </div>`;
}

Finora.views.overview = { paymentCopy, paymentStatus, overview, mount };
})(window.Finora);
