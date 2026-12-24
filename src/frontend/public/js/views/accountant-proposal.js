(function (Finora) {
  'use strict';
  const { esc } = Finora.lib.format;
  const { ic } = Finora.components.ui;
  const { money, when } = Finora.views.orderStatus;
  const amountText = value => String(value).replace(/(?<![\d.,])\d{4,15}(?=\s*(?:đồng|đ|₫|VND)(?!\p{L}))/gu,
    digits => Number(digits).toLocaleString('vi-VN'));
  const passed = review => review?.verdict === 'pass' && !review.blocking;
  const decisions = {
    unknown: ['Chưa kiểm tra', 'Xem phiếu xác minh'],
    clear: ['Đã xác minh chưa yêu cầu hoàn', 'Xem đề nghị hoàn'],
    pending: ['Đã gửi, đang chờ', 'Xem phiếu theo dõi'],
    partial: ['Đã hoàn một phần', 'Kiểm tra số còn lại'],
    done: ['Cổng báo hoàn đủ', 'Xem điều kiện đóng'],
  };
  const ready = data => data.case.customer_money && !Finora.views.accountantCase.stale(data) &&
    !data.proposal?.policy_stale && !data.case.refund_balance?.pending_vnd && data.case.refund_balance?.status !== 'settled' &&
    (!data.proposal?.action_kind || data.proposal.action_kind === 'refund') &&
    data.case.refund_balance?.max_new_request_vnd !== 0 &&
    !data.proposal?.decision_review?.blocking && !['awaiting_confirmation','resolved','approved','no_action','handed_off','sent_simulated','awaiting_response'].includes(data.status)
    && !Finora.views.accountantCase.waitsForOwner(data);
  function refundable(o, data) {
    const balance = o?.refund_balance;
    if (balance?.status !== 'open' || balance.pending_vnd !== 0 || !balance.release_id ||
        !balance.transactions?.length || balance.max_new_request_vnd !== balance.remaining_vnd ||
        balance.remaining_vnd !== o.refund_due_vnd || !balance.transactions.every(t =>
          t.payment_id && t.provider_txn_id && Number.isSafeInteger(t.amount_vnd) && t.amount_vnd > 0) ||
        balance.transactions.reduce((sum,t) => sum + t.amount_vnd, 0) !== balance.remaining_vnd) return [];
    if (data && (data.case.case_key !== o.id || data.case.release_id !== balance.release_id ||
        data.case.refund_balance?.max_new_request_vnd !== balance.remaining_vnd ||
        data.proposal?.recoverable_vnd !== balance.remaining_vnd || data.proposal.amount_basis !== 'gross')) return [];
    return balance.transactions;
  }
  function question(o, data) {
    const blocked = !refundable(o, data).length;
    const marketplace = o.method_code === 'ESCROW';
    return `<fieldset class="os-choice"><legend>Đã có yêu cầu hoàn ${marketplace ? 'trên sàn' : 'qua cổng'} chưa?</legend>
      ${Object.entries(decisions).map(([id,[label]]) => `<label><input type="radio" name="refund-status" value="${id}"
        ${id === 'unknown' ? 'checked' : ''} ${id === 'clear' && blocked ? 'disabled' : ''}>${id === 'clear' && o.refund_balance?.settled_vnd ?
          'Đã kiểm tra, chưa yêu cầu hoàn phần còn lại' : marketplace && id === 'done' ? 'Sàn báo hoàn đủ' : label}</label>`).join('')}
      ${blocked ? '<p>Chưa khớp số tiền có thể hoàn với giao dịch gốc. Tải lại hồ sơ và kiểm tra chứng từ trước khi ký.</p>' : ''}</fieldset>`;
  }
  function adviceContent(data, order) {
    const { refs } = Finora.views.accountantCase;
    const p = data.proposal;
    const report = data.report;
    const ai = p?.source === 'ai';
    const {agentText, agentList} = Finora.components.boards;
    const checked = ai && passed(p.decision_review);
    const investigated = report?.source === 'ai' && passed(report.trace?.decision_review);
    const sources = values => refs((Array.isArray(values) ? values : []).filter(key => Object.hasOwn(data.evidence || {}, key)));
    const section = (title, body, references, open = false, tone = '') => `<details class="os-analysis ${tone}" ${open ? 'open' : ''}>
      <summary>${esc(title)}${ic('down')}</summary><div>${body}${references ? `<div class="ac-meta">${sources(references)}</div>` : ''}</div></details>`;
    const para = value => value ? `<p class="os-pre">${esc(amountText(value))}</p>` : '';
    const approved = value => value ? `<p class="os-pre">${agentText(value)}</p>` : '';
    const finding = investigated ? approved : para;
    const blocks = [];
    const sections = ai && Array.isArray(p.advisory_sections) ? p.advisory_sections.filter(s => s && typeof s.body === 'string' && s.body.trim() && typeof s.title === 'string' && s.title.trim()) : [];
    for (const [index, item] of sections.entries())
      blocks.push(section(item.title, checked ? approved(item.body) : para(item.body), item.refs, index === 0 && !p.board, 'os-agent'));
    const contradict = (report?.claims || []).filter(c => c.stance === 'contradicting');
    const hypotheses = report?.proposed_hypotheses || [];
    if (contradict.length || hypotheses.length) blocks.unshift(section('Điểm cần kiểm chứng',
      contradict.map(c => finding(c.statement) + sources([c.ref])).join('') +
      hypotheses.map(item => finding('Giả thuyết · ' + item.statement) + sources(item.refs)).join(''), null, true, 'os-conflict'));
    const questions = report?.questions_for_accountant || [];
    if (questions.length || report?.missing_data?.length) blocks.push(section('Cần bổ sung gì?',
      (investigated ? agentList(questions) : questions.map(para).join('')) + (report.missing_data || []).map(gap => finding([gap.what, gap.holder].filter(Boolean).join(' · '))).join(''), null, !sections.length));
    const additions = (p?.checklist_additions_vi || []).filter((_,idx) => p.narrative?.['checklist_additions_vi.' + idx]?.source === 'ai');
    if (additions.length) blocks.push(section('Kiểm tra bổ sung', checked ? agentList(additions) : additions.map(para).join('')));
    if (ai && p.rejected_vi?.length) blocks.push(section('Vì sao chưa chọn phương án khác?',
      checked ? agentList(p.rejected_vi.map(item => item.reason_vi)) : p.rejected_vi.map(item => para(item.reason_vi)).join('')));
    const trace = order?.journey?.filter(step => step.status === 'bad' || step.step === 'cash_drawer') || [];
    const first = order?.book_issues?.length ? order.journey.find(step => step.step === 'books') : trace[0];
    const support = (report?.claims || []).filter(c => c.stance === 'supporting');
    if (first || support.length) blocks.push(section('Căn cứ truy vết',
      (first ? `<b>${esc(first.label)}</b>${para(first.note)}` : '') +
        support.map(c => finding(c.statement) + sources([c.ref])).join(''), first?.refs));
    if (ai && p.narrative?.draft_message_vi?.source === 'ai' && p.draft_package?.body && !p.draft_package.message)
      blocks.push(section('Bản nháp AI', (checked ? approved(p.draft_package.body) : para(p.draft_package.body)) +
        '<button type="button" class="ac-btn" data-cmd="view-plan">Xem nội dung trong Cách xử lý</button>'));
    return blocks.length ? `<div class="os-review-list">${blocks.join('')}</div>` : '';
  }
  function nextCheck(c) {
    if (c.refund_balance?.pending_vnd) return 'Chờ kết quả từ kênh thanh toán ban đầu. Đối chiếu mã hoàn trên biên nhận mới với giao dịch gốc.';
    if (c.refund_balance?.status === 'unverified') return 'Xác minh giao dịch gốc và các yêu cầu hoàn trước khi xử lý tiền.';
    if (c.customer_money && c.refund_balance?.settled_vnd)
      return 'Đã ghi nhận hoàn một phần. Kiểm tra phần còn lại và mọi yêu cầu chưa có kết quả.';
    if (c.money_state === 'books_only') return 'Đối chiếu bút toán gốc với bảng kê. Lệch sổ chưa chứng minh cửa hàng thiếu tiền.';
    if (c.money_state === 'in_transit') return 'Khoản này còn trong hạn. Kiểm tra bảng kê và ghi có sau kỳ thanh toán.';
    return ({
      DUPLICATE_CAPTURE: 'So từng lần thu với mã đơn và số phải trả. Kiểm tra các lần hoàn trên kênh thanh toán ban đầu.',
      CANCEL_NOT_REFUNDED: 'Đối chiếu lần thu gốc, thời điểm hủy và trạng thái hoàn trên kênh thanh toán ban đầu.',
      COD_NOT_REMITTED: 'Kiểm tra vận đơn, bảng kê thu hộ và sao kê. Một lần chuyển tiền có thể gộp nhiều đơn.',
      PAYOUT_NETTING: 'Dòng phạt đã có trên bảng kê. Kiểm tra hợp đồng dùng giờ giao khách hay giờ bàn giao cho hãng.',
      FALSE_PAYMENT_SUCCESS: 'Đối chiếu nhật ký bán hàng và sao kê. Chưa yêu cầu khách trả lại khi chưa rõ trạng thái.',
      PARTIAL_PAYMENT: 'Kiểm tra các lần thanh toán và khoản giảm trừ đã duyệt trước khi xác nhận số còn thiếu.',
      CHARGEBACK: 'Kiểm tra thông báo ghi nợ và hạn phản hồi của ngân hàng trước khi chuẩn bị chứng từ.',
    })[c.primary_code] || 'Đối chiếu chứng từ gốc. Khi cần làm rõ nguyên nhân, mở mục Chứng từ để điều tra thêm.';
  }
  function suggest(data, o, hasBoard = false) {
    const c = data.case;
    const book = c.money_state === 'books_only';
    const refund = c.customer_money;
    const closed = Finora.views.accountantCase.closed(data);
    if (closed || c.refund_balance?.status === 'settled' || c.cod_cleared) {
      const status = c.refund_balance?.status === 'settled' ? 'Đã hoàn đủ cho khách' :
        c.cod_cleared ? 'Đã khớp tiền thu hộ' : 'Hồ sơ đã kết thúc';
      return `<div class="os-proposal"><div class="os-advice"><h3>${status}</h3>
        ${c.refund_balance?.status === 'settled' ? '<p>Không còn khoản phải hoàn. Khoản hoàn khách không làm tăng doanh thu.</p>' : ''}
        <button class="ac-btn" type="button" data-cmd="section" data-id="proof">Xem chứng từ và lịch sử</button></div></div>`;
    }
    if (Finora.views.accountantCase.stale(data)) data = {...data, proposal:null, report:null};
    const sent = ['handed_off','sent_simulated','awaiting_response'].includes(data.status);
    const title = sent ? 'Đã bàn giao mô phỏng' : c.title || 'Tình trạng hồ sơ';
    const why = sent ? 'Đang chờ chứng từ xác nhận kết quả.' :
      nextCheck(c);
    const partner = o?.partner_name || c.partner_name;
    const control = ready(data) && o && data.proposal && !['open','reopened','rejected'].includes(data.status);
    const proposal = sent || ['open','reopened','rejected'].includes(data.status) ? null : data.proposal;
    const isAi = proposal?.source === 'ai' &&
      (proposal.narrative?.rationale_vi?.source === 'ai' || proposal.advisory_sections?.length > 0);
    const explanation = isAi && proposal.narrative?.rationale_vi?.source === 'ai' ? proposal.rationale : null;
    const reason = explanation && passed(proposal.decision_review) ? Finora.components.boards.agentText(explanation) :
      esc(amountText(explanation || proposal?.rationale || why));
    const canPropose = !sent && !Finora.views.accountantCase.isFollow(data) && !Finora.views.accountantCase.waitsForOwner(data) && data.status !== 'approved';
    const disposition = {wait_and_recheck: 'Theo dõi và kiểm tra lại', no_action: 'Chưa cần can thiệp', request_data: 'Bổ sung chứng từ trước khi kết luận'};
    const headline = (!sent && !proposal ? 'Việc cần kiểm tra' : disposition[proposal?.action_kind]) || title;
    return `<div class="os-proposal">
      <div class="os-advice">${hasBoard ? '' : `<strong>${ic('spark')}${isAi ? 'Đề xuất AI' : proposal ? 'Đề xuất theo quy tắc' : 'Hồ sơ đối soát'}</strong>
      <h3>${esc(headline)}</h3>${explanation || !isAi ? `<p class="os-pre">${reason}</p>` : ''}
      ${!explanation && o?.refund_due_vnd && o.primary_code === 'DUPLICATE_CAPTURE' ? '<p>Lô có thể khớp sao kê dù khách bị thu hai lần.</p>' : ''}
      ${(c.recheck_on || o?.recheck_on) ? `<p>Kiểm lại ${when(c.recheck_on || o.recheck_on)}</p>` : ''}`}
      ${proposal?.fallback_note ? `<details><summary>Vì sao dùng quy tắc dự phòng?</summary>
        <p>${esc(proposal.fallback_note)} Finora dùng quy tắc dựa trên chứng từ. Bạn vẫn cần kiểm tra trước khi quyết định.</p></details>` : ''}
      ${Finora.components.decisionReview(proposal?.decision_review, esc)}
      ${Finora.components.boards?.narrativeSources?.(proposal, data.report) || ''}
      ${control ? '<button type="button" class="os-shortcut" data-cmd="jump-question">Đến câu hỏi xác minh ↓</button>' : ''}</div>
      ${adviceContent({...data,proposal}, o)}
      ${control ? question(o, data) : ''}
      <dl class="ac-dl"><dt>Phụ trách</dt><dd>${esc(data.assignment?.recipient_name || (refund ? 'Bộ phận thanh toán' : 'Kế toán cửa hàng'))}</dd>
      ${partner && !book ? `<dt>Đối chiếu với</dt><dd>${esc(partner)}</dd>` : ''}
      ${c.deadline ? `<dt>Hạn hồ sơ</dt><dd>${when(c.deadline)}</dd>` : !book && !o?.recheck_on ? '<dt>Hạn hồ sơ</dt><dd>Cần xác minh với đối tác</dd>' : ''}
      <dt>Điều kiện đóng</dt><dd>${refund ? 'Khớp mã hoàn, số tiền, giao dịch gốc và sổ.' : book ? 'Có bút toán mới và số dư đã khớp.' : 'Có chứng từ đối chiếu và kết quả được kiểm chứng.'}</dd></dl>
      <div class="os-advice-links">
      ${canPropose && proposal?.action_kind === 'request_data' && Finora.views.dailyWork && !Finora.accountantApi.isMock()
        ? `<button class="ac-btn" type="button" data-cmd="defer">${ic('clock')}${data.assignment ? 'Sửa lịch theo dõi' : 'Để theo dõi'}</button>` : ''}
      ${!sent && !data.report ? '<button class="ac-btn" type="button" data-cmd="run">Điều tra thêm</button>' : ''}
      ${!refund && !book ? '<button class="ac-btn" type="button" data-cmd="show-contract">Xem hợp đồng</button>' : ''}
      <button class="ac-btn" type="button" data-cmd="view-plan">Xem cách xử lý ${ic('arrow')}</button>
      ${canPropose && proposal && !proposal.decision_review?.blocking ? `<button class="ac-btn" type="button" data-cmd="propose">${ic('spark')}Lập đề xuất mới</button>` : ''}</div></div>`;
  }
  const txnField = index => index ? 'transaction-' + index : 'transaction';
  function verification(o, data, values) {
    const transactions = refundable(o, data);
    if (!transactions.length || transactions.some((t,i) => values[txnField(i)] !== t.provider_txn_id))
      throw Object.assign(new Error(), {policyMessage:'Kiểm tra lại từng giao dịch gốc và số tiền còn được hoàn.'});
    const reference = values.verification?.trim() || '';
    if (!/^[A-Za-z][A-Za-z0-9_-]{2,63}$/.test(reference) || !/[0-9]/.test(reference) ||
        /[0-9]{9}/.test(reference.replace(/[-_]/g,'')))
      throw Object.assign(new Error(), {policyMessage:'Nhập mã phiếu bắt đầu bằng chữ, có số và không chứa thông tin cá nhân. Ví dụ TS-12345.'});
    return {transactions, reference, release_id:o.refund_balance.release_id};
  }
  function preview(o, mode) {
    const net = money(o.refund_due_vnd);
    const receipts = o.payments.filter(p => ['success','partial','collected_by_carrier'].includes(p.status));
    const txns = receipts.map(p => esc(p.txn_ref || p.id));
    const parts = {
      unknown: `Nhờ bộ phận thanh toán kiểm tra ${txns.join(', ') || 'giao dịch gốc'} và các mã hoàn liên quan với ${esc(o.partner_name || 'đối tác')}. Ghi lại trạng thái và thời gian phản hồi trước khi lập yêu cầu hoàn.`,
      pending: 'Đối chiếu mã yêu cầu với giao dịch gốc. Ghi mã và ngày đối tác hẹn trong phiếu theo dõi. Tạm dừng yêu cầu mới.',
      partial: 'Chỉ nhập phần vừa xác minh sau ngày chốt. Tách khoản chờ xử lý và đối chiếu sao kê trước khi trình duyệt.',
      done: 'Kiểm tra mã hoàn đã thành công, giao dịch gốc, tổng số tiền và bút toán. Chờ dữ liệu mới xác nhận trước khi đóng hồ sơ.',
      clear: 'Xác nhận từng lần thu còn phải hoàn qua phương thức ban đầu. Chỉ ký khi đã kiểm tra chưa có yêu cầu hoàn cho phần này.',
    };
    const fields = {
      clear: `<div class="ac-sign-fields">${refundable(o).map((t,i) => `<label>${esc(t.payment_id)} · Hoàn ${money(t.amount_vnd)}
        <select required name="${txnField(i)}"><option value="">Chọn giao dịch gốc</option><option value="${esc(t.provider_txn_id)}">${esc(t.provider_txn_id)} · ${money(t.amount_vnd)}</option></select></label>`).join('')}
        <label>Mã phiếu tra soát<input required name="verification" maxlength="64" placeholder="Ví dụ TS-12345" autocomplete="off"></label></div>
        <p>Chỉ nhập mã phiếu, không nhập tên, số điện thoại hay thông tin người mua.</p>`,
      pending: '<label>Mã yêu cầu hoàn<input name="pending-id" required maxlength="80"></label><label>Ngày kiểm lại<input type="date" name="pending-date" required></label>',
      partial: `<label>Đã hoàn thêm sau ngày chốt (đ)<input type="number" min="0" max="${o.refund_due_vnd}" name="paid" value="0"></label>
        <label>Đang chờ xử lý (đ)<input type="number" min="0" max="${o.refund_due_vnd}" name="held" value="0"></label>
        <p data-remainder role="status">Chưa hoàn ${net}</p>`,
    };
    return `<div class="os-review">${mode === 'clear' ? '' : `<b>${esc(o.id)} · Phải hoàn ${net}</b>`}<p>${parts[mode]}</p>${fields[mode] || ''}
      ${mode !== 'clear' ? '<p>Phiếu dùng để đối chiếu, chưa thay đổi số liệu hoặc gửi yêu cầu hoàn.</p>' : ''}</div>`;
  }
  function previewFields(dialog, o, mode) {
    if (mode === 'partial') dialog.addEventListener('input', () => {
      const fields = dialog.querySelector('form').elements;
      const paid = fields.paid.valueAsNumber, held = fields.held.valueAsNumber;
      const balance = o.refund_due_vnd - paid;
      fields.held.setCustomValidity(held > balance ? 'Số đang chờ vượt phần chưa hoàn.' : '');
      dialog.querySelector('[data-remainder]').textContent = ![paid,held].every(n => Number.isSafeInteger(n) && n >= 0) || held > balance
        ? 'Kiểm tra lại số tiền. Tổng đã hoàn và đang chờ phải nằm trong khoản phải hoàn.'
        : `Chưa hoàn ${money(balance)} · Đang chờ ${money(held)} · Chưa yêu cầu ${money(balance - held)}. Chờ cập nhật chứng từ.`;
    });
  }
  Finora.views.accountantProposal = { adviceContent, suggest, decisions, preview, previewFields, ready, verification, refundable };
})(window.Finora);
