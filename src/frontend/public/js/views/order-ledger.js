import { esc, date, icon, money } from './owner-ui.js';

const pageSize = 12;
const states = {
  received:['Đã nhận','good'], short:['Thiếu tiền','warn'], excess:['Thu dư','danger'],
  in_transit:['Đang về','info'], realized_loss:['Đã ghi nhận mất','danger'],
  misallocated:['Gắn nhầm đơn','warn'], unapplied:['Chờ gắn tiền','warn'],
  no_capture:['Chưa thu','neutral'], unknown:['Chưa rõ','neutral'], batch_review:['Kiểm tra lô','warn'],
};
const filters = [['','Mọi trạng thái'],['case','Có hồ sơ đối soát'],['books','Lệch sổ'],
  ...Object.entries(states).map(([key,[label]]) => [key,label])];
const numeric = Number.isSafeInteger;
const value = n => numeric(n) ? money(n) : '—';
const refund = row => row.refund_due_vnd > 0 || ['CANCEL_NOT_REFUNDED','DUPLICATE_CAPTURE'].includes(row.primaryCode);

export function orderDelta(row) {
  // An order receipt is not a cash drawer discrepancy, a refund amount or a journal adjustment.
  const {received, contractual_net_vnd:expected, moneyState:state} = row;
  if (row.verification !== 'record_backed' || !numeric(received) || !numeric(expected) || row.net_assumption ||
      refund(row) || ['CASH_DRAWER_SHORT','ENG_CASH_DRAWER_EXCESS'].includes(row.primaryCode)) return null;
  const difference = received - expected;
  if (!numeric(difference)) return null;
  if (state === 'received' && difference === 0) return 0;
  if ((state === 'short' && difference < 0) || (state === 'excess' && difference > 0)) return difference;
  return null;
}

function status(row) {
  const [label,tone] = refund(row) ? ['Kiểm tra hoàn','danger'] :
    Object.hasOwn(states,row.moneyState) ? states[row.moneyState] : states.unknown;
  const note = row.booksState === 'mismatch' || row.books_gap_vnd != null ? 'Lệch sổ' :
    row.verification === 'needs_verification' ? 'Cần xác minh' : '';
  return `<span class="pill ${tone}">${label}</span>${note ? `<small>${note}</small>` : ''}`;
}

const delta = row => {
  const n = orderDelta(row);
  return `<span class="${n < 0 ? 'ol-minus' : n > 0 ? 'ol-plus' : ''}">${n > 0 ? '+' : ''}${value(n)}</span>`;
};

export function orderTable(result) {
  const {rows, total, page, pages, size} = result;
  if (!rows.length) return `<div class="ol-message" role="status">Không có đơn phù hợp.
    <button class="btn" type="button" data-ol-reset>Xóa bộ lọc</button></div>`;
  const from = (page - 1) * size + 1;
  return `<table aria-label="Đối chiếu tiền theo từng đơn">
    <thead><tr><th>Đơn hàng</th><th>Kênh · Ngày</th><th>Dự kiến</th><th>Thực nhận</th><th>Chênh lệch</th><th>Trạng thái</th></tr></thead>
    <tbody>${rows.map((r,i) => `<tr data-ol-row="${i}">
      <td><button type="button" data-ol-open aria-haspopup="dialog" aria-label="Xem chứng từ ${esc(r.id)}">${esc(r.id)} ${icon('chevron')}</button>
        <small title="${esc(r.summary)}">${esc(r.summary)}</small></td>
      <td>${esc(r.channel || r.method || 'Chưa rõ kênh')}<small>${esc(r.date)} · ${esc(r.time)}</small></td>
      <td data-label="Dự kiến">${value(r.contractual_net_vnd)}</td>
      <td data-label="Thực nhận">${value(r.received)}</td>
      <td data-label="Chênh lệch">${delta(r)}</td>
      <td>${status(r)}</td>
    </tr>`).join('')}</tbody></table>
    <div class="ol-pages"><span role="status">${from}–${from + rows.length - 1} trên ${total.toLocaleString('vi-VN')} đơn</span>
      <nav aria-label="Phân trang đơn hàng"><button type="button" class="btn" data-ol-prev aria-label="Trang trước" ${page === 1 ? 'disabled' : ''}>${icon('chevron')}</button>
      <span>${page} / ${pages}</span>
      <button type="button" class="btn" data-ol-next aria-label="Trang sau" ${page >= pages ? 'disabled' : ''}>${icon('chevron')}</button></nav></div>`;
}

