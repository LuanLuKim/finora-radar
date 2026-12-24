import { balance, schedule, followUp, bindPosition, change, priority, channels as channelNames } from './owner-position.js';
import { esc, money, rate, date, icon, badge, head, card, spark, empty, row } from './owner-ui.js';

export const periods = [90, 28, 7, 3, 1];

const shortDate = iso => date(iso).slice(0, 5);
function rangeLabel(week, start, end) {
  // The API groups by Monday, including partial weeks on both ends of the selected period.
  const sunday = new Date(Date.parse(week) + 6 * 86400000).toISOString().slice(0, 10);
  const from = week < start ? start : week;
  const to = sunday > end ? end : sunday;
  return from === to ? shortDate(from) : `${shortDate(from)} – ${shortDate(to)}`;
}

const valueLabel = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 2 });
function tick(value) {
  if (value >= 1e6) return valueLabel.format(value / 1e6) + ' tr';
  if (value >= 1000) return valueLabel.format(value / 1000) + 'k';
  return String(value);
}
export function weeklyChart({ weekly, start, end }, field) {
  if (!weekly?.length) return empty('Chưa có dữ liệu theo tuần.');
  const values = weekly.map(item => item[field]);
  if (values.some(value => !Number.isFinite(value) || value < 0)) return empty('Chưa đủ dữ liệu để so sánh theo tuần.');
  const peak = Math.max(...values);
  const label = field === 'sales_vnd' ? 'doanh thu' : 'tiền về';
  if (!peak) return empty(`Chưa ghi nhận ${label} trong kỳ này.`);
  const unit = Math.max(1, 10 ** Math.floor(Math.log10(peak / 4)));
  const ceiling = Math.ceil(peak / (4 * unit)) * 4 * unit;
  const grid = [4, 3, 2, 1, 0].map(i => `<div><span>${tick(ceiling * i / 4)}</span></div>`).join('');
  const bars = weekly.map(({ week }, index) => {
    const dates = rangeLabel(week, start, end);
    const height = 100 * values[index] / ceiling;
    return `<button type="button" class="ow-week" style="--height:${height}%;--delay:${Math.round(Math.sqrt(index)*32)}ms"
      aria-label="${dates}, ${money(values[index])}" aria-pressed="${index === values.indexOf(peak)}">
      <i></i><span class="ow-bar-tip" data-range="${dates}">${money(values[index])}</span><span class="ow-week-label">${dates.slice(0, 5)}<span class="ow-end-date">${dates.slice(5)}</span></span>
    </button>`;
  }).join('');
  return `<div class="ow-chart-body"><div class="ow-grid-lines" aria-hidden="true">${grid}</div>
    <div class="ow-bars" role="group" aria-label="So sánh ${label} từng tuần trong kỳ">${bars}</div></div>`;
}

function trendValues(data, field) {
  const title = field === 'sales_vnd' ? 'Doanh thu bán hàng' : 'Tiền về theo ngày ghi có';
  return `<div class="ow-trend-summary" aria-live="polite" aria-atomic="true">
    <h2>${title}</h2><div><strong class="ow-total">${money(data.totals[field])}</strong>
      ${change(data.totals[field], data.previous?.[field])}</div>
  </div>${weeklyChart(data, field)}`;
}

function charts(data, field) {
  return `<div class="op-report-grid op-charts">
    <section class="ow-card ow-trend">
      <div class="op-switch" role="group" aria-label="Chỉ số theo tuần">
        <button type="button" data-series="sales_vnd" aria-pressed="${field === 'sales_vnd'}" aria-controls="ow-series">Doanh thu</button>
        <button type="button" data-series="received_vnd" aria-pressed="${field === 'received_vnd'}" aria-controls="ow-series">Tiền về</button>
      </div>
      <div id="ow-series">${trendValues(data, field)}</div>
    </section>
    ${card('Doanh thu theo kênh', distribution(data), badge(`${data.channels.length} kênh`))}
  </div>`;
}

