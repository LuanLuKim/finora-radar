import { esc, icon, money, date, dateTime, badge, head, button, empty, art } from './owner-ui.js';
import { approvalBoard, narrativeSources } from '../components/recommendation-board.js';
import { decisionReview } from '../components/decision-review.js';
import { agentText } from '../components/agent-text.js';
import { amendment, referenceCard } from './amendments.js';

export const amendmentDecisions = {
  approve: ['Duyệt phụ lục', 'Áp dụng điều khoản cho đúng hợp đồng, loại vấn đề và thời gian hiệu lực. Đề xuất bị ảnh hưởng phải lập lại trước khi ký.', 'Đã duyệt phụ lục.'],
  reject: ['Từ chối', 'Điều khoản này sẽ không được áp dụng. Kế toán sẽ thấy lý do để kiểm tra lại.', 'Đã từ chối phụ lục.'],
  retire: ['Thu hồi', 'Ngừng sử dụng điều khoản này và giữ lại lịch sử. Đề xuất bị ảnh hưởng phải lập lại trước khi ký.', 'Đã thu hồi phụ lục.'],
};

export function decisionsFor(row) {
  if (!row?.can_decide) return [];
  if (row.status === 'pending') return row.stale_scope ? ['reject'] : ['reject', 'approve'];
  return row.status === 'approved' ? ['retire'] : [];
}

// Dự tính trong đúng hồ sơ phát sinh. Không tự tính ngày hay suy rộng sang đơn khác.
function amendmentPreview(row) {
  const preview = row.preview;
  if (row.status !== 'pending' || !preview) return '';
  const conflict = preview.agreement_status === 'conflict' || preview.deadline_status === 'conflict';
  const past = preview.deadline_state === 'past';
  const resolved = preview.deadline_status === 'resolved' && preview.deadline;
  const deadline = resolved ? `Hạn phản hồi ${date(preview.deadline)}${past ? ' · Đã qua hạn' : preview.deadline_state === 'open' ? ' · Còn hạn' : ''}` :
    preview.deadline_status === 'conflict' ? 'Các phụ lục có hạn phản hồi khác nhau.' : 'Chưa xác minh được hạn phản hồi.';
  return `<aside class="pc-preview ${conflict || past || !resolved ? 'pc-warning' : ''}">
    <b>Nếu duyệt phụ lục này · ${esc(row.case_key)}</b>${preview.as_of ? `<small>Dữ liệu chốt ${date(preview.as_of)}</small>` : ''}
    ${conflict ? '<p><b>Có điều khoản mâu thuẫn. Cần xác nhận bản ưu tiên.</b></p>' : ''}
    <p>${deadline}</p><p>${esc(preview.next_step)}</p>
    ${preview.missing?.length ? `<b>Cần bổ sung</b><ul>${preview.missing.map(value => `<li>${esc(value)}</li>`).join('')}</ul>` : ''}
  </aside>`;
}

function amendmentInbox(rows = []) {
  if (!rows.length) return '';
  const pending = [], history = [], sources = [];
  rows.forEach((row, index) => {
    if (row.reference_only) { sources.push(referenceCard(row)); return; }
    const actions = decisionsFor(row).map(decision =>
      `<button type="button" class="ow-btn ${decision === 'approve' ? 'primary' : ''}"
        data-ow="amendment" data-index="${index}" data-decision="${decision}">${amendmentDecisions[decision][0]}</button>`).join('');
    const controls = actions ? `<div class="ow-actions">${actions}</div>` : row.status === 'pending' ?
      '<p class="pc-warning">Cần chủ cửa hàng khác người lập duyệt phụ lục này.</p>' : '';
    (row.status === 'pending' ? pending : history).push(amendment(row, amendmentPreview(row) + controls));
  });
  return `<section class="ow-card pc-inbox">
    <header class="ow-section"><h2>Phụ lục hợp đồng</h2>${pending.length ? badge(pending.length + ' chờ duyệt', 'amber') : ''}</header>
    ${pending.length ? '<p class="ow-sub">Đối chiếu với tài liệu gốc trước khi duyệt. Phụ lục không thay đổi biểu phí hay số tiền trên hồ sơ.</p>' : ''}
    ${pending.join('')}
    ${sources.length ? `<h3>Nguồn phí và kỳ chuyển tiền · chỉ đối chiếu</h3>${sources.join('')}` : ''}
    ${history.length ? `<details class="pc-history"><summary>Đã xử lý (${history.length})</summary>${history.join('')}</details>` : ''}
  </section>`;
}

