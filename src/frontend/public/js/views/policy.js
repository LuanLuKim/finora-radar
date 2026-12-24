import { esc, date, icon } from './owner-ui.js';
import { citations, mountPolicySources } from './policy-sources.js';
import { amendment, amendmentBody, amendmentCodes, amendmentForm, cause, channel, financialTerms, referenceCard, validity } from './amendments.js';

const list = values => values?.length ? `<ul>${values.map(value => `<li>${esc(value)}</li>`).join('')}</ul>` : '';
const button = (action, title, symbol) =>
  `<button class="ac-btn" type="button" data-policy-action="${action}">${symbol ? icon(symbol) : ''}${title}</button>`;
const states = {
  resolved: 'Có căn cứ', insufficient: 'Còn thiếu', conflict: 'Mâu thuẫn', candidate: 'Cần xác minh',
};
const outOfDate = { expired: 'Hết hiệu lực', not_effective: 'Chưa hiệu lực' };
const documents = {
  'reference/merchant_provider_contracts.csv': 'Hợp đồng', 'reference/sla_policies.csv': 'Quy định ân hạn',
  'reference/root_causes.csv': 'Hướng dẫn đối soát', 'data/sales_orders.csv': 'Đơn hàng',
  'data/settlements.csv': 'Bảng kê', 'data/settlement_lines.csv': 'Dòng bảng kê', 'data/payments.csv': 'Giao dịch',
};

function source(item, prefix = '') {
  const title = Object.hasOwn(documents, item.document) && !item.approved_at && documents[item.document];
  return `<div class="pc-source"><b>${prefix}${title || esc(item.document)} · ${esc(item.reference)}</b>
    <p>${esc(item.excerpt)}</p>
    <small>${title ? esc(item.document) + ' · ' : ''}${item.effective_from ? validity(item) + ' · ' : ''}Bản ${esc(item.version)}${item.locator ? ' · ' + esc(item.locator).replace(/^row:/, 'dòng ') : ''}</small></div>`;
}

function claim(item) {
  const label = Object.hasOwn(outOfDate, item.lookup) ? outOfDate[item.lookup] :
    Object.hasOwn(states, item.status) ? states[item.status] : states.candidate;
  return `<article class="pc-claim">
    <div class="pc-line"><b>${item.path_code ? esc(cause(item.path_code)) + ' · ' : ''}${esc(item.title)}</b><span class="pc-state" data-status="${esc(item.status)}">${label}</span></div>
    <p>${esc(item.answer)}</p>
    ${item.missing?.length ? `<div class="pc-gap"><strong>Cần bổ sung</strong>${list(item.missing)}</div>` : ''}
    ${item.sources?.length ? `<details><summary>Tra nguồn (${item.sources.length})<span class="sr-only"> · ${esc(item.title)}</span></summary>
      ${item.sources.map(row => source(row)).join('')}</details>` : ''}
  </article>`;
}

function change(item) {
  return `<div class="pc-change"><b>${esc(item.title)}</b>${list(item.differences)}<p>${esc(item.impact)}</p>
    <details><summary>So sánh hai bản</summary>${source(item.previous, 'Bản trước · ')}${source(item.current, 'Áp dụng · ')}</details></div>`;
}

function pathCard(path, cases, asOf) {
  const answered = path.deadline_status === 'resolved' && path.deadline;
  const past = path.deadline_state === 'past';
  const conflict = path.agreement_status === 'conflict' || path.deadline_status === 'conflict';
  const deadline = answered ? `${date(path.deadline)}${past ? ' · Đã qua hạn' : path.deadline_state === 'open' ? ' · Còn hạn' : ''}` :
    path.deadline_status === 'conflict' ? 'Điều khoản mâu thuẫn' : 'Chưa xác minh';
  return `<section class="pc-path">
    <div class="pc-line"><h3>${cases > 1 ? esc(cause(path.code)) : 'Bước tiếp theo'}</h3><small>Chốt ${date(asOf)}</small></div>
    ${conflict ? '<p class="pc-warning">Các phụ lục có điều khoản mâu thuẫn. Cần xác nhận bản ưu tiên.</p>' : ''}
    <p>${esc(path.next_step)}</p>
    <dl class="pc-facts">
      <dt>Đầu mối</dt><dd>${esc(path.contact)}</dd>
      ${path.deadline_status !== 'not_applicable' ? `<dt>Hạn phản hồi</dt><dd class="${past || !answered ? 'pc-gap' : ''}"><b>${deadline}</b></dd>` : ''}
      ${path.reminder_on ? `<dt>Nhắc nội bộ</dt><dd>${date(path.reminder_on)}</dd>` : ''}
    </dl>
    <details><summary>Chứng từ cần đối chiếu</summary>${list(path.evidence)}
      ${path.missing?.length ? `<b class="pc-gap">Còn thiếu</b>${list(path.missing)}` : ''}</details>
  </section>`;
}

