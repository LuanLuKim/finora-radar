import { bindDrop, encodeUpload, mountTables, uploadBox } from './uploaded-data.js';
import { date, esc, icon } from './owner-ui.js';
import { cause, channel, financialTerms } from './amendments.js';
import { editTranscript } from './contract-transcript.js';

const PRIVATE = 'private_contract', PUBLIC = 'public_policy';
const LIMIT = 2_000_000;
const lookup = (values, key, fallback = '') => Object.hasOwn(values, key) ? values[key] : fallback;
const statuses = {
  needs_review: ['Cần người kiểm tra', 'warn'],
  rejected: ['Không sử dụng', 'danger'],
  auto_verified: ['Chờ chủ cửa hàng duyệt', 'warn'],
  reviewed: ['Đã rà căn cứ', 'good'],
  reference_only: ['Chỉ tham khảo', 'info'],
  superseded: ['Đã có bản mới', 'neutral'],
};
const kindName = kind => kind === PRIVATE ? 'Hợp đồng riêng' : 'Chính sách công khai';
const statusName = status => lookup(statuses, status, ['Chưa xác minh', 'warn']);
const where = row => {
  const page = row.page && 'Trang ' + row.page;
  if (page && (row.reference === page || row.reference?.startsWith(page + ' · '))) return esc(row.reference);
  return [page, row.reference].filter(Boolean).map(esc).join(' · ');
};
const badge = status => {
  const [label, tone] = statusName(status);
  return `<span class="pill ${tone}">${label}</span>`;
};

export function citations(rows = []) {
  if (!rows.length) return '';
  const links = rows.map((row, i) => `<a href="#policy-sources" data-policy-action="sources" data-citation="${i}" aria-haspopup="dialog">
      <span><b>${esc(row.title)} · Bản ${esc(row.version)}</b><small>${kindName(row.source_kind)} · ${where(row)}</small></span>
      ${badge(row.status)}${icon('chevron')}</a>`);
  return `<section class="ps-citations"><h3>Nguồn chính sách liên quan</h3>
    <p>Kiểm tra bản gốc và phạm vi áp dụng trước khi lập phụ lục.</p>
    ${links.slice(0,3).join('')}
    ${links.length > 3 ? `<details><summary>Xem thêm ${links.length - 3} trích dẫn</summary>${links.slice(3).join('')}</details>` : ''}
  </section>`;
}

function externalLink(value) {
  try {
    const target = new URL(value);
    if (target.protocol !== 'https:' || target.username || target.password) return '';
    return `<a class="ps-url" href="${esc(target.href)}" target="_blank" rel="noreferrer noopener">
      ${esc(target.hostname)} · Mở nguồn gốc ${icon('arrow')}</a>`;
  } catch { return ''; }
}

const list = (items, cls = '') => items?.length ?
  `<ul class="${cls}">${items.map(item => `<li>${esc(item)}</li>`).join('')}</ul>` : '';

function terms(row) {
  const fields = row.terms || {};
  const basis = lookup({delivery:'Giao cho khách', handover:'Bàn giao cho hãng'}, fields.penalty_basis);
  const unit = lookup({calendar:'ngày theo lịch', business:'ngày làm việc'}, fields.day_type, 'ngày, cần kiểm cách đếm');
  const event = lookup({settlement_date:'ngày lập bảng kê', delivered_at:'ngày giao khách',
    expected_payout_date:'ngày dự kiến chuyển tiền', due_with_grace:'ngày hết ân hạn'}, fields.deadline_event);
  const fact = (title, text) => text ? `<dt>${title}</dt><dd>${esc(text)}</dd>` : '';
  const result = [
    fact('Hiệu lực từ', fields.effective_from && date(fields.effective_from)),
    fact('Đến hết', fields.effective_to && date(fields.effective_to)),
    fact('Ngày ký', fields.signed_on && date(fields.signed_on)),
    fact('Mốc tính phạt', basis),
    fact('Thời hạn nêu trong tài liệu', Number.isInteger(fields.deadline_days) &&
      `${fields.deadline_days} ${unit}${event ? ' từ ' + event : ' · chưa rõ mốc bắt đầu'}`),
    fact('Đầu mối', fields.contact), fact('Chứng từ', fields.evidence?.join(' · ')),
  ].join('');
  return (result ? `<dl class="pc-facts">${result}</dl>` : '') + financialTerms({...row, fields});
}