export function orderFact(view, mid, row, releaseId) {
  const fact = view?.stores?.[mid]?.orderFacts?.[row.id];
  if (!releaseId || view?.releases?.[mid] !== releaseId || fact?.id !== row.id ||
      fact.received_vnd !== row.received || fact.expected_net_vnd !== row.contractual_net_vnd ||
      fact.money_state !== row.moneyState) return null;
  return fact;
}

function detail(row, fact, mid, accountant) {
  const field = (key,v) => `<div><dt>${key}</dt><dd>${v}</dd></div>`;
  const evidence = [
    ...(fact.payments || []).map(p => ['Thanh toán',p.txn_ref || p.id,p.amount_vnd]),
    ...(fact.refunds || []).map(p => ['Giao dịch hoàn',p.id,p.amount_vnd]),
    ...(fact.bank || []).map(b => ['Sao kê',b.ref || b.id,b.amount_vnd]),
    ...(fact.settlements || []).map(s => ['Bảng kê cả lô',s.id,s.net_vnd]),
  ];
  const key = row.caseId || fact.case_key;
  const href = '/?' + new URLSearchParams({shop:mid,case:key}) + '#workspace';
  const full = accountant && window.Finora.views?.orderStatus?.full;
  return `<p>${esc(row.summary)}</p><small>${esc(fact.channel)} · ${esc(fact.method)} · ${esc(row.date)} ${esc(row.time)}</small>
    <dl>${field('Giá trị đơn',value(row.payable))}${field('Dự kiến sau phí',value(row.contractual_net_vnd))}
      ${field('Thực nhận',value(row.received))}${field('Chênh lệch',delta(row))}
      ${row.refund_due_vnd > 0 ? field('Phải hoàn khách',value(row.refund_due_vnd)) : ''}
      ${row.books_gap_vnd != null ? field('Chênh lệch sổ',value(row.books_gap_vnd)) : ''}
      ${row.expected_payout_date ? field('Dự kiến tiền về',date(row.expected_payout_date)) : ''}</dl>
    ${refund(row) ? '<p>Kiểm tra khoản hoàn theo giao dịch gốc của khách, tách riêng với tiền nhận sau phí.</p>' :
      row.moneyState === 'in_transit' ? '<p>Tiền đang về. Đối chiếu lại khi đến ngày dự kiến nhận.</p>' :
      orderDelta(row) == null ? '<p>Chưa thể kết luận chênh lệch tiền của riêng đơn này. Kiểm tra chứng từ và tình trạng thu, hoàn.</p>' : ''}
    ${fact.net_assumption ? `<small>${esc(fact.net_assumption)}</small>` : ''}
    ${accountant && key ? `<a class="btn primary" href="${esc(href)}">Mở hồ sơ đối soát ${icon('arrow')}</a>` : ''}
    ${full ? full(fact) : `<h3>Chứng từ liên quan</h3>
      ${evidence.length ? `<dl>${evidence.map(([label,id,n]) => field(label + `<small>${esc(id)}</small>`, value(n))).join('')}</dl>` :
      '<p>Chưa có chứng từ liên kết.</p>'}`}`;
}

