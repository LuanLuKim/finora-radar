import { esc, date } from './owner-ui.js';

const events = {
  settlement_date: 'ngày lập bảng kê', delivered_at: 'ngày giao khách',
  expected_payout_date: 'ngày dự kiến chuyển tiền', due_with_grace: 'ngày hết ân hạn',
};
const statuses = { pending: 'Chờ duyệt', approved: 'Đã duyệt', rejected: 'Đã từ chối', retired: 'Đã thu hồi' };
const causes = {
  PAYOUT_NETTING: 'Khoản phạt của sàn', COD_NOT_REMITTED: 'Tiền thu hộ chưa về',
  SETTLEMENT_LATE: 'Chậm quyết toán', CHARGEBACK: 'Tranh chấp thanh toán',
  PROVIDER_HOLD: 'Khoản tạm giữ', FEE_OVERCHARGE: 'Thu phí vượt mức', SHIPPING_OMITTED: 'Thiếu phí giao hàng',
};
export const cause = code => Object.hasOwn(causes, code) ? causes[code] : code;
export const validity = row => `Từ ${date(row.effective_from)} ${row.effective_to ? 'đến hết ' + date(row.effective_to) : '· chưa ấn định ngày kết thúc'}`;
export const channel = row => [row.provider_code, row.method_code, row.rail_code].filter(Boolean)
  .filter((value, index, values) => values.indexOf(value) === index).map(esc).join(' · ');

export function financialTerms(row) {
  const facts = row.financial_terms || row.origin?.financial_terms;
  if (!facts || !Object.keys(facts).length) return '';
  const fields = row.fields || row;
  const amount = n => Number(n).toLocaleString('vi-VN') + ' đ';
  const rate = n => (n / 100).toLocaleString('vi-VN') + '%';
  const strict = facts.waiver_operator === 'gt';
  const day = facts.payout_day_type === 'business' ? 'ngày làm việc' :
    facts.payout_day_type === 'calendar' ? 'ngày theo lịch' : 'chưa rõ cách đếm ngày';
  return `<div class="pc-reference">
    <b>Chỉ đối chiếu · không thay đổi biểu phí, lịch chuyển hay số tiền</b>
    <dl class="pc-facts">
      <dt>Hiệu lực</dt><dd>${fields.effective_from ? validity(fields) : 'Chưa rõ ngày bắt đầu'}</dd>
      ${fields.signed_on ? `<dt>Ngày ký</dt><dd>${date(fields.signed_on)}</dd>` : ''}
      ${facts.cod_fee_bps != null ? `<dt>Phí COD</dt><dd>${rate(facts.cod_fee_bps)}</dd>` : ''}
      ${facts.waiver_vnd != null ? `<dt>Ngưỡng miễn phí</dt><dd>${strict ? 'Trên' : 'Từ'} ${amount(facts.waiver_vnd)} (${strict ? 'không gồm' : 'gồm'} mức này)</dd>` : ''}
      ${facts.payout_days != null ? `<dt>Kỳ chuyển tiền</dt><dd>T+${esc(facts.payout_days)} ${day}</dd>` : ''}
      ${facts.return_flat_vnd != null ? `<dt>Phí hoàn</dt><dd>${amount(facts.return_flat_vnd)}</dd>` : ''}
      ${facts.return_fee_by_region ? '<dt>Phí hoàn</dt><dd>Cần bảng giá theo vùng</dd>' : ''}
      ${Object.entries(facts.return_fee_vnd || {}).map(([key, n]) => `<dt>Phí hoàn · ${esc(key)}</dt><dd>${amount(n)}</dd>`).join('')}
    </dl></div>`;
}