function check(row) {
  if (row.decision?.verdict === 'unavailable') return 'Chưa thể kiểm tra tự động';
  if (row.status === 'auto_verified') return 'Đã đối chiếu với trích dẫn';
  return 'Căn cứ áp dụng';
}

function nextStep(status, isPublic, mayReview) {
  if (status === 'superseded') return 'Đã có phiên bản thay thế. Mở bản mới để kiểm tra.';
  if (status === 'rejected') return 'Không dùng đoạn này. Kiểm tra bản gốc và bổ sung nguồn đúng nếu cần.';
  if (status === 'needs_review') return mayReview
    ? 'So trích đoạn với bản gốc, kiểm tra mốc thời gian và phạm vi trước khi xác nhận.'
    : 'Cần người có quyền kiểm tra độc lập. Mở bản gốc và gửi người phụ trách đối chiếu.';
  if (isPublic || status === 'reference_only') return 'Chỉ để đối chiếu. Kiểm tra hợp đồng riêng trước khi đề nghị xử lý.';
  if (status === 'auto_verified') return mayReview
    ? 'Máy đã đối chiếu với trích dẫn. So với bản gốc rồi xác nhận để dùng khi chuẩn bị chứng từ.'
    : 'Máy đã đối chiếu với trích dẫn. Chưa dùng cho hồ sơ đến khi chủ cửa hàng xác nhận.';
  return 'Muốn dùng điều kiện hoặc hạn, mở Hợp đồng trong hồ sơ liên quan và trình phụ lục riêng.';
}

function clauseTitle(row) {
  if (row.code !== 'GENERAL') return cause(row.code) || 'Điều khoản';
  const { evidence, contact } = row.terms || {};
  if (evidence?.length && contact) return 'Chứng từ và đầu mối tiếp nhận';
  if (evidence?.length) return 'Chứng từ cần chuẩn bị';
  if (contact) return 'Đầu mối tiếp nhận';
  return 'Điều khoản chung';
}

function clause(row, source, index, open, context) {
  const status = source.superseded ? 'superseded' : row.status;
  const isPublic = source.source_kind === PUBLIC;
  const pending = status === 'auto_verified' || (status === 'needs_review' && !source.original_available);
  const review = !isPublic && pending && context.canReview && row.can_review === true;
  const scanned = row.method === 'ocr' || row.edited_by;
  const inspect = !isPublic && source.original_available && !source.superseded;
  const canAmend = source.source_kind === PRIVATE && status === 'reviewed' &&
    context.amendCode && [context.amendCode].flat().includes(row.code) && context.releaseId === source.release_id;
  const method = /ocr/i.test(row.method) ? 'OCR bản quét' : lookup({
    text:'Văn bản', native:'Đọc trực tiếp', native_text:'Lớp chữ PDF', pdf:'Lớp chữ PDF',
    xlsx:'Bảng tính', web:'Trang chính thức', html:'Trang chính thức',
  }, row.method, 'Đọc trực tiếp');
  const confidence = Number.isFinite(row.confidence) ? ' · Độ tin cậy ' +
    (100 * row.confidence).toLocaleString('vi-VN', {maximumFractionDigits:1}) + '%' : '';
  return `<details class="ps-clause" data-clause="${index}" ${open ? 'open' : ''}>
    <summary><span><b>${esc(clauseTitle(row))}</b><small>${where(row)}</small></span>
      ${badge(status)}${icon('down')}</summary>
    <div class="ps-clause-body">
      <div class="ps-quotation"><small>${method}${confidence}</small><blockquote>${esc(row.excerpt)}</blockquote></div>
      ${terms(row)}
      ${row.edited_by ? `<small>Bản chép đã sửa · ${esc(row.edited_by)} · ${date(row.edited_at)}</small>` : ''}
      ${inspect ? '<button type="button" class="btn" data-transcript>Mở toàn văn hợp đồng</button>' : ''}
      <div class="ps-check"><b>${check(row)}</b>
        ${row.decision?.gate_name === 'Contract Procedure Quality Gate' ? '<small>Kiểm tra đầu ra AI</small>' : ''}
        ${list(row.reasons?.map(reason => /gemini/i.test(reason) ? "Chưa thể kiểm tra tự động." : reason))}${list(row.warnings,'ps-warnings')}
        ${row.reviewed_by ? `<small>Người rà soát · ${esc(row.reviewed_by)} · ${date(row.reviewed_at)}</small>` : ''}</div>
      <p>${nextStep(status,isPublic,review)}</p>
      ${review ? `<div class="ps-review">
        <label class="ps-choice"><input type="checkbox" data-compared>Đã so với bản gốc. Xác nhận này chỉ ghi nhận việc rà soát.</label>
        <div class="ps-actions">${inspect && scanned ? '' : '<button type="button" class="btn primary" data-review="approve" disabled>Xác nhận căn cứ</button>'}
        <button type="button" class="btn" data-review="reject" disabled>Không sử dụng</button></div>
      </div>` : ''}
      ${canAmend ? '<button type="button" class="btn" data-open-amendment>Mở biểu mẫu phụ lục</button>' : ''}
      <p role="alert" class="ps-message"></p>
    </div></details>`;
}