export function approvalReason(item) {
  if (item.reason === 'books_change') return 'Phương án làm thay đổi sổ kế toán nên cần hai người duyệt.';
  if (item.reason === 'amount_above_threshold') return 'Giá trị đề xuất vượt ngưỡng duyệt một người.';
  if (item.reason === 'related_total_above_threshold') return 'Tổng các phần của cùng khoản này vượt ngưỡng duyệt một người.';
  return 'Hồ sơ yêu cầu hai người duyệt độc lập.';
}

export function amountBasis(item) {
  return item.amount_basis === 'net' ? ' · sau phí' : item.amount_basis === 'gross' ? ' · trước phí' : '';
}

function solution(item) {
  // Show the reviewed proposal verbatim. A workflow action code is only a label.
  if (item.rationale) return item.rationale;
  return item.solution || (/\s/.test(item.next_action || '') ? item.next_action : 'Chưa có thuyết minh cho phương án này.');
}

function amount(item) {
  if (item.next_action === 'request_data') return money(item.amount_vnd);
  return item.amount_basis === 'none' ? 'Không áp dụng' : money(item.amount_vnd);
}

function label(item) {
  if (item.next_action === 'request_data') return 'Yêu cầu thanh toán';
  if (item.next_action === 'refund') return 'Cần hoàn khách';
  if (item.next_action === 'claim') return 'Đề nghị tra soát';
  if (item.next_action === 'book_correction') return 'Giá trị điều chỉnh';
  return 'Giá trị đề xuất';
}

function missingVerification(item) {
  return item.next_action === 'refund' && !item.first?.refund_verification?.transactions?.length;
}

export function held(item) {
  return Boolean(item.first?.valid === false || item.policy_stale || item.decision_review?.blocking || missingVerification(item));
}

export function refundSummary(item) {
  const proof = item.first?.refund_verification;
  if (item.next_action !== 'refund' || !proof?.transactions?.length) return '';
  const payments = proof.transactions.map(t => `${t.payment_id} · ${t.provider_txn_id} · ${money(t.amount_vnd)}`);
  const target = item.primary_code === 'DUPLICATE_CAPTURE' ? 'Hoàn theo lần thu thừa' : 'Hoàn theo giao dịch gốc';
  return `${target} ${payments.join(', ')}. Phiếu tra soát ${proof.reference}.`;
}

function previousReturn(item) {
  const prior = item.previous_return;
  if (!prior) return '';
  return `<aside class="pc-warning"><strong>${esc(prior.name)} đã trả lại bản ${esc(prior.version)} · ${date(prior.at)}</strong>
    <p>${esc(prior.note || 'Chưa ghi lý do.')}</p>
    <p>${prior.evidence_changed ? 'Dữ liệu đối soát đã đổi.' : 'Vẫn cùng bản chốt dữ liệu.'}
      Đề xuất trước ${money(prior.amount_vnd)} · Bản này ${money(item.amount_vnd)}.</p></aside>`;
}

function entry(row, index, active) {
  const status = held(row) ? 'Tạm dừng ký' : 'Chờ bạn ký';
  return `<button type="button" data-ow="case" data-index="${index}" class="ow-entry ${active ? 'chosen' : ''}" aria-controls="ow-proposal" aria-pressed="${active}">
    <span><small>${esc(row.store_name)}</small><strong>${esc(row.title)}</strong>
      <em>${amount(row)}</em><small>${status} · Bản ${esc(row.proposal_version)}</small>
      ${row.deadline ? `<small>Hạn phản hồi ${date(row.deadline)}</small>` : ''}</span>${icon('chevron')}
  </button>`;
}

function proofSection(title, body, symbol = 'doc') {
  return `<details class="ow-proof"><summary>${icon(symbol)}<span>${esc(title)}</span>${icon('chevron')}</summary>
    <div class="ow-proof-body">${body}</div></details>`;
}