export function policyPanel(answer) {
  const { contracts = [], changes = [], resolution_paths: paths = [], amendments = [], claims = [] } = answer;
  const canAdd = answer.can_propose_amendment && contracts.length === 1;
  const active = new Set(paths.filter(path => path.agreement_status === 'resolved').flatMap(path => path.agreement_ids || []));
  return `<div class="pc-tools">
    <button type="button" class="ac-btn" data-policy-action="sources" aria-haspopup="dialog">${icon('doc')}Nguồn chính sách</button>
    ${canAdd ? button('add', 'Bổ sung phụ lục', 'plus') : ''}
    <button type="button" class="ac-btn pc-reload" data-cmd="reload" aria-label="Tải lại hồ sơ và hợp đồng">Tải lại</button>
  </div>
  <div role="status" data-policy-status></div>
  ${citations(answer.policy_citations)}
  <div class="pc-grid">
    <div class="pc-steps">
      ${paths.map(path => pathCard(path, paths.length, answer.as_of)).join('')}
      ${contracts.length ? `<section><h3>Hợp đồng áp dụng</h3>
        ${contracts.map(row => `<div class="pc-contract"><b>${esc(row.contract_id)} · ${channel(row)}</b>
          <small>Giao dịch ${date(row.transaction_date)} · ${validity(row)}</small></div>`).join('')}</section>` : ''}
      ${changes.length ? `<section><h3>Thay đổi so với kỳ trước</h3>${changes.map(change).join('')}</section>` : ''}
      ${answer.references?.length ? `<section><h3>Nguồn phí và kỳ chuyển tiền · chỉ đối chiếu</h3>${answer.references.map(referenceCard).join('')}</section>` : ''}
      ${amendments.length ? `<section><h3>Phụ lục của hợp đồng</h3>${amendments.map(row => amendment(row, '',
        active.has(row.agreement_id) ? 'Đang áp dụng' : '')).join('')}</section>` : ''}
    </div>
    <section><h3>Căn cứ theo từng khoản</h3>
      ${claims.map(claim).join('') || '<p>Chưa có đủ chứng từ để đối chiếu.</p>'}</section>
  </div>`;
}

function upload(file) {
  if (file.size > 2 * 1024 * 1024) throw new Error('Tệp vượt quá 2 MB.');
  if (/\.txt$/i.test(file.name)) return file.text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('Không thể đọc tệp.'));
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.readAsDataURL(file);
  });
}

