/* Khung đơn của kế toán: tóm tắt, hành trình, đơn hàng, cách xử lý. */
(function (Finora) {
  'use strict';
  const { esc, stamp } = Finora.lib.format,
    { ic } = Finora.components.ui;
  const text = (value) => esc(value ?? '—');
  const money = (value) =>
    Number.isSafeInteger(value) ? new Intl.NumberFormat('vi-VN').format(value) + 'đ' : 'Chưa rõ';
  // A moment saved in UTC belongs to the Vietnamese day: signed at 04:00 here is still yesterday there.
  const local = (value) => (/T.*(Z|[+-]\d\d:\d\d)$/.test(value) ? new Date(Date.parse(value) + 7 * 3600000).toISOString() : value);
  const date = (value) => (value ? text(local(value).slice(0, 10).split('-').reverse().join('/')) : 'Chưa có hạn');
  const shortDate = (value) => (value ? text(value.slice(5, 10).split('-').reverse().join('/')) : '');
  const names = {
    claim_cod: 'Tra soát thu hộ',
    short: 'Quá hạn / thiếu',
    loss: 'Đã xác nhận mất',
    realized_loss: 'Đã xác nhận mất',
    excess: 'Tiền thừa của khách',
    in_transit: 'Đang trong hạn',
    books_only: 'Lệch sổ',
    unknown: 'Chưa xác định',
    verified: 'Đã xác minh',
    suspected: 'Nghi vấn',
    confirmed: 'Xác nhận',
    corrected: 'Hiệu chỉnh',
    rejected: 'Đã trả lại',
    proposed: 'Có bản nháp',
    open: 'Mới mở',
    awaiting_confirmation: 'Chờ xác nhận nguyên nhân',
    awaiting_approval: 'Chờ duyệt',
    approved: 'Đủ duyệt',
    sent_simulated: 'Đã gửi (mô phỏng)',
    handed_off: 'Đã bàn giao (mô phỏng)',
    awaiting_response: 'Chờ phản hồi',
    watching: 'Đang theo dõi',
    resolved: 'Đã đóng',
    reopened: 'Mở lại',
    no_action: 'Không cần xử lý',
    self_arrived: 'Tiền tự về',
    after_intervention: 'Tiền về sau xử lý',
    attributed_recovery: 'Thu hồi có bằng chứng quy kết',
    partner_acknowledged: 'Đối tác đã tiếp nhận',
    partner_requested_evidence: 'Đối tác yêu cầu chứng từ',
    partner_reported_paid: 'Đối tác báo đã trả',
    no_response: 'Chưa có phản hồi',
    submitted: 'Đã nộp hồ sơ',
    partner_declined: 'Đối tác từ chối',
    code: 'cùng loại lỗi',
    partner: 'cùng đối tác',
    channel: 'cùng kênh',
    step: 'cùng bước lệch',
    amount_band: 'cùng tầm tiền',
    payout_day: 'cùng ngày trả tiền',
  };
  // Hồ sơ sổ sách mang khóa máy (BOOKS-…); người đọc chỉ cần biết đó là việc của sổ.
  const HOLDERS = { accountant: 'kế toán cửa hàng', payment_provider: 'cổng thanh toán', carrier: 'hãng vận chuyển', bank: 'ngân hàng', platform: 'sàn', payer: 'người chuyển tiền' };
  const caseName = (key) => (String(key).startsWith('BOOKS-') ? 'Sổ kế toán' : text(key));
  const label = (key) => text(names[key] || key),
    amountLabel = (row) =>
      row.customer_money
        ? 'Phải hoàn khách'
        : row.money_state === 'in_transit'
          ? 'Đang trong hạn'
          : row.involves_books && row.amount_at_stake_vnd == null
            ? 'Lệch sổ'
            : row.money_state === 'short'
              ? 'Đang thiếu'
              : names[row.money_state] || 'Cần kiểm tra';
  const chip = (value, color = 'gray') => `<span class="ac-chip ac-${color}">${value}</span>`;
  const btn = (cmd, title, kind = '', extra = '') =>
    `<button type="button" class="ac-btn ${kind}" data-cmd="${cmd}" ${extra}>${title}</button>`;
  const list = (rows, empty = '') =>
    rows?.length
      ? `<ul class="ac-list">${rows.map((value) => `<li>${text(value)}</li>`).join('')}</ul>`
      : empty && `<p class="ac-muted">${empty}</p>`;
  // Mã bản ghi hiển thị bằng tên chứng từ; mã gốc vẫn nằm trong data-ref.
  const sources = {
    sales_orders: 'Đơn bán hàng',
    bank_statement: 'Sao kê ngân hàng',
    payments: 'Giao dịch',
    settlements: 'Lô quyết toán',
    settlement_lines: 'Dòng bảng kê',
    cod_shipments: 'Vận đơn',
    ar_subledger: 'Bút toán',
    gl_journal: 'Bút toán sổ cái',
    refunds: 'Hoàn tiền',
    contracts: 'Hợp đồng',
    cash_drawer_daily: 'Sổ két',
  };
  const refName = (ref) => {
    const value = String(ref);
    if (value.startsWith('reference/')) return 'Quy định xử lý';
    if (value.startsWith('docs/')) return 'Quy trình nội bộ';
    const [kind, ...rest] = value.split(':');
    if (kind === 'finding') return `Đơn ${rest[2]}`;
    if (kind === 'merchant_provider_contracts') return `Hợp đồng ${rest[0]}`;
    if (kind === 'sla_policies') return `Hạn trả của ${rest[0].split('|')[0]}`;
    return sources[kind] ? `${sources[kind]} ${rest.join(':').split('|').pop()}` : value;
  };
  const refLink = (ref) => btn('ref', ic('orders') + text(refName(ref)), 'ac-ref', `data-ref="${text(ref)}"`);
  // Nhiều mã gốc có thể cùng một tên hiển thị; chỉ cần một nút.
  const refs = (values) => [...new Map((values || []).map((ref) => [refName(ref), ref])).values()].map(refLink).join(' ');
  const person = (id) => text(Finora.demoPrincipals?.find((row) => row.account_id === id)?.name || id);

  const DONE = ['handed_off', 'sent_simulated', 'awaiting_response', 'resolved'];
  const closed = data => ['resolved', 'no_action'].includes(data.status);
  const stale = data => {
    const p = data.proposal, c = data.case;
    return p && ((p.release_id && p.release_id !== c.release_id) || (p.case_key && p.case_key !== c.case_key) ||
      (p.merchant_id && p.merchant_id !== c.merchant_id) ||
      (p.action_kind === 'refund' && c.refund_balance &&
        (c.refund_balance.pending_vnd || p.recoverable_vnd !== c.refund_balance.max_new_request_vnd)));
  };
  const verifyOnly = data => data.proposal?.action_kind === 'request_data' ||
    (!data.proposal && (data.case.primary_code === 'PAYOUT_NETTING' ||
      data.case.penalty_vnd || data.orders?.some(o => o.rail_basis === 'domestic_fallback')));
  function decisionAmount(data) {
    const {case:c,proposal:p} = data;
    if (verifyOnly(data)) return `Xác minh ${money(c.amount_at_stake_vnd)} · Yêu cầu trả ${money(p?.recoverable_vnd ?? 0)}`;
    const amount = p?.recoverable_vnd ?? c.amount_at_stake_vnd;
    const title = c.customer_money ? c.primary_code === 'DUPLICATE_CAPTURE' ? 'Hoàn theo lần thu thừa' : 'Hoàn khách' :
      p?.action_kind === 'claim' ? 'Tra soát' : 'Giá trị';
    return amount == null ? '' : `${title} ${money(amount)}`;
  }
  const isFollow = (data) =>
    Boolean(data.case.refund_balance?.pending_vnd) || data.case.refund_balance?.status === 'settled' ||
    data.case.money_state === 'in_transit' ||
    ['watching', 'resolved', 'no_action'].includes(data.status) ||
    ['wait_and_recheck', 'no_action'].includes(data.proposal?.action_kind);
  // Bản nháp có tiền, sửa sổ hoặc hoàn khách chỉ mở để ký sau khi kế toán xác nhận nguyên nhân.
  const unconfirmed = data => data.status === 'awaiting_confirmation';
  const confirmedBy = data => data.confirmation?.required && data.confirmation.state === 'confirmed'
    ? `${text(data.confirmation.actor_name)} đã xác nhận nguyên nhân · ${stamp(new Date(data.confirmation.at))}` : '';
  function findingStep(data) {
    if (!unconfirmed(data)) return '';
    const last = data.confirmation?.state === 'stale' ? data.confirmation : null;
    return `<section class="ac-transfer ac-finding" aria-label="Xác nhận nguyên nhân"><b>Xác nhận nguyên nhân trước khi ký</b>
      <p>${last ? `Chứng từ đã thay đổi sau lần xác nhận của ${text(last.actor_name)} (${stamp(new Date(last.at))}). Kiểm tra và xác nhận lại.`
        : 'Đề nghị đang là bản nháp. Kiểm tra chứng từ rồi xác nhận để mở bước ký.'}</p>
      <div class="ac-actions">${btn('disposition', 'Xác nhận', 'ac-primary', 'data-id="confirmed"')}${
        btn('disposition', 'Sửa', '', 'data-id="corrected"')}${btn('disposition', 'Bác bỏ', '', 'data-id="rejected"')}</div>
      <small>Sửa hoặc bác bỏ cần ghi lý do và đóng bản nháp. Số tiền trên hồ sơ không đổi.</small></section>`;
  }
  const signed = (data) => (data.approvals || []).filter((row) => row.decision === 'approve');
  const required = (data) => data.approvers_required ?? data.proposal?.approval_requirement?.approvers_required ?? 1;
  function signatureStatus(data) {
    const need = required(data);
    if (data.proposal?.policy_stale || data.proposal?.decision_review?.blocking) return 'Tạm dừng ký';
    if (data.status === 'approved') return 'Đủ chữ ký · Chờ bàn giao';
    if (unconfirmed(data)) return 'Bản nháp · Chưa xác nhận nguyên nhân';
    if (waitsForOwner(data)) return '1/2 chữ ký · Chờ chủ cửa hàng';
    return need > 1 ? 'Cần kế toán và chủ cửa hàng ký' : 'Cần kế toán ký';
  }
  const waitsForOwner = (data) => !data.proposal?.policy_stale && !data.proposal?.decision_review?.blocking &&
    data.status === 'awaiting_approval' && required(data) > 1 && signed(data).length > 0;
  const caseStatus = (data) => {
    if (data.case.cod_cleared) return 'Đã khớp sao kê';
    if (closed(data)) return label(data.status);
    if (data.case.refund_balance?.pending_vnd) return 'Chờ biên nhận hoàn';
    if (data.proposal?.policy_stale && !DONE.includes(data.status)) return 'Điều khoản đã thay đổi';
    if (data.proposal?.decision_review?.blocking && !DONE.includes(data.status)) return 'Đang kiểm tra · Tạm dừng ký';
    if (waitsForOwner(data)) return 'Chờ chủ duyệt';
    if (data.status === 'awaiting_approval') return 'Chờ bạn duyệt';
    if (data.case.money_state === 'in_transit' && !['resolved', 'no_action'].includes(data.status)) return 'Trong hạn';
    return label(data.status);
  };

  const section = (key, title, body, extra = '') =>
    `<section class="ac-section" data-section="${key}"><h4>${title}${extra}</h4>${body}</section>`;

  function summary(data) {
    const row = data.case,
      orders = data.orders || [],
      order = orders.length === 1 ? orders[0] : null;
    const tile = (name, value, note = '', tone = '') =>
      `<div class="${tone}"><small>${name}</small><b class="num">${value}</b>${note ? `<span>${note}</span>` : ''}</div>`;
    const tiles = order
      ? [
          tile('Phải nhận', money(order.expected_net_vnd), order.due_date ? `hạn ${date(order.due_date)}` : 'chưa có hạn'),
          tile('Đã về', money(order.received_vnd)),
          tile(text(amountLabel(row)), money(row.amount_at_stake_vnd), '', 'stake'),
        ]
      : [
          ...(orders.length ? [tile('Số đơn', orders.length)] :
            row.deadline ? [tile('Hạn đối chiếu', date(row.deadline))] : []),
          tile(text(amountLabel(row)), money(row.amount_at_stake_vnd), '', 'stake'),
        ];
    return `<div class="ac-tiles ${toneIcon(row)[1]}">${tiles.join('')}</div><dl class="ac-dl">${data.kind && data.kind !== amountLabel(row) ? `<dt>Loại lệch</dt><dd>${text(data.kind)}</dd>` : ''}<dt>Nguyên nhân</dt><dd>${text(row.summary).replaceAll(' ₫', 'đ')}</dd><dt>Ai xử lý</dt><dd>${text(data.owner_party || row.partner_name || row.partner)}</dd></dl>`;
  }

  function trail(steps, stuck) {
    if (!steps?.length) return '';
    const icon = { ok: 'check', bad: 'close', wait: 'clock' };
    return `<ol class="peek-trail">${steps.map((step) => `<li class="${step.status}"><span class="step-dot">${ic(icon[step.status])}</span><span><b>${text(step.label)}</b><small>${[shortDate(step.date), text(step.note).replaceAll(' ₫', 'đ')].filter(Boolean).join(' · ')}</small></span></li>`).join('')}</ol>${stuck ? `<p class="peek-stuck">${ic('warning')}<span>${text(stuck).replaceAll(' ₫', 'đ')}</span></p>` : ''}`;
  }

  function orderBlock(data) {
    const orders = data.orders || [];
    if (!orders.length) return '';
    if (orders.length > 1)
      return section('order', `Đơn liên quan · ${orders.length}`, `<ul class="ac-items">${orders.map((order) => `<li><span><b>${text(order.order_id)}</b><small>${text(order.items.map((item) => item.name).join(', '))} · ${text(order.method)}</small></span><b class="num">${money(order.payable_vnd)}</b></li>`).join('')}</ul>`);
    const order = orders[0];
    const facts = [
      ['Đặt lúc', order.ordered_at ? `${date(order.ordered_at)} ${text(order.ordered_at.slice(11, 16))}` : null],
      ['Kênh bán', [order.channel, order.channel_ref].filter(Boolean).join(' · ')],
      ['Phương thức', order.method],
      ['Mã giao dịch', order.txn_ref],
      ['Mã vận đơn', order.tracking_no],
      ['Giao hàng', order.fulfillment],
    ].filter(([, value]) => value);
    return section('order', `Đơn hàng ${text(order.order_id)}`,
      `<ul class="ac-items">${order.items.map((item) => `<li><span><b>${text(item.name)}</b><small>Số lượng ${text(item.qty)}</small></span><b class="num">${money(item.amount_vnd)}</b></li>`).join('')}<li class="total"><span>Khách phải trả</span><b class="num">${money(order.payable_vnd)}</b></li></ul><dl class="ac-dl">${facts.map(([name, value]) => `<dt>${name}</dt><dd>${name === 'Đặt lúc' ? value : text(value)}</dd>`).join('')}</dl>`);
  }

  const step = (state, title, body = '') => `<li class="${state}"><b>${title}</b>${body}</li>`;

  function returned(data) {
    if (closed(data)) return '';
    const prior = (data.proposal_history || []).find(p => p.decisions.some(d => d.decision === 'reject'));
    const rejection = (prior?.decisions || data.approvals || []).find(d => d.decision === 'reject');
    if (!rejection) return '';
    const assignee = data.assignment?.recipient_name || prior?.decisions.find(d => d.decision === 'approve')?.name;
    const task = data.status === 'rejected' ? 'Đối chiếu lý do trên và bổ sung chứng từ trước khi lập bản mới.' :
      data.case.refund_balance?.pending_vnd ? 'Đang chờ kết quả hoàn. Chưa trình lại.' :
      'So với chứng từ mới trước khi quyết định.';
    return `<aside class="ac-return"><b>${rejection.name ? text(rejection.name) : person(rejection.actor)} đã trả lại bản ${text(prior?.version ?? rejection.proposal_version)} · ${date(rejection.at)}</b>
      <p>${text(rejection.note || 'Chưa ghi lý do.')}</p>
      <small>${text(assignee || 'Kế toán cửa hàng')} · ${task}</small></aside>`;
  }

  function reviewBasis(basis, version) {
    if (!basis) return '';
    const terms = basis.terms || [], notes = basis.knowledge || [];
    const usage = {context:'Ngữ cảnh lúc lập', cited:'Đề xuất trích dẫn', investigation:'Điều tra trích dẫn'};
    const docs = {'reference/merchant_provider_contracts.csv':'Biểu phí hợp đồng', 'reference/sla_policies.csv':'Quy định ân hạn'};
    return `<details class="ac-sources ac-history"><summary>Căn cứ của bản ${text(version)} · ${terms.length} điều khoản, ${notes.length} ghi nhớ</summary>
      ${basis.legacy || basis.missing?.length ? '<p class="ac-muted">Bản này chưa lưu đủ phiên bản nguồn. Chỉ hiển thị những căn cứ truy được.</p>' : ''}
      ${terms.map(t => `<article><b>${text(Object.hasOwn(docs, t.document) ? docs[t.document] : t.document)} · ${text(t.reference)}</b>
        <small>Bản ${text(t.version)}${t.page ? ' · Trang ' + text(t.page) : ''}</small><p>${text(t.excerpt)}</p></article>`).join('')}
      ${notes.length ? '<p class="ac-muted">Ghi nhớ chỉ cung cấp ngữ cảnh, không xác lập quyền đòi tiền.</p>' : ''}
      ${notes.map(n => `<article><b>${text(usage[n.role] || 'Ghi nhớ')}</b><small>${text(n.ref)}</small><p>${text(n.statement)}</p></article>`).join('')}
    </details>`;
  }

  function history(data) {
    const rows = data.proposal_history || [];
    if (!rows.length) return '';
    const kinds = {refund:'Hoàn khách', wait_and_recheck:'Theo dõi', request_data:'Xin chứng từ',
      claim:'Tra soát', book_correction:'Điều chỉnh sổ', no_action:'Không can thiệp'};
    return `<details class="ac-sources ac-history"><summary>Lịch sử đề xuất (${rows.length})</summary>
      ${rows.map(item => `<article><b>Bản ${text(item.version)} · ${text(kinds[item.action_kind] || 'Đề xuất')} · ${money(item.amount_vnd)}</b>
        <small>${item.source === 'ai' ? 'Có AI hỗ trợ' : 'Theo quy tắc'} · ${text(item.release_id)}</small>
        ${item.decisions.map(d => `<p>${text(d.name)} · ${date(d.at)} · ${d.decision === 'reject' ? 'Trả lại' : 'Đã ký'}${d.note ? ' · ' + text(d.note) : ''}</p>`).join('')}
        ${reviewBasis(item.review_basis, item.version)}
        ${[...(item.evidence_refs || []), ...(item.policy_sources || [])].filter(v => typeof v === 'string').map(ref => text(refName(ref))).join(' · ')}
      </article>`).join('')}</details>`;
  }

  function progressEvidence(item, sources) {
    if (!sources && !item.link_state) return '';
    if (item.link_state === 'prior_handoff') return '<small>Lượt bàn giao trước. Kiểm tra lại chứng từ cũ.</small>';
    if (item.link_state === 'changed') return `<small>Chứng từ ${text(item.credit_ref)} đã thay đổi. Cần đối chiếu lại.</small>`;
    const allowed = new Set(item.source_refs || []);
    const groups = (sources?.groups || []).map(group => {
      const credits = group.credits.filter(c => allowed.has(c.ref));
      const lines = group.lines.filter(line => allowed.has(line.ref));
      if (!credits.length && !lines.length) return '';
      return `<div>${group.batch_ref ? refLink(group.batch_ref) : '<b>Ghi Có trực tiếp</b>'}
        ${lines.map(line => `<p>${refLink(line.ref)} · ${text(line.order_id || 'Theo kỳ')} · ${money(line.amount_vnd)}</p>`).join('')}
        ${credits.length ? credits.map(credit => `<p>Ghi Có${group.batch_ref ? ' của lô' : ''} · ${date(credit.booking_date)} · ${money(credit.amount_vnd)} ${refLink(credit.ref)}</p>`).join('') :
          '<p>Đã có bảng kê. Chưa khớp ghi Có ngân hàng.</p>'}
        </div>`;
    }).join('');
    const refund = sources?.refund_refs ? `<p>Tra kết quả hoàn tại cổng. Ghi Có của lô chưa chứng minh khách đã nhận tiền.
      ${refs(sources.refund_refs) || 'Chưa khớp biên nhận hoàn.'}</p>` : '';
    if (!groups) return refund || '<small>Chưa có dòng phân bổ hoặc ghi Có khớp hồ sơ. Xin mã lô và chứng từ chuyển tiền.</small>';
    const selected = item.link_state === 'selected';
    return `<details class="ac-progress-evidence"><summary>${selected ? 'Ghi Có đã chọn cho phản hồi' : 'Phân bổ và ghi Có của hồ sơ'}</summary>
      ${selected ? '' : '<small>Đối chiếu theo dữ liệu hiện tại. Phản hồi này chưa chỉ định riêng dòng ghi Có.</small>'}
      ${refund}${groups}</details>`;
  }

  function transfer(data) {
    const {assignment, handoff, case:c} = data;
    const updates = data.progress || [];
    if (!handoff && !assignment && !updates.length) return '';
    const current = updates.filter(item => item.handoff_id === handoff?.handoff_id);
    const ticket = current.some(item => item.partner_reference);
    const cod = c.primary_code === 'COD_NOT_REMITTED' || data.orders?.some(o => o.method_code === 'COD');
    const open = !closed(data) && !c.cod_cleared;
    const paid = current.at(-1)?.status === 'partner_reported_paid';
    const author = assignment?.author_name && assignment.author_name !== '[redacted]' ?
      text(assignment.author_name) + ' phân công' : 'Phân công nội bộ';
    return `<section class="ac-transfer"><b>${assignment ? 'Phụ trách · ' + text(assignment.recipient_name) : 'Bàn giao và theo dõi'}</b>
      ${assignment ? `<p>${author}${assignment.as_of ? ' · Kỳ chốt ' + date(assignment.as_of) : ''} · Hẹn nội bộ ${date(assignment.due)}</p><p>${text(assignment.note)}</p>` : ''}
      ${handoff ? `<p>Đã bàn giao mô phỏng · ${person(handoff.actor)} · ${stamp(new Date(handoff.at))}</p>` : ''}
      ${c.reminder_due_on ? `<p><b>Đến hạn nhắc đối tác từ ${date(c.reminder_due_on)}.</b> Chưa có phản hồi sau lần bàn giao. ${c.escalate_to ? `Người nhận chuyển cấp: ${text(c.escalate_to)}.` : ''}</p>` : ''}
      ${updates.map(item => `<article><p>${date(item.at)} · ${person(item.actor)} · ${label(item.status)}${item.partner_reference ? ' · Mã tiếp nhận ' + text(item.partner_reference) : ''}${item.note ? ' · ' + text(item.note) : ''}</p>
        ${progressEvidence(item, data.progress_sources)}</article>`).join('')}
      ${open && cod && !ticket ? '<p>Chưa có mã tiếp nhận. Xác minh lần gửi trước khi liên hệ lại.</p>' : ''}
      ${open && cod ? `<p>${paid ? 'Đối tác báo đã chuyển. ' : ''}Đối chiếu mã lô, bảng phân bổ và ghi Có. Còn theo dõi ${money(c.amount_at_stake_vnd)}.</p>` : ''}
    </section>`;
  }

  function plan(data) {
    const proposal = data.proposal,
      order = data.orders?.[0];
    if (isFollow(data)) {
      const on = data.case.recheck_on || order?.recheck_on || proposal?.recheck_on || order?.due_with_grace;
      if (data.status === 'resolved' || data.status === 'no_action')
        return section('plan', caseStatus(data), '<p class="ac-muted">Xem kết quả và căn cứ trong mục Chứng từ.</p>');
      return section('plan', 'Chưa cần yêu cầu thanh toán', `<p>${on ? `Mốc kiểm tra tiếp theo là ngày ${date(on)}.` : 'Đối chiếu lại khi có chứng từ mới.'}</p>`);
    }
    const done = DONE.includes(data.status),
      need = required(data),
      approvals = signed(data),
      party = data.form?.party || data.owner_party || data.case.partner_name || data.case.partner,
      books = data.case.money_state === 'books_only';
    const sourceRefs = [...new Set((data.trace || []).flatMap(row => row.source_refs || []))];
    const priority = new Set();
    for (const item of data.orders || []) {
      const fact = Finora.views.orderStatus?.fact(item.order_id);
      for (const batch of fact?.settlements || []) {
        for (const line of batch.lines || []) {
          if (line.type === 'penalty' || line.type === 'refund') priority.add('settlement_lines:' + line.id);
        }
      }
    }
    const important = sourceRefs.filter(ref => priority.has(ref) || /^(payments|refunds|bank_statement|cod_shipments):/.test(ref));
    const first = important.length ? important : sourceRefs.slice(0, 4);
    const rest = sourceRefs.filter(ref => !first.includes(ref));
    const evidence = (proposal?.evidence_checklist?.length ? list(proposal.evidence_checklist) : '') +
      `<div class="ac-meta">${refs(first)}</div>` +
      (rest.length ? `<details class="ac-sources"><summary>Xem thêm ${rest.length} chứng từ</summary><div class="ac-meta">${refs(rest)}</div></details>` : '');
    const lines = data.form?.lines?.length ? `<ul class="ac-lines">${data.form.lines.map((line) => `<li>${text(line.replace(/^- /, '')).replaceAll(' ₫', 'đ')}</li>`).join('')}</ul>` : '';
    const locked = data.case.cod_cleared || data.case.evidence_hold || proposal?.preconditions?.some(
      check => ['verify_penalty', 'verify_handover', 'verify_conflicting_terms', 'check_late_exception'].includes(check));
    const form = data.form
      ? done || locked
        ? `<div class="ac-letter"><p>${text(draftText(data)).replaceAll('\n', '<br>')}</p>${lines}</div>`
        : `<div class="ac-letter"><textarea name="message" rows="7" maxlength="2000" aria-label="Nội dung gửi ${text(party)}">${text(draftText(data))}</textarea>${lines}<div class="ac-letter-foot"><small>${approvals.length ? 'Lưu bản sửa sẽ yêu cầu duyệt lại.' : 'Lưu nội dung đã sửa để kiểm tra lại trước khi ký.'}</small>${btn('save', 'Lưu chỉnh sửa', '', 'hidden')}</div></div>`
      : '';
    const approver = need > 1 ? 'Kế toán gửi, chủ cửa hàng duyệt' : 'Một người duyệt là đủ';
    const signatures = approvals.map((row) => `<p class="ac-signed">${ic('check')}${person(row.actor)} đã duyệt</p>`).join('');
    const after = data.handoff
      ? '<p>Đây là mô phỏng, Finora không gửi thật.</p>'
      : data.case.customer_money
        ? '<p>Đối chiếu mã hoàn với giao dịch gốc, số tiền và sổ. Duyệt xong chưa có nghĩa là khách đã nhận tiền.</p>'
        : books
          ? '<p>Chỉ xác nhận đã sửa khi đối chiếu được bút toán mới và số dư sau điều chỉnh.</p>'
          : proposal?.recheck_on
        ? `<p>Kiểm tra lại ngày ${date(proposal.recheck_on)}.</p>`
        : '<p>Chỉ tính là thu hồi khi có chứng từ tiền về.</p>';
    const approved = data.status === 'approved' || done;
    const cause = !data.confirmation?.required ? '' : step(unconfirmed(data) ? 'now' : 'done', 'Xác nhận nguyên nhân',
      confirmedBy(data) ? `<p class="ac-signed">${ic('check')}${confirmedBy(data)}</p>` : '<p>Bước ký mở sau khi kế toán xác nhận.</p>');
    return section('plan', approver, `<ol class="ac-plan">${step(done || approvals.length ? 'done' : 'now', 'Đối chiếu chứng từ', evidence)}${cause}${step(done ? 'done' : approvals.length ? '' : 'now', books ? 'Đề nghị sửa sổ' : `Nội dung gửi ${text(party)}`, form)}${step(approved ? 'done' : approvals.length ? 'now' : '', 'Duyệt', `<p>${approvals.length}/${need} lượt duyệt</p>${signatures}`)}${step(done ? 'now' : '', books ? 'Ghi lại bút toán' : data.case.customer_money ? 'Kiểm tra hoàn khách' : 'Theo dõi tiền về', after)}</ol>`);
  }

  function remittanceReview(data) {
    const review = data.cod_review;
    if (!review) return '';
    const held = review.blocked || data.case.evidence_hold;
    const reasons = {
      order_reference: 'Trùng mã đơn, giao dịch hoặc vận đơn',
      batch_reference: 'Trùng mã lô hoặc tham chiếu chuyển tiền',
      same_day_amount: 'Cùng ngày và số tiền dự kiến',
      same_day_sum: 'Khớp tổng tiền nhiều vận đơn cùng hãng trong ngày',
      carrier_amount: 'Cùng hãng và số tiền dự kiến',
    };
    const batches = review.batches.map(batch => `<li>${batch.has_header ? refLink('settlements:' + batch.id) : text(batch.id)}
      · ${money(batch.total_vnd)} cả lô · ${batch.member_line ? 'Có dòng tham chiếu đơn' : 'Chưa xác nhận đơn thuộc lô'}
      ${batch.missing_reference ? ' · Thiếu mã chuyển tiền' : ''} ${refs(batch.line_refs)}</li>`).join('');
    const credits = review.credits.map(credit => `<li>${refLink(credit.ref)} · ${date(credit.day)} · ${money(credit.amount_vnd)}
      <br>${text(reasons[credit.reason])}${credit.missing_reference ? ' · Thiếu mã đối chiếu' : ''}
      ${credit.assigned ? ' · Đã phân bổ, kiểm tra liên kết gốc' : ''}</li>`).join('');
    return `<div class="pc-source"><h5>Đối chiếu tiền thu hộ</h5>
      ${held ? '<p class="pc-warning">Tạm dừng yêu cầu thanh toán. Cần khớp chứng từ gốc trước khi xác nhận khoản tiền về.</p>' : ''}
      <p>${review.reported ? 'Hãng báo đã chuyển tiền. ' : data.human_review?.status === 'reported_remittance' ?
          'Kế toán báo hãng đã chuyển tiền. ' : ''}Đã tìm theo mã đơn, vận đơn, giao dịch và mã lô.</p>
      <p>Chứng từ có thể liên quan · ${text(review.batch_count)} lô · ${text(review.credit_count)} báo có.
        ${review.batch_count > 8 || review.credit_count > 8 ? 'Hiển thị tối đa 8 mục mỗi loại.' : ''}</p>
      ${batches || credits ? `<ul>${batches}${credits}</ul><p>Chưa phân bổ thêm tiền cho đơn. Trùng số tiền hoặc ngày chưa đủ để kết luận.</p>` : ''}
      ${held ? `<h5>Chứng từ và bước còn thiếu</h5>${list(review.missing)}` : ''}
    </div>`;
  }

  // Kết quả do mã tính từ quy tắc ghép, nên hiển thị cả khi phần diễn giải AI bị chặn.
  function trials(report) {
    const rows = Object.values(report?.trace?.simulations || {});
    if (!rows.length) return '';
    const outcomes = { confirmed: ['Khớp hệ thống', 'green'], unique: ['Còn một khả năng'],
      ambiguous: ['Chưa phân định được'], infeasible: ['Đã loại'], no_candidate: ['Chưa có khoản khớp'] };
    const side = (ref) => ref === 'outside_case' ? 'Khoản ngoài hồ sơ' : refLink(ref);
    const pair = (item) => `<li>${side(item.source)} ghép với ${side(item.target)}<br>${text(item.text)}</li>`;
    return `<div class="pc-source"><h5>Phép thử phân bổ</h5>
      <p class="ac-muted">Phép thử, không phải bằng chứng. Sổ và số dư không thay đổi.</p>
      ${rows.map((row) => `<p>${chip(...(outcomes[row.outcome] || ['Cần kiểm tra']))} ${text(row.summary)}</p>
        ${row.batches.length ? `<p>${text(row.batches.join(' '))}</p>` : ''}
        ${row.truncated ? '<p class="ac-muted">Còn khả năng khác chưa liệt kê hết.</p>' : ''}
        ${row.pairs.length ? `<details class="ac-sources"><summary>Xem ${row.pairs.length} cặp đã thử</summary><ul class="ac-list">${row.pairs.map(pair).join('')}</ul></details>` : ''}
        ${row.needed.length ? `<p>Cần thêm:</p>${list(row.needed)}` : ''}`).join('')}
    </div>`;
  }

  // Những điểm mã đã đối chiếu ngoài lời ghi chú. Điểm chưa chắc được nêu để kế toán xem lại.
  function compared(checks, target) {
    if (!checks) return '';
    const row = (title, ok, words) => `<dt>${title}</dt><dd${ok ? '' : ' class="ac-unsure"'}><span>${words}</span></dd>`;
    const { placed, booked, days, name_check: name, rivals, clock, recheck } = checks;
    const mine = clock?.bills.find((bill) => bill.payment === target);
    const time = !placed.length ? '' : mine ? row('Thời gian', true, `In bill lúc ${text(placed[0].slice(11, 16))}, tiền về sau ${mine.minutes} phút`) : row('Thời gian', days <= 5, `Đặt ${date(placed[0])} ${text(placed[0].slice(11, 16))}, tiền về ${date(booked.at(-1))}${
      days > 5 ? `. Sau ${days} ngày, lâu hơn thường lệ` : ''}`);
    const people = { same: [true, 'Tên người chuyển trùng người mua'], partner: [true, 'Đúng đối tác đã thu tiền của đơn'],
      other: [false, 'Tên người chuyển khác người mua. Hỏi lại nếu chưa chắc'], unnamed: [false, 'Sao kê không ghi tên người chuyển'] }[name];
    const payer = people ? row('Người trả', ...people) : '';
    const why = { before_bill: () => 'in sau khi tiền đã về', fits: (bill) => `cũng hợp giờ, đã chờ ${bill.minutes} phút`,
      slower_than_ever: (bill) => `đã chờ ${bill.minutes} phút, chậm hơn mọi lần khách từng trả ở đây (${clock.pace.payments} lần, chậm nhất ${clock.pace.slowest} phút)` };
    const others = mine ? clock.bills.filter((bill) => bill !== mine) : [];
    const rerun = !recheck ? '' : recheck.status !== 'closes' ? row('Đối soát lại', false, 'Chưa chạy lại được vì thiếu điều khoản hợp đồng')
      : row('Đối soát lại', true, `${recheck.orders.length > 1 ? `Cả ${recheck.orders.length} đơn nhận` : 'Đơn nhận'} đủ tiền, đơn khác không đổi${
        recheck.others_close ? `. Còn ${recheck.others_close} cách khác cũng đủ tiền, nên phải xem căn cứ bên trên` : ''}`);
    if (others.length) return time + payer + row('Đơn khác', others.every((bill) => bill.fit !== 'fits'),
      others.map((bill) => `${refLink(bill.order)} ${why[bill.fit](bill)}`).join('<br>')) + rerun;
    return time + payer + row('Đơn khác', !rivals.length, rivals.length
      ? `${rivals.length} đơn khác cùng số tiền còn chờ: ${rivals.map((ref) => refLink(ref)).join(' ')}` : 'Không còn đơn nào khác cùng số tiền') + rerun;
  }

  // AI đọc nội dung rồi đề xuất, mã kiểm tổng tiền. Chưa ghi nhận gì cho tới khi kế toán xác nhận.
  function allocations(report) {
    const groups = report?.trace?.proposed_links || [];
    if (!groups.length) return '';
    const paid = (item) => item.target.startsWith('payments:');
    const refsOf = (rows) => [...new Set(rows)].map((ref) => `<span>${refLink(ref)}</span>`).join('');
    return groups.map((group) => `<div class="ac-match"><h5>Đề xuất ghép tiền ${chip('Chờ kế toán xác nhận')}</h5>
      <dl><dt>Tiền vào</dt><dd>${refsOf(group.links.map((item) => item.source))}</dd>
        <dt>Trả cho</dt><dd>${refsOf(group.links.filter(paid).map((item) => item.order))}</dd>
        ${group.links.every(paid) ? '' : `<dt>Trừ của</dt><dd>${refsOf(group.links.filter((item) => !paid(item)).map((item) => item.order))}</dd>`}
        <dt>Số tiền</dt><dd><b class="num">${money(group.total_vnd)}</b> <span class="ac-muted">${group.left_vnd ? `trả đủ đơn, còn dư ${money(group.left_vnd)} để riêng, chưa rõ là tiền gì` : 'hai bên bằng nhau'}${group.after_fee ? ' sau phí của đối tác' : ''}${group.taken_off_vnd ? `, đã trừ ${money(group.taken_off_vnd)} hoàn tiền hoặc cước hàng trả` : ''}</span></dd>
        ${group.support.length ? `<dt>Lời ghi</dt><dd class="ac-quotes">${group.support.map((item) => `<span>“${text(item.quote)}” ${refLink(item.ref)}</span>`).join('')}</dd>` : ''}${compared(group.checks, group.links.find(paid)?.target)}</dl>
      <p class="ac-muted">Số dư và sổ chưa thay đổi.</p></div>`).join('');
  }

  // Mọi cách ghép cùng đủ tiền, đặt cạnh nhau, và chứng từ duy nhất phân định được. Do mã tính, không phải AI.
  function settling(data) {
    const choice = data.report?.trace?.settling;
    if (!choice) return '';
    const { ways, total, gap, ask, chosen } = choice;
    const source = { payer: 'người chuyển nói', carrier: 'bảng kê ghi', platform: 'bảng kê ghi' }[choice.holder];
    const orders = (rows) => rows.map((ref) => refLink(ref)).join(' ');
    const row = (way, i) => `<li${i === chosen ? ' class="is-chosen"' : ''}><div><b>Cách ${i + 1}</b>${i === chosen ? chip('Đang đề xuất', 'green') : ''}</div>
      <p>Trả cho ${orders(way.orders)}${way.taken_off.map((item) => `<br>trừ ${money(item.amount_vnd)} ${refLink(item.ref)}`).join('')}</p>
      <small>Đúng khi ${source} ${text(way.tell)}</small>${way.reconciles === 'closes' ? '<small>Đối soát lại: khép sổ</small>' : way.reconciles === 'fails' ? '<small class="ac-unsure">Đối soát lại: không khép sổ</small>' : ''}${
        i !== chosen && teachable(data) ? btn('teach', chosen == null ? 'Đúng là cách này' : 'Chọn cách này thay', '', `data-way="${i}"`) : ''}</li>`;
    const title = !ways.length ? 'Khoản tiền chưa giải thích hết' : total === 1 ? 'Chỉ một cách đủ tiền' : `${total} cách ghép cùng đủ tiền`;
    return `<section class="ac-settle" aria-label="Các cách ghép đủ tiền"><h5>${title}</h5>
      ${ask ? `<p class="ac-ask"><b>Chứng từ cần xin để phân định.</b> ${text(ask)}</p>` : '<p class="ac-muted">Số tiền không phân định được. Căn cứ trích ở trên chọn cách đang đề xuất.</p>'}
      ${gap ? `<p>Nếu trả cho ${orders(gap.orders)}: ${gap.missing_vnd > 0 ? 'còn thiếu' : 'còn thừa'} <b class="num">${money(Math.abs(gap.missing_vnd))}</b> chưa có chứng từ.</p>` : ''}
      ${ways.length ? `<ol>${ways.slice(0, 6).map(row).join('')}</ol>` : ''}
      ${ways.length > 6 ? `<details class="ac-sources"><summary>Xem thêm ${ways.length - 6} cách</summary><ol start="7">${ways.slice(6).map((way, i) => row(way, i + 6)).join('')}</ol></details>` : ''}
      ${total > ways.length ? `<p class="ac-muted">Còn ${total - ways.length} cách khác chưa hiển thị.</p>` : ''}</section>`;
  }

  // Khách báo bị trừ hai lần: mã kiểm chéo các nguồn, AI chỉ đọc thư. Số tiền và kết luận đối soát không đổi.
  const SENDERS = { GATEWAY: 'Cổng thanh toán', BANK: 'Ngân hàng của khách', RECON: 'Bộ phận đối soát', SELLER: 'Kế toán cửa hàng', SUPPORT: 'Chăm sóc khách hàng', CUSTOMER: 'Khách hàng' };
  const USABLE = { OK: 'Đã đối chiếu', LAGGING: 'Chưa cập nhật đủ', EMPTY: 'Thiếu dòng của giao dịch', UNAVAILABLE: 'Chưa có', STALE: 'Thuộc kỳ khác' };
  function doubleCharge(data) {
    const found = data.report?.trace?.double_charge;
    if (!found) return '';
    const state = found.differs ? chip('Khác với đối soát', 'red') : !found.verdict ? chip('Chưa kết luận') : found.provisional ? chip('Kết luận tạm') : chip('Đã đối chiếu', 'green');
    return `<section class="ac-settle" aria-label="Kiểm tra trừ tiền hai lần"><h5>Có thu hai lần không? ${state}</h5>
      <p><b>${text(found.title)}</b></p>
      ${found.refs.length ? `<p>${found.refs.map((ref) => `<span>${refLink(ref)}</span>`).join(' ')}</p>` : ''}
      ${found.sources.length ? `<ul class="ac-list">${found.sources.map((row) => `<li>${text(row.title)}: ${text(USABLE[row.status] || 'Chưa dùng được')}</li>`).join('')}</ul>` : ''}
      ${found.letters_used.map((row) => `<p>Thư của ${text(row.sender)}: “${text(row.quote)}”</p>`).join('')}
      ${found.letters_refused.map((row) => `<p class="ac-muted">Không dùng thư ${text(row.letter)}: ${text(row.why)}.</p>`).join('')}
      ${found.letter_agent === 'FAILED' ? '<p class="ac-muted">AI chưa đọc được thư. Hãy điều tra lại sau ít phút.</p>' : ''}
      <p class="ac-muted">Phần này không đổi số tiền hay kết quả đối soát.</p>${closed(data) ? '' : btn('letter', 'Nhập thư trả lời')}</section>`;
  }

  function letterForm() {
    return `<label>Ai viết thư này?<select name="sender" required><option value="">Chọn người viết</option>${Object.entries(SENDERS).map(([key, name]) => `<option value="${key}">${name}</option>`).join('')}</select></label>
      <label>Tiêu đề<input name="subject" maxlength="160"></label>
      <label>Nội dung<textarea name="text" rows="5" minlength="5" maxlength="3000" required placeholder="Dán nguyên văn, giữ mã giao dịch"></textarea></label>
      <p>Lời của khách và nhân viên hỗ trợ chỉ để tham khảo. Kết luận dựa vào thư luôn là kết luận tạm.</p>`;
  }

  // Tên thật chỉ có ở đây, cho kế toán của cửa hàng. AI chỉ đọc nhãn.
  function people(data) {
    const rows = data.people || [];
    return rows.length ? `<details class="ac-sources"><summary>Người A, Người B là ai?</summary>
      <p class="ac-muted">AI chỉ đọc nhãn, không nhận tên thật.</p>
      <ul class="ac-list">${rows.map((row) => `<li>${text(row.label)}: ${text(row.name)}</li>`).join('')}</ul></details>` : '';
  }

  // Đơn chuyển khoản còn mở: kế toán chỉ ra tiền nào của đơn nào và dấu hiệu đã dùng, để lần sau AI tự nhận ra.
  function teachable(data) {
    return !closed(data) && !!data.teachable?.credits?.length;
  }

  function lessonForm(data) {
    const { credits, payments } = data.teachable;
    const pay = (row) => `<label class="ac-check"><input type="checkbox" name="payment" value="${text(row.ref)}" ${row.own ? 'checked' : ''}><span>${caseName(row.order_id)} · còn chờ ${money(row.amount_vnd)}</span></label>`;
    const others = payments.filter((row) => !row.own);
    return `<fieldset class="ac-pick"><legend>Tiền nào trả cho đơn này?</legend>${credits.map((row) =>
        `<label class="ac-check"><input type="checkbox" name="credit" value="${text(row.ref)}"><span>${date(row.date)} · ${money(row.amount_vnd)}<small>${text(row.text || 'Không có nội dung')}</small></span></label>`).join('')}</fieldset>
      <fieldset class="ac-pick"><legend>Đơn được trả</legend>${payments.filter((row) => row.own).map(pay).join('')}
        ${others.length ? `<details><summary>Khoản này trả chung cho đơn khác</summary>${others.map(pay).join('')}</details>` : ''}</fieldset>
      <label>Dấu hiệu nào giúp bạn nhận ra?<textarea name="note" rows="3" minlength="12" maxlength="1000" required placeholder="Ví dụ: khách ghi “chốt live” là đơn có mã LV, xem trong ghi chú đơn"></textarea></label>
      <label>Dùng lại cho<select name="reach"><option value="shop">Mọi kênh của cửa hàng</option><option value="channel">Chỉ đơn cùng kênh này</option></select></label>
      <p>Finora viết lại thành quy tắc chung, thử lại trên đơn này, đúng kết quả của bạn thì mới xin xác nhận. Số dư và sổ không thay đổi.</p>`;
  }

  const LESSON_SAYS = {
    needs_sign: (row) => row.ask,
    already_solved: () => 'AI đã tự tìm ra đúng kết quả này nên không cần ghi nhớ thêm.',
    duplicate: (row) => `Cửa hàng đã có ghi nhớ này: “${row.existing.statement}”`,
    conflict: (row) => `Trái với ghi nhớ đang dùng: “${row.existing.statement}” Hãy đính chính hoặc ngừng dùng ghi nhớ đó trước.`,
    not_helpful: (row) => `Finora hiểu là: “${row.statement}” Thử lại trên đơn này AI vẫn chưa ra cùng kết quả. Hãy ghi rõ hơn dấu hiệu và nơi nhìn thấy.`,
    not_tested: () => 'AI chưa trả lời nên chưa thử lại được ghi nhớ này. Hãy gửi lại sau ít phút.',
  };

  function investigation(data) {
    const report = data.report,
      dispo = data.human_disposition;
    const guard = report?.trace?.decision_review;
    const passed = report?.source === 'ai' && guard?.verdict === 'pass' && !guard.blocking;
    const render = passed ? Finora.components.boards.agentText : text;
    const bullets = passed ? Finora.components.boards.agentList : list;
    const claims = (stance, title) => {
      const rows = report.claims.filter((claim) => claim.stance === stance);
      return rows.length ? `<h5>${title}</h5><ul class="ai-list${stance === 'contradicting' ? ' ai-conflict' : ''}">${rows.map((claim) =>
        `<li>${render(claim.statement)} ${refLink(claim.ref)}</li>`).join('')}</ul>` : '';
    };
    const explanation = report?.explanation?.accountant;
    const checked = guard?.blocking ? 'Diễn giải của AI chưa qua kiểm tra. Đang hiển thị dữ kiện đã đối chiếu.'
      : guard?.verdict === 'pass' && report.source === 'ai' ? 'Diễn giải của AI đã qua kiểm tra.'
        : report?.source === 'fallback' ? 'Kết quả từ chứng từ hiện có.' : '';
    const body = report
      ? `${explanation ? `<p class="ai-prose">${render(explanation)}</p>` : ''}${people(data)}${doubleCharge(data)}${passed ? allocations(report) : ''}${settling(data)}${claims('supporting', 'Bằng chứng ủng hộ')}${claims('contradicting', 'Bằng chứng mâu thuẫn')}${trials(report)}${report.missing_data.length ? `<h5>Còn thiếu</h5>${bullets(report.missing_data.map((gap) => `${String(gap.what).replace(/\.$/, '')}. Bên giữ: ${HOLDERS[gap.holder] || (gap.holder ? label(gap.holder) : 'chưa rõ')}`))}` : ''}${report.questions_for_accountant.length ? `<h5>Cần bạn trả lời</h5>${bullets(report.questions_for_accountant)}` : ''}`
      : '<p class="ac-muted">Chưa chạy điều tra sâu cho đơn này.</p>';
    const opinion = dispo ? `<p>${person(dispo.actor)} · ${data.human_review?.status === 'reported_remittance' ?
      'Báo đã chuyển COD' : label(dispo.disposition)} · ${text(dispo.note)}</p>` : '';
    const actions = closed(data) ? '' : `<div class="ac-actions">${btn('run', ic('search') + 'Điều tra thêm')}${btn('disposition', 'Ghi ý kiến kế toán')}${teachable(data) ? btn('teach', 'Tôi đã tìm ra, chỉ cho Finora') : ''}</div>`;
    const similar = (data.similar_cases || []).filter(other => other.outcome?.attribution).map((other) => `<div class="ac-rowhead">${btn('case', caseName(other.case_key), '', `data-id="${text(other.case_key)}"`)}<small>${other.matched_features.map(label).join(', ')} · ${other.outcome?.attribution ? label(other.outcome.attribution) : 'chưa có kết quả'}</small></div>`).join('');
    const outcome = data.outcome
      ? `<h5>Kết quả</h5><p>${data.case.customer_money ? 'Khoản hoàn đã khớp' : data.outcome.simulated ? 'Mô phỏng' :
          data.outcome.attribution ? label(data.outcome.attribution) : 'Đã khớp chứng từ'} · ${money(data.outcome.amount_vnd)}</p>
        ${data.outcome.confirmed_by ? `<p>${person(data.outcome.confirmed_by)} xác nhận · ${date(data.outcome.effective_at)}</p>` : ''}
        ${refs(data.outcome.evidence_refs)}`
      : '';
    const allRefs = refs([...Object.keys(data.evidence || {}), ...(data.trace || []).flatMap((row) => row.source_refs)]);
    return `<section class="ac-section ac-more" data-section="evidence"><h4>Chứng từ và điều tra</h4>
      ${checked ? `<p class="ac-checked">${checked}</p>` : ''}
      ${remittanceReview(data)}${allRefs ? `<div class="ac-meta">${allRefs}</div>` : ''}${closed(data) ? '' : body}${opinion}${actions}${similar ? `<h5>Đơn tương tự</h5>${similar}` : ''}${outcome}${history(data)}</section>`;
  }

  function actions(data) {
    const hint = (value) => `<p class="rv-note">${value}</p>`;
    if (data.case.cod_cleared) return hint('Đã khớp tiền thu hộ. Không cần lập thêm yêu cầu.');
    if (data.status === 'resolved') return hint('Hồ sơ đã đóng. Xem kết quả trong mục Chứng từ.');
    if (data.case.refund_balance?.status === 'settled') return hint('Đã hoàn đủ. Kiểm tra kết quả đồng bộ hồ sơ.');
    if (data.case.refund_balance?.pending_vnd) return hint('Chờ kết quả hoàn. Mức được đề nghị mới hiện là 0 đ.');
    if (isFollow(data)) {
      const on = data.case.recheck_on || data.proposal?.recheck_on || data.orders?.[0]?.recheck_on;
      return hint(on ? `Chưa cần xử lý. Kiểm tra lại ngày ${date(on)}.` : 'Chưa cần xử lý. Đối chiếu lại khi có chứng từ mới.');
    }
    if (DONE.includes(data.status))
      return `${hint(`${label(data.status)}. Chỉ ghi nhận kết quả khi có chứng từ.`)}${data.handoff ? btn('progress', 'Ghi phản hồi của đối tác') : ''}`;
    if (data.proposal?.policy_stale || data.proposal?.decision_review?.blocking)
      return btn('propose', 'Lập lại đề xuất', 'ac-primary ac-wide');
    if (unconfirmed(data)) return btn('disposition', 'Xác nhận nguyên nhân', 'ac-primary ac-wide', 'data-id="confirmed"') +
      hint('Đề nghị đang là bản nháp. Bước ký mở sau khi bạn xác nhận.');
    const primary = (title) => btn('execute', title, 'ac-primary ac-wide');
    if (data.status === 'approved') return primary('Bàn giao mô phỏng');
    if (waitsForOwner(data)) {
      const first = signed(data)[0];
      return hint(`${first?.actor ? person(first.actor) : 'Kế toán'} đã ký bước 1. Chờ chủ cửa hàng duyệt.`);
    }
    const next = verifyOnly(data) ? 'Xem yêu cầu bổ sung chứng từ' : 'Xem trước khi ký';
    if (required(data) > 1) return primary(next) + hint('Bạn ký bước 1. Chủ cửa hàng quyết định ở bước 2.');
    return primary(next) + hint('Bàn giao mô phỏng. Finora không gửi cho đối tác hay chuyển tiền.');
  }

  // Biểu tượng và màu theo tình trạng tiền của hồ sơ.
  const issueIcons = {
    COD_NOT_REMITTED: 'truck', SHIPPING_OMITTED: 'truck', FEE_OVERCHARGE: 'card',
    SETTLEMENT_LATE: 'clock', PROVIDER_HOLD: 'bank', FALSE_PAYMENT_SUCCESS: 'warning',
    PARTIAL_PAYMENT: 'person', CHARGEBACK: 'refund', PAYOUT_NETTING: 'orders',
  };
  const toneIcon = (row) =>
    row.customer_money ? ['refund', 'danger']
      : row.money_state === 'in_transit' ? ['clock', 'info']
        : row.money_state === 'books_only' ? ['book', 'neutral']
          : [issueIcons[row.primary_code] || 'wallet', row.money_state === 'realized_loss' ? 'danger' : 'warn'];

  function settlementProof(data) {
    const key = data.case.case_key;
    if (data.orders?.length !== 1 || data.orders[0].order_id !== key) return;
    const order = Finora.views.orderStatus?.fact(key);
    if (!order || order.id !== key) return;
    const lineType = data.case.primary_code === 'PAYOUT_NETTING' ? 'penalty' :
      data.case.primary_code === 'FEE_OVERCHARGE' ? 'payment_fee' : null;
    if (!lineType) return;
    const lines = (order.settlements || []).flatMap(b => b.lines || []).filter(l => l.type === lineType);
    if (!lines.length || lines.some(l => !Number.isSafeInteger(l.amount_vnd))) return;
    const links = lines.map(l => 'settlement_lines:' + l.id);
    if (!links.every(k => data.evidence?.[k])) return;
    if (lineType === 'penalty') {
      const sale = 'sales_orders:' + key;
      if (lines.length !== 1 || !data.evidence[sale] || -lines[0].amount_vnd !== data.case.amount_at_stake_vnd) return;
      const minutes = (Date.parse(order.promise_deliver_by) - Date.parse(order.delivered_at)) / 60000;
      const delivery = Number.isFinite(minutes) && minutes >= 1 ? `Khách nhận sớm ${Math.floor(minutes)} phút. ` : '';
      return {refs:[links[0],sale], why:delivery + 'Cần xác minh giờ hẹn, giờ bàn giao cho hãng và điều khoản tính phạt.'};
    }
    const expected = order.components?.payment_fee;
    if (!Number.isSafeInteger(expected) || expected > 0 || !order.contract_id) return;
    const fee = -lines.reduce((sum,l) => sum + l.amount_vnd, 0);
    if (fee <= -expected) return;
    const assumed = order.rail_basis === 'domestic_fallback';
    const formula = `Phí thực trừ ${money(fee)} − ${assumed ? 'phí giả định' : 'phí theo hợp đồng'} ${money(-expected)} = ${money(fee + expected)}`;
    const why = assumed ? `Giả định thẻ nội địa, sau phí ${money(order.expected_net_vnd)}. Cần xác nhận loại thẻ và biểu phí.` :
      `${formula} · ${order.contract_id}`;
    return {refs:links, why, details:`<div class="os-fee"><b>${formula}</b>
      <div class="ac-meta">${btn('show-contract', 'Hợp đồng ' + text(order.contract_id), 'ac-ref')} ${refs(links)}</div>
      ${data.case.penalty_vnd ? `<p>Khoản phạt ${money(data.case.penalty_vnd)} cần xác minh riêng với sàn.</p>` : ''}</div>`};
  }

  function newSections(data, hasBoard, proof) {
    const os = Finora.views.orderStatus;
    const orders = (data.orders || []).map(item => os?.fact(item.order_id)).filter(Boolean);
    if (!orders.length) return null;
    const o = orders[0], single = orders.length === 1;
    const orderGroups = fn => orders.map(order => single ? fn(order) :
      `<details class="os-order"><summary>${text(order.id)}${Number.isSafeInteger(order.books_gap_vnd) ? ' · ' + money(order.books_gap_vnd) : ''}</summary>${fn(order)}</details>`).join('');
    const facts = data.case.refund_balance && Finora.views.receipts ? '' : single ? `${os.badges(o)}${os.amounts(o)}${os.signal(o)}
      ${o.bank_date && o.money_state !== 'in_transit' ? `<p class="os-dates">Ngày ghi có ${os.when(o.bank_date)}</p>` :
        os.dates(o) ? `<p class="os-dates">${os.dates(o)}</p>` : ''}` :
      `<p class="os-dates">${orders.length} đơn ${closed(data) ? 'liên quan' : 'cần đối chiếu'} · ${text(data.case.summary)}</p>`;
    const items = orderGroups(order => `${os.payments(order, single ? data.case.payment_roles : [])}${os.batches(order)}${os.sale(order)}`);
    const ledger = data.case.money_state === 'books_only' ? orderGroups(os.ledger) : '';
    return [
      ['summary', 'Hồ sơ', `${facts}${proof?.details || ''}<div class="os-split"><div class="os-left">${ledger}${items}</div>${Finora.views.accountantProposal.suggest(data, single ? o : null, hasBoard)}</div>`],
      ['finance', 'Đối chiếu', orderGroups(os.finance)],
      ['journey', 'Hành trình', single ? section('journey', 'Hành trình đơn', trail(data.journey || o.journey, data.stuck)) : orderGroups(os.journey)],
    ];
  }

  function guide(data) {
    const row = data.case;
    const hint = row.customer_money ? 'Xác định giao dịch gốc, lần thu thừa và số dư còn phải hoàn sau các lần hoàn trước.'
      : row.money_state === 'books_only' ? 'So bút toán với chứng từ. Lệch sổ cần đối chiếu kế toán trước khi xem xét dòng tiền.'
      : row.primary_code === 'COD_NOT_REMITTED' ? 'Kiểm tra vận đơn, lô thu hộ và báo có. Nếu hãng báo đã trả, yêu cầu mã lô và xác minh trước.'
      : row.money_state === 'in_transit' ? 'So ngày đến hạn với ngày chốt. Kiểm tra lại khi có sao kê mới.'
      : 'So từng đơn với bảng kê, phí thực tế và giao dịch ghi có tại ngân hàng.';
    const matches = (data.similar_cases || []).filter(row => row.outcome?.attribution);
    return `<section class="wm-guide"><b>Kiểm tra hồ sơ theo 3 bước</b><ol>
      <li>${hint} ${btn('section', 'Mở chứng từ', 'ac-ref', 'data-id="proof"')}${matches.length ? ' · Có ' + matches.length + ' hồ sơ tương tự đã có kết quả.' : ''}</li>
      <li>Kiểm tra điều khoản đúng kênh và thời hạn áp dụng. ${btn('section', 'Xem hợp đồng', 'ac-ref', 'data-id="policy"')}</li>
      <li>Đọc ghi chú, bổ sung chứng cứ còn thiếu rồi xem lại đề xuất trước khi ký. ${btn('section', 'Xem cách xử lý', 'ac-ref', 'data-id="plan"')}</li>
    </ol></section>`;
  }

  function render(data, active = 'summary', reading = 'standard') {
    if (closed(data) || stale(data) || data.case.refund_balance?.status === 'settled')
      data = {...data, proposal:null, report:null, form:null, approvals:[],
        status: DONE.includes(data.status) || isFollow(data) ? data.status : 'reopened'};
    const row = data.case,
      [icon, iconTone] = toneIcon(row);
    // Giữ nguyên các biểu mẫu trong DOM để không mất bản đang sửa khi đối chiếu chứng từ.
    const proof = settlementProof(data);
    const board = Finora.components.boards?.caseBoard(data, Finora.demoPrincipals, Finora.identity?.id, refs, proof) || '';
    const extra = newSections(data, !!board, proof);
    const changes = Finora.views.receipts?.balances(data, Finora.views.orderStatus?.fact(row.case_key)) || '';
    const unlinked = row.unlinked_refunds?.length ? `<aside class="ac-return">
      <b>Mã hoàn chưa gắn với lần thu</b><p>${text(row.summary)}</p>${refs(row.unlinked_refunds)}</aside>` : '';
    const context = returned(data) + transfer(data) + findingStep(data) + unlinked;
    if (extra) extra[0][2] = context + board + changes + extra[0][2];
    const explanation = data.proposal?.fallback_note && !data.proposal.policy_stale
      ? `<p class="ac-muted">Đề xuất chỉ dựa trên quy tắc. ${text(data.proposal.fallback_note)}</p>` : '';
    const review = explanation + Finora.components.decisionReview(data.proposal?.decision_review, esc) +
      (Finora.components.boards?.narrativeSources?.(data.proposal, data.report) || '');
    const adjustment = (data.proposal?.action_kind === 'book_correction' || row.money_state === 'books_only')
      && data.proposal && !DONE.includes(data.status) ? '<div data-adjustment></div>' : '';
    const sections = [
      ...(extra || [['summary', 'Hồ sơ', context + board + changes + summary(data) + review +
        (data.journey?.length ? section('journey', 'Hành trình đơn', trail(data.journey, data.stuck)) : '') +
        orderBlock(data)]]),
      ['policy', 'Hợp đồng', '<div class="pc-panel" data-policy></div>'],
      ['plan', 'Cách xử lý', context + adjustment + review + plan(data) + reviewBasis(data.proposal?.review_basis, data.proposal?.version) + (closed(data) ? history(data) :
        section('note', 'Ghi chú hôm nay', '<div data-note><p class="ac-muted">Đang tải…</p></div>', btn('note', '+ Đề nghị dùng lại', 'ac-ref')))],
      ['proof', 'Chứng từ', investigation(data)],
    ];
    if (reading === 'guided' && !closed(data)) sections[0][2] = guide(data) + sections[0][2];
    const asOf = row.as_of || Finora.data?.fixtures?.release?.asOf;
    return `<div class="rv-side-body ac-scroll" tabindex="0" aria-label="Hồ sơ đối soát">
      <header class="rv-side-head"><span class="tone-icon ${iconTone}">${ic(icon)}</span><div><h2>${text(row.title)}</h2><small>${row.store_name ? text(row.store_name) + ' · ' : ''}${text(row.partner_name || row.partner)} · ${caseName(row.case_key)} · ${caseStatus(data)}${asOf ? ` · Chốt ${date(asOf)}` : ''}${row.amount_at_stake_vnd != null && !verifyOnly(data) ? `<span class="ac-context-value"> · ${money(row.amount_at_stake_vnd)}</span>` : ''}${data.proposal ? ` · Bản ${text(data.proposal.version)}` : ''}</small></div>
      ${Finora.views.dossierExport && !Finora.accountantApi.isMock() ? '<button type="button" class="text-btn" data-cmd="export">Xuất hồ sơ</button>' : ''}
      ${extra ? '<button type="button" class="text-btn os-expand" data-cmd="expand">Mở rộng</button>' : ''}<button type="button" class="text-btn" data-cmd="back">Quay lại</button></header>
      <div class="ac-tabs" role="group" aria-label="Nội dung hồ sơ">
        ${sections.map(([key, name]) => `<button type="button" data-cmd="section" data-id="${key}" aria-pressed="${active === key}" aria-controls="ac-panel-${key}">${name}</button>`).join('')}
      </div>
      ${data.proposal?.policy_stale && !DONE.includes(data.status) ? '<p class="pc-warning">Điều khoản áp dụng đã thay đổi. Xem mục Hợp đồng rồi lập lại đề xuất trước khi ký.</p>' : ''}
      ${sections.map(([key, , body]) => `<div id="ac-panel-${key}" class="ac-panel" ${active === key ? '' : 'hidden'}>${body}</div>`).join('')}
    </div>
    <footer class="rv-side-foot">${(extra || verifyOnly(data)) && !data.case.cod_cleared && !isFollow(data) && !DONE.includes(data.status) && !waitsForOwner(data) ?
        `<div class="os-sign"><b>${decisionAmount(data)}</b><small>${caseName(row.case_key)} · ${signatureStatus(data)}</small></div>
        ${!data.proposal || ['open','reopened','rejected'].includes(data.status) ? btn('propose','Lập đề xuất','ac-primary ac-wide') :
          !data.proposal.policy_stale && Finora.views.accountantProposal.ready(data) ? btn('refund-preview', 'Xem phiếu xác minh', 'ac-primary ac-wide') : actions(data)}` : actions(data)}</footer>`;
  }

  function draftText(data) {
    const draft = data.proposal?.draft_package;
    if (!draft || ['open','reopened','rejected'].includes(data.status)) return data.form?.message;
    return draft.message || draft.body || data.form?.message;
  }
  function needsRevision(data, message) {
    return data.proposal?.draft_package && message && message.trim() !== (draftText(data) || '').trim();
  }

  // Mỗi lần ký chỉ áp dụng cho bản người dùng vừa xem và xác nhận.
  async function execute(request, merchantId, key, { me, message, saveOnly = false, reviewed, note = '', refundVerification } = {}) {
    const base = `/api/merchants/${encodeURIComponent(merchantId)}`,
      path = `${base}/cases/${encodeURIComponent(key)}`;
    const read = async () => {
      const current = await request(`${path}/workspace`);
      if (current.proposal?.policy_stale || (!saveOnly && current.proposal?.decision_review?.blocking))
        throw Object.assign(new Error('Cần xem lại đề xuất'), {code: 'review_blocked'});
      return current;
    };
    let data = await read();
    const requireFinding = () => {
      if (!saveOnly && unconfirmed(data)) throw Object.assign(new Error('Chưa xác nhận nguyên nhân'), {status: 409, code: 'confirmation_required'});
    };
    requireFinding();
    if (reviewed && (data.case.release_id !== reviewed.case.release_id ||
        data.status !== reviewed.status || data.proposal?.version !== reviewed.proposal?.version ||
        data.proposal?.proposal_id !== reviewed.proposal?.proposal_id || draftText(data) !== draftText(reviewed)))
      throw Object.assign(new Error('Hồ sơ đã thay đổi'), {status: 409});
    // Bộ dữ liệu mẫu có sẵn bản nháp nhưng chưa đưa vào luồng ký.
    const mockDraft = data.status === 'proposed' && Finora.accountantApi.isMock(path);
    if (!data.proposal || mockDraft || ['open', 'reopened', 'rejected'].includes(data.status)) {
      await request(`${path}/propose`, {});
      if (!saveOnly && !mockDraft) return 'recheck';
      data = await read();
      requireFinding();
    }
    const edited = message ?? draftText(data);
    const refund = data.proposal?.action_kind === 'refund' || (!data.proposal?.action_kind && data.case.customer_money);
    if (reviewed && !saveOnly && refund && data.status === 'awaiting_approval' &&
        (!refundVerification || refundVerification.release_id !== data.case.release_id))
      throw Object.assign(new Error('Chưa xác minh giao dịch hoàn'), {status: 400});
    if (needsRevision(data, edited)) {
      const revision = await request(`${path}/revise`, { version: data.proposal.version, message: edited });
      data = await read();
      if (data.proposal?.version !== revision.proposal?.version || data.proposal?.proposal_id !== revision.proposal?.proposal_id)
        throw Object.assign(new Error('Phiên bản đã đổi'), {status: 409});
    }
    if (saveOnly) return 'saved';
    if (!reviewed || reviewed.proposal?.version !== data.proposal.version ||
        reviewed.proposal?.proposal_id !== data.proposal.proposal_id ||
        reviewed.proposal?.decision_review?.verdict !== data.proposal.decision_review?.verdict)
      return 'recheck';
    if (data.status === 'awaiting_approval' && !signed(data).some((row) => row.actor === me)) {
      const { proposal_id, version } = data.proposal;
      await request(`${base}/proposals/${encodeURIComponent(proposal_id)}/approve`,
        { version, note, ...(refundVerification && {refund_verification:refundVerification}) });
      data = await read();
      if (data.proposal?.version !== version || data.proposal?.proposal_id !== proposal_id ||
          data.case.release_id !== reviewed.case.release_id) throw Object.assign(new Error('Phiên bản đã đổi'), {status: 409});
    }
    if (data.status === 'approved') {
      const { proposal_id, version } = data.proposal;
      await request(`${path}/handoff`, {proposal_id, version});
      return 'done';
    }
    return data.status === 'awaiting_approval' ? 'sent' : 'noop';
  }

  Finora.views.accountantCase = {
    render,
    execute,
    draftText,
    lessonForm,
    letterForm,
    LESSON_SAYS,
    needsRevision,
    trail,
    text,
    money,
    date,
    chip,
    btn,
    label,
    amountLabel,
    caseName,
    toneIcon,
    refs,
    isFollow,
    required,
    signatureStatus,
    decisionAmount,
    closed,
    stale,
    unconfirmed,
    confirmedBy,
    waitsForOwner,
  };
})(window.Finora);