export function sourceDetail(item, index, context) {
  const rows = item.clauses || [];
  const format = item.url ? 'Trang chính thức' : lookup({pdf:'PDF',xlsx:'XLSX',text:'Văn bản'}, item.format);
  const target = context.citation?.source_id === item.id ? context.citation : null;
  const first = target ? rows.findIndex(row => row.id === target.clause_id) :
    Math.max(0, rows.findIndex(row => row.status === 'needs_review'));
  const missing = rows.filter(row => ['needs_review','auto_verified'].includes(row.status)).length;
  return `<details class="ps-record" data-record="${index}" ${context.selected === item.id ? 'open' : ''}>
    <summary><span class="tone-icon ${item.source_kind === PRIVATE ? 'good' : 'info'}">${icon('doc')}</span>
      <span class="ps-record-title"><b>${esc(item.title)}</b>
        <small>${item.contract_id ? esc(item.provider_code) + " · " + esc(item.contract_id) : "Chưa ghép đối tác"} · ${item.pages} trang${item.added_at ? " · " + date(item.added_at) : ""}</small></span>
      ${item.superseded ? badge('superseded') : missing ? `<span class="pill warn">${missing} cần xem</span>` : ''}
      ${icon('down')}</summary>
    <div class="ps-record-body">
      <div class="ps-meta"><b>Bản ${esc(item.version)}</b>${format ? `<span>${format}</span>` : ''}<span>${esc(item.pages)} trang</span>
        <span>${esc(item.ocr_pages)} trang OCR</span><span>${rows.length} điều khoản</span>
        ${item.added_at ? `<span>Đọc ngày ${date(item.added_at)}</span>` : ''}${externalLink(item.url)}</div>
      ${item.original_available ? '<button type="button" class="btn" data-original>Tải PDF gốc</button><p role="alert" class="ps-message" data-original-error></p>' : ''}
      ${item.match_reason ? '<p class="ps-muted">' + esc(item.match_reason) + '</p>' : ''}
      ${list(item.warnings,'ps-warnings')}
      ${item.original_available && !item.superseded ?
        `<button type="button" class="btn primary" data-transcript>${item.independent_reviewer?'Đối chiếu toàn văn':'Chỉnh sửa toàn văn'}</button>
         ${item.return_note ? '<p class="ps-warnings">Cần sửa · '+esc(item.return_note)+'</p>' : ''}
         ${item.transcription_status==='reviewed'?'<p>Đã xác nhận toàn văn · '+esc(item.checked_by)+'</p>':''}` : ''}
      ${rows.map((row,i) => clause(row,item,i,i === first,context)).join('') ||
        '<p>Chưa nhận diện được điều khoản. Kiểm tra chất lượng bản gốc hoặc nhập đoạn văn bản.</p>'}
      <details class="ps-hash"><summary>Mã đối chiếu nguồn · SHA-256</summary><code>${esc(item.sha256)}</code>
        ${item.previous_sha256 ? `<small>Bản trước</small><code>${esc(item.previous_sha256)}</code>` : ''}</details>
    </div></details>`;
}