export function referenceCard(row) {
  return `<details class="pc-amendment">
    <summary>${row.store_name ? esc(row.store_name) + ' · ' : ''}${esc(row.contract_id)} · ${esc(row.document)} · ${esc(row.reference)}
      ${row.conflicts?.length ? '<span class="pc-warning">Mức khác nhau</span>' : ''}</summary>
    <div class="pc-record">${financialTerms(row)}
      ${row.conflicts?.length ? `<p class="pc-warning">Kiểm tra kỳ hiệu lực và mức khác tại ${row.conflicts.map(esc).join(', ')}.</p>` : ''}
      <blockquote>${esc(row.excerpt)}</blockquote>
      <small>Hợp đồng riêng · ${esc(row.case_key)} · ${esc(row.proposed_by)} · ${date(row.proposed_at)}</small>
      <small>SHA-256 · ${esc(row.sha256)}</small>
    </div></details>`;
}

function term(row) {
  if (!row.deadline_event || !Number.isInteger(row.deadline_days)) return 'Phụ lục này chưa nêu cách tính hạn.';
  const unit = row.day_type === 'business' ? 'ngày làm việc' : 'ngày theo lịch';
  return `${row.deadline_days} ${unit} từ ${esc(events[row.deadline_event])}. Ngày bắt đầu là ngày 0, tính đến hết ngày (UTC+7).`;
}

// Cùng một trích đoạn và phạm vi cho người lập, người duyệt và lịch sử hồ sơ.
export function amendment(row, actions = '', statusText = '') {
  const field = (label, value) => value ? `<dt>${label}</dt><dd>${value}</dd>` : '';
  const history = (label, who, at) => who ? `<small>${label} · ${esc(who)} · ${date(at)}</small>` : '';
  const status = Object.hasOwn(statuses, row.status) ? statuses[row.status] : 'Chưa xác minh';
  const basis = row.penalty_basis === 'delivery' ? 'Giờ giao khách' :
    row.penalty_basis === 'handover' ? 'Giờ bàn giao cho hãng' : '';
  return `<details class="pc-amendment">
    <summary><span>${row.store_name ? esc(row.store_name) + ' · ' : ''}${esc(row.contract_id)} · ${esc(row.document)} · ${esc(row.reference)}</span>
      <span class="pc-state" data-status="${esc(row.status)}">${esc(statusText) || status}</span></summary>
    <div class="pc-record">
      ${row.stale_scope ? '<p class="pc-warning">Dữ liệu đã đổi. Bản này không thể duyệt. Kế toán cần lập lại phụ lục để cập nhật danh sách hồ sơ bị ảnh hưởng.</p>' : ''}
      <div><b>${esc(cause(row.code))} · ${esc(row.case_key)}</b><small>${channel(row)} · Giao dịch ${date(row.transaction_date)}</small></div>
      <blockquote>${esc(row.excerpt)}</blockquote>
      ${financialTerms(row)}
      <dl class="pc-facts">
        ${field('Loại nguồn', row.origin ? 'Hợp đồng riêng · ' + esc(row.origin.format.toUpperCase()) : 'Hợp đồng riêng · nhập tay')}
        ${field('Hiệu lực', validity(row))}${field('Mốc tính phạt', basis)}
        ${field('Ngày ký', row.signed_on ? date(row.signed_on) : '')}
        ${field('Căn cứ hồi tố', esc(row.retroactive_reference))}
        ${field('Hạn phản hồi', term(row))}${field('Đầu mối', esc(row.contact))}
        ${field('Chứng từ', (row.evidence || []).map(esc).join(' · '))}
        ${field('Lý do', esc(row.decision_note))}
      </dl>
      ${row.origin ? `<details><summary>Kiểm tra nguồn trích</summary><small>SHA-256 · ${esc(row.origin.sha256)}</small>
        <p>${row.origin.amended_fields.length ? 'Kế toán đã sửa ' + row.origin.amended_fields.length + ' trường so với bản trích tự động. Đối chiếu lại với nguyên văn.' : 'Các trường đã trích được giữ nguyên.'}</p></details>` : ''}
      ${row.affected_cases?.length ? `<details><summary>${row.affected_cases.length} hồ sơ cùng phạm vi khi lập phụ lục</summary>
        <p>${row.affected_cases.map(esc).join(' · ')}</p><small>Khi duyệt hoặc thu hồi, kiểm tra và lập lại các đề xuất cũ thuộc phạm vi này.</small></details>` : ''}
      <div class="pc-byline">
        ${history('Bản ' + esc(row.version) + ' · Người lập', row.proposed_by, row.proposed_at)}
        ${row.status === 'retired' ? history('Đã duyệt', row.approved_by, row.approved_at) : ''}
        ${history(status, row.decided_by, row.decided_at || row.approved_at)}
      </div>
      ${actions}
    </div></details>`;
}

