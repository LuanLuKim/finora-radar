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
const STATE = { NEW: 'Mới', IN_PROGRESS: 'Đang đọc', ANSWERED: 'Có kết luận', WAITING_EVIDENCE: 'Chờ chứng từ', HANDED_OVER: 'Đã chuyển', VERIFIED: 'Đã xác minh' };
const STOP = {
  ENOUGH_EVIDENCE: 'Đã đủ bằng chứng. Đọc thêm chỉ tốn chi phí.', CONFLICT: 'Các nguồn mâu thuẫn. Cần người kiểm tra, hệ thống không tự chọn bên nào.',
  NO_SOURCE_LEFT: 'Không còn nguồn nào dùng được ở thời điểm này.', BUDGET_EXHAUSTED: 'Đã hết ngân sách đọc cho hồ sơ này.',
  WAITING: 'Bạn đang xem từng bước. Có thể đọc tiếp.',
};
const READ = { OK: ['Dùng được', 'good'], STALE: ['Khác kỳ, không dùng', 'warn'], LAGGING: ['Chưa cập nhật tới lúc giao dịch', 'warn'],
  EMPTY: ['Thiếu dòng của giao dịch', 'warn'], UNAVAILABLE: ['Không có', 'warn'] };
const LESSON = { PROPOSED: ['Mới đề xuất', 'neutral'], PASSED: ['Thử đạt, chờ duyệt', 'info'], FAILED: ['Thử không đạt', 'warn'], ACTIVE: ['Đang dùng', 'good'],
  SUSPENDED: ['Tạm dừng', 'danger'] };
const TEMPORARY = { letter: 'Sổ còn thiếu hoặc mâu thuẫn, nên phần này dựa vào thư đã được đọc hai lần độc lập. Cần chứng từ gốc trước khi đóng.',
  disputed: 'Các sổ cho kết luận này, nhưng có thư của bên nắm thông tin nói khác. Hãy hỏi lại trước khi đóng.',
  reference: 'Sổ giao dịch và sao kê khớp nhau, nhưng thông báo của khách ghi một mã không nguồn nào có. Hãy hỏi lại khách trước khi đóng.',
  links: 'Mới có một nguồn cho biết khoản thu trả cho hóa đơn nào. Nếu nguồn đó sai thì kết luận cũng sai.',
  charges: 'Mới có một nguồn cho biết số lần thu. Biên nhận của cả hai thông báo sẽ giúp phát hiện nếu sổ thiếu dòng.' };
const WORDS_OFF = { MODEL_OFF: 'AI đang tắt trên máy chủ.', MODEL_NOT_CONFIGURED: 'Máy chủ chưa cấu hình mô hình AI.', LOOKS_PERSONAL: 'Lời khách có thể chứa thông tin cá nhân nên không gửi cho AI.',
  QUOTE_NOT_FOUND: 'AI trích một câu không có trong lời khách nên kết quả bị loại.' };
const AI_OFF = { MODEL_OFF: 'AI đang tắt trên máy chủ.', NOTHING_READ: 'Hãy điều tra trước khi hỏi AI.', MODEL_NOT_CONFIGURED: 'Máy chủ chưa cấu hình mô hình AI.' };

const fresh = () => ({ data: null, error: '', open: '', file: null, cross: false, replay: null, ai: null, sent: '', problem: '', adding: false, found: null, wide: false, batch: null });
const short = (verdict, stop) => verdict ? tag(...SHORT[verdict]) : stop === 'CONFLICT' ? tag('Nguồn mâu thuẫn', 'danger') : tag(stop ? 'Còn mở' : 'Chưa điều tra', stop ? 'warn' : 'neutral');

function cases(m, busy) {
  return `<ul class="mei-cases">${m.data.cases.map(c => `<li><button type="button" data-va="mei:open:${esc(c.case_id)}" aria-pressed="${m.open === c.case_id}" ${busy ? 'disabled' : ''}>
    <strong>${esc(c.case_id)}</strong> ${short(c.verdict, c.stop_reason)}<small>${vnd(c.amount_vnd)}, hai thông báo cách ${c.gap_seconds} giây, đối tác ${esc(c.partner_id)}${STATE[c.status] ? `. ${STATE[c.status]}` : ''}${c.recheck?.length ? '. Đã có nguồn để kiểm lại' : c.provisional ? '. Kết luận tạm' : c.next_step === 'WAIT' ? `. Tự chạy lại khi có: ${c.waits_for.map(s => esc(m.data.sources[s])).join(' hoặc ')}` : c.next_step === 'PERSON' ? '. Cần người xem' : ''}${c.clock ? `. ${left(c.clock)[0]}` : ''}</small></button></li>`).join('')}</ul>`;
}

/** Work on many cases at once. Tables shared by several cases are opened and paid for once. */
function many(m, busy) {
  const rows = m.data.cases, fresh = rows.filter(c => !c.runs).slice(0, 100), ready = rows.filter(c => c.recheck?.length), late = rows.filter(c => c.can_wait && c.next_step === 'WAIT');
  const b = m.batch;
  return `<div class="va-tabs">${fresh.length > 1 ? button('batch:new', `Điều tra ${fresh.length} ca mới`, busy) : ''}${ready.length ? button('batch:ready', `Chạy lại ${ready.length} ca đã có sổ`, busy, true) : ''}
    ${late.length ? button('batch:late', `Mô phỏng sổ về cho ${late.length} ca đang chờ`, busy) : ''}</div>
    ${m.problem && !m.open && !m.adding ? `<p class="va-note va-danger" role="alert">${esc(m.problem)}</p>` : ''}
    ${b ? `<p class="va-note" role="status">${b.cases.length ? `Đã chạy ${b.cases.length} ca, ${b.cases.filter(c => c.verdict).length} ca có kết luận. Phí đọc ${b.cost} đơn vị${b.saved ? `, bớt ${b.saved} nhờ dùng chung sổ` : ''}.` : 'Chưa có sổ mới nào về.'}</p>` : ''}`;
}