export function mountOrderLedger(root, {mid,request}) {
  const {identity} = window.Finora, actor = identity.id;
  const endpoint = '/api/merchants/' + encodeURIComponent(mid);
  root.innerHTML = `<section class="ol-ledger">
    <header><h2>Đối chiếu từng đơn <span data-ol-count></span></h2><button type="button" class="btn" data-ol-refresh>Tải lại</button></header>
    <form role="search"><label>${icon('search')}<input type="search" name="q" aria-label="Tìm đơn hàng" placeholder="Tìm mã đơn, sản phẩm, giao dịch…" maxlength="160"></label>
      <select name="state" aria-label="Trạng thái đơn">${filters.map(([key,label]) => `<option value="${key}">${label}</option>`).join('')}</select>
      <select name="sort" aria-label="Sắp xếp đơn"><option value="">Theo ngày đặt</option>
        <option value="expected">Dự kiến cao nhất</option><option value="received">Thực nhận cao nhất</option>
        <option value="books">Lệch sổ lớn nhất</option></select></form>
    <p>Chênh lệch bằng thực nhận trừ dự kiến sau phí. Dấu “—” chỉ khoản chưa đủ căn cứ để so sánh.</p>
    <div data-ol-results tabindex="-1"></div></section>`;
  const panel = root.querySelector('.ol-ledger'), form = panel.querySelector('form');
  const results = panel.querySelector('[data-ol-results]');
  const count = panel.querySelector('[data-ol-count]');
  let ticket = 0, timer, current;
  const active = () => panel.isConnected && !panel.closest('[inert]') && actor === window.Finora.identity.id;
  const errorText = error => error.status === 403 ? 'Bạn không còn quyền xem dữ liệu cửa hàng này.' :
    error.status === 409 ? 'Dữ liệu đã thay đổi. Tải lại bảng để kiểm tra.' : 'Chưa tải được dữ liệu. Vui lòng thử lại.';
  async function load(page = 1, focus = false) {
    clearTimeout(timer);
    const id = ++ticket;
    const params = new URLSearchParams({page,size:pageSize,view:'ledger'});
    for (const name of ['q','state','sort']) {
      const value = form.elements.namedItem(name).value.trim();
      if (value) params.set(name,value);
    }
    current = null;
    count.textContent = '';
    results.innerHTML = '<div class="ol-message" role="status">Đang tải đơn hàng…</div>';
    try {
      const result = await request(endpoint + '/orders?' + params);
      if (ticket !== id || !active()) return;
      if (result.merchant_id !== mid) throw {status:403};
      if (!result.release_id) throw {status:409};
      current = result;
      count.textContent = result.total.toLocaleString('vi-VN');
      results.innerHTML = orderTable(result);
      if (focus) {
        results.focus({preventScroll:true});
        panel.scrollIntoView({block:'start'});
      }
    } catch (error) {
      if (ticket === id && active()) results.innerHTML = `<div class="ol-message" role="alert">${errorText(error)}</div>`;
    }
  }
  async function openOrder(row) {
    const id = ticket;
    const dialog = document.createElement('dialog');
    dialog.className = 'ol-detail';
    dialog.setAttribute('aria-label','Chứng từ ' + row.id);
    dialog.innerHTML = `<header><h2>${esc(row.id)}</h2><button type="button" class="btn">Đóng</button></header>
      <section><p role="status">Đang tải chứng từ…</p></section>`;
    panel.append(dialog);
    const section = dialog.querySelector('section');
    dialog.onclose = () => dialog.remove();
    dialog.querySelector('button').onclick = () => dialog.close();
    dialog.showModal();
    try {
      const view = await request(endpoint + '/view');
      if (!active() || !dialog.open || id !== ticket) return;
      const fact = orderFact(view,mid,row,current.release_id);
      if (!fact) throw {status:409};
      section.innerHTML = detail(row,fact,mid,identity.roleKey !== 'owner');
    } catch (error) {
      if (active() && dialog.open) section.innerHTML = `<p role="alert">${errorText(error)}</p>`;
    }
  }
  form.onsubmit = event => { event.preventDefault(); load(); };
  form.elements.namedItem('q').oninput = () => {
    clearTimeout(timer);
    ticket++;
    current = null;
    timer = setTimeout(() => { if (active()) load(); },280);
  };
  form.elements.namedItem('state').onchange = () => load();
  form.elements.namedItem('sort').onchange = () => load();
  panel.onclick = event => {
    if (!active()) return;
    const button = event.target.closest('button'), tr = event.target.closest('[data-ol-row]');
    if (button?.matches('[data-ol-refresh]')) return load();
    if (button?.matches('[data-ol-reset]')) { form.reset(); return load(); }
    if (!current) return;
    if (button?.matches('[data-ol-prev]')) return load(current.page-1,true);
    if (button?.matches('[data-ol-next]')) return load(current.page+1,true);
    if (tr) openOrder(current.rows[Number(tr.dataset.olRow)]);
  };
  return load();
}