const percent = new Intl.NumberFormat('vi-VN', { style: 'percent', maximumFractionDigits: 1 });
export function distribution({ channels, totals }) {
  if (!channels.length) return empty('Chưa có doanh thu theo kênh.');
  const sales = totals.sales_vnd;
  const valid = Number.isFinite(sales) && sales > 0 && channels.every(row => Number.isFinite(row.sales_vnd) && row.sales_vnd >= 0)
    && channels.reduce((sum, item) => sum + item.sales_vnd, 0) === sales;
  if (!valid) return channels.map(item => row(item.label, money(item.sales_vnd))).join('');
  const ordered = [...channels].sort((a, b) => b.sales_vnd - a.sales_vnd);
  let offset = 0;
  const slices = ordered.map((item, index) => {
    const size = item.sales_vnd / sales * 100;
    const gap = ordered.length > 1 ? Math.min(1, size / 6) : 0;
    const slice = `<circle class="ow-slice" data-sector="${index}" cx="100" cy="100" r="78" pathLength="100"
      stroke-dasharray="${size - gap} 100" stroke-dashoffset="${-offset - gap / 2}"/>`;
    offset += size;
    return slice;
  }).join('');
  const legend = ordered.map(({ label, sales_vnd }, index) =>
    `<button type="button" class="ow-key" data-sector="${index}" aria-pressed="false">
      <i></i><span>${esc(channelNames[label] || label)}</span><strong>${percent.format(sales_vnd / sales)}</strong>
      <small>${money(sales_vnd)}</small></button>`).join('');
  return `<div class="ow-distribution">
    <div class="ow-ring"><svg viewBox="0 0 200 200" fill="none" aria-hidden="true">${slices}</svg>
      <div class="ow-ring-label"><span>Tổng cộng</span><strong>${money(sales)}</strong></div>
    </div><div class="ow-legend">${legend}</div></div>`;
}

