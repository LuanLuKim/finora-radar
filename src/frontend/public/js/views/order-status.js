(function (Finora) {
  'use strict';
  const { esc } = Finora.lib.format;
  const { ic, pill, iconBox } = Finora.components.ui;
  const money = n => Number.isSafeInteger(n) ? new Intl.NumberFormat('vi-VN').format(n) + 'đ' : 'Chưa rõ';
  const when = value => value ? esc([value.slice(0, 10).split('-').reverse().join('/'), value.slice(11, 19)].join(' ').trim()) : 'Chưa rõ';
  const fact = id => Finora.state.store?.shop?.()?.orderFacts?.[id];
  const cash = o => o.method_code === 'CASH';
  const received = o => cash(o) ? 'Đã thu tại quầy' : o.received_vnd < 0 ? 'Ròng sau ghi nợ' : 'Đã nhận';
  const lineNames = { sale: 'Tiền bán hàng', platform_subsidy: 'Trợ giá sàn', payment_fee: 'Phí thanh toán',
    commission: 'Hoa hồng', withholding: 'Khấu trừ', shipping_fee: 'Phí vận chuyển', penalty: 'Phạt',
    refund: 'Hoàn khách', chargeback: 'Truy đòi', adjustment: 'Điều chỉnh', shipping: 'Phí giao hàng' };
  const states = { received: 'Đã nhận', excess: 'Thu thừa', short: 'Đang thiếu', realized_loss: 'Đã mất',
    in_transit: 'Đang về', misallocated: 'Gắn nhầm đơn', unapplied: 'Chờ gắn tiền', no_capture: 'Chưa ghi nhận thu' };
  const statuses = { success: 'Thành công', partial: 'Thanh toán một phần', held: 'Tạm giữ', failed: 'Thất bại',
    pending: 'Đang chờ', collected_by_carrier: 'Đã thu hộ', completed: 'Hoàn tất', rejected: 'Từ chối',
    requested: 'Đã yêu cầu', reversed: 'Đã đảo', cancelled: 'Đã hủy', processing: 'Đang xử lý' };
  const issue = o => (o.book_issues || []).map(i => `${esc(i.title)} · ${money(i.gap_vnd)}`).join(' · ');
  function badges(o) {
    const state = o.money_state;
    const books = o.book_issues?.length || o.books_state === 'mismatch' ? 'Lệch sổ' :
      { consistent: 'Sổ khớp', pending_expected: 'Chờ ghi sổ' }[o.books_state] || 'Chưa rõ sổ';
    return `<span class="os-badges">${pill(o.primary_code === 'PAYOUT_NETTING' ? 'Xác minh khoản phạt' :
      o.rail_basis === 'domestic_fallback' ? 'Xác minh loại thẻ' :
      state === 'received' ? received(o) : states[state] || 'Chưa xác định',
      state === 'received' ? 'good' : state === 'in_transit' ? 'info' : 'warn')}${pill(books, books === 'Lệch sổ' ? 'warn' : 'neutral')}${
      o.refund_due_vnd ? pill('Phải hoàn khách', 'danger') : ''}</span>`;
  }
  function stake(o) {
    if (o.primary_code === 'PAYOUT_NETTING') return ['Khoản cần xác minh', o.amount_at_stake_vnd];
    if (o.rail_basis === 'domestic_fallback' && o.amount_at_stake_vnd != null) return ['Chênh lệch giả định', o.amount_at_stake_vnd];
    if (o.primary_code === 'CASH_DRAWER_SHORT') return ['Thiếu quỹ cả ngày', o.amount_at_stake_vnd];
    if (o.primary_code === 'CHARGEBACK') return ['Đã bị ghi nợ', o.amount_at_stake_vnd];
    if (o.refund_due_vnd) return ['Phải hoàn khách', o.refund_due_vnd];
    if (o.primary_code === 'PARTIAL_PAYMENT') return ['Còn nợ', o.amount_at_stake_vnd];
    if (o.money_state === 'in_transit') return ['Đang về', o.transit_vnd];
    if (o.money_state === 'short') return ['Còn thiếu', o.amount_at_stake_vnd];
    if (o.books_gap_vnd != null) return ['Lệch sổ', o.books_gap_vnd];
    if (o.amount_at_stake_vnd != null) return ['Cần xử lý', o.amount_at_stake_vnd];
    return null;
  }
  const cancelled = o => !!o.cancelled_at || o.primary_code === 'CANCEL_NOT_REFUNDED';
  const orderLabel = o => cancelled(o) ? 'Giá trị trước hủy' : 'Khách phải trả';
  const netLabel = o => o.rail_basis === 'domestic_fallback' ? 'Giả định thẻ nội địa' :
    cancelled(o) ? 'Sau phí trước hoàn' : 'Phải nhận sau phí';
  function amounts(o, compact = false) {
    const alert = stake(o);
    const gross = o.refund_due_vnd || o.primary_code === 'PARTIAL_PAYMENT';
    const rows = compact ? [[orderLabel(o), o.payable], [netLabel(o), o.expected_net_vnd], [received(o), o.received_vnd]]
      : gross ? [[orderLabel(o), o.payable], ['Khách đã trả', o.collected_vnd]]
        : [[netLabel(o), o.expected_net_vnd], [received(o), o.received_vnd]];
    if (alert) rows.push(alert);
    return `<span class="os-amounts ${compact ? 'compact-amounts' : ''}">${rows.map(([name, value], index) =>
      `<span class="${alert && index === rows.length - 1 ? o.refund_due_vnd ? 'os-danger' : 'os-warning' : ''}"><small>${name}</small><b class="num">${money(value)}</b></span>`).join('')}</span>`;
  }
  function dates(o) {
    if (cash(o)) return '';
    const values = [['Dự kiến tiền về', o.due_date], ['Hết ân hạn', o.due_date && o.due_with_grace],
      ['Mốc điều tra nội bộ', !o.due_date && o.investigation_payout_date], ['Kiểm lại', o.recheck_on]];
    return values.filter(([,d]) => d).map(([label,d]) => `${label} ${when(d)}`).join(' · ');
  }
  function signal(o) {
    const notes = [issue(o)];
    if (o.net_assumption) notes.push(esc(o.net_assumption));
    if (o.method_code === 'COD' && o.collected_vnd != null && o.carrier_fee_vnd != null)
      notes.push(`${esc(o.carrier || 'Hãng vận chuyển')} thu ${money(o.collected_vnd)} − phí ${money(o.carrier_fee_vnd)} = ${money(o.collected_vnd - o.carrier_fee_vnd)}`);
    if (cash(o)) notes.push(o.primary_code === 'CASH_DRAWER_SHORT'
      ? 'Máy ghi thu ' + money(o.collected_vnd) + '. Thiếu quỹ tính cho cả ngày, chưa thể quy phần thiếu cho đơn này.'
      : 'Tiền mặt tại quầy. Cần biên bản theo ca nếu muốn xác định người bàn giao.');
    if (o.refund_due_vnd) notes.push(`${netLabel(o)} ${money(o.expected_net_vnd)} · Đã nhận ${money(o.received_vnd)}. Hoàn theo số tiền khách đã trả.`);
    if (o.primary_code === 'PAYOUT_NETTING') notes.push(`Giao lúc ${when(o.delivered_at)} · Hẹn giao ${when(o.promise_deliver_by)}`);
    if (o.verification === 'needs_verification') notes.push('Còn thông tin cần xác minh trước khi kết luận.');
    return notes.filter(Boolean).map(s => `<p class="os-signal">${s}</p>`).join('');
  }
  function search(o) {
    if (!o) return '';
    const batches = o.settlements || [];
    return [o.id, o.tracking_no, o.partner_ref, o.channel_ref, o.channel, o.partner_name, o.case_keys,
      ...o.payments.flatMap(p => [p.id, p.txn_ref]), ...o.refunds.flatMap(r => [r.id, r.provider_refund_id]),
      ...batches.flatMap(s => [s.id, s.bank_ref, ...s.lines.map(l => l.id)]),
      ...[o,...batches].flatMap(s => (s.bank || []).flatMap(b => [b.id, b.ref]))].join(' ');
  }
  function lookup(o, summary) {
    return `<button type="button" class="os-lookup" data-action="order-info:${esc(o.id)}">
      <span class="os-top"><b>${esc(o.id)} · ${esc(o.channel)}</b>${ic('chev')}</span>${badges(o)}
      <small>${when(o.ordered_at)} · ${esc(o.method)} · ${esc(o.payment_status)}</small>
      <small>${esc(summary)}</small>${amounts(o, true)}${issue(o) ? `<small class="os-issue">${issue(o)}</small>` : ''}
      ${dates(o) && o.money_state !== 'received' ? `<small>${dates(o)}</small>` : ''}</button>`;
  }
  function peek(o) {
    const trail = Finora.views.accountantCase.trail(o.journey);
    return `<div class="peek-head">${iconBox(o.case_key ? 'orders' : 'check', o.case_key ? 'warn' : 'good')}
      <div><strong>${esc(o.case_title || o.id)}</strong><small>${esc([o.case_title && o.id, o.channel, o.method].filter(Boolean).join(' · '))}</small></div></div>
      ${badges(o)}${amounts(o)}${signal(o)}
      ${o.method_code === 'COD' ? `<small>Ghi nhận giao dịch ${when(o.payments[0]?.at)}</small>` : ''}
      ${o.money_state === 'in_transit' ? `<small>${dates(o)}</small>` : ''}
      <section class="peek-sec"><h4>Hành trình đơn</h4>${trail}</section>
      <button type="button" class="btn dark" tabindex="-1" data-action="${o.case_key ? 'case:' + esc(o.case_key) : 'order-info:' + esc(o.id)}">${o.case_key ? 'Mở hồ sơ đối soát' : 'Xem chứng từ đơn'}${ic('arrow')}</button>`;
  }
  const row = (title, value) => `<div class="os-value-row"><span>${title}</span><b>${value}</b></div>`;
  const group = (title, body) => `<section class="os-group"><h4>${title}</h4>${body}</section>`;
  function sale(o) {
    return group('Bán hàng và giao nhận', row('Đặt hàng', when(o.ordered_at)) +
      row(esc(o.channel), esc(o.channel_ref || o.id)) + row('Giao hàng', esc(o.fulfillment || 'Chưa rõ')) +
      (o.tracking_no ? row('Vận đơn', esc(o.tracking_no)) : '') +
      (o.delivered_at ? row('Đã giao', when(o.delivered_at)) : '') +
      (o.promise_deliver_by ? row('Hẹn giao', when(o.promise_deliver_by)) : '') +
      (o.cancelled_at ? row('Hủy đơn', when(o.cancelled_at)) : '') +
      `<details><summary>Chi tiết hàng hóa · ${o.items.length} dòng</summary>${o.items.map(i => row(`${esc(i.name)} × ${esc(i.qty)}`, money(i.amount_vnd))).join('')}
      ${row('Giá trị hàng', money(o.gmv_vnd))}${row('Giảm giá của cửa hàng', money(o.discount_merchant_vnd))}
      ${row('Giảm giá của sàn', money(o.discount_platform_vnd))}${row('Phí giao khách trả', money(o.shipping_customer_vnd))}
      ${row(orderLabel(o), money(o.payable))}</details>`);
  }
  function settlementBasis(o, p) {
    const {sale, platform_subsidy: subsidy = 0} = o.components || {};
    if (o.method_code !== 'ESCROW') {
      const terms = p.contract_id && Number.isSafeInteger(p.contractual_fee_vnd)
        ? `${p.fee_assumed ? 'Phí giả định' : 'Phí theo'} ${esc(p.contract_id)} · ${money(p.contractual_fee_vnd)}`
        : p.settlement_lines ? 'Chưa xác định biểu phí của lần thu này' : '';
      const lines = (p.settlement_lines || []).map(esc).join(', ');
      return `<small>${esc(p.id)} · Phí ${money(p.fee_vnd)} · Sau phí ${money(p.net_vnd)}</small>
        ${terms ? `<small>${terms}${lines ? ' · ' + lines : ''}</small>` : ''}`;
    }
    const basis = [sale, subsidy, p.fee_vnd, p.net_vnd].every(Number.isSafeInteger) &&
      o.payments.length === 1 && sale + subsidy - p.fee_vnd === p.net_vnd;
    if (!basis) return `<small>${esc(p.id)} · Xem các khoản cộng trừ của sàn ở mục Đối chiếu.</small>`;
    const label = o.primary_code === 'PAYOUT_NETTING' ? 'Dự kiến trước phạt' : 'Dự kiến sau phí';
    return `<small>${esc(p.id)} · Khách thanh toán cho sàn</small>
      <div class="os-basis">${row('Tiền bán hàng',money(sale))}
        ${subsidy ? row('Trợ giá sàn',money(subsidy)) : ''}
        ${row('Phí và khấu trừ',money(-p.fee_vnd))}${row(label,money(p.net_vnd))}</div>`;
  }
  function payments(o, roles = []) {
    const lines = (o.settlements || []).flatMap(b => b.lines || []);
    const rows = o.payments.map(p => {
      const role = roles.find(r => r.payment_id === p.id && r.provider_txn_id === p.txn_ref);
      const label = !role ? '' : role.excess_vnd > 0 ?
        (cancelled(o) ? 'Thu trước hủy' : 'Lần thu thừa') : 'Thanh toán đơn';
      const linked = (o.method_code === 'ESCROW' || !p.settlement_lines?.length) && p.txn_ref &&
        o.payments.filter(other => other.txn_ref === p.txn_ref).length === 1
        ? lines.filter(line => line.txn_ref === p.txn_ref).map(line => esc(line.id)) : [];
      return `<div class="os-payment">${label ? `<b class="os-role">${label}</b>` : ''}${row(esc(p.txn_ref || p.id), money(p.amount_vnd))}
      <small>${esc(p.provider || o.method)} · ${esc(statuses[p.status] || p.status)} · ${when(p.at)}</small>
      ${settlementBasis(o, p)}${linked.length ? `<small>Dòng lô · ${linked.join(' · ')}</small>` : ''}</div>`;
    }).join('');
    const refunds = o.refunds.map(r => `<div class="os-payment">${row(esc(r.provider_refund_id || r.id), money(r.amount_vnd))}
      <small>${esc(r.id)} · ${esc(r.payment_id)} · ${esc(statuses[r.status] || r.status)} · ${when(r.at)}</small></div>`).join('');
    return group('Giao dịch thanh toán', `<small>${esc(o.payment_status)} · ${esc(o.method)}</small>${rows || '<p>Chưa có chứng từ giao dịch.</p>'}`) +
      (refunds || o.refund_due_vnd ? group('Hoàn khách', refunds || `<p>Chưa có dòng hoàn trong dữ liệu chốt. Cần tra cứu yêu cầu đang xử lý trên ${o.method_code === 'ESCROW' ? 'sàn' : 'cổng thanh toán'}.</p>`) : '');
  }
  function compare(o) {
    const batches = o.settlements;
    const actual = {};
    for (const line of batches.flatMap(b => b.lines)) {
      if (line.amount_vnd == null || actual[line.type] === null) actual[line.type] = null;
      else actual[line.type] = (actual[line.type] || 0) + line.amount_vnd;
    }
    const expected = o.components || {};
    const keys = [...new Set([...Object.keys(expected), ...Object.keys(actual)])].filter(k => expected[k] || k in actual);
    const line = (name, a, b, total = '') => `<div class="${total}"><span>${name}</span><b>${a}</b><b>${b}</b></div>`;
    const total = batches.length && Object.values(actual).every(Number.isSafeInteger)
      ? Object.values(actual).reduce((a,b) => a+b,0) : null;
    return group('Đối chiếu theo đơn', (o.contract_id ? `<small>Hợp đồng ${esc(o.contract_id)}</small>` : '') +
      (o.net_assumption ? `<p class="os-issue">${esc(o.net_assumption)}</p>` : '') +
      (keys.length ? `<div class="os-matrix">${line('Khoản mục',o.rail_basis === 'domestic_fallback' ? 'Giả định' : 'Hợp đồng','Bảng kê')}${keys.map(k =>
        line(esc(lineNames[k] || k), k in expected ? money(expected[k]) : '—', k in actual ? money(actual[k]) : '—')).join('')}
        ${line('Sau phí', money(o.expected_net_vnd), money(total), 'os-sum')}</div>
        <small>“—” là khoản không có dòng đối chiếu.</small>` : '<p>Chưa đủ dữ liệu đối chiếu hợp đồng và bảng kê.</p>') +
      row(received(o), money(o.received_vnd)) +
      (o.received_vnd != null && o.expected_net_vnd != null && o.received_vnd !== o.expected_net_vnd
        ? row('Thực nhận trừ phải nhận', money(o.received_vnd - o.expected_net_vnd)) : '') +
      (o.refund_due_vnd ? '<small>Chênh lệch sau phí khác số tiền phải hoàn khách. Kiểm tra phí được hoàn riêng với đối tác.</small>' : '') +
      (dates(o) ? `<p>${dates(o)}</p>` : ''));
  }
  function batches(o) {
    const bank = b => `<div class="os-payment">${row(esc(b.id),money(b.amount_vnd))}<small>Ngày ghi sổ ${when(b.date)} · ${esc(b.ref || 'Chưa có mã tham chiếu')}</small></div>`;
    if (cash(o)) return '';
    return group('Lô quyết toán và sao kê', (o.settlements.map(s =>
      `<div class="os-batch">${row('Toàn lô ' + esc(s.id), money(s.net_vnd))}
       <small>${esc(s.provider || o.method)} · ${when(s.date)} · ${esc(s.bank_ref || 'Chưa có tham chiếu')}</small>
       ${(s.bank || []).map(bank).join('') || '<p>Chưa ghép được sao kê cho lô.</p>'}
       <details><summary>Phân bổ cho ${esc(o.id)} · ${s.lines.length} dòng</summary>${s.lines.map(l =>
         row(`${esc(lineNames[l.type] || l.type)}<small>${esc(l.id)} · ${esc(l.txn_ref || '')}</small>`,money(l.amount_vnd))).join('')}</details></div>`
    ).join('') + (o.bank || []).map(bank).join('')) || '<p>Chưa có lô hoặc dòng sao kê phân bổ cho đơn này.</p>');
  }
  function ledger(o) {
    const l = o.ledger;
    if (!l) return group('Sổ kế toán', '<p>Chưa có dòng sổ cho đơn.</p>');
    const fields = {invoice_ar_vnd: 'Phải thu', fee_booked_vnd:'Phí đã ghi', commission_booked_vnd:'Hoa hồng đã ghi',
      withholding_booked_vnd:'Khấu trừ đã ghi', shipping_expense_booked_vnd:'Chi phí giao hàng', liability_3387_vnd:'Treo trên 3387',
      bank_booked_vnd:'Ghi ngân hàng', cash_booked_vnd:'Ghi quỹ', open_ar_vnd:'Công nợ còn mở'};
    return group('Sổ kế toán', `<small>${esc(l.id)} · Cập nhật ${when(l.updated_at)}</small>` +
      (issue(o) ? `<p class="os-issue">${issue(o)}</p>` : '') +
      Object.entries(fields).map(([k,label]) => row(label, money(l[k]))).join(''));
  }
  const finance = o => compare(o) + batches(o) + ledger(o);
  const journey = o => group('Hành trình đơn', Finora.views.accountantCase.trail(o.journey));
  const full = o => `<div class="os-details">${badges(o)}${amounts(o)}${signal(o)}${payments(o)}${finance(o)}${journey(o)}${sale(o)}</div>`;
  Finora.views.orderStatus = { fact, search, badges, amounts, signal, dates, lookup, peek, sale, payments, finance, batches, journey, ledger, full, money, when, states };
})(window.Finora);