export function officialSources(data, contractId) {
  const contract = data.contracts.find(c => c.contract_id === contractId);
  return contract ? data.external_sources.filter(s => s.provider_code === contract.provider_code) : [];
}

function inputPanel(data, kind, contractId, web) {
  const sites = officialSources(data, contractId);
  return `<label class="ps-label">Chính sách công khai
    <select name="external_id" ${contractId ? '' : 'disabled'}>
      <option value="">Chọn trang của đối tác</option>
      ${sites.map(s => `<option value="${esc(s.id)}" ${web === s.id ? 'selected' : ''}>${esc(s.title)}</option>`).join('')}
    </select></label>
    ${web ? externalLink(sites.find(s=>s.id===web)?.url) : ''}
    <small>${contractId && !sites.length ? 'Chưa có trang công khai cho đối tác này.' : 'Dùng để tham khảo khi đối chiếu hợp đồng.'}</small>
    <button class="btn" type="submit" data-read-source ${web ? '' : 'disabled'}>Tra cứu</button>`;
}

export function libraryForm(data, kind, contractId, locked) {
  return `<form class="ps-form" autocomplete="off"><fieldset>
    ${data.can_submit_own_upload===false?'<p class="ps-warnings">Nếu bạn tải hoặc sửa tệp, cửa hàng sẽ thiếu chủ độc lập để duyệt. Hãy để kế toán tải và sửa, chủ cửa hàng rà soát.</p>':''}
    ${uploadBox('contract')}
    <small>Finora tự đọc hợp đồng, phụ lục và ghép với hồ sơ phù hợp tại cửa hàng.</small>
    <details class="ps-partner" ${kind===PUBLIC ? 'open' : ''}>
      <summary>Tra cứu chính sách đối tác</summary>
      <label class="ps-label">Đối tác và hợp đồng
        <select name="contract_id" ${locked ? 'disabled' : ''}>
          <option value="">Chọn hợp đồng</option>
          ${data.contracts.map(c => `<option value="${esc(c.contract_id)}" ${c.contract_id === contractId ? 'selected' : ''}>
            ${channel(c)} · ${esc(c.contract_id)}</option>`).join('')}
        </select>
      </label>
      <div class="ps-input">${inputPanel(data,PUBLIC,contractId,'')}</div>
    </details>
  </fieldset><p role="alert" class="ps-message"></p></form>`;
}

function inputError(message) {
  throw Object.assign(new Error(message), { input: true });
}

export function sourceError(error) {
  if (error.input) return error.message;
  return lookup({
    no_readable_text:'Không đọc được chữ. Hãy thử bản quét rõ hơn hoặc dán nguyên văn điều khoản.',
    no_clauses:'Chưa tìm thấy điều khoản. Kiểm tra tài liệu, ngày hiệu lực và nội dung cần đối chiếu.',
    source_unavailable:'Chưa truy cập được trang chính thức. Thử lại sau hoặc nhập tệp công khai.',
  }, error.code, lookup({
    400:'Kiểm tra mã hợp đồng, tên và định dạng tệp. Bỏ thông tin cá nhân và mật khẩu trước khi nhập.',
    401:'Phiên làm việc đã hết. Hãy đăng nhập lại.',
    403:'Bạn không có quyền xem hoặc kiểm tra nguồn này.',
    404:'Không tìm thấy nguồn hoặc điều khoản. Hãy tải lại danh sách.',
    409:'Phiên bản đã thay đổi. Tải lại hồ sơ trước khi tiếp tục.',
    413:'Dung lượng quá lớn. Chọn tệp tối đa 2 MB.',
    502:'Chưa kết nối được nguồn. Thử lại sau hoặc nhập tệp công khai.',
    503:'Hệ thống đang đọc tài liệu khác. Vui lòng thử lại sau.',
  }, error.status, 'Chưa xác nhận được kết quả. Tải lại danh sách trước khi thử lại.'));
}