// Mouse and keyboard preview a segment. Tap/click pins it until a second tap.
export function bindDashboard(root, currentModel) {
  let field = 'sales_vnd';
  bindPosition(root);
  root.addEventListener('change', event => {
    if (!event.target.matches('[data-portion]')) return;
    const box = event.target.closest('.ow-statement');
    const report = currentModel()?.bank_credits;
    if (!report) return;
    const choices = [...box.querySelectorAll('[data-portion]:checked')].map(input => input.dataset.portion);
    const {total, overlap} = allocationTotal(report.items, choices);
    box.querySelector('[data-portion-total]').textContent = choices.length ?
      `Đã chọn · ${money(total)}${overlap ? ' · Đơn thuộc lô đã chọn chỉ tính một lần.' : ''}` :
      'Chọn lô hoặc đơn để cộng phần đã phân bổ.';
  });
  function highlight(group, item) {
    const index = item?.dataset.sector;
    for (const mark of group.querySelectorAll('[data-sector]')) {
      mark.classList.toggle('highlight', mark.dataset.sector === index);
    }
    const label = group.querySelector('.ow-ring-label');
    const key = group.querySelector('.ow-key.highlight');
    label.querySelector('span').textContent = key?.querySelector('span').textContent || 'Tổng cộng';
    label.querySelector('strong').textContent = key?.querySelector('small').textContent || label.dataset.total;
  }
  function setSegment(event) {
    const target = event.target.closest('[data-sector]');
    if (!target || target.contains(event.relatedTarget)) return;
    const group = target.closest('.ow-distribution');
    const label = group.querySelector('.ow-ring-label');
    label.dataset.total ||= label.querySelector('strong').textContent;
    const pinned = group.querySelector('[aria-pressed="true"]');
    const key = group.querySelectorAll('.ow-key')[Number(target.dataset.sector)];
    if (event.type === 'click') {
      pinned?.setAttribute('aria-pressed', 'false');
      key.setAttribute('aria-pressed', String(key !== pinned));
      highlight(group, key === pinned ? null : key);
    } else {
      highlight(group, event.type === 'pointerout' || event.type === 'focusout' ? pinned : target);
    }
  }
  for (const type of ['pointerover', 'pointerout', 'focusin', 'focusout', 'click']) {
    root.addEventListener(type, setSegment);
  }
  root.addEventListener('click', event => {
    const series = event.target.closest('[data-series]');
    if (series && currentModel() && field !== series.dataset.series) {
      field = series.dataset.series;
      for (const option of series.parentElement.children) option.setAttribute('aria-pressed', String(option === series));
      root.querySelector('#ow-series').innerHTML = trendValues(currentModel(), field);
    }
    const bar = event.target.closest('.ow-week');
    if (bar) for (const item of bar.parentNode.children) item.setAttribute('aria-pressed', String(item === bar));
    const help = event.target.closest('.ow-method-toggle');
    if (help) {
      const panel = root.querySelector('#ow-method');
      panel.hidden = !panel.hidden;
      help.setAttribute('aria-expanded', String(!panel.hidden));
    }
    const reports = event.target.closest('.ow-reports-toggle');
    if (reports) {
      const panel = root.querySelector('#ow-reports');
      panel.hidden = !panel.hidden;
      reports.setAttribute('aria-expanded', String(!panel.hidden));
    }
    const expand = event.target.closest('.ow-expand');
    if (expand) {
      const expanded = expand.closest('.ow-comparison').classList.toggle('expanded');
      expand.setAttribute('aria-expanded', String(expanded));
      expand.querySelector('span').textContent = expanded ? 'Thu gọn' : 'Chi tiết';
    }
    const sort = event.target.closest('[data-store-sort]');
    if (sort) {
      const table = sort.closest('table');
      const th = sort.closest('th');
      const ascending = th.getAttribute('aria-sort') === 'descending';
      const index = th.cellIndex;
      table.querySelectorAll('[aria-sort]').forEach(el => el.removeAttribute('aria-sort'));
      th.setAttribute('aria-sort',ascending ? 'ascending' : 'descending');
      const body = table.tBodies[0];
      const value = tr => tr.cells[index].dataset.value;
      [...body.rows].sort((a,b) => {
        const x = value(a), y = value(b);
        if (!x || !y) return Number(!!y) - Number(!!x);
        return (Number(x) - Number(y)) * (ascending ? 1 : -1);
      }).forEach(tr => body.append(tr));
    }
  });
  return () => field;
}

const creditTypes = {
  bank_interest: 'Lãi ngân hàng', owner_funding: 'Chủ tự nộp', unidentified_credit: 'Chưa rõ nguồn',
  customer_transfer: 'Chuyển khoản theo đơn', payout: 'Theo lô quyết toán',
};

// Each selection belongs to one statement row, even when two stores use the same order numbers.
export function allocationTotal(items, choices) {
  const selected = new Set(choices);
  let total = 0, overlap = false;
  items.forEach(({batch}, index) => {
    if (!batch) return;
    const all = selected.has(`${index}:all`);
    if (all) total += batch.net_vnd;
    batch.orders.forEach((order, part) => {
      if (!selected.has(`${index}:${part}`)) return;
      if (all) overlap = true;
      else total += order.amount_vnd;
    });
  });
  return {total, overlap};
}

function allocationChoices(tx, index) {
  if (!tx.batch) return '';
  const {batch_id, orders, period_vnd} = tx.batch;
  return `<div class="ow-portions">
    <label><input type="checkbox" data-portion="${index}:all">Cả lô ${esc(batch_id)}</label>
    ${orders.map((part, i) => `<label><input type="checkbox" data-portion="${index}:${i}">
      ${esc(part.order_id)} · ${money(part.amount_vnd)}</label>`).join('')}
    ${period_vnd ? `<small>Điều chỉnh cấp lô · ${money(period_vnd)}</small>` : ''}
  </div>`;
}