const dateOf = value => value ? value.split('-').reverse().join('/') : '';
function left(c) {
  const n = Math.abs(c.days_left ?? 0);
  return { ON_TIME: [`Còn ${n} ngày làm việc`, 'neutral'], DUE_SOON: [n ? `Sắp hết hạn, còn ${n} ngày làm việc` : 'Hết hạn hôm nay', 'warn'],
    OVERDUE: [c.days_left == null ? 'Quá hạn' : `Quá hạn ${n} ngày làm việc`, 'danger'], CLOSED_IN_TIME: ['Đã xác minh trong hạn', 'good'], CLOSED_LATE: ['Xác minh sau hạn', 'danger'],
    NO_CALENDAR: ['Chưa tính được hạn', 'warn'] }[c.status];
}

function policy(m, busy) {
  const p = m.file.policy;
  if (!p) return '';
  const c = p.clock, rows = m.found?.passages || p.notices;
  const passage = x => `<li><strong>${esc(x.where)}</strong>, ${esc(x.title)} ${x.synthetic ? tag('Mô phỏng', 'warn') : ''}<blockquote>${esc(x.text)}</blockquote>${/^https:/.test(x.source_url || '') ? `<small><a href="${esc(x.source_url)}" target="_blank" rel="noopener noreferrer">Xem văn bản gốc</a></small>` : ''}</li>`;
  return `<div class="va-plan"><p>${tag(...left(c))} ${c.due ? `Hạn xử lý: <strong>${dateOf(c.due)}</strong>` : 'Chưa có lịch nghỉ lễ cho khoảng thời gian này nên Finora không đoán hạn.'}</p>
    <p><small>Tiếp nhận ${dateOf(c.received)}, tính tới ${dateOf(c.today)}. Căn cứ: ${esc(p.clause.where)}, ${esc(p.clause.title)}.${c.agree_by ? ` Nếu chưa rõ lỗi bên nào, cần thỏa thuận phương án với khách trước ${dateOf(c.agree_by)}.` : ''}</small></p>
    <details${m.found ? ' open' : ''}><summary>Quy định liên quan</summary><ul class="mei-steps">${passage(p.clause)}</ul>
      <p class="va-note">${p.reviewed ? '' : 'Luật này chưa được bộ phận pháp chế duyệt. '}${esc(c.calendar)}</p>
      <form data-va-form="mei-policy"><label>Tìm trong quy định và thông báo đối tác<input name="q" minlength="2" maxlength="300" required value="${esc(m.found?.query || '')}"></label>${save('Tìm', busy)}</form>
      ${rows.length ? `<ul class="mei-steps">${rows.map(passage).join('')}</ul>` : `<p>${m.found ? 'Không tìm thấy đoạn nào phù hợp.' : 'Đối tác này chưa có thông báo nào.'}</p>`}</details></div>`;
}

function answers(run, names) {
  const r = run.result, all = new Map(run.steps.flatMap(s => s.records).map(x => [x.id, x]));
  const rows = (r.verdict ? r.decisive_ids : r.conflicting_ids.length ? r.conflicting_ids : r.decisive_ids).map(id => all.get(id)).filter(Boolean);
  const money = [r.charged_times != null && `Số lần thu: <strong>${r.charged_times}</strong>`, r.returned_vnd != null && `Đã hoàn: <strong>${vnd(r.returned_vnd)}</strong>`,
    r.review_refund_vnd > 0 && `Cần xem xét hoàn: <strong>${vnd(r.review_refund_vnd)}</strong>`].filter(Boolean);
  const change = r.missing.length ? `<p>Cần một trong các nguồn sau:</p><ul>${r.missing.map(x => `<li><strong>${esc(x.ask)}</strong><small>Lý do: ${esc(x.why)}. Bên cung cấp: ${esc(x.provider)}.</small></li>`).join('')}</ul>` :
    `<p>${esc(r.could_change || 'Khi hai nguồn khớp nhau, hoặc một bên đính chính.')}</p>`;
  return `<div class="mei-answers" aria-live="polite">
    <section class="mei-main"><h3>Có thu trùng không?</h3><p class="mei-say">${r.verdict ? ANSWER[r.verdict] : 'Chưa kết luận được.'}</p>${r.provisional ? `<p>${tag('Kết luận tạm', 'warn')} ${TEMPORARY[r.provisional]}</p>` : ''}${money.length ? `<p>${money.join('. ')}.</p>` : ''}
      ${r.verdict ? '' : `<p>Còn có thể là: ${r.open.map(h => esc(names[h])).join('; ')}.</p>`}</section>
    <section><h3>Bằng chứng quyết định là gì?</h3>${rows.length ? `<ul>${rows.map(x => `<li>${esc(x.text)}<small><code>${esc(x.id)}</code>, có từ ${time(x.available_at)}</small></li>`).join('')}</ul>` : '<p>Chưa có bản ghi nào đủ để dựa vào.</p>'}</section>
    <section><h3>Vì sao dừng ở đây?</h3><p>${r.provisional ? 'Đủ để tạm kết luận theo nguồn đang có. Có thêm nguồn độc lập thì nên kiểm lại.' : esc(STOP[run.stop_reason])}</p><p>Đã đọc ${run.steps.length} nguồn, ${run.cost} đơn vị chi phí, chờ khoảng ${run.minutes} phút (giả định).</p></section>
    <section><h3>Điều gì có thể làm thay đổi kết luận?</h3>${change}</section></div>`;
}

const TOLD = { one: 'chỉ thu một lần', two: 'thu hai lần', returned: 'đã hoàn', not_returned: 'chưa hoàn khoản nào', same: 'hai giao dịch trả cùng một khoản', different: 'hai giao dịch trả hai khoản khác nhau' };
const REFUSED = { UNSURE: 'người viết chưa chắc', NO_QUOTE: 'câu trích không có trong thư', NOT_ENTITLED: 'người viết không phải bên nắm thông tin này', OTHER_CASE: 'thư nói về giao dịch khác',
  SECOND_READING: 'lần đọc độc lập không thấy ý này', CLASH: 'có thư khác nói ngược lại', NO_ENTRY: 'thư không nêu đủ mã giao dịch', BAD_VALUE: 'ý không hợp lệ', OLD: 'thư viết trước giao dịch' };