export const amendmentCodes = answer => (answer?.resolution_paths || [])
  .filter(path => path.deadline_status !== 'not_applicable').map(path => path.code);

export function amendmentForm(answer) {
  const contract = answer.contracts[0], codes = amendmentCodes(answer);
  return `<div class="pc-form">
    <p><strong>${esc(contract.contract_id)} · ${channel(contract)}</strong><br>${codes.length === 1 ? esc(cause(codes[0])) + ' · ' : ''}Giao dịch ${date(contract.transaction_date)}<br>${validity(contract)}</p>
    <details class="pc-import" open>
      <summary>Đọc PDF, Excel hoặc văn bản</summary>
      <p>Finora trích điều khoản tại máy chủ nội bộ. Tệp gốc không được lưu hay gửi tới AI. Bỏ thông tin cá nhân trước khi nhập.</p>
      <label>Loại tài liệu<select data-source><option value="private_contract">Hợp đồng hoặc phụ lục riêng</option>
        <option value="public_policy">Chính sách công khai · chỉ tham khảo</option></select></label>
      <label>Tệp tối đa 2 MB<input type="file" data-document accept=".pdf,.xlsx,.txt"></label>
      <label>Hoặc dán điều khoản<textarea rows="2" data-paste placeholder="Điều 4.2. Hiệu lực từ 01/09/2026…"></textarea></label>
      <button type="button" class="ac-btn" data-extract>Đọc điều khoản</button>
      <div data-result role="status"></div>
    </details>
    <fieldset data-workflow ${answer.can_propose_amendment ? '' : 'hidden disabled'}>
    <h3>Đối chiếu với hợp đồng riêng</h3>
    ${codes.length > 1 ? `<label>Áp dụng cho vấn đề<select name="path_code" required>
      <option value="">Chọn một vấn đề</option>${codes.map(code => `<option value="${esc(code)}">${esc(cause(code))}</option>`).join('')}
    </select></label>` : ''}
    <p>Chọn một trích đoạn hoặc chép đúng điều khoản của hợp đồng này.</p>
    <div data-proof hidden>
      <label class="ac-check"><input type="checkbox" name="source_verified">Đã so trích đoạn, ngày và điều kiện với bản gốc</label>
      <button class="ac-btn" type="button" data-manual>Nhập lại bằng tay</button>
    </div>
    <div class="pc-pair">
      <label>Tên tài liệu<input required name="document" maxlength="160" placeholder="Tên hoặc số phụ lục"></label>
      <label>Điều, khoản hoặc trang<input required name="reference" maxlength="160" placeholder="Ví dụ, Điều 3.2"></label>
    </div>
    <label>Trích nguyên văn<textarea required rows="3" maxlength="1600" name="excerpt"></textarea></label>
    <div class="pc-pair">
      <label>Hiệu lực từ<input required name="effective_from" type="date" min="${esc(contract.effective_from)}" max="${esc(contract.transaction_date)}"></label>
      <label>Đến hết (nếu có)<input type="date" name="effective_to" min="${esc(contract.transaction_date)}" ${contract.effective_to ? `max="${esc(contract.effective_to)}"` : ''}></label>
    </div>
    <div class="pc-pair">
      <label>Ngày ký (nếu có)<input name="signed_on" type="date"></label>
      <label>Căn cứ hồi tố (nếu có)<input name="retroactive_reference" maxlength="160" placeholder="Điều, khoản cho phép hồi tố"></label>
    </div>
    <h3>Điều kiện áp dụng</h3>
    <p>Điền ít nhất một mục có trong trích đoạn. Chủ cửa hàng duyệt trước khi áp dụng cho các giao dịch cùng hợp đồng, loại vấn đề và thời gian hiệu lực. Biểu phí và số tiền giữ nguyên.</p>
    ${codes.includes('PAYOUT_NETTING') ? `<label>Mốc tính phạt<select name="penalty_basis"><option value="">Chưa nêu</option>
      <option value="delivery">Giờ giao khách</option><option value="handover">Giờ bàn giao cho hãng</option></select></label>` : ''}
    <label>Hạn phản hồi hoặc khiếu nại<select name="deadline_event">
      <option value="">Chưa nêu</option>${Object.entries(events).map(([key, label]) => `<option value="${key}">Từ ${label}</option>`).join('')}
    </select></label>
    <div data-duration hidden>
      <div class="pc-pair">
        <label>Số ngày<input type="number" name="deadline_days" min="0" max="3650" step="1" required disabled></label>
        <label>Cách đếm<select name="day_type" required disabled><option value="">Chọn theo phụ lục</option>
          <option value="calendar">Ngày theo lịch</option><option value="business">Ngày làm việc</option></select></label>
      </div>
      <p>Ngày bắt đầu là ngày 0. Hạn tính đến hết ngày theo giờ Việt Nam (UTC+7).</p>
    </div>
    <label>Đầu mối tiếp nhận<input name="contact" maxlength="160" placeholder="Tên bộ phận hoặc kênh tiếp nhận"></label>
    <label>Chứng từ cần có<textarea rows="2" name="evidence" placeholder="Mỗi dòng một loại, tối đa 12 loại"></textarea></label>
    </fieldset>
  </div>`;
}

