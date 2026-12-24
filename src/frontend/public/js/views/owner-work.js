import { esc, money, date, empty, head, icon } from './owner-ui.js';

export const workStates = {
  waiting_owner: 'Chờ bạn ký', untouched: 'Chưa xử lý', working: 'Đang xử lý', done: 'Đã xong',
};
const time = new Intl.DateTimeFormat('vi-VN', { day:'2-digit', month:'2-digit', year:'numeric',
  hour:'2-digit', minute:'2-digit', timeZone:'Asia/Ho_Chi_Minh' });
// Calendar day in Vietnam, comparable with the value of a date input.
const localDay = at => at ? new Date(Date.parse(at) + 7 * 3600000).toISOString().slice(0, 10) : '';

export function matchesWork(row, {state = '', store = '', basis = 'ordered', from = '', to = ''}) {
  if (state && row.state !== state) return false;
  if (store && row.merchant_id !== store) return false;
  if (!from && !to) return true;
  const day = basis === 'updated' ? localDay(row.last_at) : row.ordered_on || '';
  return !!day && (!from || day >= from) && (!to || day <= to);
}

const countBy = rows => Object.fromEntries(Object.keys(workStates)
  .map(key => [key, rows.filter(row => row.state === key).length]));
const chips = rows => Object.entries(countBy(rows)).map(([key, count]) =>
  `<li class="ow-state ${key}" data-work-count="${key}">${workStates[key]} · ${count}</li>`).join('');

function storeItem({id, name, location}, rows, selected) {
  const counts = Object.entries(countBy(rows)).filter(([, count]) => count);
  const open = kind => rows.filter(row => row.kind === kind && row.state !== 'done')
    .reduce((sum, row) => sum + row.amount_vnd, 0);
  return `<button type="button" class="os-rank ow-work-store" data-work-store="${esc(id)}" aria-pressed="${id === selected}"
      data-find="${esc([name, id, location].filter(Boolean).join(' '))}">
    <span class="os-name">${esc(name)}<small>${esc(location || id)}</small></span>
    <span class="os-value">${rows.length} hồ sơ</span>
    <span class="ow-work-bar" aria-hidden="true">${counts.map(([key, count]) => `<i class="${key}" style="flex-grow:${count}"></i>`).join('')}</span>
    <small>${counts.map(([key, count]) => `${workStates[key]} ${count}`).join(' · ') || 'Không có hồ sơ cần theo dõi'}</small>
    <small>Thiếu ${money(open('short'))} · Phải hoàn ${money(open('refund'))}</small>
  </button>`;
}

