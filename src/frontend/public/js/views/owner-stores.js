import { date, empty, esc, head, icon, money, paymentLabel } from './owner-ui.js';
import { causes, channels } from './owner-position.js';
import { distribution, periodControl, weeklyChart } from './owner-dashboard.js';

const measures = [
  ['sales_vnd', 'Doanh thu'],
  ['received_vnd', 'Tiền đã về'],
  ['short_vnd', 'Thiếu cần kiểm tra'],
  ['refund_vnd', 'Phải hoàn khách'],
  ['transit_vnd', 'Đang trong hạn'],
];
const percent = new Intl.NumberFormat('vi-VN', { style:'percent', maximumFractionDigits:1 });
const day = value => date(value).slice(0,5);
const orders = count => Number.isInteger(count) ? count + ' đơn' : 'Chưa rõ số đơn';

export function rankedStores(data, field = 'sales_vnd') {
  const current = new Map(data.position?.stores?.map(row => [row.merchant_id, row]));
  return data.stores.map(shop => {
    const cash = current.get(shop.id);
    // A missing cross-period snapshot is unknown, even if the period refund is zero.
    return { ...shop, ...cash, refund_vnd:cash?.refund_vnd };
  }).sort((a,b) => (b[field] ?? -Infinity) - (a[field] ?? -Infinity) || a.name.localeCompare(b.name,'vi'));
}

// Each row contributes once. Name the actual source and keep the method when it adds detail.
function sourceLabel({method, partner}) {
  if (!partner || partner === 'unknown' || partner === 'BANK_TRANSFER' || partner === 'CASH') {
    return paymentLabel(method && method !== 'unknown' ? method : partner);
  }
  const name = paymentLabel(partner, 'partner');
  if (method === 'COD') return 'COD qua ' + name;
  if (method === 'CARD') return 'Thẻ qua ' + name;
  if (method === 'EWALLET') return 'Ví ' + name;
  if (method === 'QR_GATEWAY') return 'QR qua ' + name;
  return name;
}

function grouped(rows, amount, expected) {
  const groups = new Map();
  let total = 0;
  for (const row of rows || []) {
    const value = row[amount];
    if (!Number.isSafeInteger(value) || value < 0) return null;
    if (!value) continue;
    const label = sourceLabel(row);
    if (!groups.has(label)) groups.set(label,{ label, value:0, reasons:new Set() });
    const group = groups.get(label);
    group.value += value;
    if (row.cause) group.reasons.add(causes[row.cause] || row.title);
    total += value;
  }
  return total === expected ? [...groups.values()].sort((a,b) => b.value - a.value) : null;
}

export function storeMix(shop) {
  if (shop.sales_vnd === 0) return empty('Chưa ghi nhận doanh thu trong kỳ này.');
  const groups = grouped(shop.sales_mix,'sales_vnd',shop.sales_vnd);
  if (!groups) return empty('Chưa đủ dữ liệu để tính tỷ trọng.');
  return distribution({ channels:groups.map(({label,value}) => ({label,sales_vnd:value})), totals:shop });
}

export function shortfallMix(shop) {
  if (shop.short_vnd === 0) return empty('Không có khoản thiếu đã xác minh tại ngày chốt.');
  const groups = grouped(shop.short_mix,'amount_vnd',shop.short_vnd);
  if (!groups) return empty('Chưa đủ dữ liệu để phân bổ tiền thiếu.');
  return groups.map(({label,value,reasons}) => {
    const ratio = value / shop.short_vnd;
    return `<div class="os-gap-row">
      <div><b>${esc(label)}</b><strong>${money(value)}</strong><span>${percent.format(ratio)}</span></div>
      <div class="os-track" aria-hidden="true"><i style="width:${ratio*100}%"></i></div>
      <small>${esc([...reasons].filter(Boolean).join(' · '))}</small>
    </div>`;
  }).join('');
}

function composition(data, shop) {
  return `<div class="os-mix-head">
    <h2>Phân bổ dòng tiền <small>${esc(shop.name)}</small></h2>
  </div>
  <div class="os-mix-panels">
    <section><h3>Tỷ trọng nguồn tiền</h3>
      <p>Doanh thu theo ngày đặt đơn · ${day(data.start)===day(data.end)?day(data.end):day(data.start)+' – '+day(data.end)}</p>
      <div id="os-chart">${storeMix(shop)}</div>
    </section>
    <section><h3>Tiền còn thiếu ở kênh nào <strong>${money(shop.short_vnd)}</strong></h3>
      <p>Theo kênh thu tiền · Đến ${day(data.end)}, gồm cả kỳ trước</p>
      <div id="os-gap">${shortfallMix(shop)}</div>
      <p class="os-gap-note">Kênh là nơi phát sinh giao dịch, chưa kết luận bên đó có lỗi. Không tính tiền đang về và tiền phải hoàn khách.</p>
    </section>
  </div>`;
}