export function amendmentBody(answer, values) {
  const invalid = policyMessage => { throw Object.assign(new Error(), { policyMessage }); };
  const codes = amendmentCodes(answer);
  if (codes.length > 1 && !codes.includes(values.path_code)) invalid('Chọn đúng vấn đề áp dụng cho phụ lục.');
  if (values.penalty_basis && (codes.length === 1 ? codes[0] : values.path_code) !== 'PAYOUT_NETTING')
    invalid('Mốc tính phạt chỉ áp dụng cho khoản phạt của sàn.');
  if (!values.document.trim() || !values.reference.trim() || !values.excerpt.trim())
    invalid('Nhập tên tài liệu, vị trí điều khoản và trích đoạn.');
  const evidence = values.evidence.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  if (evidence.length > 12 || evidence.some(line => line.length > 160))
    invalid('Tối đa 12 loại chứng từ, mỗi dòng không quá 160 ký tự.');
  if (!values.penalty_basis && !values.deadline_event && !values.contact.trim() && !evidence.length)
    invalid('Hãy ghi ít nhất một điều kiện, đầu mối hoặc loại chứng từ nêu trong phụ lục.');
  if (values.signed_on && values.signed_on > values.effective_from && !values.retroactive_reference?.trim())
    invalid('Ngày hiệu lực trước ngày ký. Cần ghi rõ điều khoản cho phép hồi tố.');
  return {
    release_id: answer.release_id, contract_id: answer.contracts[0].contract_id,
    ...(codes.length > 1 ? {path_code:values.path_code} : {}),
    document: values.document.trim(), reference: values.reference.trim(), excerpt: values.excerpt.trim(),
    effective_from: values.effective_from, effective_to: values.effective_to || null,
    signed_on: values.signed_on || null, retroactive_reference: values.retroactive_reference?.trim() || '',
    penalty_basis: values.penalty_basis || null, deadline_event: values.deadline_event || null,
    deadline_days: values.deadline_event ? Number(values.deadline_days) : null,
    day_type: values.deadline_event ? values.day_type : 'calendar', contact: values.contact.trim(), evidence,
  };
}