// A library citation is not a signed extraction. Copy only editable workflow terms,
// never financial terms, review decisions, identities, or an origin supplied by the client.
export function reviewedDraft(answer, row, source, clause) {
  const contract = answer?.contracts?.[0], code = clause?.code;
  if (!source?.id || !source.sha256 || !Number.isInteger(source.version) || !clause?.id ||
      !contract || !code || answer.contracts.length !== 1 || answer.can_propose_amendment !== true ||
      answer.case_key !== row.case_key || answer.release_id !== row.release_id ||
      source.release_id !== row.release_id || source.merchant_id !== row.merchant_id ||
      source.contract_id !== contract.contract_id || source.provider_code !== contract.provider_code ||
      source.source_kind !== 'private_contract' || source.superseded || clause.status !== 'reviewed' ||
      !amendmentCodes(answer).includes(code) || !source.clauses?.includes(clause)) return null;
  const current = answer.policy_citations?.some(c => c.source_id === source.id && c.clause_id === clause.id &&
    c.status === clause.status && c.code === code && c.source_kind === source.source_kind &&
    c.version === source.version && c.sha256 === source.sha256 && c.title === source.title &&
    c.reference === clause.reference && c.page === clause.page);
  if (!current) return null;
  const terms = clause.terms || {}, fields = {};
  if (amendmentCodes(answer).length > 1) fields.path_code = code;
  for (const key of ['effective_from','effective_to','signed_on','contact','retroactive_reference']) {
    if (typeof terms[key] === 'string') fields[key] = terms[key];
  }
  if (code === 'PAYOUT_NETTING' && ['delivery','handover'].includes(terms.penalty_basis))
    fields.penalty_basis = terms.penalty_basis;
  if (['settlement_date','delivered_at','expected_payout_date','due_with_grace'].includes(terms.deadline_event)) {
    fields.deadline_event = terms.deadline_event;
    if (Number.isInteger(terms.deadline_days) && terms.deadline_days >= 0 && terms.deadline_days <= 3650)
      fields.deadline_days = terms.deadline_days;
    if (['calendar','business'].includes(terms.day_type)) fields.day_type = terms.day_type;
  }
  if (Array.isArray(terms.evidence) && terms.evidence.every(s => typeof s === 'string'))
    fields.evidence = [...terms.evidence];
  return {document:source.title, reference:clause.reference, excerpt:clause.excerpt, fields};
}