function rankList(rows, field, active, matches) {
  const total = rows.every(s => Number.isFinite(s[field]) && s[field] >= 0)
    ? rows.reduce((n,s) => n + s[field],0) : 0;
  const label = measures.find(([key]) => key === field)[1].toLowerCase();
  return rows.map((s,i) => {
    if (!matches(s)) return '';
    const share = total ? s[field]/total : null;
    const gauge = share == null ? '' : `<span class="os-share" title="Tỷ trọng ${label} của tất cả cửa hàng">
      <svg viewBox="0 0 42 24" fill="none" stroke-width="5" aria-hidden="true">
        <path d="M3 21a18 18 0 0 1 36 0" stroke="var(--edge)"/>
        <path d="M3 21a18 18 0 0 1 36 0" stroke="currentColor" pathLength="100" stroke-dasharray="${share*100} 100"/>
      </svg><span class="sr-only">Tỷ trọng ${label} </span>${percent.format(share)}</span>`;
    return `<button type="button" class="os-rank" data-store-id="${esc(s.id)}" aria-pressed="${s.id===active}" aria-controls="os-detail os-mix">
      <span class="os-number">#${i+1}</span><span class="os-name">${esc(s.name)}<small>${esc(s.location || s.id)}</small></span>
      ${icon('arrow')}<span class="os-value">${money(s[field])}${gauge}</span>
    </button>`;
  }).join('') || empty('Không tìm thấy cửa hàng. Thử tên, mã hoặc thành phố khác.');
}

function reasons(data, shop) {
  const lines = (data.position?.groups || []).flatMap(group => group.stores
    .filter(s => s.merchant_id === shop.id)
    .map(s => ({...s,kind:group.kind,title:causes[group.cause] || group.title})))
    .sort((a,b) => Number(b.kind==='refund') - Number(a.kind==='refund') || b.amount_vnd - a.amount_vnd);
  if (!lines.length) return empty(shop.short_vnd===0 && shop.refund_vnd===0
    ? 'Chưa ghi nhận khoản thiếu hoặc phải hoàn.' : 'Chưa có chi tiết theo nguyên nhân.');
  const items = lines.map(item => {
    const refund = item.kind==='refund';
    const via = [...new Set([channels[item.channel] || item.channel,item.partner].filter(Boolean))].join(' · ');
    return `<div class="os-reason ${refund?'refund':'short'}">
      ${icon(refund?'refund':'warn')}<span>${esc(item.title)}
      <small>${esc([orders(item.order_count),via].filter(Boolean).join(' · '))}</small></span>
      <strong>${money(item.amount_vnd)}</strong></div>`;
  });
  return items.slice(0,3).join('') + (items.length > 3
    ? `<details><summary>Thêm ${items.length-3} khoản</summary>${items.slice(3).join('')}</details>` : '');
}

function trend(data, shop) {
  const weekly = data.weekly.map(({week},i) => ({week,sales_vnd:shop.weekly_sales_vnd?.[i]}));
  if (weekly.length > 1) return `<h3>Doanh thu theo tuần</h3>${weeklyChart({...data,weekly},'sales_vnd')}`;
  // One point cannot establish a trend. Compare the same window across stores.
  const rows = rankedStores(data);
  const peak = rows[0]?.sales_vnd;
  return '<h3>Doanh thu cùng kỳ báo cáo</h3>' + (peak > 0 ? rows.map(row =>
    `<div class="os-peer ${row.id===shop.id?'selected':''}"><span>${esc(row.name)}</span>
      <strong>${money(row.sales_vnd)}</strong><i style="--width:${100*row.sales_vnd/peak}%"></i></div>`).join('')
    : empty('Chưa ghi nhận doanh thu trong kỳ.'));
}