export async function importBody(data, { contractId, kind, web, file, text, title, remote }) {
  if (!data.contracts.some(row => row.contract_id === contractId)) inputError('Chọn hợp đồng của cửa hàng.');
  const scope = { release_id:data.release_id, contract_id:contractId };
  if (web) {
    if (kind !== PUBLIC || !officialSources(data,contractId).some(row => row.id === web))
      inputError('Chọn nguồn chính thức của đúng đối tác.');
    return {...scope, external_id:web};
  }
  if (![PRIVATE,PUBLIC].includes(kind)) inputError('Chọn loại nguồn.');
  if (!title?.trim() || title.trim().length > 160) inputError('Nhập tên tài liệu, tối đa 160 ký tự.');
  if (!file && !text?.trim()) inputError('Chọn một tệp hoặc dán nguyên văn điều khoản.');
  if (file && text?.trim()) inputError('Chỉ chọn một tệp hoặc một đoạn văn bản.');
  const suffix = file?.name.match(/\.(pdf|xlsx|txt)$/i)?.[1]?.toLowerCase();
  if (file && !suffix) inputError('Chọn tệp PDF, XLSX hoặc TXT.');
  if ((file ? file.size : new TextEncoder().encode(text).length) > LIMIT) inputError('Tài liệu vượt quá 2 MB.');
  const format = !file || suffix === 'txt' ? 'text' : suffix;
  let content = text;
  if (file) {
    if (!file.size) inputError('Tệp rỗng. Hãy chọn tài liệu có nội dung.');
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (format === 'text') {
      try { content = new TextDecoder('utf-8',{fatal:true}).decode(bytes); }
      catch { inputError('Hãy lưu tệp TXT ở định dạng UTF-8 hoặc dán nguyên văn điều khoản.'); }
    } else {
      let binary = '';
      for (let i = 0; i < bytes.length; i += 16384) binary += String.fromCharCode(...bytes.subarray(i,i+16384));
      content = btoa(binary);
    }
  }
  if (format === 'text' && !content.trim()) inputError('Tệp rỗng. Hãy chọn tài liệu có nội dung.');
  if (format === 'text' && Array.from(content).length > 200_000) inputError('Văn bản vượt quá 200.000 ký tự.');
  return {...scope, title:title.trim(), source_kind:kind, format, content,
    allow_remote:kind === PRIVATE && data.remote_available === true && remote === true};
}

function emptyList() {
  return `<div class="ps-empty"><span class="tone-icon good">${icon('doc')}</span>
    <h3>Chưa có hợp đồng</h3><p>Tệp đã tải lên sẽ xuất hiện ở đây cùng các điều khoản liên quan.</p></div>`;
}