function evidence(item) {
  // Older releases put checklist requirements in evidence. They are not signed source records.
  const rows = item.evidence || [];
  const isCheck = row => row.kind === 'requirement' || row.label === 'Yêu cầu chứng từ';
  const checks = rows.filter(isCheck);
  const records = rows.filter(row => !isCheck(row));
  const references = (item.evidence_refs || []).map(group =>
    `<div><strong>${esc(group.label)}</strong><p>${group.refs.map(esc).join(' · ')}</p></div>`).join('');
  const summaries = records.map(proof => `<div><strong>${esc(proof.label)}</strong>
      <small>${esc(proof.ref)}</small><p>${esc(proof.detail)}</p></div>`).join('');
  const checklist = checks.map(row => `<li>${esc(row.detail)}</li>`).join('');
  const draft = item.solution && item.solution !== solution(item) ?
    proofSection('Nội dung bàn giao', `<p class="ow-letter">${esc(item.solution)}</p>`, 'brief') : '';
  const preview = records.length
    ? records.slice(0, 2).map(proof => `<p><strong>${esc(proof.ref)}</strong> · ${esc(proof.detail)}</p>`).join('')
    : references ? '<p>Hồ sơ có mã tham chiếu. Hãy kiểm tra chứng từ gốc nếu cần xác minh nội dung.</p>' : '';
  return `${preview ? `<div class="ow-evidence-note">${preview}</div>` : ''}<div class="ow-proof-set">
    ${references || summaries ? proofSection('Chứng từ tham chiếu của hồ sơ', references + summaries) :
      empty('Chưa có chứng từ tham chiếu trong đề xuất.')}
    ${checklist ? proofSection('Mục cần đối chiếu', `<ul>${checklist}</ul>`, 'list') : ''}
    ${draft}
  </div>`;
}

