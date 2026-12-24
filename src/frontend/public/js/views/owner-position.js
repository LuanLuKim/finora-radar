import { esc, date, money, icon, empty } from './owner-ui.js';

const shortDate = day => date(day).slice(0, 5);
const names = (directory, id) => directory.find(shop => shop.id === id)?.name || id;
const delta = (day, days) => new Date(Date.parse(day) + days * 86400000).toISOString().slice(0, 10);
const count = n => Number.isInteger(n) ? `${n} đơn` : 'Chưa rõ số đơn';

export function change(now, before) {
  if (!Number.isFinite(now) || !Number.isFinite(before) || before <= 0) return '';
  const shift = (now - before) / before;
  const percent = Math.abs(shift).toLocaleString('vi-VN', { style: 'percent', maximumFractionDigits: 1 });
  const label = shift === 0 ? 'Bằng kỳ trước' : `${shift > 0 ? 'Tăng' : 'Giảm'} ${percent} so với kỳ trước`;
  return `<small class="op-change${shift === 0 ? '' : shift > 0 ? ' increase' : ' decrease'}">${label}</small>`;
}

export function balance({ position, totals, previous, start, end }) {
  const period = start === end ? date(end) : `${shortDate(start)} – ${shortDate(end)}`;
  const tiles = [
    ['transit', 'clock', 'Tiền chưa đến ngày về'],
    ['short', 'warn', 'Thiếu cần kiểm tra'],
    ['refund', 'refund', 'Phải hoàn khách'],
  ];
  return `<section class="op-balance" aria-label="Tiền vào trong kỳ và các khoản đang theo dõi">
    <div class="op-received">
      <h2>${icon('wallet')}Tiền bán đã về <button type="button" class="ow-method-toggle" aria-controls="ow-method" aria-expanded="false" aria-label="Cách tính dòng tiền">${icon('info')}</button></h2>
      <strong>${money(totals.received_vnd)}</strong>
      <small>Tính cho đơn bán · ${period}</small>
    </div>
    ${tiles.map(([key, sym, title]) => `<button type="button" class="op-amount op-${key}${position?.[key + '_vnd'] > 0 ? ' has-value' : ''}" data-jump="${key}" aria-controls="${key === 'transit' ? 'op-calendar' : 'op-follow'}" ${position ? '' : 'disabled'}>
      <span>${icon(sym)}${title}${icon('arrow')}</span>
      <strong>${money(position?.[key + '_vnd'])}</strong>
      <small>${count(position?.[key + '_count'])} · Tính đến ${shortDate(end)}</small>
    </button>`).join('')}
  </section>
  <div id="ow-method" class="ow-method" hidden>
    <p><strong>Tiền bán đã về</strong> tính theo ngày ghi có, kể cả tiền của đơn cũ, sau khi phân bổ và trừ khoản ghi nợ liên quan. Số này gồm cả phần đối tác giữ lại để cấn trừ khoản khác, nên có thể khác tổng ghi có trên sao kê. ${change(totals.received_vnd,previous?.received_vnd)}</p>
    <p><strong>Tiền trong hạn, thiếu cần kiểm tra và phải hoàn khách</strong> gồm cả kỳ trước, tính đến ${date(end)}. Tiền trong hạn gồm cả khoản còn trong thời gian ân hạn. Tiền thiếu gồm cả khoản bị trừ sai hoặc chưa khớp. Tiền hoàn tính đủ số khách đã trả.</p>
    <p><strong>Phải nhận sau phí</strong> trong báo cáo tính theo đơn đặt trong kỳ. Do khác mốc ngày, các số ở trên không cộng thành số phải nhận.</p>
  </div>`;
}

const industryIcons = new Map([['Thời trang', 'shirt'], ['Tạp hóa', 'basket'], ['Nhà thuốc', 'pharmacy']]);
function byStore(day, directory) {
  if (!day?.stores?.length) return '<p class="op-muted">Chưa có khoản nào dự kiến về ngày này từ các đơn đã ghi nhận.</p>';
  return `<div class="op-credits">${day.stores.map(store => {
    const shop = directory.find(item => item.id === store.merchant_id);
    const industry = shop?.location?.split(' · ')[0];
    return `<div>
      ${icon(industryIcons.get(industry) || 'shop')}
      <span>${esc(shop?.name || store.merchant_id)}<small>${count(store.order_count)}</small></span>
      <strong>${money(store.amount_vnd)}</strong>
    </div>`;
  }).join('')}</div>`;
}