function importTerms(form, extract, save, initial) {
  const $ = selector => form.querySelector(selector);
  const fields = form.elements, file = $('[data-document]'), paste = $('[data-paste]');
  const source = $('[data-source]'), panel = $('[data-result]'), button = $('[data-extract]');
  const proof = $('[data-proof]'), submit = $('[type=submit]');
  let candidates = [], origin = null, draft = null, run = 0;
  function use(candidate) {
    if (draft) {
      fields.document.value = '';
      proof.querySelector('[data-draft-note]')?.remove();
    }
    draft = initial && candidate === initial ? initial : null;
    origin = candidate?.origin || null;
    proof.hidden = !origin && !draft;
    fields.document.readOnly = !!draft;
    fields.source_verified.checked = false;
    fields.source_verified.required = fields.reference.readOnly = fields.excerpt.readOnly = !proof.hidden;
    const values = candidate?.fields || {};
    if (fields.path_code) {
      fields.path_code.value = values.path_code || (values.penalty_basis ? 'PAYOUT_NETTING' : '');
      fields.path_code.dispatchEvent(new Event('change'));
    }
    fields.reference.value = candidate?.reference || '';
    fields.excerpt.value = candidate?.excerpt || '';
    fields.evidence.value = (values.evidence || []).join('\n');
    for (const key of ['effective_from', 'effective_to', 'signed_on', 'penalty_basis', 'deadline_event',
      'deadline_days', 'day_type', 'contact', 'retroactive_reference']) {
      if (fields[key]) fields[key].value = values[key] ?? '';
    }
    fields.deadline_event.dispatchEvent(new Event('change'));
    if (draft) {
      $('.pc-import').open = false;
      fields.document.value = draft.document;
      const note = document.createElement('p');
      note.dataset.draftNote = '';
      note.textContent = 'Bản nháp từ trích dẫn đã rà. Kiểm tra với bản gốc trước khi gửi. Phụ lục sẽ được ghi nhận như nhập tay.';
      proof.prepend(note);
    }
    if (origin && !fields.document.value && file.files.length) fields.document.value = file.files[0].name.slice(0, 160);
    fields.document.focus();
  }
  function invalidate() {
    run++;
    candidates = [];
    panel.replaceChildren();
    if (origin || draft) use(null);
    button.disabled = false;
    submit.disabled = submit.hidden || source.value === 'public_policy';
    if (source.value === 'public_policy') panel.textContent = 'Chỉ dùng để so sánh. Nguồn công khai không xác lập quyền hoặc hạn hợp đồng.';
  }
  file.onchange = () => { paste.value = ''; invalidate(); };
  paste.oninput = () => { file.value = ''; invalidate(); };
  source.onchange = invalidate;
  $('[data-manual]').onclick = () => use(null);
  panel.onclick = async e => {
    const pick = e.target.closest('[data-choose]');
    if (pick && candidates[pick.dataset.choose]?.origin) use(candidates[pick.dataset.choose]);
    const action = e.target.closest('[data-save-ref]');
    if (!action) return;
    const candidate = candidates[action.dataset.saveRef], card = action.closest('article');
    const message = card.querySelector('[data-feedback]'), name = card.querySelector('[data-title]').value.trim();
    if (!name || !card.querySelector('[data-confirm]').checked) {
      message.textContent = 'Nhập tên tài liệu và xác nhận đã so với bản gốc.';
      return;
    }
    action.disabled = true;
    try {
      await save({document:name, reference:candidate.reference, excerpt:candidate.excerpt,
        origin:candidate.reference_origin, reference_only:true, source_verified:true});
    } catch (error) {
      message.textContent = error.status === 409 ? 'Đã lưu hoặc hồ sơ đã thay đổi. Tải lại để kiểm tra.' :
        'Chưa lưu được. Kiểm tra tên tài liệu và đọc lại trích đoạn.';
      action.disabled = false;
    }
  };
  button.onclick = async () => {
    const selected = file.files[0], ticket = ++run;
    if (!selected && !paste.value.trim()) {
      panel.textContent = 'Chọn tệp hoặc dán đoạn văn bản cần đọc.';
      return;
    }
    button.disabled = submit.disabled = true;
    panel.textContent = 'Đang tìm điều khoản…';
    try {
      const format = selected ? selected.name.split('.').pop().toLowerCase() : 'text';
      const content = selected ? await upload(selected) : paste.value;
      if (ticket !== run || !form.isConnected) return;
      const result = await extract({ content, format: format === 'txt' ? 'text' : format, source_kind: source.value });
      if (ticket !== run || !form.isConnected) return;
      candidates = result.candidates;
      const privateSource = result.source_kind === 'private_contract';
      panel.innerHTML = `<p>${privateSource ? 'Bản trích chưa duyệt. Chọn điều khoản rồi kiểm tra từng trường.' :
        'Chỉ tham khảo. Chính sách công khai không thay thế hợp đồng riêng.'}</p>
        ${result.skipped ? `<p class="pc-gap">Đã bỏ qua ${result.skipped} đoạn quá dài, có dữ liệu riêng hoặc chưa nhận diện được.</p>` : ''}
        ${candidates.map((row, i) => `<article class="pc-source">
          <b>${esc(row.reference)}</b><p>${esc(row.excerpt)}</p>
          ${financialTerms(row)}
          ${list(row.warnings)}
          ${row.reference_origin ? `<label>Tên tài liệu<input data-title maxlength="160" value="${esc(selected?.name || '')}"></label>
            <label class="ac-check"><input type="checkbox" data-confirm>Đã đối chiếu với bản gốc của hợp đồng này</label>
            <button class="ac-btn" type="button" data-save-ref="${i}">Lưu để đối chiếu</button><p data-feedback></p>` : ''}
          ${row.origin ? `<button class="ac-btn" type="button" data-choose="${i}">Dùng trích đoạn này</button>` : ''}
        </article>`).join('') || '<p>Chưa đọc được điều khoản. Với bản scan, dán đoạn văn bản đã nhận dạng. Với Excel, dùng dòng đầu làm tiêu đề.</p>'}`;
    } catch (error) {
      if (ticket !== run) return;
      panel.textContent = error.status === 409 ? 'Hồ sơ đã đổi. Tải lại trước khi đọc.' :
        'Kiểm tra tệp tối đa 2 MB. Dùng PDF có chữ (tối đa 50 trang), Excel không công thức hoặc văn bản UTF-8.';
    } finally {
      if (ticket === run) {
        button.disabled = false;
        submit.disabled = submit.hidden || source.value === 'public_policy';
      }
    }
  };
  if (initial) use(initial);
  form.addEventListener('input', event => {
    if ((origin || draft) && event.target !== fields.source_verified) fields.source_verified.checked = false;
  });
  return () => ({origin, draft});
}

