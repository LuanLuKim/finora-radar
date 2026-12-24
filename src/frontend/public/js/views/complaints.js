/* Điều tra khiếu nại. Chỉ vẽ kết quả của backend; mọi thao tác đi qua views/assurance. */
(function (Finora) {
'use strict';

const { esc } = Finora.lib.format;
const vnd = n => Number.isSafeInteger(n) ? `${n.toLocaleString('vi-VN')} ₫` : 'Chưa xác định';
const time = value => { const [d, t = ''] = (value || '').split('T'); return d ? `${t.slice(0, 8)} ${d.split('-').reverse().join('/')}`.trim() : 'chưa rõ'; };
const tag = (text, tone = 'neutral') => `<span class="va-tag va-${tone}">${esc(text)}</span>`;
const button = (action, text, busy, main) => `<button type="button" class="va-button${main ? ' va-primary' : ''}" data-va="mei:${esc(action)}" ${busy ? 'disabled' : ''}>${esc(text)}</button>`;

const SHORT = { NOTICE_REPEATED: ['Thông báo gửi lặp', 'good'], DOUBLE_CHARGE: ['Thu trùng', 'danger'], TWO_OBLIGATIONS: ['Hai khoản khác nhau', 'good'],
  REVERSED: ['Đã hoàn', 'good'] };
const ANSWER = {
  NOTICE_REPEATED: 'Không. Khách chỉ bị thu một lần, thông báo gửi hai lần.',
  DOUBLE_CHARGE: 'Có. Khách bị thu hai lần cho cùng một khoản phải trả.',
  TWO_OBLIGATIONS: 'Không. Hai lần thu là cho hai khoản phải trả khác nhau.',
  REVERSED: 'Từng thu hai lần, nhưng một lần đã được hoàn.',
};
const STOP = {
  ENOUGH_EVIDENCE: 'Đã đủ bằng chứng. Đọc thêm chỉ tốn chi phí.', CONFLICT: 'Các nguồn mâu thuẫn. Cần người kiểm tra, hệ thống không tự chọn bên nào.',
  NO_SOURCE_LEFT: 'Không còn nguồn nào dùng được ở thời điểm này.', BUDGET_EXHAUSTED: 'Đã hết ngân sách đọc cho hồ sơ này.',
  WAITING: 'Bạn đang xem từng bước. Có thể đọc tiếp.',
};
const READ = { OK: ['Dùng được', 'good'], STALE: ['Khác kỳ, không dùng', 'warn'], LAGGING: ['Chưa cập nhật tới lúc giao dịch', 'warn'],
  EMPTY: ['Thiếu dòng của giao dịch', 'warn'], UNAVAILABLE: ['Không có', 'warn'] };
const LESSON = { PROPOSED: ['Mới đề xuất', 'neutral'], PASSED: ['Thử đạt, chờ duyệt', 'info'], FAILED: ['Thử không đạt', 'warn'], ACTIVE: ['Đang dùng', 'good'],
  SUSPENDED: ['Tạm dừng', 'danger'] };
const AI_OFF = { MODEL_OFF: 'AI đang tắt trên máy chủ.', NOTHING_READ: 'Hãy điều tra trước khi hỏi AI.', MODEL_NOT_CONFIGURED: 'Máy chủ chưa cấu hình mô hình AI.' };

const fresh = () => ({ data: null, error: '', open: '', file: null, cross: false, replay: null, ai: null, sent: '' });
const short = (verdict, stop) => verdict ? tag(...SHORT[verdict]) : stop === 'CONFLICT' ? tag('Nguồn mâu thuẫn', 'danger') : tag(stop ? 'Còn mở' : 'Chưa điều tra', stop ? 'warn' : 'neutral');

function cases(m, busy) {
  return `<ul class="mei-cases">${m.data.cases.map(c => `<li><button type="button" data-va="mei:open:${esc(c.case_id)}" aria-pressed="${m.open === c.case_id}" ${busy ? 'disabled' : ''}>
    <strong>${esc(c.case_id)}</strong> ${short(c.verdict, c.stop_reason)}<small>${vnd(c.amount_vnd)}, hai thông báo cách ${c.gap_seconds} giây, đối tác ${esc(c.partner_id)}</small></button></li>`).join('')}</ul>`;
}

function answers(run, names) {
  const r = run.result, all = new Map(run.steps.flatMap(s => s.records).map(x => [x.id, x]));
  const rows = (r.verdict ? r.decisive_ids : r.conflicting_ids.length ? r.conflicting_ids : r.decisive_ids).map(id => all.get(id)).filter(Boolean);
  const money = [r.charged_times != null && `Số lần thu: <strong>${r.charged_times}</strong>`, r.returned_vnd != null && `Đã hoàn: <strong>${vnd(r.returned_vnd)}</strong>`,
    r.review_refund_vnd > 0 && `Cần xem xét hoàn: <strong>${vnd(r.review_refund_vnd)}</strong>`].filter(Boolean);
  const change = r.missing.length ? `<p>Cần một trong các nguồn sau:</p><ul>${r.missing.map(x => `<li><strong>${esc(x.ask)}</strong><small>Lý do: ${esc(x.why)}. Bên cung cấp: ${esc(x.provider)}.</small></li>`).join('')}</ul>` :
    `<p>${esc(r.could_change || 'Khi hai nguồn khớp nhau, hoặc một bên đính chính.')}</p>`;
  return `<div class="mei-answers" aria-live="polite">
    <section class="mei-main"><h3>Có thu trùng không?</h3><p class="mei-say">${r.verdict ? ANSWER[r.verdict] : 'Chưa kết luận được.'}</p>${money.length ? `<p>${money.join('. ')}.</p>` : ''}
      ${r.verdict ? '' : `<p>Còn có thể là: ${r.open.map(h => esc(names[h])).join('; ')}.</p>`}</section>
    <section><h3>Bằng chứng quyết định là gì?</h3>${rows.length ? `<ul>${rows.map(x => `<li>${esc(x.text)}<small><code>${esc(x.id)}</code>, có từ ${time(x.available_at)}</small></li>`).join('')}</ul>` : '<p>Chưa có bản ghi nào đủ để dựa vào.</p>'}</section>
    <section><h3>Vì sao dừng ở đây?</h3><p>${esc(STOP[run.stop_reason])}</p><p>Đã đọc ${run.steps.length} nguồn, ${run.cost} đơn vị chi phí, chờ khoảng ${run.minutes} phút (giả định).</p></section>
    <section><h3>Điều gì có thể làm thay đổi kết luận?</h3>${change}</section></div>`;
}

function trail(run, names) {
  return `<h3>Đã đọc theo thứ tự nào</h3><ol class="mei-steps">${run.steps.map(s => `<li><strong>${esc(s.title)}</strong> ${tag(...READ[s.status])}${s.lesson_id ? ` ${tag('Theo bài học', 'info')}` : ''}
      <small>${esc(s.why)}</small>${s.records.length ? `<ul>${s.records.map(x => `<li>${esc(x.text)}</li>`).join('')}</ul>` : ''}</li>`).join('')}</ol>
    ${run.next ? `<p>Nguồn nên đọc tiếp: <strong>${esc(run.next.title)}</strong>, ${run.next.cost} đơn vị.</p>` : ''}
    ${run.result.rejected.length ? `<h3>Khả năng đã loại</h3><ul class="mei-steps">${run.result.rejected.map(x => `<li><strong>${esc(names[x.hypothesis])}</strong><small>${esc(x.why)}</small></li>`).join('')}</ul>` : ''}`;
}

function history(m, busy) {
  const runs = m.file.runs;
  return `<details${m.replay ? ' open' : ''}><summary>Lịch sử điều tra (${runs.length})</summary><ul class="mei-steps">${runs.map(r => `<li>Lần ${r.run}, dữ liệu tới ${time(r.as_of)} ${short(r.result.verdict, r.stop_reason)}
    ${r.refuted ? tag('Đã bị bác bỏ', 'danger') : ''} ${button(`replay:${r.run}`, 'Dựng lại', busy)}${m.replay?.run === r.run ? ` ${m.replay.same ? tag('Trùng kết quả cũ', 'good') : tag('Lệch kết quả cũ', 'danger')}` : ''}</li>`).join('')}</ul></details>`;
}

function opinion(m, names, busy) {
  const options = (items, empty) => `<option value="">${empty}</option>${Object.entries(items).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join('')}`;
  return `<details${m.sent ? ' open' : ''}><summary>Ý kiến của chuyên viên</summary><p class="va-note">Ý kiến được lưu riêng và chưa được coi là đúng. Gợi ý nguồn nên đọc trước sẽ thành bài học cần thử.</p>
    ${m.sent ? `<p role="status">${esc(m.sent)}</p>` : ''}<form data-va-form="mei"><label>Theo bạn, kết luận là<select name="verdict">${options(names, 'Không có ý kiến')}</select></label>
      <label>Lần sau nên đọc trước<select name="first_source">${options(m.data.sources, 'Không gợi ý')}</select></label>
      <label>Ghi chú<input name="note" maxlength="500"></label><button class="va-button" ${busy ? 'disabled' : ''}>Gửi ý kiến</button></form></details>`;
}

function model(m, names, busy) {
  if (!m.ai) return button(`ai:${m.open}`, 'Hỏi AI về bản ghi đã đọc', busy);
  return `<div class="va-plan"><h4>AI gợi ý ${tag('Chỉ để tham khảo', 'warn')}</h4>${m.ai.reason ? `<p>${esc(AI_OFF[m.ai.reason] || 'AI chưa trả lời được. Kết luận theo quy tắc vẫn dùng được.')}</p>` :
    `<ul>${m.ai.suggestions.map(s => `<li><strong>${esc(names[s.hypothesis_id])}</strong>. ${esc(s.reason)} <small>Căn cứ: ${s.evidence_ids.map(esc).join(', ')}</small></li>`).join('') || '<li>AI thấy chưa đủ để gợi ý.</li>'}</ul>`}</div>`;
}

function detail(m, busy) {
  const f = m.file, run = f.runs.at(-1), row = m.data.cases.find(c => c.case_id === m.open), names = m.data.hypotheses, c = f.complaint;
  return `<h2>${esc(c.title)}</h2><ul class="mei-notices">${c.notices.map(([id, at]) => `<li>Trừ <strong>${vnd(c.amount_vnd)}</strong><small>${time(at)}, thông báo ${esc(id)}</small></li>`).join('')}</ul>
    <div class="va-tabs">${button(`run:${m.open}`, run ? 'Điều tra lại' : 'Điều tra giao dịch', busy, true)}${!run || run.stop_reason === 'WAITING' ? button(`step:${m.open}`, 'Đọc từng nguồn', busy) : ''}
      ${run && row?.can_wait ? button(`later:${m.open}`, 'Nhận chứng từ bổ sung', busy) : ''}
      <button type="button" class="va-button" data-va="mei:cross:" aria-pressed="${m.cross}">Bắt buộc hai nguồn: ${m.cross ? 'bật' : 'tắt'}</button></div>
    ${!run ? '<p class="va-note">Chưa đọc nguồn nào. Finora sẽ chọn từng nguồn và dừng khi đủ bằng chứng.</p>' : `
      ${run.refutes ? `<p class="va-note va-warn" role="status">Chứng từ mới cho kết quả khác. Lần này thay cho lần ${run.refutes}.${run.suspended.length ? ' Bài học dựa trên nguồn sai đã tạm dừng.' : ''}${run.review_cases.length ? ` Nên xem lại: ${run.review_cases.map(esc).join(', ')}.` : ''}</p>` : ''}
      ${answers(run, names)}${trail(run, names)}${model(m, names, busy)}${history(m, busy)}${opinion(m, names, busy)}`}`;
}

function lessons(m, busy) {
  if (!m.data.lessons.length) return '';
  return `<h3>Bài học</h3><ul class="mei-steps">${m.data.lessons.map(x => { const t = x.trial; return `<li><strong>Đối tác ${esc(x.partner_id)}${x.when ? `, ${esc(x.when)}` : ''}: đọc ${esc(m.data.sources[x.first])} trước</strong> ${tag(...LESSON[x.status])}
    <small>Từ ${esc(x.from_case)}.${x.reason ? ` ${esc(x.reason)}` : ''}${t ? ` Thử trên ${t.cases} ca để riêng: đúng ${t.right_before} → ${t.right_after}, chi phí ${t.cost_before} → ${t.cost_after}.` : ''}</small>
    ${['PROPOSED', 'FAILED', 'SUSPENDED'].includes(x.status) ? button(`shadow:${x.lesson_id}`, 'Thử trên ca cũ', busy) : ''}${x.status === 'PASSED' ? button(`activate:${x.lesson_id}`, 'Duyệt dùng', busy, true) : ''}
    ${x.status === 'ACTIVE' ? button(`suspend:${x.lesson_id}`, 'Tạm dừng', busy) : ''}</li>`; }).join('')}</ul>`;
}

function html(m, busy) {
  if (m.error) return `<p class="va-note va-danger" role="alert">${esc(m.error)} <button type="button" class="va-button" data-va="reload">Tải lại</button></p>`;
  if (!m.data) return '<p class="va-note" role="status">Đang tải khiếu nại…</p>';
  if (!m.data.cases.length) return '<p class="va-note">Cửa hàng này chưa có khiếu nại nào.</p>';
  return `<div class="mei"><aside><h3>Khiếu nại</h3>${cases(m, busy)}<p class="va-note">Thứ tự đọc học từ ${m.data.learned_from} ca đã xác minh. ${tag('Dữ liệu mô phỏng', 'warn')}</p>${lessons(m, busy)}</aside>
    <div class="mei-file">${m.file ? detail(m, busy) : '<p class="va-note">Chọn một khiếu nại. Các ca trông giống nhau nhưng bằng chứng khác nhau.</p>'}</div></div>`;
}

Finora.views.complaints = { fresh, html };
})(window.Finora);