export function workPanel({work, directory, end}, store = '') {
  const title = head('Tiến độ xử lý', `Đến ${date(end)}, gồm cả kỳ trước`);
  if (!work) return title + `<section class="ow-card">${empty('Chưa có dữ liệu tiến độ xử lý.')}</section>`;
  const shop = id => directory.find(item => item.id === id)?.name || id;
  const stores = [...new Set([...directory.map(item => item.id), ...work.map(row => row.merchant_id)])];
  const inStore = work.filter(row => !store || row.merchant_id === store);
  const rows = work.map(row => `<tr data-work data-state="${row.state}" data-store="${esc(row.merchant_id)}"
      data-ordered="${esc(row.ordered_on || '')}" data-updated="${esc(row.last_at || '')}"${store && row.merchant_id !== store ? ' hidden' : ''}>
    <td data-label="Đơn"><span>${esc(row.order_id)}<small>${esc(shop(row.merchant_id))}</small>${row.ordered_on ? `<small>Đặt ${date(row.ordered_on)}</small>` : ''}</span></td>
    <td data-label="Vấn đề" class="ow-work-issue">${esc(row.title)}</td>
    <td data-label="Số tiền" class="num">${money(row.amount_vnd)}</td>
    <td data-label="Tình trạng"><span class="ow-state ${row.state}">${workStates[row.state]}</span></td>
    <td data-label="Kế toán làm gần nhất"><span>${row.last_at
      ? `${esc(row.last_action)}<small>${esc(row.last_by)} · ${time.format(new Date(row.last_at))}</small>`
      : '<small>Chưa có thao tác nào</small>'}</span></td>
    <td data-label="Kế toán phụ trách">${esc(row.accountant || 'Chưa giao')}</td>
  </tr>`).join('');
  const options = Object.entries(workStates).map(([value, label]) => `<option value="${value}">${label}</option>`).join('');
  const picker = stores.length > 1 ? `<div class="os-directory">
      <h2>Cửa hàng</h2>
      <label class="os-search">${icon('search')}<input type="search" data-work-search aria-label="Tìm cửa hàng" placeholder="Tìm cửa hàng" autocomplete="off"></label>
      <div class="os-ranks" role="group" aria-label="Chọn cửa hàng">
        ${storeItem({id:'', name:'Tất cả cửa hàng', location:stores.length + ' cửa hàng'}, work, store)}
        ${stores.map(id => storeItem(directory.find(item => item.id === id) || {id, name:id},
          work.filter(row => row.merchant_id === id), store)).join('')}
      </div>
    </div>` : '';
  const shown = inStore.length;
  return title + `<section class="ow-card ow-work${picker ? ' os-explorer' : ''}" data-selected="${esc(store)}">
    ${picker}<div class="ow-work-main">
    <ul class="ow-work-counts">${chips(inStore)}</ul>
    <div class="ow-work-filters">
      <label>Tình trạng<select data-work-filter="state"><option value="">Tất cả</option>${options}</select></label>
      <label>Lọc ngày theo<select data-work-filter="basis"><option value="ordered">Ngày đặt đơn</option><option value="updated">Ngày kế toán cập nhật</option></select></label>
      <label>Từ ngày<input type="date" data-work-filter="from"></label>
      <label>Đến ngày<input type="date" data-work-filter="to"></label>
    </div>
    <p class="op-muted" data-work-shown aria-live="polite">${shown ? shown + ' hồ sơ' : 'Không có khoản thiếu hoặc phải hoàn đang theo dõi.'}</p>
    <div class="ow-work-wrap" role="region" aria-label="Danh sách hồ sơ" tabindex="0"><table class="ow-table">
      <thead><tr><th scope="col">Đơn</th><th scope="col">Vấn đề</th><th scope="col" class="num">Số tiền</th>
        <th scope="col">Tình trạng</th><th scope="col">Kế toán làm gần nhất</th><th scope="col">Kế toán phụ trách</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
  </div></section>`;
}

function applyWorkFilter(panel) {
  const filter = Object.fromEntries([...panel.querySelectorAll('[data-work-filter]')]
    .map(input => [input.dataset.workFilter, input.value]));
  filter.store = panel.dataset.selected;
  const counts = {};
  let shown = 0;
  for (const item of panel.querySelectorAll('[data-work]')) {
    const {state, store, ordered, updated} = item.dataset;
    if (!filter.store || store === filter.store) counts[state] = (counts[state] || 0) + 1;
    item.hidden = !matchesWork({state, merchant_id: store, ordered_on: ordered, last_at: updated}, filter);
    if (!item.hidden) shown++;
  }
  for (const chip of panel.querySelectorAll('[data-work-count]')) {
    const key = chip.dataset.workCount;
    chip.textContent = `${workStates[key]} · ${counts[key] || 0}`;
  }
  panel.querySelector('[data-work-shown]').textContent = shown ? shown + ' hồ sơ' : 'Không có hồ sơ khớp bộ lọc.';
}

export function bindWork(root, onStore) {
  root.addEventListener('change', event => {
    if (event.target.matches('[data-work-filter]')) applyWorkFilter(event.target.closest('.ow-work'));
  });
  root.addEventListener('input', event => {
    if (!event.target.matches('[data-work-search]')) return;
    const {fold} = window.Finora.lib.stores;
    const query = fold(event.target.value);
    for (const item of event.target.closest('.os-directory').querySelectorAll('[data-work-store]')) {
      item.hidden = !fold(item.dataset.find).includes(query);
    }
  });
  root.addEventListener('click', event => {
    const card = event.target.closest('[data-work-store]');
    if (!card) return;
    const panel = root.querySelector('.ow-work');
    panel.dataset.selected = card.dataset.workStore;
    for (const item of card.parentNode.children) item.setAttribute('aria-pressed', String(item === card));
    applyWorkFilter(panel);
    panel.querySelector('.ow-work-wrap').scrollTo(0, 0);
    onStore?.(card.dataset.workStore);
  });
}