export function storeDetail(data, shop) {
  const share = key => data.totals[key] > 0 && Number.isFinite(shop[key]) && shop[key] >= 0
    ? percent.format(shop[key]/data.totals[key]) + (key === 'sales_vnd' ? ' doanh thu' : ' tiền về') + ' toàn hệ thống'
    : key === 'sales_vnd' ? 'Theo ngày đặt đơn' : 'Theo ngày ghi có';
  const indicators = [
    ['sales_vnd', 'growth', share('sales_vnd')],
    ['received_vnd', 'wallet', share('received_vnd')],
    ['short_vnd', 'warn', orders(shop.short_count)+' · Đến '+day(data.end)],
    ['refund_vnd', 'refund', orders(shop.refund_count)+' · Đến '+day(data.end)],
  ];
  const unknown = !Number.isFinite(shop.short_vnd) || !Number.isFinite(shop.refund_vnd);
  const status = unknown ? 'Chưa đủ dữ liệu'
    : shop.refund_vnd ? 'Cần hoàn khách' : shop.short_vnd ? 'Cần kiểm tra' : 'Không có khoản thiếu hoặc phải hoàn';
  return `<article class="os-facts">
    <header><div><h2>${esc(shop.name)}</h2><p>${esc(shop.location || shop.id)}</p></div>
      <span class="os-state ${unknown?'unknown':shop.refund_vnd?'refund':shop.short_vnd?'short':''}">${status}</span>
      <button type="button" data-ow="store-flow" class="ow-link">Xem dòng tiền ${icon('arrow')}</button>
    </header>
    <dl class="os-indicators">${indicators.map(([key,symbol,note]) => `<div>
      <dt>${icon(symbol)}${measures.find(([field]) => field===key)[1]}</dt>
      <dd>${money(shop[key])}<small>${note}</small></dd></div>`).join('')}</dl>
    <div class="os-split-view">
      <section class="os-weekly">${trend(data,shop)}</section>
      <section class="os-issues"><h3>Khoản cần xử lý</h3><p>Đến ${day(data.end)}, gồm cả kỳ trước</p>
        <div class="os-reasons">${reasons(data,shop)}</div>
        <a class="ow-link os-improve" href="#owner-prevention">Xem cải tiến vận hành ${icon('arrow')}</a>
      </section>
    </div>
  </article>`;
}

export function storeAnalytics(data) {
  const range = data.start===data.end ? date(data.end) : date(data.start)+' – '+date(data.end);
  const title = head('Phân tích cửa hàng', range,periodControl(data));
  if (!data.stores.length) return title + empty('Chưa có cửa hàng trong phạm vi của bạn.');
  return title + `<section class="ow-card os-explorer">
    <div class="os-directory">
      <h2>Xếp hạng cửa hàng</h2>
      <label class="os-search">${icon('search')}<input type="search" aria-label="Tìm trong bảng xếp hạng" placeholder="Tìm tên, mã hoặc thành phố" autocomplete="off"></label>
      <label class="os-sort">Xếp theo <select aria-label="Xếp hạng từ cao xuống thấp">
        ${measures.map(([key,label]) => `<option value="${key}">${label}</option>`).join('')}</select></label>
      <div class="os-ranks"></div>
    </div><div id="os-detail" aria-live="polite"></div>
  </section><section class="ow-card os-mix" id="os-mix" aria-live="polite"></section>`;
}

export function bindStores(root, data, active, choose, preferences = {}) {
  const board = root.querySelector('.os-explorer');
  if (!board) return;
  const search = board.querySelector('input');
  const select = board.querySelector('select');
  const list = board.querySelector('.os-ranks');
  const view = board.querySelector('#os-detail');
  const { fold } = window.Finora.lib.stores;
  const mix = root.querySelector('#os-mix');
  if (preferences.sort) select.value = preferences.sort;
  const subtitle = root.querySelector('.ow-head p');
  const range = subtitle.textContent;
  let rows = rankedStores(data,select.value);
  function filter() {
    const query = fold(search.value);
    list.innerHTML = rankList(rows,select.value,active,s => fold([s.name,s.id,s.location].join(' ')).includes(query));
  }
  function show() {
    const shop = rows.find(s => s.id === active);
    subtitle.textContent = shop.name + ' · ' + range;
    view.innerHTML = storeDetail(data, shop);
    mix.innerHTML = composition(data, shop);
  }
  search.addEventListener('input',filter);
  select.addEventListener('change',() => {
    preferences.sort = select.value;
    rows = rankedStores(data,select.value);
    filter();
  });
  board.addEventListener('click',event => {
    const button = event.target.closest('[data-store-id]');
    if (!button) return;
    active = button.dataset.storeId;
    choose(active);
    for (const row of list.querySelectorAll('button')) row.setAttribute('aria-pressed',String(row.dataset.storeId===active));
    show();
    if (matchMedia('(max-width: 760px)').matches) {
      button.scrollIntoView({block:'nearest', inline:'center'});
      view.scrollIntoView({block:'start'});
    }
  });
  filter();
  show();
  const selected = list.querySelector('[aria-pressed=true]');
  if (selected) list.scrollLeft = selected.offsetLeft - 4;
}