// Walk from statement credits to the received card, so the two totals can be checked by hand.
function bridge(report, received) {
  const {batch_offset_vnd: offset, sales_debits_vnd: debits, sales_credits_vnd: credits} = report;
  if (![received, offset, debits].every(Number.isFinite) || received === credits) return '';
  const signed = value => (value < 0 ? '−' : '+') + money(Math.abs(value));
  const other = received - credits - offset + debits;
  return `<section class="ow-bridge"><h3>Vì sao khác “Tiền bán đã về”</h3>
    ${row('Ghi có theo lô và đơn bán hàng', money(credits))}
    ${offset ? row('Đối tác giữ lại để cấn trừ trước khi chuyển', signed(offset)) : ''}
    ${debits ? row('Ngân hàng trừ lại (hoàn giao dịch, lô âm)', signed(-debits)) : ''}
    ${other ? row('Chênh lệch khác, cần đối chiếu', signed(other)) : ''}
    ${row('Tiền bán đã về', money(received))}
  </section>`;
}

export function statement({bank_credits: report, directory, end, start, totals}) {
  if (!report) return '';
  const due = report.unidentified_vnd;
  const lines = report.items.map((tx, index) => {
    const shop = directory.find(store => store.id === tx.merchant_id)?.name || tx.merchant_id;
    const type = creditTypes[tx.source] || 'Cần đối chiếu';
    const unknown = tx.source === 'unidentified_credit';
    const button = tx.editable ? `<button type="button" class="ow-link" data-ow="credit-source" data-index="${index}">
      ${unknown ? 'Xác nhận tiền chủ tự nộp' : 'Đính chính nguồn tiền'}</button>` : '';
    return {unknown, html: `<li><div>
        <b>${esc(type)}</b> · ${esc(tx.statement_id)}
        <small>${date(tx.day)} · ${esc(shop)}</small>
        ${tx.confirmed_by ? `<small>Ghi chú của ${esc(tx.confirmed_by)} · ${date(tx.confirmed_at)} · Bản ${tx.version}</small>` : ''}
      </div><strong>${money(tx.amount_vnd)}</strong>${button}${allocationChoices(tx, index)}</li>`};
  });
  return `<details class="ow-statement">
    <summary><span>${icon('list')}Đối chiếu sao kê ngân hàng</span>
      ${due ? `<b>Chưa rõ nguồn · ${money(due)}</b>` : `<small>${lines.length} dòng ghi có</small>`}${icon('down')}</summary>
    <div>
      <p class="op-muted">${date(start)} – ${date(end)} · Mỗi dòng ghi có tính một lần, trước khi trừ ghi nợ hoặc phân bổ cho các đơn.</p>
      ${report.incomplete_stores.length ? '<p role="status">Thiếu sao kê cho một phần kỳ. Tổng chỉ gồm các dòng đã nhập.</p>' : ''}
      ${row('Tổng tiền vào', money(report.total_vnd))}
      ${row('Theo lô và đơn bán hàng', money(report.sales_credits_vnd))}
      ${row('Ngoài bán hàng', money(report.non_sales_vnd))}
      ${row('Tiền vào chưa rõ thuộc đơn nào', money(due))}
      ${bridge(report, totals?.received_vnd)}
      ${report.items.some(tx => tx.batch) ? '<output class="ow-portion-total" data-portion-total>Chọn lô hoặc đơn để cộng phần đã phân bổ.</output>' : ''}
      ${lines.length ? `<ul>${lines.sort((a,b) => Number(b.unknown) - Number(a.unknown)).map(line => line.html).join('')}</ul>` : ''}
    </div></details>`;
}