export function schedule({ position, end, directory }) {
  const days = position?.schedule;
  if (!days) return '';
  const next = Array.from({length: 7}, (_,i) => delta(end, i + 1));
  const entries = next.map(d => days.find(day => day.date === d));
  const week = ['CN', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7'];
  const initial = Math.max(0, entries.findIndex(Boolean));
  const upcoming = entries.reduce((sum, item) => sum + (item?.amount_vnd || 0), 0);
  // Contractual payout dates can precede the snapshot while the grace period is still open.
  const outside = days.filter(item => !next.includes(item.date));
  const other = outside.reduce((sum, item) => sum + item.amount_vnd, 0);
  const step = (n, label) => `<button type="button" class="op-step" data-step="${n}" aria-label="${label}"
    ${next[initial + n] ? '' : 'disabled'}>${icon('chevron')}</button>`;
  return `<section class="ow-card op-calendar" id="op-calendar">
    <header class="ow-section"><h2>Lịch tiền về</h2>
      ${globalThis.window?.Finora?.config?.extendedTools ? `<button type="button" data-plan class="op-plan" aria-haspopup="dialog">${icon('plus')}Ước tính khoản chi</button>` : ''}
    </header>
    <div class="op-days" role="group" aria-label="Ngày dự kiến nhận tiền">
      ${step(-1,'Ngày trước')}
      ${next.map((d,i) => `<button type="button" data-day="${i}" aria-controls="op-day-${i}" aria-pressed="${i===initial}" aria-label="${date(d)}, ${money(entries[i]?.amount_vnd ?? 0)}">
        <small>${week[new Date(d).getUTCDay()]}</small>
        <strong>${d.slice(-2)}${entries[i]?.amount_vnd ? '<i></i>' : ''}</strong>
      </button>`).join('')}
      ${step(1,'Ngày sau')}
    </div>
    <div class="op-days-data" aria-live="polite">${next.map((d,i) => `<div id="op-day-${i}" ${i===initial?'':'hidden'}>
      ${byStore(entries[i],directory)}
      ${entries[i]?.stores?.length > 1 ? `<div class="op-selected"><span>Tổng ngày ${shortDate(d)} · ${count(entries[i].order_count)}</span><strong>${money(entries[i].amount_vnd)}</strong></div>` : ''}
    </div>`).join('')}</div>
    <div class="op-week-total"><span>Tổng 7 ngày tới</span><strong>${money(upcoming)}</strong></div>
    ${outside.length ? `<details class="op-other-days">
      <summary>Trong hạn, ngoài lịch 7 ngày <strong>${money(other)}</strong>${icon('down')}</summary>
      <p class="op-muted">Các khoản này chưa tính vào ước tính chi tiêu 7 ngày tới.</p>
      ${outside.map(item => `<section><h3>${item.date ? 'Dự kiến ' + date(item.date) : 'Chưa có ngày dự kiến'} · ${count(item.order_count)}</h3>
        ${byStore(item,directory)}</section>`).join('')}
    </details>` : ''}
  </section>`;
}

export const causes = {
  COD_NOT_REMITTED: 'Chưa nhận tiền thu hộ COD',
  SETTLEMENT_LATE: 'Đối tác trả tiền trễ',
  PARTIAL_PAYMENT: 'Khách thanh toán thiếu',
  PAYOUT_NETTING: 'Cần đối chiếu căn cứ tính phạt',
  PROVIDER_HOLD: 'Đối tác đang giữ tiền',
  FALSE_PAYMENT_SUCCESS: 'Báo đã thu, chưa thấy tiền',
  SHIPPING_OMITTED: 'Thiếu phí giao hàng',
  FEE_OVERCHARGE: 'Phí cao hơn hợp đồng',
  DUPLICATE_CAPTURE: 'Khách bị thu hai lần',
  CANCEL_NOT_REFUNDED: 'Đơn hủy chưa hoàn tiền',
};
const stages = {
  open: 'Cần xác minh', proposed: 'Đã có đề xuất', awaiting_confirmation: 'Chờ kế toán xác nhận nguyên nhân', awaiting_approval: 'Chờ duyệt nội bộ, chưa cần bạn ký',
  rejected: 'Cần xem lại', approved: 'Đã đủ chữ ký', sent_simulated: 'Đã bàn giao mô phỏng',
  awaiting_response: 'Chờ phản hồi', watching: 'Đang theo dõi', reopened: 'Đã mở lại',
  handed_off: 'Đã bàn giao', resolved_simulated: 'Đã xử lý mô phỏng', monitoring: 'Đang theo dõi', resolved: 'Đã xác minh kết quả', no_action: 'Không cần can thiệp',
};
export const channels = { WEB: 'Website', POS: 'Tại quầy', SHOPEE: 'Shopee', TIKTOK: 'TikTok Shop', SFOOD: 'ShopeeFood', GRAB: 'GrabFood' };

function groupsFor(position, kind) {
  return position.groups.filter(group => group.kind === kind).sort((a,b) => b.amount_vnd - a.amount_vnd);
}

export function priority({ position }) {
  if (!position?.groups?.length) return '';
  const refund = position.refund_vnd > 0;
  const kind = refund ? 'refund' : 'short';
  const items = groupsFor(position, kind);
  const [first] = items;
  if (!(first?.amount_vnd > 0)) return '';
  const reasons = {
    CANCEL_NOT_REFUNDED: 'đã hủy chưa hoàn tiền',
    DUPLICATE_CAPTURE: 'bị thu tiền hai lần',
  };
  const text = refund && items.length <= 2 && items.every(item => reasons[item.cause])
    ? items.map(item => `${count(item.order_count)} ${reasons[item.cause]}`).join(' · ')
    : `${causes[first.cause] || first.title} · ${count(first.order_count)} · ${money(first.amount_vnd)}`;
  return `<button type="button" class="op-priority ${kind}" data-priority="${kind}" aria-controls="op-follow">
    ${icon(refund ? 'refund' : 'warn')}<span><strong>${refund ? 'Ưu tiên hoàn khách' : 'Khoản thiếu lớn nhất'}</strong>
      <span>${esc(text)}</span></span><b>Xem chi tiết ${icon('arrow')}</b>
  </button>`;
}

function caseDetail(store, directory, title, cause, cut, preview) {
  const shop = names(directory,store.merchant_id);
  const route = [channels[store.channel] || store.channel,store.partner].filter(Boolean);
  const method = [...new Set(route)].join(' · ');
  const review = store.proposal_id && Number.isInteger(store.proposal_version);
  const step = review ? 'Chờ bạn ký' : stages[store.status] || 'Chưa có tiến độ';
  const due = store.payout_due && store.payout_due < cut ?
    'Hết hạn chờ ' + date(store.payout_due) + ' · Trễ ' + Math.floor((Date.parse(cut) - Date.parse(store.payout_due)) / 86400000) + ' ngày' : null;
  const assigned = [store.assignee || 'Chưa giao người xử lý',store.deadline ? 'Hạn xử lý ' + date(store.deadline) : null,
    store.recheck_on ? 'Hẹn rà ' + date(store.recheck_on) : due ? 'Cần đối chiếu ngay' : null].filter(Boolean);
  const request = [
    shop, method, title, count(store.order_count), money(store.amount_vnd), due,
    'Dữ liệu đến ' + date(cut) + '. Nhờ kế toán đối chiếu, xác nhận người phụ trách và báo lại thời điểm có kết quả.',
  ].filter(Boolean).join(' · ');
  const action = review
    ? `<button class="ow-link" type="button" data-ow="review" data-shop="${esc(store.merchant_id)}" data-proposal="${esc(store.proposal_id)}" data-version="${store.proposal_version}">Mở hồ sơ cần ký ${icon('arrow')}</button>`
    : `<button class="ow-link" type="button" data-copy-request="${esc(request)}">Sao chép yêu cầu đối soát</button>`;
  return `<div><span>${esc(shop)}</span><b>${money(store.amount_vnd)}</b>
    <small>${esc([count(store.order_count),store.ordered_on && 'Ngày đặt ' + date(store.ordered_on),method,step].filter(Boolean).join(' · '))}</small>
    ${due ? `<small class="op-due">${esc(due)}</small>` : ''}
    ${assigned.length ? `<small>${esc(assigned.join(' · '))}</small>` : ''}
    <div class="op-case-actions">
      ${cause && store.channel ? `<button class="ow-link" type="button" data-ow="related" data-shop="${esc(store.merchant_id)}"
        data-cause="${esc(cause)}" data-channel="${esc(store.channel)}" data-title="${esc(title)}" aria-haspopup="dialog">
        ${icon('search')}${preview ? 'Tra đơn cửa hàng' : 'Xem đơn liên quan'}</button>` : ''}
      ${action}<small role="status"></small>
    </div></div>`;
}

function groupDetails(item, directory, cut, preview) {
  const shops = [...new Set(item.stores.map(s => names(directory, s.merchant_id)))];
  const origin = shops.length === 1 ? shops[0] : `${shops.length} cửa hàng`;
  const title = causes[item.cause] || item.title;
  const needsSignature = item.stores.some(store => store.proposal_id && Number.isInteger(store.proposal_version));
  return `<details class="op-group">
    <summary><span><strong>${esc(title)}</strong>
      <small>${count(item.order_count)} · ${esc(origin)}${needsSignature ? ' · Chờ bạn ký' : ''}</small></span>
      <b>${money(item.amount_vnd)}</b>${icon('down')}</summary>
    <div class="op-cases">${item.stores.map(store => caseDetail(store,directory,title,item.cause,cut,preview)).join('')}</div>
  </details>`;
}

export async function copyRequest(button) {
  const message = button.dataset.copyRequest;
  const result = button.nextElementSibling;
  try {
    await navigator.clipboard.writeText(message);
    result.textContent = button.dataset.copyLabel || 'Đã sao chép. Bạn có thể gửi nội dung này cho kế toán.';
  } catch {
    result.innerHTML = '<label>Sao chép nội dung bên dưới để gửi kế toán<textarea rows="4" readonly></textarea></label>';
    const field = result.querySelector('textarea');
    field.value = message;
    field.focus();
    field.select();
  }
}

export function followUp({ position, directory, end }, preview = false) {
  if (!position) return '';
  const kinds = [['short','Tiền thiếu'],['refund','Hoàn khách']];
  const primary = position.groups.find(group => group.stores.some(store => store.proposal_id))?.kind ||
    (position.refund_count ? 'refund' : 'short');
  const panels = kinds.map(([key, label]) => {
    const rows = groupsFor(position, key);
    const total = position[key + '_vnd'];
    const ratio = total && rows.length > 1 ? Math.round(rows[0].amount_vnd / total * 100) : 0;
    const summary = ratio >= 40 ? `<p class="op-insight">${icon('info')}<span>${esc(rows[0].cause === 'COD_NOT_REMITTED' ? 'Tiền COD chưa khớp sao kê' : causes[rows[0].cause] || rows[0].title)} chiếm <strong>${ratio}%</strong> ${key==='short' ? 'số tiền thiếu' : 'số tiền cần hoàn'}.</span></p>` : '';
    return `<div id="op-${key}" ${key===primary?'':'hidden'}>
      ${summary}
      ${rows.slice(0,3).map(item => groupDetails(item, directory, end, preview)).join('') || empty(`Chưa ghi nhận khoản ${label.toLowerCase()} đến ${date(end)}.`)}
      ${rows.length > 3 ? `<details class="op-more"><summary>Xem thêm ${rows.length-3} nguyên nhân ${icon('down')}</summary>${rows.slice(3).map(item => groupDetails(item,directory,end,preview)).join('')}</details>` : ''}
    </div>`;
  }).join('');
  return `<section class="ow-card op-follow" id="op-follow">
    <header class="ow-section"><div><h2>Khoản cần theo dõi</h2><small class="op-muted">Đến ${shortDate(end)}, gồm cả kỳ trước</small></div>
      <div role="group" class="op-switch" aria-label="Loại khoản tiền">${kinds.map(([key,label]) => `<button type="button" data-kind="${key}" aria-controls="op-${key}" aria-pressed="${primary===key}">${label}</button>`).join('')}</div>
    </header>${panels}
  </section>`;
}

export function bindPosition(root) {
  function select(selector, button) {
    for (const item of root.querySelectorAll(selector)) {
      item.setAttribute('aria-pressed', String(item === button));
      root.querySelector('#' + item.getAttribute('aria-controls')).hidden = item !== button;
    }
  }
  root.addEventListener('click', event => {
    const copy = event.target.closest('[data-copy-request]');
    if (copy) copyRequest(copy);
    const calendar = event.target.closest('.op-days');
    if (calendar) {
      const step = event.target.closest('[data-step]');
      const current = calendar.querySelector('[aria-pressed=true]');
      const day = step ? calendar.querySelector(`[data-day="${Number(current.dataset.day) + Number(step.dataset.step)}"]`)
        : event.target.closest('[data-day]');
      if (!day) return;
      select('[data-day]',day);
      for (const arrow of calendar.querySelectorAll('[data-step]')) {
        arrow.disabled = !calendar.querySelector(`[data-day="${Number(day.dataset.day) + Number(arrow.dataset.step)}"]`);
      }
      if (step?.disabled) day.focus({ preventScroll:true });
    }
    const kind = event.target.closest('[data-kind]');
    if (kind) select('[data-kind]',kind);
    const priority = event.target.closest('[data-priority]')?.dataset.priority;
    const jump = priority || event.target.closest('[data-jump]')?.dataset.jump;
    if (jump) {
      const target = jump === 'transit' ? root.querySelector('.op-days [aria-pressed=true]') : root.querySelector(`[data-kind="${jump}"]`);
      if (!target) return;
      if (jump !== 'transit') select('[data-kind]',target);
      if (priority) {
        const group = root.querySelector(`#op-${priority} .op-group`);
        if (group) group.open = true;
      }
      target.focus({preventScroll:true});
      target.closest('.ow-card').scrollIntoView({block:'start'});
    }
  });
}