// One mounted view owns one merchant. A detached page can never post after an async file read.
export function mountPolicySources(root, { mid, shop, contractIds, releaseId, citation, amendCode, onAmend, onChange,
    request = window.Finora.accountantApi.request }) {
  const endpoint = '/api/merchants/' + encodeURIComponent(mid) + '/policy/sources';
  const actor = window.Finora.identity.id;
  const active = () => root.isConnected && !root.closest('[inert]') && actor === window.Finora.identity.id;
  const $ = selector => root.querySelector(selector);
  let data, contractId = '', kind = PRIVATE, web = '', selected = citation?.source_id, busy = false, shown = [];
  let tab = !contractIds && new URLSearchParams(window.location?.search).get('tab') === 'data' ? 'table' : 'contract';
  const heading = `<div class="ps-heading"><div><h1>${contractIds ? 'Hợp đồng' : 'Nguồn dữ liệu'}</h1>
    <p>${shop ? esc(shop) + ' · ' : ''}${esc(mid)}</p></div>
    <button type="button" class="btn" data-reload-sources>Tải lại</button></div>
    ${contractIds ? '' : '<div class="ps-tabs" role="group" aria-label="Nguồn dữ liệu"><button data-space="contract" aria-pressed="true">Hợp đồng</button><button data-space="table" aria-pressed="false">Dữ liệu</button></div>'}`;

  function listSources() {
    shown = data.sources;
    if (!shown.some(s => s.id === selected)) selected = undefined;
    const context = {selected, citation, amendCode, releaseId, currentRelease:data.release_id, canReview:data.can_review === true};
    const shortcut = $('[data-jump-sources]');
    shortcut.hidden = !shown.length;
    shortcut.textContent = `Xem ${shown.length} tài liệu đã đọc`;
    $('[data-read-list]').innerHTML = `<div class="ps-list-heading"><h2>Tài liệu đã lưu</h2>
      <span class="pill">${shown.length} tệp</span></div>
      ${shown.map((item, i) => sourceDetail(item,i,context)).join('') || emptyList(contractId)}`;
  }

  function focusRecord() {
    const row = $('[data-record][open]');
    const element = row?.querySelector('[data-clause][open] summary') || row?.querySelector('summary');
    if (element) {
      element.focus({preventScroll:true});
      element.scrollIntoView({block:'nearest'});
    }
  }

  async function load(message = '') {
    if (tab === 'table') {
      root.innerHTML = heading + '<div data-table-host></div>';
      $('[data-space=contract]').setAttribute('aria-pressed','false');
      $('[data-space=table]').setAttribute('aria-pressed','true');
      return mountTables($('[data-table-host]'),{mid,request,active,error:sourceError,busy:()=>busy,lock:x=>{ busy=x; }});
    }
    busy = true;
    root.innerHTML = heading + '<p class="ps-loading" role="status">Đang tải nguồn của cửa hàng…</p>';
    $('[data-reload-sources]').disabled = true;
    if (root.querySelectorAll) root.querySelectorAll('[data-space]').forEach(b=>b.disabled=true);
    try {
      const response = await request(endpoint);
      if (!active()) return;
      if (response?.merchant_id !== mid || !response.release_id || (releaseId && releaseId !== response.release_id))
        throw {status:409};
      const contracts = response.contracts.filter(c => !contractIds || contractIds.includes(c.contract_id));
      const sources = response.sources.filter(s => (!s.merchant_id || s.merchant_id === mid)
        && ((!contractIds && s.contract_id == null) || contracts.some(c => c.contract_id === s.contract_id && c.provider_code === s.provider_code)));
      data = {...response, contracts, sources};
      if (!contracts.length && contractIds) {
        root.innerHTML = heading + '<p class="ps-loading">Chưa có hợp đồng trong phạm vi này. Hãy kiểm tra lại cửa hàng và hồ sơ.</p>';
        return;
      }
      if (citation) {
        const match = sources.find(s => s.id === citation.source_id && (!citation.sha256 || citation.sha256 === s.sha256)
          && (!citation.version || citation.version === s.version) && s.clauses.some(c => c.id === citation.clause_id));
        if (match) contractId = match.contract_id;
        else {
          citation = null;
          amendCode = null;
          message = 'Trích đoạn đã thay đổi. Đối chiếu phiên bản mới nhất trong danh sách.';
        }
      }
      if (!contracts.some(c => c.contract_id === contractId)) contractId = contracts.length === 1 ? contracts[0].contract_id : '';
      web = '';
      root.innerHTML = `${heading}<p class="ps-notice" role="status">${esc(message)}</p>
        <button type="button" class="btn" data-jump-sources hidden></button>
        <div class="ps-grid">${libraryForm(data,kind,contractId,contracts.length === 1)}
          <section data-read-list tabindex="-1" aria-label="Tài liệu đã đọc"></section></div>`;
      listSources();
      bindDrop($('[data-drop]'), uploadContracts);
      if (citation) focusRecord();
    } catch (error) {
      if (active()) root.innerHTML = heading + `<p class="ps-loading" role="alert">${esc(sourceError(error))}</p>`;
    } finally {
      busy = false;
      if (active()) {
        $('[data-reload-sources]').disabled = false;
        if (root.querySelectorAll) root.querySelectorAll('[data-space]').forEach(b=>b.disabled=false);
      }
    }
  }

  function replaceInput() {
    $('.ps-input').innerHTML = inputPanel(data,kind,contractId,web);
    $('.ps-form .ps-message').textContent = $('.ps-notice').textContent = '';
  }

  async function write(task, feedback, progress) {
    if (busy || !active()) return;
    busy = true;
    const controls = root.querySelectorAll('button:enabled, input:enabled, textarea:enabled, select:enabled');
    controls.forEach(el => el.disabled = true);
    const submitter = feedback.closest('form')?.querySelector('[data-read-source]');
    const previous = submitter?.innerHTML;
    if (submitter) submitter.textContent = progress;
    root.setAttribute('aria-busy', 'true');
    feedback.textContent = '';
    $('.ps-notice').textContent = progress;
    try {
      const {source,duplicate} = await task();
      if (!active()) return;
      if (!source || source.merchant_id !== mid) throw {status:409};
      onChange?.();
      selected = source.id;
      citation = null;
      await load(duplicate ? 'Nguồn này đã được đọc. Đang hiển thị bản đã lưu.' :
        'Đã cập nhật nguồn. Chưa thay đổi điều khoản áp dụng, số tiền hoặc hạn.');
    } catch (error) {
      if (!active()) return;
      if ([401,403,409].includes(error.status)) {
        root.innerHTML = heading + `<p class="ps-loading" role="alert">${esc(sourceError(error))}</p>`;
      } else {
        $('.ps-notice').textContent = '';
        feedback.textContent = sourceError(error);
        feedback.scrollIntoView({block:'nearest'});
      }
    } finally {
      busy = false;
      root.removeAttribute('aria-busy');
      if (submitter) submitter.innerHTML = previous;
      controls.forEach(el => el.disabled = false);
    }
  }

  root.addEventListener('change', event => {
    if (busy) return;
    const el = event.target;
    if (el.name === 'contract_id') {
      contractId = el.value;
      web = '';
      citation = null;
      replaceInput();
      listSources();
    } else if (el.name === 'external_id') {
      web = el.value;
      replaceInput();
      $('[name=external_id]').focus({preventScroll:true});
    } else if (el.matches('[data-compared]')) {
      el.closest('.ps-review').querySelectorAll('[data-review]').forEach(btn => btn.disabled = !el.checked);
    }
  });
  async function uploadContracts(files) {
    if (busy || !active()) return;
    if(data.can_submit_own_upload===false && !window.confirm('Không còn chủ độc lập nếu bạn là người tải. Chỉ lưu PDF để tham khảo?')) return;
    busy = true;
    const controls = [...root.querySelectorAll('button:enabled, input:enabled, select:enabled')];
    controls.forEach(el => el.disabled=true);
    const notices = [];
    let changed = false;
    try {
      for (const file of files) {
        if (!active()) return;
        $('.ps-notice').textContent = 'Đang lưu và đọc ' + file.name + '…';
        try {
          const content = await encodeUpload(file,true);
          if (!active()) return;
          const response = await request(endpoint,{release_id:data.release_id, filename:file.name,content});
          if (!active()) return;
          const source = response?.source;
          if (source?.merchant_id !== mid || !source.original_available) throw {status:409};
          const outside = contractIds && !contractIds.includes(source.contract_id);
          notices.push(outside ? 'Đã lưu tại Nguồn dữ liệu. Tệp chưa khớp với hồ sơ này.' :
            response.duplicate ? 'Tệp này đã có trong kho hợp đồng.' : 'Đã lưu ' + source.title + '.');
          if (!response.duplicate) changed = true;
          selected = outside ? null : source.id;
          citation = null;
        } catch (error) {
          notices.push(file.name + ' · ' + (error.status ? sourceError(error) : error.message || 'Không thể tải tệp.'));
          if ([401,403,409].includes(error.status)) break;
        }
      }
      if (!active()) return;
      if (changed) onChange?.();
      web = '';
      kind = PRIVATE;
      if (!contractIds) contractId = '';
      await load(notices.join(' '));
      if (active() && files.length===1 && selected && !citation) {
        const record=$('[data-record][open]');
        const ready=record && shown[Number(record.dataset.record)];
        if (ready?.original_available && ready.release_id===data.release_id) {
          openTranscript(ready);
        }
      }
    } finally {
      busy = false;
      controls.forEach(el => el.disabled=false);
    }
  }

  function openTranscript(source) {
    editTranscript(root,{source,data,endpoint,request,active,error:sourceError,
      saved:async (updated,approved)=>{
        selected=updated.id;
        citation=null;
        onChange?.();
        await load(updated.return_note ? 'Đã trả bản chép cho kế toán kiểm tra.' : approved ? 'Đã xác nhận toàn văn. Biểu phí và hạn vẫn giữ nguyên.' :
          'Đã lưu bản chép. Cần một chủ cửa hàng khác người nhập kiểm tra trên PDF gốc.');
        if (active()) focusRecord();
      }});
  }

  async function download(button) {
    const record = button.closest('[data-record]');
    const source = shown[Number(record.dataset.record)];
    if (!source?.original_available) return;
    button.disabled = true;
    try {
      const result = await request(endpoint+'/'+encodeURIComponent(source.id)+'/original');
      if (!active() || !record.isConnected) return;
      if (!result?.content || result.sha256 !== source.sha256) throw {status:409};
      const bytes = Uint8Array.from(atob(result.content), c=>c.charCodeAt(0));
      const digest = await crypto.subtle.digest('SHA-256',bytes);
      if (Array.from(new Uint8Array(digest),x=>x.toString(16).padStart(2,'0')).join('')!==source.sha256) throw {status:409};
      if (!active() || !record.isConnected) return;
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob([bytes],{type:'application/pdf'}));
      link.download = result.filename;
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    } catch(error) {
      record.querySelector('[data-original-error]').textContent=sourceError(error);
    } finally { button.disabled=false; }
  }

  root.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button || busy || !active()) return;
    if (button.matches('[data-reload-sources]')) return load();
    if (button.matches('[data-jump-sources]')) {
      $('[data-read-list]').focus({preventScroll:true});
      $('[data-read-list]').scrollIntoView({block:'start'});
      return;
    }
    if (button.dataset.space) {
      if (tab !== button.dataset.space) {
        tab=button.dataset.space;
        const url = new URL(location.href);
        if (tab==='table') url.searchParams.set('tab','data');
        else url.searchParams.delete('tab');
        history.replaceState(history.state,'',url);
        return load();
      }
      return;
    }
    if (button.matches('[data-original]')) return download(button);
    if (button.matches('[data-transcript]')) {
      const source=shown[Number(button.closest('[data-record]').dataset.record)];
      openTranscript(source);
      return;
    }
    if (!button.dataset.review && !button.matches('[data-open-amendment]')) return;
    const block = button.closest('[data-clause]');
    const source = shown[Number(button.closest('[data-record]').dataset.record)];
    const row = source?.clauses[Number(block.dataset.clause)];
    if (button.matches('[data-open-amendment]')) {
      if (row?.status === 'reviewed' && amendCode && [amendCode].flat().includes(row.code) && source.source_kind === PRIVATE &&
          !source.superseded && source.release_id === releaseId) onAmend?.(source,row);
      return;
    }
    if (!data.can_review || !row?.can_review || !['needs_review','auto_verified'].includes(row.status) || source.superseded ||
        source.source_kind !== PRIVATE || !block.querySelector('[data-compared]')?.checked) return;
    const payload = {release_id:data.release_id, version:source.version, clause_id:row.id, decision:button.dataset.review,
      compared:true, sha256:source.sha256};
    write(() => request(endpoint + '/' + encodeURIComponent(source.id) + '/review', payload),
      block.querySelector('.ps-message'), 'Đang ghi kết quả đối chiếu…');
  });
  root.addEventListener('submit', event => {
    event.preventDefault();
    if (busy || !active() || !event.target.matches('.ps-form')) return;
    if (!web) return;
    kind = PUBLIC;
    const options = {contractId, kind, web};
    write(async () => {
      const body = await importBody(data, options);
      if (active()) return request(endpoint, body);
    }, $('.ps-form .ps-message'), web ? 'Đang đọc trang chính thức…' : 'Đang đọc và kiểm tra điều khoản…');
  });
  return load();
}