function comparison({ stores, totals, position, end, bank_credits }, mid) {
  const columns = [
    ['Doanh thu', 'sales_vnd'], ['Đã về', 'received_vnd'], ['Trong hạn', 'transit_vnd'],
    ['Cần kiểm tra', 'short_vnd'], ['Hoàn khách', 'refund_vnd'],
    ['Phí thực tế', 'fee_bps'], ['Theo tuần', 'weekly_sales_vnd'],
  ];
  const rows = stores.map(shop => {
    const current = position?.stores.find(item => item.merchant_id === shop.id);
    const data = { ...shop, ...current };
    return `<tr>
      <th scope="row"><button class="ow-shop" data-ow="shop" data-key="${esc(shop.id)}">
        <b>${icon('shop')}</b><span>${esc(shop.name)}<small>${esc(shop.location || shop.id)}</small></span>
      </button></th>
      ${columns.map(([label,key]) => `<td data-label="${label}" data-value="${Number.isFinite(data[key]) ? data[key] : ''}" class="${data[key] ? 'has-'+key : ''}">${key === 'weekly_sales_vnd' ? spark(data[key]) : key === 'fee_bps' ? rate(data[key]) : money(data[key])}</td>`).join('')}
    </tr>`;
  }).join('');
  const headers = columns.map(([label,key]) => {
    const sortable = !mid && stores.length > 1 && key !== 'weekly_sales_vnd';
    return `<th scope="col">${sortable ? `<button type="button" data-store-sort="${key}" title="Sắp xếp theo ${label.toLowerCase()}">${label}${icon('down')}</button>` : label}</th>`;
  }).join('');
  return `<section class="ow-card ow-comparison">
    <header class="ow-section"><h2>${mid ? 'Chi tiết cửa hàng' : 'So sánh cửa hàng'}</h2><div class="ow-actions">
      ${mid ? '<button class="ow-link" data-ow="all">Xem tất cả cửa hàng</button>' : ''}
      <button class="ow-expand" type="button" aria-controls="ow-comparison" aria-expanded="false"><span>Chi tiết</span>${icon('expand')}</button>
    </div></header>
    <p class="op-muted">Doanh thu, tiền đã về và phí theo kỳ. Các khoản đang theo dõi tính đến ${shortDate(end)}, gồm cả kỳ trước.</p>
    <div id="ow-comparison" class="ow-table-wrap"><table class="ow-table">
      <thead><tr><th scope="col">Cửa hàng</th>${headers}</tr></thead><tbody>${rows}</tbody>
    </table></div>
    <div class="ow-accounting">${row('Tỷ lệ phí thanh toán thực tế', rate(totals.fee_bps))}${row('Ghi có ngoài bán hàng', money(bank_credits?.non_sales_vnd ?? totals.non_sales_vnd))}</div>
  </section>`;
}

function reports({issues = [], directory}) {
  if (!issues.length) return '';
  return `<section id="ow-reports" class="ow-card" hidden>
    <h2>Kế toán báo chủ</h2><p class="op-muted">Thông báo của các cửa hàng đang xem, không lọc theo kỳ.</p>
    <ul>${issues.map(issue => {
      const name = directory.find(item => item.id === issue.merchant_id)?.name;
      return `<li><strong>${esc(issue.title)}</strong>
        <small>${esc(name || issue.merchant_id)} · ${esc(issue.assignee || 'Chưa rõ người báo')}</small>
        ${Number.isFinite(issue.amount_vnd) ? `<b>${money(issue.amount_vnd)}</b>` : ''}</li>`;
    }).join('')}</ul>
  </section>`;
}