const AGENT_OFF = { MODEL_OFF: 'AI đang tắt trên máy chủ nên chưa đọc thư.', MODEL_NOT_CONFIGURED: 'Máy chủ chưa cấu hình mô hình AI.', NOTHING_TO_READ: 'Thư có thể chứa thông tin cá nhân nên không gửi cho AI.' };

/** What the agent traced in the letters, and what code did with it. The conclusion above is always the rules'. */
function agent(run, f) {
  const a = run.agent;
  if (!a) return '';
  if (a.status !== 'DONE') return `<div class="va-plan"><h4>Agent đọc thư</h4><p>${esc(AGENT_OFF[a.reason] || 'AI chưa trả lời được. Kết luận chỉ dựa vào các sổ.')}</p></div>`;
  const title = new Map(f.letters.map(x => [x.letter, `${f.senders[x.sender]}: ${x.subject}`])), kept = Object.values(a.findings);
  return `<div class="va-plan"><h4>Agent đọc thư ${tag('AI', 'info')}</h4><p>${esc(a.summary)}</p>
    <p><small>Đã mở ${a.opened.length} thư${a.opened.length ? `: ${a.opened.map(x => esc(title.get(x) || x)).join('; ')}` : ''}. ${a.hidden ? `${a.hidden} thư không gửi cho AI vì có thể chứa thông tin cá nhân.` : ''}</small></p>
    ${kept.length ? `<ul class="mei-steps">${kept.map(x => `<li><strong>${esc(TOLD[x.value])}</strong> ${tag('Đã kiểm hai lần', 'good')}<blockquote>${esc(x.quote)}</blockquote><small>${esc(title.get(x.letter) || x.letter)}</small></li>`).join('')}</ul>` : '<p>Không ý nào đủ điều kiện để dùng.</p>'}
    ${a.refused.length ? `<details><summary>Ý bị loại (${a.refused.length})</summary><ul>${a.refused.map(x => `<li>${esc(TOLD[x.value])}: ${esc(REFUSED[x.reason])}<small>${esc(title.get(x.letter) || x.letter)}</small></li>`).join('')}</ul></details>` : ''}
    ${!run.result.verdict && a.next_question ? `<p>AI đề xuất hỏi ${esc(a.next_question.to)}: ${esc(a.next_question.question)}</p>` : ''}</div>`;
}

function letters(m, busy) {
  const f = m.file, rows = f.letters || [];
  return `<details${rows.length ? ' open' : ''}><summary>Thư và ghi chú (${rows.length})</summary><p class="va-note">Agent đọc khi bấm điều tra. Lời khách và ghi chú chăm sóc khách hàng không được dùng làm bằng chứng.</p>
    ${rows.length ? `<ul class="mei-steps">${rows.map(x => `<li><strong>${esc(f.senders[x.sender])}</strong>: ${esc(x.subject)}<blockquote>${esc(x.text)}</blockquote><small>${time(x.at)}</small></li>`).join('')}</ul>` : ''}
    ${f.sample_letters && !rows.some(x => x.prepared) ? button('letters:', 'Nạp thư mẫu', busy) : ''}
    <form data-va-form="mei-letter"><label>Người viết${select('sender', f.senders || {})}</label><label>Tiêu đề<input name="subject" maxlength="160"></label>
      <label>Nội dung<textarea name="text" minlength="5" maxlength="3000" required></textarea></label>${save('Lưu thư', busy)}</form></details>`;
}

/** Both sides of each contradiction and the one question to ask. Nobody is assumed to be right. */
function questions(run) {
  const rows = run.questions || [];
  return rows.length ? `<div class="va-plan"><h4>Chỗ mâu thuẫn cần hỏi lại (${rows.length})</h4><ul class="mei-steps">${rows.map(q => `<li><strong>Hỏi ${esc(q.to)}:</strong> ${esc(q.question)}
    <small>${esc(q.between[0])}, nhưng ${esc(q.between[1])}.</small></li>`).join('')}</ul></div>` : '';
}

function why(second, sources) {
  if (!second) return '';
  const [bad, seen] = second.slips;
  const reason = second.reason === 'AMOUNT' ? 'khoản tiền lớn' : `khả năng nguồn này sai khoảng ${Math.round(second.doubt * 100)}%, tính từ các ca đã xác minh`;
  return `<p class="va-note">Đòi thêm nguồn thứ hai sau ${esc(sources[second.after])}: ${reason}.${second.says ? ' Lời khách không khớp với nguồn này.' : ''}${seen ? ` Với đối tác này, nguồn đó từng sai ${bad}/${seen} ca.` : ''}</p>`;
}

function trail(run, names, sources) {
  return `${why(run.second, sources)}${(run.rewritten || []).map(x => `<p class="va-note">Mã <code>${esc(x.from)}</code> trên thông báo được đọc là <code>${esc(x.to)}</code> theo luật đã duyệt.</p>`).join('')}
    ${(run.skipped || []).map(s => `<p class="va-note">Không đọc ${esc(s.title)}: ${s.checked ? READ[s.status][0].toLowerCase() : 'chưa dùng được'}.${s.from_cases.length ? ` ${s.from_cases.map(esc).join(', ')} cũng vừa gặp.` : ''} Bớt ${s.cost} đơn vị chi phí.</p>`).join('')}
    <h3>Đã đọc theo thứ tự nào</h3><ol class="mei-steps">${run.steps.map(s => `<li><strong>${esc(s.title)}</strong> ${tag(...READ[s.status])}${s.lesson_id ? ` ${tag('Theo bài học', 'info')}` : ''}${s.shared_from ? ` ${tag('Dùng chung sổ', 'info')}` : ''}
      <small>${esc(s.why)}</small>${s.records.length ? `<ul>${s.records.map(x => `<li>${esc(x.text)}</li>`).join('')}</ul>` : ''}</li>`).join('')}</ol>
    ${run.next ? `<p>Nguồn nên đọc tiếp: <strong>${esc(run.next.title)}</strong>, ${run.next.cost} đơn vị.</p>` : ''}
    ${run.result.rejected.length ? `<h3>Khả năng đã loại</h3><ul class="mei-steps">${run.result.rejected.map(x => `<li><strong>${esc(names[x.hypothesis])}</strong><small>${esc(x.why)}</small></li>`).join('')}</ul>` : ''}`;
}