export function approvals(data, active) {
  const list = data.items, item = list[active] || list[0];
  const paused = list.filter(held).length;
  const heading = head('Hộp duyệt', paused ? `${paused} hồ sơ tạm dừng ký, cần kế toán xem lại.` :
    data.amendments?.length ? 'Xem điều khoản và các đề xuất kế toán cần bạn duyệt.' :
    'Các đề xuất cần chữ ký của bạn sau khi kế toán đã duyệt.');
  const appendix = data.amendments?.length ? `<details class="rb-details"><summary>Phụ lục hợp đồng (${data.amendments.length})</summary>${amendmentInbox(data.amendments)}</details>` : '';
  if (!item && appendix) return heading + appendix;
  if (!item) return heading + `<section class="ow-card ow-inbox-clear">
      ${art('check')}
      <h2>Không còn hồ sơ chờ duyệt</h2>
      <p>Kế toán vẫn có thể đang xử lý các khoản chênh lệch. Bạn có thể xem tiến độ ở màn Dòng tiền.</p>
      <a class="ow-btn primary" href="#owner">Xem dòng tiền ${icon('arrow')}</a>
    </section>`;
  const blocked = held(item);
  const review = decisionReview(item.decision_review, esc, true);
  const requestReview = `<div class="ow-review-submit">
    <p class="ow-foot">Từ chối bản ${esc(item.proposal_version)} kèm lý do để kế toán xử lý.</p>
    <div class="ow-actions">${button('Yêu cầu xem lại', 'reject', 'primary')}</div>
  </div>`;
  const deadline = item.deadline ? `Hạn phản hồi ${date(item.deadline)}` :
    item.deadline_review ? 'Cần xác minh hạn phản hồi' : '';
  return heading + `<div class="ow-split ow-inbox">
    <section class="ow-card ow-list">
      <header class="ow-section"><h2>Chờ quyết định</h2>${badge(list.length,'amber')}</header>
      ${list.map((row, i) => entry(row, i, row === item)).join('')}
    </section>
    <div class="ow-stack"><section class="ow-card ow-decision" id="ow-proposal" aria-labelledby="ow-proposal-title">
      <div class="ow-section">
        <div class="ow-actions">
          ${badge(blocked ? 'Tạm dừng ký' : 'Chờ bạn ký', blocked ? 'amber' : 'green')}
          ${item.customer_money ? badge('Tiền của khách', 'amber') : ''}
        </div>
        <span class="ow-meta">${esc(item.case_key)} · Bản ${esc(item.proposal_version)}</span>
      </div>
      <h2 class="ow-title" id="ow-proposal-title">${esc(item.title)}</h2>
      <p class="ow-sub">${esc(item.store_name)}${item.counterparty ? ` · ${esc(item.counterparty)}` : ''}${item.as_of ? ` · Chốt ${date(item.as_of)}` : ''}</p>
      ${item.first?.valid === false ? '<p class="pc-warning">Quyền của người ký đầu đã thay đổi. Trả lại hồ sơ để kế toán có quyền ký bản mới.</p>' : ''}
      ${item.policy_stale ? '<p class="pc-warning">Điều khoản đã thay đổi. Yêu cầu kế toán xem lại và lập đề xuất mới trước khi ký.</p>' : ''}
      ${missingVerification(item) ? '<p class="pc-warning">Chưa khớp giao dịch gốc với khoản hoàn đã ký. Yêu cầu kế toán kiểm tra lại và lập đề xuất mới.</p>' : ''}
      ${blocked ? review + requestReview : approvalBoard(item)}
      ${previousReturn(item)}
      <div class="ow-review-amount">
        <div><span>${label(item)}${amountBasis(item)}</span><strong>${amount(item)}</strong>
          ${Number.isFinite(item.excess_after_fees_vnd) ?
            `<span>Cùng đơn này, cửa hàng thu thừa ${money(item.excess_after_fees_vnd)} sau phí.</span>` : ''}</div>
        <div><h3>Vì sao cần hai chữ ký?</h3><p>${approvalReason(item)}</p>
          ${deadline ? `<strong class="ow-review-due">${icon('clock')} ${deadline}</strong>` : ''}</div>
      </div>
      ${refundSummary(item) ? `<div class="ow-evidence-note"><strong>${esc(item.first.name)} đã kiểm tra ở bước 1</strong>
        <p>${esc(refundSummary(item))}</p><p>Kế toán xác nhận chưa có yêu cầu hoàn cho phần tiền này. Kiểm tra lại tại ${esc(item.partner_name || 'kênh thanh toán ban đầu')} trước khi ký.</p></div>` : ''}
      <h3>${blocked ? 'Đề xuất của kế toán' : 'Phương án chờ duyệt'}</h3>
      <p class="ow-review-reason">${!blocked && item.decision_review?.verdict === 'pass' ? agentText(solution(item)) : esc(solution(item))}</p>
      ${blocked ? '' : review}
      ${narrativeSources(item)}
      ${evidence(item)}
      <div class="ow-steps">
        ${item.confirmation?.state === 'confirmed' ? `<div class="ow-sign"><b>${icon('check')}</b><span><strong>${esc(item.confirmation.actor_name)}</strong>
          <small>Xác nhận nguyên nhân · ${dateTime(item.confirmation.at)}</small></span></div>${icon('arrow')}` : ''}
        <div class="ow-sign"><b>${icon('check')}</b><span><strong>${esc(item.first.name)}</strong>
          <small>Bước 1 · Đã duyệt ${date(item.first.at)}</small></span></div>
        ${icon('arrow')}
        <div class="ow-sign"><b>${icon('clock')}</b><span><strong>${blocked ? 'Tạm dừng ký' : 'Chờ bạn ký'}</strong><small>Bước 2 · Chủ cửa hàng</small></span></div>
      </div>
      ${blocked ? '' : `<div class="ow-review-submit">
        <p class="ow-foot"><strong>MÔ PHỎNG</strong> · Sau khi bạn ký, kế toán tiếp tục xử lý bên ngoài Finora. Finora không gửi hồ sơ hay chuyển tiền thật.</p>
        <div class="ow-actions">${button('Yêu cầu xem lại', 'reject')}${button('Duyệt và bàn giao', 'approve', 'primary')}</div>
      </div>`}
      <small class="ow-review-ref">Mã đề xuất ${esc(item.proposal_id)}</small>
    </section></div>
  </div>` + appendix;
}