// Gắn dữ liệu với đúng vùng hồ sơ. Chuyển đơn sẽ tháo cả vùng và các trình xử lý.
export function mountPolicy(slot, { path, request, row, modal }) {
  let data, busy = false;
  const status = () => slot.querySelector('[data-policy-status]');
  function lock(value) {
    busy = value;
    slot.setAttribute('aria-busy', String(value));
    for (const control of slot.querySelectorAll('button')) control.disabled = value;
  }
  async function load(focus = '') {
    if (busy) return;
    lock(true);
    const progress = 'Đang tra hợp đồng…';
    if (status()) status().textContent = progress;
    else slot.innerHTML = `<p role="status">${progress}</p>`;
    try {
      const answer = await request(path);
      if (!slot.isConnected) return;
      if (answer.case_key !== row.case_key || answer.release_id !== row.release_id)
        throw Object.assign(new Error(), { status: 409 });
      data = answer;
      slot.innerHTML = policyPanel(answer);
    } catch (error) {
      if (!slot.isConnected) return;
      if (error.status === 409) {
        data = null;
        slot.innerHTML = '<p class="pc-warning" role="alert">Hồ sơ hoặc phụ lục đã thay đổi. Tải lại hồ sơ trước khi tiếp tục.</p><button type="button" class="ac-btn" data-cmd="reload">Tải lại hồ sơ</button>';
      } else {
        data = null;
        slot.innerHTML = `<p role="alert">${error.status === 403 ? 'Bạn không có quyền xem hợp đồng của cửa hàng này.' : 'Chưa tải được căn cứ hợp đồng.'}</p>${button('retry', 'Thử lại')}`;
      }
    } finally {
      lock(false);
      if (focus && !slot.closest('[hidden]')) slot.querySelector(`[data-policy-action="${focus}"]`)?.focus({preventScroll: true});
    }
  }
  function propose(selection = null) {
    const answer = data;
    const currentDraft = latest => selection && window.Finora.identity.id === selection.actor &&
      reviewedDraft(latest, row, selection.source, selection.clause);
    const initial = currentDraft(answer);
    if (selection && !initial) {
      status().textContent = 'Trích dẫn hoặc quyền đã thay đổi. Mở lại nguồn đúng phiên bản để lập phụ lục.';
      return;
    }
    const dialog = modal('Bổ sung phụ lục', amendmentForm(answer), 'Gửi chủ cửa hàng duyệt', async values => {
      if (!slot.isConnected || data !== answer || busy) throw Object.assign(new Error(), {status: 409});
      const body = amendmentBody(answer, values);
      const {origin, draft} = getSource();
      if (origin || draft) {
        if (!values.source_verified)
          throw Object.assign(new Error(), {policyMessage:'Hãy xác nhận đã đối chiếu với bản gốc.'});
        if (/hồi tố|retroactive/i.test(body.excerpt) && !body.retroactive_reference)
          throw Object.assign(new Error(), {policyMessage:'Bổ sung điều khoản cho phép hồi tố.'});
        if (origin) Object.assign(body, {origin, source_verified:true});
      }
      lock(true);
      try {
        if (draft) {
          const latest = await request(path);
          if (!dialog.open || !slot.isConnected || data !== answer || !currentDraft(latest) ||
              getSource().draft !== draft || !form.elements.source_verified.checked ||
              (draft.fields.path_code && body.path_code !== draft.fields.path_code) ||
              body.document !== draft.document || body.reference !== draft.reference || body.excerpt !== draft.excerpt ||
              (draft.fields.signed_on && body.signed_on !== draft.fields.signed_on))
            throw Object.assign(new Error(), {status:409});
        }
        const result = await request(path + '/amendments', body);
        if (!slot.isConnected) return;
        data = { ...answer, amendments: [result.amendment, ...(answer.amendments || [])] };
        slot.innerHTML = policyPanel(data);
        status().textContent = 'Đã gửi chủ cửa hàng duyệt. Phụ lục chưa được áp dụng.';
        slot.closest('.ac-scroll').scrollTop = 0;
      } catch (error) {
        error.policyMessage = {
          400: 'Kiểm tra ngày hiệu lực, trích đoạn và đầu mối. Xóa thông tin cá nhân và ký tự < hoặc >.',
          403: 'Bạn không có quyền gửi phụ lục cho cửa hàng này.',
          409: 'Điều khoản có thể đã tồn tại, nguồn hoặc hồ sơ đã thay đổi. Đóng cửa sổ và tải lại để kiểm tra.',
        }[error.status] || 'Chưa xác nhận được kết quả. Tải lại để kiểm tra trước khi gửi lần nữa.';
        throw error;
      } finally {
        lock(false);
      }
    });
    dialog.classList.add('pc-dialog');
    const form = dialog.querySelector('form'), duration = form.querySelector('[data-duration]');
    const submit = form.querySelector('[type=submit]');
    submit.hidden = submit.disabled = !answer.can_propose_amendment;
    const {path_code:branch, penalty_basis:penalty} = form.elements;
    if (branch && penalty) {
      const togglePenalty = () => {
        penalty.disabled = penalty.closest('label').hidden = branch.value !== 'PAYOUT_NETTING';
        if (penalty.disabled) penalty.value = '';
      };
      branch.addEventListener('change', togglePenalty);
      togglePenalty();
    }
    form.elements.deadline_event.addEventListener('change', event => {
      duration.hidden = !event.target.value;
      form.elements.deadline_days.disabled = form.elements.day_type.disabled = duration.hidden;
    });
    const getSource = importTerms(form, body => request(path + '/extract', {...body, release_id:answer.release_id}), async body => {
      if (busy || !slot.isConnected || data !== answer) throw Object.assign(new Error(), {status:409});
      lock(true);
      try {
        await request(path + '/amendments', {...body, release_id:answer.release_id});
      } finally { lock(false); }
      dialog.close();
      if (slot.isConnected) await load('add');
    }, initial);
    dialog.addEventListener('close', () => slot.querySelector('[data-policy-action="add"]')?.focus({preventScroll:true}));
  }
  function showSources(trigger) {
    const answer = data, contracts = answer.contracts || [];
    const canAmend = contracts.length === 1 && answer.can_propose_amendment;
    const dialog = document.createElement('dialog');
    dialog.className = 'ps-dialog';
    dialog.setAttribute('aria-label', 'Nguồn chính sách');
    dialog.innerHTML = `<div class="ps-top"><b>Hồ sơ ${esc(row.case_key)}</b>
      <button type="button" class="btn" data-close-sources>Về hợp đồng</button></div>
      <div data-policy-library></div>`;
    slot.append(dialog);
    let changed = false, selection = null;
    dialog.querySelector('[data-close-sources]').onclick = () => dialog.close();
    dialog.onclose = async () => {
      dialog.remove();
      if (!slot.isConnected || data !== answer) return;
      if (changed || selection) await load('sources');
      else trigger.focus({preventScroll:true});
      if (selection && slot.isConnected && data && !busy) propose(selection);
    };
    dialog.showModal();
    mountPolicySources(dialog.querySelector('[data-policy-library]'), {
      mid: row.merchant_id, shop: window.Finora.state.store.shop().name, releaseId:answer.release_id,
      contractIds: contracts.map(c => c.contract_id), citation: answer.policy_citations?.[trigger.dataset.citation],
      amendCode: canAmend && amendmentCodes(answer), request,
      onChange: () => { changed = true; },
      onAmend: (source, clause) => {
        selection = {source, clause, actor:window.Finora.identity.id};
        dialog.close();
      },
    });
  }
  slot.addEventListener('click', event => {
    const trigger = event.target.closest('[data-policy-action]');
    const action = trigger?.dataset.policyAction;
    if (!action || busy) return;
    if (action === 'sources' && data) {
      event.preventDefault();
      showSources(trigger);
    }
    if (action === 'add' && data?.can_propose_amendment && data.contracts?.length === 1) propose();
    if (action === 'retry') load('sources');
  });
  load();
}