function link(x, sources) {
  if (x.kind === 'SOURCE') return `${sources[x.source]}: ${READ[x.status][0].toLowerCase()}`;
  return { CONFLICT: x.about === 'charges' ? 'nguồn mâu thuẫn về số lần thu' : 'nguồn mâu thuẫn về hóa đơn', REFERENCE: 'đối tác ghi mã theo cách khác', PARTNER: `cùng đối tác ${x.partner_id}`,
    CHARGES: `cùng ${x.times} lần thu`, TIMING: `cùng ${x.timing}` }[x.kind];
}

/** Older cases with the same obstacle. The text says where the likeness comes from, so nobody has to trust a score. */
function similar(m, names, busy) {
  const s = m.file.similar, sources = m.data.sources;
  if (!s || (!s.cases.length && !s.precedent)) return '';
  return `<details open><summary>Ca cũ gặp cùng trở ngại (${s.cases.length})</summary><p class="va-note">Để tham khảo, không phải bằng chứng. Ca giống nhau vẫn có thể có kết quả khác nhau.</p>
    <ul class="mei-steps">${s.cases.map(c => `<li><strong>${esc(c.case_id)}</strong> ${c.verdict ? tag(...SHORT[c.verdict]) : tag('Còn mở', 'warn')}${c.verified ? ` ${tag('Đã xác minh', 'good')}` : ''}${c.overturned ? ` ${tag('Từng kết luận sai', 'danger')}` : ''}
      <small>Giống ở: ${c.relations.map(x => esc(link(x, sources))).join('; ')}.</small>
      ${c.helped_by.length ? `<p>Ca đó có kết luận sau khi có thêm: ${c.helped_by.map(x => esc(sources[x])).join(', ')}.</p>` : ''}${button(`open:${c.case_id}`, 'Mở ca này', busy)}</li>`).join('')}</ul>
    ${s.precedent ? `<p>Trong các ca cũ đã xác minh, ${s.precedent.cases} ca cùng đối tác gặp cùng trở ngại. Kết quả: ${Object.entries(s.precedent.verdicts).map(([k, n]) => `${esc(SHORT[k][0].toLowerCase())} ${n} ca`).join(', ')}.</p>` : ''}</details>`;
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

const OCR = { local: 'OCR đọc từ ảnh', live: 'SmartReader', fixture: 'Bản nhập sẵn, chưa qua OCR', typed: 'Nhập tay' };
const select = (name, items, empty) => `<select name="${name}">${empty ? `<option value="">${empty}</option>` : ''}${Object.entries(items).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join('')}</select>`;
const save = (text, busy) => `<button class="va-button" ${busy ? 'disabled' : ''}>${text}</button>`;
const clock = (name, value = '') => `<input type="datetime-local" step="1" name="${name}" value="${esc(value.slice(0, 19))}">`;

function newCase(busy) {
  return `<h2>Khiếu nại mới</h2><form data-va-form="mei-new"><label>Tiêu đề<input name="title" maxlength="120" value="Một hóa đơn, hai thông báo trừ tiền"></label>
    <label>Số tiền mỗi thông báo (đồng)<input name="amount" inputmode="numeric" required></label><label>Tài khoản hoặc ví của khách<input name="account" maxlength="60" required></label>
    <label>Mã đối tác thanh toán<input name="partner_id" maxlength="20" required></label>
    ${[1, 2].map(i => `<label>Thông báo ${i}, lúc${clock(`at${i}`)}</label><label>Mã giao dịch trên thông báo ${i}, nếu có<input name="ref${i}" maxlength="60"></label>`).join('')}
    ${save('Lập khiếu nại', busy)}</form>`;
}

function sources(m, busy) {
  const rows = m.file.sources || [];
  return `<details><summary>Dữ liệu các nguồn (${rows.length} tệp đã nạp)</summary>${rows.length ? `<ul class="mei-steps">${rows.map(t => `<li><strong>${esc(t.title)}</strong>, bản ${t.version_no}, ${t.row_count} dòng
      <small>${esc(t.file_name)}, ${t.period ? `kỳ ${esc(t.period)}` : `dữ liệu tới ${time(t.synced_to)}`}, nạp lúc ${time(t.at)}</small></li>`).join('')}</ul>` : ''}
    <p class="va-note">Tệp CSV hoặc Excel. Bản mới thay bản cũ cho lần điều tra sau, lần trước vẫn giữ nguyên.</p>
    <form data-va-form="mei-source"><label>Nguồn${select('source', m.data.sources)}</label><label>Tệp<input type="file" name="file" accept=".csv,.xlsx" required></label>
      <label>Dữ liệu cập nhật tới (mọi nguồn trừ bảng phân bổ)${clock('synced_to')}</label><label>Kỳ của bảng phân bổ, ví dụ 11/2026<input name="period" maxlength="7"></label>${save('Nạp tệp', busy)}</form>
    <p>Tệp mẫu: ${Object.entries(m.data.sources).map(([k, v]) => button(`template:${k}`, v, busy)).join(' ')}</p></details>`;
}

/** The customer's own words. A person confirms what the model read before it can make Finora doubt a table. */
function words(m, busy) {
  const rows = m.file.statements || [], said = m.data.says, open = rows.some(r => !r.confirmed);
  return `<details${open ? ' open' : ''}><summary>Lời khách (${rows.length})</summary><p class="va-note">Khách có thể nhầm. Finora chỉ so lời khách với các nguồn để tìm chỗ cần hỏi lại, không dùng làm bằng chứng.</p>
    ${rows.map(r => `<div class="va-plan"><blockquote>${esc(r.text)}</blockquote>
      ${r.confirmed ? `<p>${tag('Đã xác nhận', 'good')} ${esc(said[r.confirmed.says] || 'Khách không nói rõ')}.</p>` : `<p>${r.reason ? esc(WORDS_OFF[r.reason] || 'AI chưa đọc được.') : `AI đọc: <strong>${esc(r.unsure ? 'Khách nói lúc một, lúc hai khoản' : said[r.says] || 'Khách không nói rõ')}</strong>.${r.quote ? ` Căn cứ: “${esc(r.quote)}”.` : ''}${r.amount_vnd ? ` Số tiền khách nói: ${vnd(r.amount_vnd)}.` : ''}${r.refunded == null ? '' : r.refunded ? ' Khách nói đã được hoàn.' : ' Khách nói chưa được hoàn.'}`}</p>
      <form data-va-form="mei-words-ok:${esc(r.statement_id)}"><label>Khách nói<select name="says"><option value="">Không nói rõ</option>${Object.entries(said).map(([k, v]) => `<option value="${esc(k)}" ${k === r.says ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></label>${save('Xác nhận', busy)}</form>`}</div>`).join('')}
    <form data-va-form="mei-words"><label>Chép lời khách<input name="text" minlength="5" maxlength="1000" required value="${rows.length ? '' : esc(m.file.sample_words || '')}"></label>${save('Nhờ AI đọc', busy)}</form></details>`;
}

/** What verified cases taught about each partner's tables. */
function experience(m) {
  const rows = m.data.experience || [], p = m.data.policy;
  if (!rows.length) return '';
  return `<details><summary>Kinh nghiệm từ ca đã xác minh</summary><p class="va-note">Đòi hai nguồn khi khoản tiền từ ${vnd(p.second_from)} hoặc khả năng sai từ ${Math.round(p.doubt_from * 100)}%. Học thêm chỉ có thể làm chặt hơn.</p>
    <ul class="mei-steps">${rows.map(x => `<li>Đối tác ${esc(x.partner_id)}, ${esc(m.data.sources[x.source])}: sai ${x.wrong}/${x.cases} ca</li>`).join('')}</ul></details>`;
}

function receipts(m, busy) {
  const rows = m.file.receipts || [];
  return `<details${rows.some(r => !r.confirmed) ? ' open' : ''}><summary>Biên nhận (${rows.length})</summary><p class="va-note">Biên nhận chỉ giúp nối thông báo với mã giao dịch, không chứng minh được đã thu hai lần.</p>
    ${rows.map(r => `<div class="va-plan"><p>${tag(OCR[r.mode] || r.mode, ['local', 'live'].includes(r.mode) ? 'good' : 'warn')} ${r.confirmed ? r.confirmed.matches ? tag('Khớp khiếu nại', 'good') : tag('Không khớp khiếu nại, không dùng', 'warn') : 'Hãy so với ảnh gốc rồi xác nhận.'}</p>
      ${r.confirmed ? `<p>${vnd(r.confirmed.fields.amount_vnd)}, ${time(r.confirmed.fields.at)}, mã ${esc(r.confirmed.fields.txn_ref)}</p>` : `<form data-va-form="mei-confirm:${esc(r.receipt_id)}">
        <label>Số tiền<input name="amount" inputmode="numeric" required value="${esc(r.fields.amount_vnd ?? '')}"></label><label>Thời điểm${clock('at', r.fields.at || '')}</label>
        <label>Mã giao dịch<input name="txn_ref" maxlength="60" required value="${esc(r.fields.txn_ref || '')}"></label>${save('Xác nhận', busy)}</form>`}</div>`).join('')}
    <form data-va-form="mei-receipt"><label>Ảnh PNG hoặc JPG<input type="file" name="file" accept="image/png,image/jpeg" required></label>${save('Đọc ảnh', busy)}</form>
    ${m.file.has_sample ? button('sample:', 'Đọc ảnh mẫu', busy) : ''} ${button('typed:', 'Nhập tay', busy)}</details>`;
}

function outcome(m, names, busy) {
  const f = m.file, checks = f.verifications || [], sent = f.handoffs || [];
  return `<details><summary>Chuyển hồ sơ và xác minh</summary>${button('dossier:', 'Tải hồ sơ', busy)}
    ${sent.map(h => `<p>Đã ghi nhận chuyển cho ${esc(h.to)}, dựa trên lần ${h.run}. Hệ thống không tự gửi ra ngoài.</p>`).join('')}
    <form data-va-form="mei-handoff"><label>Chuyển cho<input name="to" maxlength="80" required></label><label>Ghi chú<input name="note" maxlength="500"></label>${save('Ghi nhận chuyển', busy)}</form>
    <h4>Kết quả xác minh độc lập</h4>${checks.map(v => `<p>${v.verdict ? esc(names[v.verdict]) : 'Đã rút xác minh'}. ${esc(m.data.basis[v.basis])}, ${esc(v.reference)} ${v.independent ? tag('Độc lập', 'good') : tag('Người xác minh đã nêu ý kiến, không tính', 'warn')}</p>`).join('')}
    <form data-va-form="mei-verify"><label>Kết quả đúng là${select('verdict', names, 'Rút xác minh trước đó')}</label><label>Căn cứ${select('basis', m.data.basis)}</label>
      <label>Số hoặc mã văn bản<input name="reference" minlength="3" maxlength="120" required></label><label>Ghi chú<input name="note" maxlength="500"></label>${save('Lưu xác minh', busy)}</form></details>`;
}

function scores(m) {
  const s = m.data.scores;
  if (!s) return '';
  const say = v => v ? esc(SHORT[v][0]) : 'Không có';
  return `<details class="mei-scores"><summary>Bảng chấm (${s.cases} ca đã xác minh)</summary>${s.cases ? `<dl class="va-facts"><div><dt>AI đúng ngay lần đầu</dt><dd>${s.ai_first_right}/${s.cases}</dd></div>
      <div><dt>AI đúng ở lần cuối</dt><dd>${s.ai_last_right}/${s.cases}</dd></div><div><dt>Chuyên viên đúng</dt><dd>${s.person_right}/${s.person_given}</dd></div>
      <div><dt>AI và người cùng sai</dt><dd>${s.both_wrong}</dd></div><div><dt>Chi phí đọc mỗi ca đúng</dt><dd>${s.cost_per_correct ?? 'Chưa tính được'}</dd></div></dl>
    <table><thead><tr><th>Ca</th><th>Đã xác minh</th><th>AI lần đầu</th><th>AI lần cuối</th><th>Chuyên viên</th></tr></thead><tbody>${s.rows.map(r => `<tr><td>${esc(r.case_id)}</td><td>${say(r.verified)}</td><td>${say(r.ai_first)}</td><td>${say(r.ai_last)}</td><td>${say(r.person)}</td></tr>`).join('')}</tbody></table>` :
    '<p>Chưa có ca nào được xác minh độc lập nên chưa chấm được.</p>'}<p class="va-note">${s.unverified} ca đã điều tra nhưng chưa xác minh, không tính đúng sai.</p></details>`;
}

function detail(m, busy) {
  const f = m.file, run = f.runs.at(-1), row = m.data.cases.find(c => c.case_id === m.open), names = m.data.hypotheses, c = f.complaint;
  return `<h2>${esc(c.title)}</h2><ul class="mei-notices">${c.notices.map(([id, at]) => `<li>Trừ <strong>${vnd(c.amount_vnd)}</strong><small>${time(at)}, thông báo ${esc(id)}</small></li>`).join('')}</ul>
    ${m.problem ? `<p class="va-note va-danger" role="alert">${esc(m.problem)}</p>` : ''}
    ${policy(m, busy)}
    <div class="va-tabs">${button(`run:${m.open}`, run ? 'Điều tra lại' : 'Điều tra giao dịch', busy, true)}${!run || run.stop_reason === 'WAITING' ? button(`step:${m.open}`, 'Đọc từng nguồn', busy) : ''}
      ${run && row?.can_wait ? button(`later:${m.open}`, 'Nhận chứng từ bổ sung', busy) : ''}
      ${run?.skipped?.length ? button(`reread:${m.open}`, 'Đọc lại mọi nguồn', busy) : ''}
      <button type="button" class="va-button" data-va="mei:cross:" aria-pressed="${m.cross}">Bắt buộc hai nguồn: ${m.cross ? 'bật' : 'tắt'}</button></div>
    ${!run ? '<p class="va-note">Chưa đọc nguồn nào. Finora sẽ chọn từng nguồn và dừng khi đủ bằng chứng.</p>' : `
      ${run.refutes ? `<p class="va-note va-warn" role="status">Chứng từ mới cho kết quả khác. Lần này thay cho lần ${run.refutes}.${run.suspended.length ? ' Bài học dựa trên nguồn sai đã tạm dừng.' : ''}${run.review_cases.length ? ` Nên xem lại: ${run.review_cases.map(esc).join(', ')}.` : ''}</p>` : ''}
      ${answers(run, names)}${agent(run, f)}${questions(run)}${trail(run, names, m.data.sources)}${similar(m, names, busy)}${model(m, names, busy)}${history(m, busy)}${opinion(m, names, busy)}`}${letters(m, busy)}${words(m, busy)}${sources(m, busy)}${receipts(m, busy)}${run ? outcome(m, names, busy) : ''}`;
}

const RULE = { PASSED: ['Thử đạt, chờ người khác duyệt', 'info'], FAILED: ['Thử không đạt', 'warn'], BLOCKED: ['Bị chặn', 'danger'], ACTIVE: ['Đang dùng', 'good'], SUSPENDED: ['Tạm dừng', 'warn'] };

function counterexample(a) {
  if (!a?.violation) return '';
  return `<p>Ví dụ làm lộ lỗi: phải đọc thành <code>${esc(a.violation.expected)}</code> nhưng luật đọc thành <code>${esc(a.violation.actual)}</code>.</p>
    <ul>${a.input_rows.filter(r => r.side === 'partner').map(r => `<li>${r.partner_id === 'OTHER_PARTNER' ? 'Một đối tác khác' : `Đối tác ${esc(r.partner_id)}`}, ngày ${dateOf(r.day)}, mã <code>${esc(r.code)}</code></li>`).join('')}</ul>`;
}

/** What several complaints show together: one request for one missing table, one rule for one repeated misreading. */
function together(m, busy) {
  const { groups = [], patterns = [], rules = [] } = m.data;
  if (!groups.length && !patterns.length && !rules.length) return '';
  const cases = ids => ids.map(esc).join(', ');
  return `<details class="mei-together" ${m.wide ? 'open' : ''}><summary>Nguyên nhân chung (${groups.length + patterns.length})</summary>
    ${groups.map(g => `<div class="va-plan"><p><strong>${esc(g.title)}</strong> của đối tác ${esc(g.partner_id)}, kỳ ${esc(g.period.split('-').reverse().join('/'))} chưa dùng được</p>
      <p>${g.cases.length} khiếu nại gặp phải: ${cases(g.cases)}.${g.open.length ? ` ${g.open.length} ca đang chờ nguồn này.` : ' Không ca nào phải chờ vì đã có nguồn thay thế.'}${g.saved ? ` Tránh đọc lại, bớt ${g.saved} đơn vị chi phí.` : ''}</p>
      ${g.open.length ? button(`request:${g.partner_id}|${g.period}|${g.source}`, 'Tải một yêu cầu chung', busy) : ''}</div>`).join('')}
    ${patterns.map(p => `<div class="va-plan"><p><strong>Đối tác ${esc(p.partner_id)} có thể đã đổi cách ghi mã</strong></p>
      <p>Thông báo ghi <code>${esc(p.sample.notice)}</code>, sổ ghi <code>${esc(p.sample.ledger)}</code>. Gặp ở ${p.cases.length} khiếu nại: ${cases(p.cases)}, sớm nhất ${dateOf(p.first_seen)}.</p>
      <p class="va-note">Hãy hỏi đối tác trước. Finora chỉ thấy dấu hiệu, chưa biết đối tác đổi từ ngày nào.</p>
      <form data-va-form="mei-rule:${esc(p.partner_id)}|${esc(p.channel)}|${esc(p.prefix)}"><label>Đối tác xác nhận áp dụng từ<input type="date" name="effective_from" required></label>
        <label>Số hoặc mã văn bản xác nhận<input name="reference" minlength="3" maxlength="120" required></label><label>Phạm vi muốn dùng${select('scope', m.data.rule_scopes)}</label>${save('Thử luật đọc mã', busy)}</form></div>`).join('')}
    ${rules.map(x => `<div class="va-plan"><p><strong>Bỏ <code>${esc(x.prefix)}</code> ở đầu mã của đối tác ${esc(x.partner_id)}</strong> ${tag(...RULE[x.status])}</p>
      <p>${esc(m.data.rule_scopes[x.scope])}. Đối tác xác nhận từ ${dateOf(x.effective_from)}, ${esc(x.reference)}.${x.reason ? ` ${esc(x.reason)}` : ''}</p>
      ${x.trial ? `<p>Thử trên ${x.trial.cases} khiếu nại có mã này: giải được thêm ${x.trial.resolved}, làm đổi kết luận cũ ${x.trial.harmed}. Đã thử phá bằng ${x.attack.cases} tình huống, chưa thấy lỗi.</p>` : ''}${counterexample(x.attack)}
      ${['PASSED', 'SUSPENDED'].includes(x.status) ? button(`rule-activate:${x.rule_id}`, 'Duyệt dùng', busy, true) : ''}${x.status === 'ACTIVE' ? `<p>Hãy điều tra lại: ${cases(x.from_cases)}.</p>${button(`rule-suspend:${x.rule_id}`, 'Tạm dừng', busy)}` : ''}</div>`).join('')}
    ${m.problem && !m.open ? `<p class="va-note va-danger" role="alert">${esc(m.problem)}</p>` : ''}</details>`;
}

function lessons(m, busy) {
  if (!m.data.lessons.length) return '';
  return `<h3>Bài học</h3><ul class="mei-steps">${m.data.lessons.map(x => { const t = x.trial; return `<li><strong>Đối tác ${esc(x.partner_id)}${x.when ? `, ${esc(x.when)}` : ''}: đọc ${esc(m.data.sources[x.first])} trước</strong> ${tag(...LESSON[x.status])}
    <small>Từ ${esc(x.from_case)}.${x.reason ? ` ${esc(x.reason)}` : ''}${t ? ` Thử trên ${t.cases} ca để riêng: đúng ${t.right_before} → ${t.right_after}, chi phí ${t.cost_before} → ${t.cost_after} khi chỉ đọc một nguồn. Ca phải đọc hai nguồn thì không bớt được.` : ''}</small>
    ${['PROPOSED', 'FAILED', 'SUSPENDED'].includes(x.status) ? button(`shadow:${x.lesson_id}`, 'Thử trên ca cũ', busy) : ''}${x.status === 'PASSED' ? button(`activate:${x.lesson_id}`, 'Duyệt dùng', busy, true) : ''}
    ${x.status === 'ACTIVE' ? button(`suspend:${x.lesson_id}`, 'Tạm dừng', busy) : ''}</li>`; }).join('')}</ul>`;
}

function html(m, busy) {
  if (m.error) return `<p class="va-note va-danger" role="alert">${esc(m.error)} <button type="button" class="va-button" data-va="reload">Tải lại</button></p>`;
  if (!m.data) return '<p class="va-note" role="status">Đang tải khiếu nại…</p>';
  return `<div class="mei"><aside><h3>Khiếu nại</h3>${button('new:', 'Lập khiếu nại mới', busy)}${many(m, busy)}${cases(m, busy)}<p class="va-note">Thứ tự đọc học từ ${m.data.learned_from} ca đã xác minh. ${tag('Dữ liệu mô phỏng', 'warn')}</p>${experience(m)}${lessons(m, busy)}</aside>
    <div class="mei-file">${scores(m)}${together(m, busy)}${m.adding ? `${m.problem ? `<p class="va-note va-danger" role="alert">${esc(m.problem)}</p>` : ''}${newCase(busy)}` : m.file ? detail(m, busy) : '<p class="va-note">Chọn một khiếu nại. Các ca trông giống nhau nhưng bằng chứng khác nhau.</p>'}</div></div>`;
}

// ------------------------------------------------------------------ actions. `io` is given by views/assurance.
const url = (id, tail = '') => `/mei/cases/${encodeURIComponent(id)}${tail}`;
const instant = value => value ? `${value.length === 16 ? `${value}:00` : value}+07:00` : '';
const amount = value => { const text = String(value).replace(/[.,\s]|đ|₫/g, ''); return /^\d+$/.test(text) ? Number(text) : null; };
async function base64(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let text = '';
  for (let i = 0; i < bytes.length; i += 32768) text += String.fromCharCode(...bytes.subarray(i, i + 32768));
  return btoa(text);
}
function download(name, text) {
  const link = document.createElement('a'), blob = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
  link.href = blob; link.download = name; link.click();
  setTimeout(() => URL.revokeObjectURL(blob), 1000);
}

/** Write, then show the case and the list as the server has them. */
async function write(io, id, tail, payload, done = () => {}) {
  const { m } = io;
  m.problem = '';
  let ok = false;
  await io.send(tail, payload, answer => { ok = true; done(answer); }, error => { m.problem = io.message(error); });
  if (!ok || !io.current()) return;
  const open = id || m.open;
  if (open) await io.ask(url(open), undefined, answer => { Object.assign(m, { open, file: answer }); }, error => { m.problem = io.message(error); });
  if (io.current()) return io.refresh();
}

/** After a file arrives, the server decides which waiting cases can run again. */
const rerun = (io, id, payload = {}) => write(io, id, '/mei/batch', payload, answer => { io.m.batch = answer; });

async function act(name, id, io) {
  const { m } = io, failed = error => { m.problem = io.message(error); };
  if (name === 'cross') { m.cross = !m.cross; return io.draw(); }
  if (name === 'batch') return rerun(io, '', id === 'new' ? { cases: m.data.cases.filter(c => !c.runs).slice(0, 100).map(c => c.case_id) } : id === 'late' ? { later: true } : {});
  if (name === 'new') { Object.assign(m, { adding: true, problem: '' }); return io.draw(); }
  if (name === 'template') return download(`mau-${id.toLowerCase()}.csv`, `\ufeff${m.data.templates[id]}`);
  if (name === 'open') return io.ask(url(id), undefined, answer => { Object.assign(m, { open: id, file: answer, adding: false, replay: null, ai: null, sent: '', problem: '', found: null }); }, failed);
  if (name === 'replay') return io.ask(url(m.open, `?replay=${encodeURIComponent(id)}`), undefined, answer => { m.replay = answer.replay; }, failed);
  if (name === 'ai') return io.ask(url(id, '/model'), undefined, answer => { m.ai = answer; }, failed);
  if (name === 'dossier') return io.ask(url(m.open, '/dossier'), undefined, answer => download(answer.file_name, answer.text), failed);
  if (name === 'sample' || name === 'typed') return write(io, m.open, url(m.open, '/receipts'), { [name]: true });
  if (name === 'letters') return write(io, m.open, url(m.open, '/letters'), { sample: true });
  if (name === 'request') {
    const [partner, period, source] = id.split('|');
    return io.ask(`/mei/groups/request?${new URLSearchParams({ partner, period, source })}`, undefined, answer => download(answer.file_name, answer.text), failed);
  }
  if (name === 'rule-activate' || name === 'rule-suspend') { m.wide = true; return write(io, '', `/mei/rules/${encodeURIComponent(id)}/${name.slice(5)}`, {}); }
  if (['shadow', 'activate', 'suspend'].includes(name)) return write(io, '', `/mei/lessons/${encodeURIComponent(id)}/${name}`, {});
  const last = m.file.runs.at(-1), read = last?.stop_reason === 'WAITING' ? last.steps.length : 0;
  // The step count comes from the server's last answer, so a repeated click never skips a source.
  return write(io, id, url(id, '/run'), { cross_check: m.cross, ...(name === 'step' && { steps: read + 1 }), ...(name === 'later' && { later: true }), ...(name === 'reread' && { reread: true }) },
    () => { m.ai = null; m.sent = ''; m.replay = null; });
}

async function submit(kind, v, io) {
  const { m } = io, stop = text => { m.problem = text; io.draw(); }, [form, id] = kind.split(':');
  if (form === 'mei') {
    if (!v.verdict && !v.first_source) { m.sent = 'Hãy chọn kết luận hoặc nguồn nên đọc trước.'; return io.draw(); }
    return write(io, m.open, url(m.open, '/feedback'), { verdict: v.verdict || null, first_source: v.first_source || null, note: v.note || '' },
      () => { m.sent = 'Đã lưu ý kiến, chưa dùng làm nhãn đúng.'; });
  }
  if (form === 'mei-rule') {
    const [partner_id, channel, prefix] = id.split('|');
    m.wide = true;
    return write(io, '', '/mei/rules', { partner_id, channel, prefix, effective_from: v.effective_from, reference: v.reference, scope: v.scope });
  }
  if (form === 'mei-policy') return io.ask(url(m.open, `/policy?q=${encodeURIComponent(v.q)}`), undefined, answer => { m.found = answer; m.problem = ''; }, error => { m.problem = io.message(error); });
  if (form === 'mei-new') {
    let made = '';
    const notices = [1, 2].filter(i => v[`at${i}`]).map(i => ({ at: instant(v[`at${i}`]), ...(v[`ref${i}`] && { txn_ref: v[`ref${i}`] }) }));
    await io.send('/mei/cases', { title: v.title, amount_vnd: amount(v.amount), account: v.account, partner_id: v.partner_id, notices },
      answer => { made = answer.case_id; m.problem = ''; }, error => { m.problem = io.message(error); });
    if (!made || !io.current()) return;
    await act('open', made, io);
    return io.current() ? io.refresh() : undefined;
  }
  if (form === 'mei-source' || form === 'mei-receipt') {
    if (!v.file?.size) return stop('Hãy chọn tệp.');
    if (v.file.size > (form === 'mei-source' ? 2 : 5) * 1048576) return stop(`Tệp lớn hơn ${form === 'mei-source' ? 2 : 5} MB.`);
    const data = await base64(v.file);
    if (!io.current()) return;
    return form === 'mei-receipt' ? write(io, m.open, url(m.open, '/receipts'), { data }) :
      write(io, m.open, url(m.open, '/sources'), { source: v.source, data, file_name: v.file.name, ...(v.source === 'ALLOCATION' ? { period: v.period } : { synced_to: instant(v.synced_to) }) })
        .then(() => io.current() && !m.problem && m.data?.cases.some(c => c.case_id === m.open && c.recheck?.length) ? rerun(io, m.open) : undefined);
  }
  if (form === 'mei-confirm') return write(io, m.open, url(m.open, `/receipts/${encodeURIComponent(id)}/confirm`), { amount_vnd: amount(v.amount), at: instant(v.at), txn_ref: v.txn_ref });
  if (form === 'mei-letter') return write(io, m.open, url(m.open, '/letters'), { sender: v.sender, subject: v.subject || '', text: v.text });
  if (form === 'mei-words') return write(io, m.open, url(m.open, '/statements'), { text: v.text });
  if (form === 'mei-words-ok') return write(io, m.open, url(m.open, `/statements/${encodeURIComponent(id)}/confirm`), { says: v.says || null });
  if (form === 'mei-handoff') return write(io, m.open, url(m.open, '/handoff'), { to: v.to, note: v.note || '' });
  if (form === 'mei-verify') return write(io, m.open, url(m.open, '/verify'), { verdict: v.verdict || null, basis: v.basis, reference: v.reference, note: v.note || '' });
}

Finora.views.complaints = { fresh, html, act, submit };
})(window.Finora);