function recovery({ recovered, start, end }) {
  if (!(recovered?.after_intervention_vnd > 0)) return '';
  return `<section class="ow-card"><details class="ow-recovery"><summary>Tiền về sau xử lý <strong>${money(recovered.after_intervention_vnd)}</strong>${icon('chevron')}</summary>
    <p>${date(start)} – ${date(end)} · Hồ sơ đã đóng theo ngày chứng từ hoặc ngày chốt xác minh.</p>
    ${Number.isInteger(recovered.received_cases) ? row('Hồ sơ có chứng từ tiền về', recovered.received_cases) : ''}
    ${Number.isInteger(recovered.attributed_vnd) ? row('Trong tiền về sau xử lý, có mã tham chiếu khớp', money(recovered.attributed_vnd)) : ''}
    ${row('Tiền tự về', money(recovered.self_arrived_vnd))}
    ${Number.isInteger(recovered.refund_cases) ? row('Đã hoàn cho khách · ' + recovered.refund_cases + ' hồ sơ', money(recovered.refunded_vnd)) : ''}
    ${row('Mô phỏng, không tính vào tiền về', money(recovered.simulated_vnd))}
    <p>Các khoản tiền về đã được đối chiếu riêng. Không cộng thêm vào tổng ghi có.</p>
  </details></section>`;
}

export function periodControl(data) {
  return `<label class="ow-control">${icon('calendar')}<select id="ow-period" aria-label="Kỳ báo cáo">
    ${periods.map(days => `<option value="${days}d" ${data.period === days+'d' ? 'selected' : ''}>${days} ngày qua</option>`).join('')}
  </select></label>`;
}

function watchedAlerts(rows = []) {
  if (!rows.length) return '';
  const top = rows[0];
  return `<details class="wm-alert"><summary>${icon('bell')}<span>${rows.length} nhóm chênh lệch chạm ngưỡng · ${esc(top.store_name)} · ${money(top.amount_vnd)}</span></summary>
    <p>So với ngưỡng riêng của từng cửa hàng theo ngày bán trong kỳ. Các khoản này đã có trong báo cáo.</p>
    ${rows.map(row => `<div><b>${esc(row.store_name)} · ${esc(row.label)} · ${esc(row.title)}</b>
    <span>${row.order_count} đơn · ${row.direction === 'excess' ? 'Thừa sau phí' : 'Thiếu'} ${money(row.amount_vnd)} · Ngưỡng ${money(row.threshold_vnd)}</span></div>`).join('')}</details>`;
}

export function dashboard(data, mid, field = 'sales_vnd', preview = false) {
  const scope = mid ? data.directory.find(item => item.id === mid)?.name : `${data.stores.length} cửa hàng`;
  const periodLabel = data.start === data.end ? `Ngày ${date(data.end)}` : `${date(data.start)} – ${date(data.end)}`;
  const period = periodControl(data);
  const pending = data.approvals_count;
  const alerts = data.issues?.length;
  const alertButton = alerts ? `<button type="button" class="ow-reports-toggle" aria-label="Kế toán báo ${alerts} vấn đề" aria-expanded="false" aria-controls="ow-reports">${icon('bell')}<span>Kế toán báo ·</span>${alerts}</button>` : '';
  const approval = `<a class="ow-btn primary${pending === 0 ? ' cleared' : ''}" href="#owner-approvals">${icon('inbox')}${pending > 0 ? `<span>${pending} hồ sơ chờ <span class="ow-pending-long">bạn </span>ký</span>` : 'Hộp duyệt'}${icon('arrow')}</a>`;
  return head('Dòng tiền', `${scope} · ${periodLabel}`, `<div class="ow-actions">${period}${alertButton}${approval}</div>`) +
    (data.lagging_stores?.length ? `<details class="wm-alert"><summary>${data.lagging_stores.length} cửa hàng chưa đủ dữ liệu đến ngày ${date(data.end)}</summary>
    ${data.lagging_stores.map(store => `<div>${esc(store.name)} · Đã chốt đến ${date(store.through)}</div>`).join('')}</details>` : '') +
    watchedAlerts(data.watched) + reports(data) + balance(data) + priority(data) + charts(data, field) +
    (data.position ? `<div class="op-overview">${schedule(data)}${followUp(data, preview)}</div>` :
      empty('Chưa có lịch tiền về và số theo dõi xuyên kỳ. Vui lòng cập nhật dịch vụ dữ liệu để xem đủ các khoản.')) +
    comparison(data, mid) + recovery(data);
}
