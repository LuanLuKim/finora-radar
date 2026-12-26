/* Finora Radar. Số tiền luôn lấy từ backend, màn hình chỉ trình bày và gửi thao tác mô phỏng. */
(function (Finora) {
'use strict';

const { esc } = Finora.lib.format;
const TABS = { mei: 'Điều tra khiếu nại', insights: 'Dòng tiền', detect: 'Khoản cần xử lý', prevent: 'Thử thay đổi luật', work: 'Việc kế toán' };
const BUCKETS = {
  fee: 'Phí hợp lệ', refund: 'Hoàn khách hợp lệ', pending: 'Còn trong hạn',
  outstanding: 'Đối tác còn phải trả', unverified: 'Chưa đủ bằng chứng', received: 'Ngân hàng đã ghi Có',
};
const FIELDS = { fee: 'valid_fee_vnd', refund: 'valid_refund_vnd', pending: 'pending_vnd',
  outstanding: 'outstanding_vnd', unverified: 'unverified_vnd', received: 'verified_received_vnd' };
const REASONS = {
  WITHIN_DEADLINE: 'Chưa tới hạn chuyển tiền', SETTLEMENT_LATE: 'Quá hạn, chưa có lô quyết toán',
  FEE_OVERCHARGE: 'Phí trừ cao hơn hợp đồng', PARTNER_REPORTS_PAID_BANK_SILENT: 'Đối tác báo đã chi, sao kê chưa có',
  CONTRACT_FEE: 'Theo hợp đồng', COMPLETED_REFUND: 'Có chứng từ hoàn', BANK_CREDIT_ALLOCATED: 'Báo Có đã phân bổ',
  UNALLOCATED_BANK_CREDIT: 'Có báo Có chưa phân bổ', UNEXPLAINED_RESIDUAL: 'Còn khoản chưa giải thích được',
  RECEIPT_NOT_ALLOCATED: 'Tiền về theo lô chưa phân bổ', EXPECTATION_UNKNOWN: 'Thiếu căn cứ tính tiền phải nhận',
};
const VIOLATIONS = {
  OUTSIDE_SCOPE_CHANGED: 'Luật sửa cả giao dịch ngoài phạm vi thông báo', IN_SCOPE_MISSED: 'Luật bỏ sót giao dịch trong phạm vi',
  PREFIX_REMOVED_WRONGLY: 'Luật cắt mã sai số lần hoặc sai độ dài', AMBIGUOUS_PAIR_CHOSEN: 'Luật tự chọn khi có nhiều khoản ngang nhau',
};
const VERDICTS = { BLOCKED: ['Chặn', 'danger'], REVIEW_REQUIRED: ['Cần người duyệt', 'warn'], INCONCLUSIVE: ['Chưa kết luận được', 'warn'] };
const READERS = { live: ['SmartReader', 'good'], local: ['OCR Tesseract đọc từ ảnh', 'good'], fixture: ['Bản nhập sẵn, chưa qua OCR', 'warn'] };
const AI_NOTES = { MODEL_OFF: 'AI đang tắt trên máy chủ. Gợi ý theo quy tắc vẫn dùng được.', NOTHING_READ: 'Hãy mở ít nhất một chứng từ trước khi hỏi AI.',
  MODEL_NOT_CONFIGURED: 'Máy chủ chưa cấu hình mô hình AI.', MODEL_UNAVAILABLE: 'Mô hình AI không trả lời. Gợi ý theo quy tắc vẫn dùng được.',
  MALFORMED_ANSWER: 'AI trả lời sai định dạng nên đã bị loại.' };
const STATUS = { OPEN: 'Đang mở', WAITING_EVIDENCE: 'Chờ chứng từ' };
const PAIR = { PAIRED: 'Đã ghép', UNPAIRED: 'Chưa ghép', AMBIGUOUS: 'Mơ hồ, giữ lại', UNKNOWN: 'Chưa xác định' };
const ORDER_LIMIT = 12;

const vnd = n => Number.isSafeInteger(n) ? `${n.toLocaleString('vi-VN')} ₫` : 'Chưa xác định';
const day = value => /^\d{4}-\d{2}-\d{2}/.test(value || '') ? value.slice(0, 10).split('-').reverse().join('/') : 'chưa có';
const why = code => REASONS[code] || code;
const tag = (text, tone = 'neutral') => `<span class="va-tag va-${tone}">${esc(text)}</span>`;
const CLAIMS = { PSP_RECORDED: 'Đối tác đã ghi nhận chuyển', MERCHANT_RECEIVED: 'Ngân hàng đã nhận tiền của đơn',
  AMOUNT_CORRECT: 'Số tiền đúng hợp đồng', READY_TO_RESOLVE: 'Có thể đề nghị giải quyết' };
const PROOF = { VERIFIED: ['Đủ bằng chứng', 'good'], SUPPORTED: ['Mới có một phía', 'warn'], INSUFFICIENT: ['Chưa đủ', 'warn'],
  CONFLICTING: ['Chứng từ mâu thuẫn', 'danger'], UNAVAILABLE: ['Nguồn đang thiếu', 'warn'] };
const GAPS = { CALENDAR_MISSING: 'chưa có lịch làm việc', TERMS_CONFLICT: 'hai điều khoản mâu thuẫn', TERMS_MISSING: 'không có điều khoản áp dụng' };
const RECORDS = { sales_orders: 'Đơn bán', payments: 'Giao dịch ở cổng thanh toán', settlements: 'Lô quyết toán', settlement_lines: 'Dòng quyết toán',
  bank_statement: 'Báo Có ngân hàng', refunds: 'Phiếu hoàn tiền', contracts: 'Biểu phí hợp đồng' };
const records = order => order.why.nodes.filter(n => RECORDS[n.kind]);
const proof = status => tag(...(PROOF[status] || [status || 'không còn', 'neutral']));
const signed = value => Number.isSafeInteger(value) && value > 0 ? `+${vnd(value)}` : vnd(value);
const fresh = (shop, tab = 'mei') => ({ shop, tab, mei: Finora.views.complaints.fresh(), data: null, error: '', open: '', busy: false, notice: null, preview: null,
  wide: false, plans: {}, files: {}, confirmed: {}, retry: null, ai: {}, readError: null,
  proofs: {}, removed: {}, dropped: '', scenario: null, terms: {}, termsError: '' });

let model = fresh(''), root = null, token = 0;

function summary(flow) {
  const gap = Number.isSafeInteger(flow.gross_order_vnd) && Number.isSafeInteger(flow.verified_received_vnd)
    ? flow.gross_order_vnd - flow.verified_received_vnd : null;
  const row = key => `<li><button type="button" class="va-line" data-va="bucket:${key}" aria-expanded="${model.open === key}">
      <span>${BUCKETS[key]}</span><strong>${vnd(flow[FIELDS[key]])}</strong></button>${model.open === key ? details(flow, key) : ''}</li>`;
  return `<div class="va-bridge">
      <div><span>Bán hàng ghi nhận</span><strong>${vnd(flow.gross_order_vnd)}</strong></div>
      <div><span>Ngân hàng đã nhận</span><strong>${vnd(flow.verified_received_vnd)}</strong></div>
      <div class="va-gap"><span>Chênh lệch cần giải thích</span><strong>${vnd(gap)}</strong></div>
    </div>
    ${flow.is_complete ? '' : `<p class="va-note va-warn" role="status">Báo cáo chưa đủ dữ liệu: ${flow.reason_codes.map(c => esc(why(c))).join(', ') || 'chưa rõ lý do'}.</p>`}
    <p><a class="va-button" href="#policy-sources">Nhập thêm tệp bán hàng, cổng thanh toán hoặc sao kê</a></p>
    <h3>Khoản chênh gồm những gì</h3>
    <ul class="va-list">${['fee', 'refund', 'pending', 'outstanding', 'unverified'].map(row).join('')}</ul>
    <dl class="va-facts"><div><dt>Phải nhận sau phí và hoàn</dt><dd>${vnd(flow.expected_net_vnd)}</dd></div>
      <div><dt>Tổn thất đã xác nhận</dt><dd>${vnd(flow.confirmed_loss_vnd)}</dd></div>
      <div><dt>Phải hoàn khách</dt><dd>${vnd(flow.customer_payable_vnd)}</dd></div>
      <div><dt>Báo Có chưa phân bổ</dt><dd>${vnd(flow.unallocated_vnd)}</dd></div></dl>
    <ul class="va-list">${row('received')}</ul>`;
}

function details(flow, key) {
  const stores = new Map();
  for (const item of flow.breakdown.filter(r => r.bucket === key && r.amount_vnd !== 0)) {
    const store = item.store_id || 'Chưa rõ cửa hàng';
    if (!stores.has(store)) stores.set(store, []);
    stores.get(store).push(item);
  }
  if (!stores.size) return '<p class="va-note">Không có khoản nào trong nhóm này.</p>';
  return `<div class="va-detail">${[...stores].sort().map(([store, rows]) => {
    const total = rows.every(r => Number.isSafeInteger(r.amount_vnd)) ? rows.reduce((s, r) => s + r.amount_vnd, 0) : null;
    const more = rows.length - ORDER_LIMIT;
    return `<section><h4>${esc(store)} <span>${vnd(total)}</span></h4><ul>${rows.slice(0, ORDER_LIMIT).map(r => `<li>
        <span>${esc(r.order_id || r.batch_id)}</span><span>${esc(why(r.reason))}</span><strong>${vnd(r.amount_vnd)}</strong>
        <small>${r.evidence_ids.map(esc).join(', ')}</small></li>`).join('')}</ul>
      ${more > 0 ? `<p class="va-note">Còn ${more} đơn khác, đã tính vào tổng.</p>` : ''}</section>`;
  }).join('')}</div>`;
}

function planView(id) {
  const plan = model.plans[id];
  if (!plan) return `<button type="button" class="va-button" data-va="plan:${esc(id)}">Cần xem gì tiếp?</button>`;
  const read = plan.read.map(r => `<li>${esc(r.title)}: <strong>${esc(r.content)}</strong> (${r.origin === 'synthetic' ? 'mô phỏng' : esc(r.origin)})</li>`).join('');
  const next = plan.next ? `<p><strong>${esc(plan.next.title)}</strong>. ${esc(plan.next.reason)}.</p>
      <button type="button" class="va-button" data-va="read:${esc(id)}">Mở chứng từ này</button>` :
    `<p>${plan.stop_reason === 'ENOUGH_EVIDENCE' ? 'Đã đủ căn cứ phân biệt.' : 'Chưa đủ căn cứ để kết luận.'}</p>`;
  return `<div class="va-plan"><h4>Chứng từ nên xem</h4>${read ? `<ul>${read}</ul>` : ''}${next}
    <p class="va-note">Giả thuyết còn lại: ${plan.open_hypotheses.map(h => esc(h.text)).join('; ') || 'không có'}. Chi phí tính bằng đơn vị mô phỏng.${plan.restricted_exists ? ' Có nguồn ngoài quyền của bạn.' : ''}</p>${aiView(id, plan)}</div>`;
}

function proofView(id) {
  const found = model.proofs[id];
  if (!found) return `<button type="button" class="va-button" data-va="proof:${esc(id)}">Đủ bằng chứng chưa?</button>`;
  return `<div class="va-plan"><h4>Từng kết luận đã đủ bằng chứng chưa</h4>${found.orders.map(order => `<section><h4>${esc(order.order_id)}</h4><ul>${
    Object.entries(CLAIMS).map(([key, label]) => { const c = order.claims[key];
      return `<li>${label}: ${proof(c.status)}${c.next_action ? ` ${esc(c.next_action)}.` : ''}</li>`; }).join('')}</ul>
    <details${model.dropped === order.order_id ? ' open' : ''}><summary>Dựa trên ${records(order).length} chứng từ</summary><ul>${records(order).map(n => `
      <li>${RECORDS[n.kind]} <code>${esc(n.id.split(':').slice(1).join(':'))}</code> <button type="button" class="va-button" data-va="drop:${esc(order.order_id)}:${esc(n.id)}" ${model.busy ? 'disabled' : ''}>Nếu chứng từ này bị rút?</button>${model.dropped === order.order_id ? dropView(model.removed[n.id]) : ''}</li>`).join('')}</ul>
      ${order.why.complete ? '' : '<p class="va-note">Danh sách chưa đầy đủ.</p>'}</details></section>`).join('')}
    ${found.orders_total > found.orders.length ? `<p class="va-note">Còn ${found.orders_total - found.orders.length} đơn khác.</p>` : ''}</div>`;
}

function dropView(r) {
  if (!r) return '';
  return `<p>${tag('Mô phỏng', 'warn')} ${r.changed.length ? `${r.changed.length} kết luận đổi:` : 'Không kết luận nào đổi.'}</p>
    <ul>${r.changed.map(c => `<li>${esc(c.order_id)}, ${esc(CLAIMS[c.claim_id])}: ${proof(c.before)} → ${proof(c.after)}</li>`).join('')}</ul>
    <p class="va-note">Đọc ${r.rows_read} dòng thay vì ${r.full_rows_read}. ${r.equals_full_scan ? 'Kết quả trùng với tính lại toàn bộ.' : 'Kết quả lệch với tính lại toàn bộ, không dùng được.'}</p>`;
}

function aiView(id, plan) {
  if (!plan.read.length) return '';
  const ai = model.ai[id], names = new Map(plan.read.map(r => [r.evidence_id, r.title])), open = new Set(plan.open_hypotheses.map(h => h.id));
  if (!ai) return `<button type="button" class="va-button" data-va="ai:${esc(id)}" ${model.busy ? 'disabled' : ''}>Hỏi AI về chứng từ đã mở</button>`;
  return `<h4>AI gợi ý ${tag('Chỉ để tham khảo', 'warn')}</h4>${ai.reason ? `<p>${esc(AI_NOTES[ai.reason] || 'AI chưa trả lời được.')}</p>` :
    ai.suggestions.length ? `<ul>${ai.suggestions.map(s => `<li><strong>${esc(ai.names[s.hypothesis_id] || s.hypothesis_id)}</strong>${open.has(s.hypothesis_id) ? '' : ` ${tag('Quy tắc đã loại', 'danger')}`}. ${esc(s.reason)} <small>Căn cứ: ${s.evidence_ids.map(e => esc(names.get(e) || e)).join(', ')}</small></li>`).join('')}</ul>` :
    '<p>AI thấy chứng từ chưa đủ để gợi ý.</p>'}
    <p class="va-note">${ai.model ? `Mô hình ${esc(ai.model)}. ` : ''}${ai.rejected ? `Đã loại ${ai.rejected} gợi ý dẫn sai nguồn. ` : ''}Quy tắc quyết định kết luận, AI không sửa số tiền.</p>`;
}

function incidents(data) {
  const older = data.cases.filter(c => c.release_id !== data.release_id);
  const past = older.length ? `<h3>Hồ sơ lập trên dữ liệu cũ</h3><p class="va-note">Dữ liệu đã được bổ sung sau khi lập. Hãy xem lại trước khi kết luận.</p>
    <ul class="va-list">${older.map(c => `<li class="va-incident">${esc(c.title)} <strong>${vnd(c.amount_vnd)}</strong> ${tag('Cần xem lại', 'warn')} ${esc(c.case_id)}</li>`).join('')}</ul>` : '';
  if (!data.incidents.length) return `<p class="va-note">Không có khoản nào cần xử lý.</p>${past}`;
  const cases = new Map(data.cases.filter(c => c.release_id === data.release_id).map(c => [c.incident_id, c]));
  return data.incidents.map(item => {
    const found = cases.get(item.incident_id), file = found && model.files[found.case_id];
    return `<article class="va-incident"><header><h3>${esc(item.title)}</h3><strong>${vnd(item.amount_vnd)}</strong></header>
      <p>${esc(why(item.reason))}. ${item.order_ids.length} đơn: ${item.order_ids.map(esc).join(', ')}${item.batch_id ? `, lô ${esc(item.batch_id)}` : ''}. Hạn gồm ân hạn: ${day(item.due_with_grace)}.</p>
      ${item.missing_evidence.length ? `<p>Còn thiếu: ${item.missing_evidence.map(e => esc(e.title)).join(', ')}.</p>` : ''}
      ${found ? `<p>${tag(STATUS[found.status] || found.status, 'info')} Hồ sơ ${esc(found.case_id)} <button type="button" class="va-button" data-va="case:${esc(found.case_id)}">Xem hồ sơ</button></p>` :
        `<button type="button" class="va-button va-primary" data-va="open:${esc(item.incident_id)}" ${model.busy ? 'disabled' : ''}>Lập hồ sơ tra soát</button>`}
      ${file ? caseView(file) : ''}${item.batch_id ? planView(item.incident_id) : ''}${proofView(item.incident_id)}</article>`;
  }).join('') + past;
}

function caseView(file) {
  const p = file.review_preview;
  return `<div class="va-plan"><p>Tạo lúc ${esc(file.created_at.slice(0, 16).replace('T', ' '))} UTC, người nhận ${esc(file.assignee_id)}.</p>
    ${p ? `<p>${tag('Mô phỏng', 'warn')} ${esc(p.reason)}. Đề nghị xem xét lại hồ sơ, hệ thống không tự đóng.</p>
      <table><thead><tr><th>Chỉ tiêu</th><th>Báo cáo gốc</th><th>Mô phỏng</th></tr></thead><tbody>${[
        ['Ngân hàng đã nhận', 'verified_received_vnd'], ['Chưa đủ bằng chứng', 'unverified_vnd'], ['Còn trong hạn', 'pending_vnd'],
        ['Đối tác còn phải trả', 'outstanding_vnd'], ['Phải nhận', 'expected_net_vnd']].map(([label, key]) =>
        `<tr><td>${label}</td><td>${vnd(p.original[key])}</td><td>${vnd(p.simulated[key])}</td></tr>`).join('')}</tbody></table>` : ''}</div>`;
}

function prevent(data) {
  const n = model.notice, labels = { partner_id: 'Đối tác', rail: 'Kênh', prefix: 'Tiền tố', effective_from: 'Từ ngày', effective_to: 'Đến ngày' };
  const steps = !n ? data.notices.map(item => `<button type="button" class="va-button va-primary" data-va="notice:${esc(item.sample_id)}" ${model.busy ? 'disabled' : ''}>Đọc thông báo nhận ngày ${day(item.recorded_at)}</button>`).join('') || '<p class="va-note">Chưa có thông báo nào.</p>' : `
    <div class="va-columns"><section><h3>Trích đoạn ${tag(...(READERS[n.ocr_mode] || [n.ocr_mode, 'warn']))}</h3>
      <pre>${n.pages.map(p => esc(p.text)).join('\n')}</pre>${Number.isFinite(n.pages[0]?.confidence) ? `<p class="va-note">Độ tin cậy trung bình của OCR: ${Math.round(n.pages[0].confidence * 100)}%. Hãy đối chiếu với ảnh gốc trước khi xác nhận.</p>` : ''}
      ${/^[A-Za-z0-9+/=]+$/.test(n.scan_png || '') ? `<details open><summary>Ảnh gốc</summary><img class="va-scan" src="data:image/png;base64,${n.scan_png}" alt="Ảnh thông báo gốc của đối tác"></details>` : ''}</section>
    <section><h3>Phạm vi cần bạn xác nhận</h3><form data-va-form>${Object.entries(labels).map(([key, label]) => `
      <label>${label}<input name="${key}" ${key.startsWith('effective') ? 'type="date"' : 'maxlength="40"'} value="${esc(model.confirmed[key] ?? n.parsed.fields[key] ?? '')}" ${key === 'effective_to' ? '' : 'required'}></label>`).join('')}
      <label class="va-check"><input type="checkbox" name="wide" ${model.wide ? 'checked' : ''}> Thử luật rộng hơn: bỏ điều kiện kênh</label>
      <button class="va-button va-primary" ${model.busy ? 'disabled' : ''}>Xác nhận phạm vi và chạy thử</button></form></section></div>`;
  const failed = model.readError && !n ? `<div class="va-note va-danger" role="alert">${esc(model.readError.text)} <button type="button" class="va-button" data-va="typed:${esc(model.readError.id)}">Dùng bản nhập sẵn</button></div>` : '';
  return failed + steps + (model.preview ? result(model.preview) : '') + termsView();
}

function termsView() {
  const t = { partner: 'P01', rail: 'CARD', from: '2026-11-01', bps: '', days: '', ...model.terms }, r = model.scenario;
  const cell = (label, key, format = vnd) => `<tr><td>${label}</td><td>${format(r.baseline[key])}</td><td>${format(r.scenario[key])}</td><td>${signed(r.delta[key])}</td></tr>`;
  return `<section><h3>Thử đổi phí hoặc hạn trả tiền</h3><form data-va-form="terms" class="va-terms">
      <label>Đối tác<input name="partner" required maxlength="40" value="${esc(t.partner)}"></label>
      <label>Kênh<input name="rail" required maxlength="40" value="${esc(t.rail)}"></label>
      <label>Áp dụng từ<input type="date" name="from" required value="${esc(t.from)}"></label>
      <label>Phí mới (100 = 1%)<input type="number" name="bps" min="0" max="10000" step="1" value="${esc(t.bps)}"></label>
      <label>Trả sau mấy ngày làm việc<input type="number" name="days" min="0" max="60" step="1" value="${esc(t.days)}"></label>
      <button class="va-button va-primary" ${model.busy ? 'disabled' : ''}>Xem tác động</button></form>
    ${model.termsError ? `<p class="va-note va-danger" role="alert">${esc(model.termsError)}</p>` : ''}
    ${!r ? '' : r.status !== 'OK' ? `<p class="va-note va-warn" role="status">Thiếu căn cứ để tính: ${r.problems.map(p => `${esc(GAPS[p.code] || p.code)} (${p.order_ids.length} đơn)`).join(', ')}.</p>` : `
      <div class="va-result" aria-live="polite"><h4>${r.changed_orders}/${r.orders} đơn thay đổi ${tag('Mô phỏng', 'warn')}</h4>
      <table><thead><tr><th>Chỉ tiêu</th><th>Hiện tại</th><th>Phương án thử</th><th>Chênh</th></tr></thead><tbody>
        ${cell('Phí', 'fee_vnd')}${cell('Phải nhận sau phí và hoàn', 'net_vnd')}${cell('Đã tới hạn', 'due_vnd')}${cell('Chưa tới hạn', 'not_due_vnd')}
        <tr><td>Ngân hàng đã ghi nhận</td><td>${vnd(r.bank_recorded_vnd)}</td><td>${vnd(r.bank_recorded_vnd)}</td><td>${vnd(0)}</td></tr></tbody></table>
      <p class="va-note">${r.assumptions.map(esc).join(' ')}${r.orders_left_out ? ` ${r.orders_left_out} đơn chưa đủ căn cứ nên không tính.` : ''} Mã ${esc(r.scenario_id)}.</p></div>`}</section>`;
}

function result(r) {
  const [label, tone] = VERDICTS[r.verdict] || [r.verdict, 'neutral'], probe = r.counterexample;
  const sample = r.changed_without_finding[0] || r.changed_ids[0];
  return `<section class="va-result" aria-live="polite"><h3>Kết quả thử ${tag(label, tone)} ${tag('Mô phỏng', 'warn')}</h3>
    <dl class="va-facts"><div><dt>Đơn phải tính lại</dt><dd>${r.touched_ids.length}/${r.work.orders_total}</dd></div>
      <div><dt>Đơn đổi kết luận</dt><dd>${r.changed_ids.length}</dd></div>
      <div><dt>Trước đó không có cảnh báo</dt><dd>${r.changed_without_finding.length}</dd></div>
      <div><dt>Tiền vẫn còn mở, gồm khoản chưa đủ bằng chứng</dt><dd>${vnd(r.residual.receivable_vnd)}</dd></div></dl>
    ${sample ? `<p>Ví dụ ${esc(sample)}: ${esc(PAIR[r.before[sample].status])} → ${esc(PAIR[r.after[sample].status])}. Ghép đúng mã không xóa khoản tiền còn thiếu.</p>` : ''}
    <p>Chạy trên lịch sử: ${r.history.passes_history ? 'không thấy khác biệt với thông báo' : `${r.history.different_ids.length} đơn khác với thông báo`}. ${r.work.full_scan_equal ? 'Kết quả chọn lọc trùng với tính toàn bộ.' : 'Kết quả chọn lọc lệch với tính toàn bộ, không dùng được.'}</p>
    ${probe.violation ? `<div class="va-plan"><h4>Phản ví dụ sau ${probe.cases} ca thử</h4><p>${esc(VIOLATIONS[probe.violation.code] || probe.violation.code)}. Mã đúng <code>${esc(probe.violation.expected)}</code>, luật cho ra <code>${esc(probe.violation.actual)}</code>.</p>
      <table><thead><tr><th>Phía</th><th>Đối tác</th><th>Kênh</th><th>Mã</th><th>Ngày</th></tr></thead><tbody>${probe.input_rows.map(x => `<tr><td>${x.side === 'partner' ? 'Đối tác' : 'Cửa hàng'}</td><td>${esc(x.partner_id)}</td><td>${esc(x.rail)}</td><td><code>${esc(x.code)}</code></td><td>${day(x.day)}</td></tr>`).join('')}</tbody></table></div>` :
      `<p>Không tìm thấy lỗi trong ${probe.cases} ca thử. Vẫn cần người duyệt.</p>`}
    <p class="va-note">${r.limits.map(esc).join(' ')} Mã phiên ${esc(r.run_id)}.</p></section>`;
}

function accounting() {
  const board = model.board;
  if (!board) return '<p role="status">Đang tải việc kế toán…</p>';
  const labels = { wait: 'Chưa đến hạn', missing_source: 'Thiếu nguồn', investigate: 'Cần xác minh',
    review: 'Chờ duyệt', review_change: 'Kiểm tra thay đổi', reassess: 'Đã mở lại', verify_outcome: 'Xác minh kết quả',
    quarantine: 'Cách ly', matched: 'Đã khớp' };
  const rows = [...board.pending.map(p => ({ key:p.key, job:p, packet:p })),
    ...board.cases.map(c => ({ key:c.publication?.key || {business_id:c.case.external_case_id},
      caseId:c.result ? c.case_id : null, packet:c.publication || {}, job:c.work, recipient:c.work.recipient }))];
  return `<h3>Việc kế toán (${rows.length})</h3>
    <button class="va-button" data-va="tab:work">Tải lại</button>
    ${board.can_run ? '<button class="va-button" data-va="early">Đối soát sớm</button>' : ''}
    <ul class="va-list">${rows.map(({key,job,packet,recipient,caseId}) => `<li><details${caseId && model.dossier?.case_id === caseId ? ' open' : ''}>
      <summary>${esc(key.business_id)} · ${esc(labels[job.action] || job.action)} · ${job.open_vnd == null ? 'Chưa có' : vnd(job.open_vnd)}</summary>
      <p>Kỳ ${esc(key.origin_period || 'chưa có')} · Bản ${esc(String(packet.revision ?? 'chưa có'))} · Phụ trách ${esc(recipient || 'nhóm kế toán')}</p>
      <p>Hạn ${day(packet.due_at)} · Xét lại ${day(job.check_at || packet.next_check_at)}</p>
      ${(job.missing || []).map(s=>esc(s === 'bank_statement' ? 'Sao kê ngân hàng' : RECORDS[s] || s)).join(', ')}
      ${job.question ? `<p>${esc(typeof job.question === 'string' ? job.question : job.question.text || '')}</p>` : ''}
      ${(packet.alternatives || []).map(a=>`<p>${a.review_only ? 'Chưa phân bổ' : 'Cần xác minh'} · ${esc(a.row_id || '')} ${a.review_only ? signed(a.delta_vnd) : ''}</p>`).join('')}
      ${caseId ? `<button class="va-button" data-va="dossier:${esc(caseId)}">Hồ sơ điều tra</button>` : ''}
      ${caseId && model.dossier?.case_id === caseId ? handoff(model.dossier) : ''}
    </details></li>`).join('')}</ul>`;
}

function handoff(file) {
  const {next,question} = file.plan;
  return `<section aria-label="Hồ sơ điều tra">
    ${next ? `<p><strong>Chứng từ cần lấy</strong> · ${esc(next.title)}</p>` : ''}
    ${question ? `<p><strong>Hỏi ${esc(question.owner)}</strong> · ${esc(question.text)}</p>` : ''}
    <pre style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(file.text)}</pre>
  </section>`;
}

async function refreshWork(early = false) {
  model.dossier = null;
  const mine = token, shop = model.shop;
  model.busy = true; draw();
  try {
    if (early) await Finora.api.request(`/api/merchants/${encodeURIComponent(shop)}/reconciliations/run`,
      {method:'POST',payload:{run:true}});
    const board = await Finora.api.request(path(shop,'/discrepancies'));
    if (mine !== token || shop !== model.shop) return;
    if (board.merchant_id !== shop || board.release_id !== model.data.release_id) return load();
    model.board = board;
  } catch (err) {
    if (mine === token) model.error = message(err);
  } finally {
    if (mine === token) { model.busy = false; draw(); }
  }
}

function body() {
  if (model.error) return `<div class="va-note va-danger" role="alert">${esc(model.error)} <button type="button" class="va-button" data-va="reload">Tải lại</button></div>`;
  if (!model.data) return '<p class="va-note" role="status">Đang tải báo cáo…</p>';
  const d = model.data;
  const about = ['mei','work'].includes(model.tab) ? '' : `<p class="va-note">Số liệu chốt ${day(d.cashflow.as_of)}, kỳ ${day(d.cashflow.period_start)} đến ${day(d.cashflow.period_end)}, ${d.cashflow.orders} đơn. ${tag(d.source_mode === 'synthetic' ? 'Dữ liệu mô phỏng' : d.source_mode, 'warn')}</p>`;
  return `<div class="va-tabs" role="tablist">${Object.entries(d.work_only ? {work:TABS.work} : TABS).map(([key, label]) => `<button type="button" role="tab" aria-selected="${model.tab === key}" data-va="tab:${key}">${label}</button>`).join('')}</div>
    ${about}<div role="tabpanel" aria-label="${TABS[model.tab]}">${model.tab === 'work' ? accounting() : model.tab === 'mei' ? Finora.views.complaints.html(model.mei, model.busy) : model.tab === 'insights' ? summary(d.cashflow) : model.tab === 'detect' ? incidents(d) : prevent(d)}</div>
    ${d.runs.length && model.tab !== 'mei' ? `<details class="va-history"><summary>Các lần chạy thử (${d.runs.length})</summary><ul>${d.runs.map(r => `<li><button type="button" class="va-button" data-va="run:${esc(r.run_id)}">${esc(r.run_id)}</button> ${esc((VERDICTS[r.verdict] || [r.verdict])[0])}${r.is_current ? '' : ' (phiên dữ liệu cũ)'}</li>`).join('')}</ul></details>` : ''}`;
}

const render = () => '<section class="vnpt-assurance"><header><h1>Finora</h1><p>Truy tận gốc. Hỏi vừa đủ.</p></header><div data-assurance></div></section>';
function draw() { if (root) root.innerHTML = body(); }

const path = (shop, tail) => `/api/merchants/${encodeURIComponent(shop)}/assurance${tail}`;
const message = error => error.status === 409 || /vừa thay đổi|409/.test(error.message)
  ? 'Dữ liệu đã đổi sang phiên khác. Hãy tải lại rồi thao tác lại.' : error.detail || error.message || 'Không kết nối được máy chủ.';

// An answer is used only while the same shop, release and screen are still open.
async function ask(tail, options, apply, failed) {
  const mine = token, shop = model.shop, release = model.data?.release_id;
  model.busy = true; draw();
  try {
    const answer = await Finora.api.request(path(shop, tail), options);
    if (mine !== token || shop !== model.shop || release !== model.data?.release_id) return;
    apply(answer);
    if (Number.isInteger(answer.version) && model.data && options?.method === 'POST') model.data.version = answer.version;
  } catch (error) {
    if (mine !== token) return;
    if (failed) failed(error); else model.error = message(error);
  } finally {
    if (mine === token) { model.busy = false; draw(); }
  }
}

function send(tail, payload, apply, failed) {
  // The same click keeps its request id, so pressing again after a lost answer cannot write twice.
  const key = JSON.stringify([tail, payload]);
  if (model.retry?.key !== key) model.retry = { key, id: `ui-${globalThis.crypto.randomUUID()}`, version: model.data.version };
  const { id, version } = model.retry;
  return ask(tail, { method: 'POST', payload: { ...payload, release_id: model.data.release_id, expected_version: version, request_id: id } },
    answer => { model.retry = null; apply(answer); }, failed);
}

async function load() {
  const mine = ++token, shop = model.shop;
  try {
    const data = await Finora.api.request(path(shop, '/overview'));
    if (mine !== token || shop !== model.shop) return;
    if (data.merchant_id !== shop) throw new Error('Phản hồi không thuộc cửa hàng đang mở.');
    model.data = data; model.error = ''; model.busy = false;
    if (data.work_only) model.tab = 'work';
    if (model.tab === 'work') return refreshWork();
  } catch (error) {
    if (mine !== token) return;
    model.error = /404/.test(error.message) || error.status === 404 ? 'Finora Radar chưa được bật trên máy chủ.' : message(error);
  }
  draw();
  if (model.tab === 'mei' && !model.error) return complaints();
}

const complaints = () => ask('/mei', undefined, answer => { model.mei.data = answer; model.mei.error = ''; },
  error => { model.mei.error = message(error); });

const complaintTools = () => { const mine = token; return { m: model.mei, ask, send, draw, message, shop: model.shop, current: () => mine === token, refresh: complaints }; };

function act(action) {
  const [name, ...rest] = action.split(':'), id = rest.join(':');
  if (name === 'reload') { const tab = model.tab; model = fresh(model.shop, tab); draw(); return load(); }
  if (name === 'tab') model.tab = id;
  if (name === 'tab' && id === 'work') return refreshWork();
  if (name === 'early' && !model.busy) return refreshWork(true);
  if (name === 'bucket') model.open = model.open === id ? '' : id;
  if (name === 'tab' && id === 'mei' && !model.mei.data && !model.busy) return complaints();
  if (['tab', 'bucket'].includes(name)) return draw();
  if (model.busy) return;
  if (name === 'dossier') {
    const board = model.board;
    if (model.tab !== 'work' || !board?.cases.some(c => c.case_id === id && c.result)) return;
    model.dossier = null;
    return ask(`/discrepancies/${encodeURIComponent(id)}/dossier`, undefined, file => {
      if (board !== model.board || model.tab !== 'work') return;
      if (file.merchant_id !== model.shop || file.case_id !== id ||
          file.release_id !== board.release_id || file.version !== board.version) {
        model.error = 'Hồ sơ đã thay đổi. Hãy tải lại trước khi bàn giao.';
        return;
      }
      model.dossier = file;
    });
  }
  if (name === 'mei') return Finora.views.complaints.act(rest[0], rest.slice(1).join(':'), complaintTools());
  if (name === 'plan' || name === 'read') {
    const plan = model.plans[id], seen = plan ? [...plan.read.map(r => r.evidence_id), ...(plan.next ? [plan.next.evidence_id] : [])] : [];
    return ask(`/incidents/${encodeURIComponent(id)}/plan?seen=${encodeURIComponent(seen.join(','))}`, undefined, answer => { model.plans[id] = answer; delete model.ai[id]; });
  }
  if (name === 'ai') {
    const seen = model.plans[id].read.map(r => r.evidence_id);
    return ask(`/incidents/${encodeURIComponent(id)}/plan?seen=${encodeURIComponent(seen.join(','))}&model=1`, undefined,
      answer => { model.ai[id] = answer.model; });
  }
  if (name === 'proof') return ask(`/incidents/${encodeURIComponent(id)}/evidence`, undefined, answer => { model.proofs[id] = answer; });
  if (name === 'drop') {
    const record = rest.slice(1).join(':');
    model.dropped = rest[0];
    return ask(`/evidence/withdraw?row=${encodeURIComponent(record)}`, undefined, answer => { model.removed[record] = answer; });
  }
  if (name === 'case') return ask(`/cases/${encodeURIComponent(id)}`, undefined, answer => { model.files[id] = answer; });
  if (name === 'run') return ask(`/runs/${encodeURIComponent(id)}`, undefined, answer => {
    model.preview = { ...answer.report, run_id: answer.run_id }; model.tab = 'prevent'; });
  if (name === 'open') return send('/cases', { incident_id: id }, answer => { model.data.cases.push(answer); });
  if (name === 'notice' || name === 'typed') return send('/read-notice', { sample_id: id, ...(name === 'typed' && { typed_copy: true }) },
    answer => { model.notice = answer; model.confirmed = {}; model.readError = null; },
    error => { if (error.code === 'notice_unavailable') model.readError = { id, text: error.detail }; else model.error = message(error); });
}

function submit(form) {
  const values = Object.fromEntries(new FormData(form));
  if (form.dataset?.vaForm?.startsWith('mei')) return model.busy ? undefined : Finora.views.complaints.submit(form.dataset.vaForm, values, complaintTools());
  if (form.dataset?.vaForm === 'terms') {
    model.terms = values; model.scenario = null;
    model.termsError = values.bps || values.days ? '' : 'Hãy nhập phí mới hoặc số ngày mới.';
    if (model.termsError) return draw();
    return ask(`/scenario?${new URLSearchParams(values)}`, undefined, answer => { model.scenario = answer; },
      error => { model.termsError = error.status === 400 ? 'Không có hợp đồng nào khớp đối tác, kênh và ngày này.' : message(error); });
  }
  model.wide = !!values.wide; delete values.wide;
  model.confirmed = values;
  const confirmed = Object.fromEntries(Object.entries(values).filter(([, v]) => v));
  const candidate = model.wide ? { prefix: confirmed.prefix, partner_id: confirmed.partner_id, rail: null,
    effective_from: confirmed.effective_from, effective_to: confirmed.effective_to || null } : null;
  return send('/preview', { draft_id: model.notice.draft_id, confirmed, candidate }, answer => {
    model.preview = answer;
    model.data.runs.push({ run_id: answer.run_id, verdict: answer.verdict, is_current: true });
  });
}

function mount(node, shop = Finora.state.store.state.store, tab = 'mei') {
  root = node;
  model = fresh(shop, tab); // never show another shop's figures while loading
  node.addEventListener('click', event => {
    const target = event.target.closest('[data-va]');
    if (target) act(target.dataset.va);
  });
  node.addEventListener('submit', event => { event.preventDefault(); submit(event.target); });
  draw();
  return load();
}

Finora.views.assurance = { render, mount, act, submit, html: body, current: () => model };
})(window.Finora);
