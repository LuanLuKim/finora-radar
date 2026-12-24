import { mountSourceGrid } from './source-grid.js';
import { esc, icon } from './owner-ui.js';

export function uploadBox(kind) {
  const pdf = kind === 'contract';
  const formats = pdf ? 'PDF' : 'Excel hoặc CSV';
  return `<label class="ps-drop" data-drop="${kind}">${icon(pdf ? 'doc' : 'data')}
    <b>${pdf ? 'Tải hợp đồng lên' : 'Tải bảng dữ liệu lên'}</b>
    <span>Kéo tệp vào đây hoặc <u>chọn tệp</u></span>
    <small>${formats} · tối đa 2 MB${pdf ? ' · 50 trang, tối đa 10 trang quét' : ' mỗi tệp'}</small>
    <input type="file" name="${pdf ? 'document' : 'workbook'}" accept="${pdf ? '.pdf' : '.xlsx,.csv'}"
      aria-label="Tải tệp ${formats}" multiple></label>`;
}

export async function encodeUpload(file, pdf) {
  if (!file || !file.size) throw new Error('Tệp trống. Hãy chọn tệp có nội dung.');
  if (file.size > 2000000) throw new Error('Tệp vượt quá 2 MB.');
  if (!(pdf ? /\.pdf$/i : /\.(xlsx|csv)$/i).test(file.name))
    throw new Error(pdf ? 'Chọn hợp đồng định dạng PDF.' : 'Chọn tệp Excel .xlsx hoặc CSV UTF-8.');
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = '';
  for (let i=0; i<bytes.length; i+=16384) binary += String.fromCharCode(...bytes.subarray(i,i+16384));
  return btoa(binary);
}

export function bindDrop(root, handle) {
  const input = root.querySelector('input[type=file]');
  root.ondragover = event => { event.preventDefault(); root.classList.add('drag'); };
  root.ondragleave = () => root.classList.remove('drag');
  root.ondrop = event => {
    event.preventDefault(); root.classList.remove('drag');
    if (!input.disabled && event.dataTransfer.files.length) handle([...event.dataTransfer.files]);
  };
  input.onchange = () => {
    const files = [...input.files];
    input.value = '';
    if (files.length) handle(files);
  };
}

export async function uploadTable(file,{mid,request,active}) {
  const endpoint = '/api/merchants/' + encodeURIComponent(mid) + '/source-import/';
  const body = {auto:true, file:{data:await encodeUpload(file,false)}};
  async function call(op) {
    if (!active()) throw new Error('Cửa hàng đã thay đổi.');
    const result = await request(endpoint+op,body);
    if (!active() || result.merchant_id !== mid) throw new Error('Cửa hàng đã thay đổi.');
    if (result.errors?.length) {
      const first = result.errors[0];
      throw new Error((first.line ? 'Dòng ' + first.line + ' · ' : '') + first.message);
    }
    return result;
  }
  if (!active()) throw new Error('Cửa hàng đã thay đổi.');
  const archive = await request(endpoint+'files',{filename:file.name,file:body.file});
  if (archive.merchant_id!==mid || !active()) throw new Error('Cửa hàng đã thay đổi.');
  if (!archive.file) throw new Error(archive.errors?.[0]?.message || 'Không thể lưu tệp.');
  if (archive.file.issue) return {text:'Đã lưu bảng gốc, chưa đối soát. '+archive.file.issue, changed:false};
  const info = await call('inspect');
  if (!info.release_id || !info.source) throw new Error('Chưa xác định được nguồn. Kiểm tra tiêu đề cột.');
  body.release_id = info.release_id;
  const preview = await call('preview');
  const replays = preview.summary?.flatMap(item => item.payment_replays || []) || [];
  const existing = {text:'Dữ liệu đã có, giữ nguyên các dòng cũ.', changed:false, replays};
  if (preview.duplicate) return existing;
  if (!preview.can_apply || !preview.preview_id || preview.release_id !== info.release_id ||
      !preview.summary?.length || preview.summary.some(s => s.counts.update || s.counts.error || s.confirmed_until))
    throw new Error('Tệp chưa đủ điều kiện để cập nhật. Kiểm tra các mã trùng và số liệu cũ.');
  body.preview_id = preview.preview_id;
  const result = await call('apply');
  if (result.duplicate) return existing;
  if (!result.applied) throw new Error('Chưa cập nhật dữ liệu. Kiểm tra lại tệp và kỳ đối soát.');
  const n = result.summary.reduce((a,s)=>a+(s.counts.add||0),0);
  const refunds = info.source === 'payments' ? (result.changes || []).filter(row =>
    row.after?.primary_code === 'DUPLICATE_CAPTURE' && row.after.customer_refund_gross_vnd > 0) : [];
  return {text:info.name + ' · Đã thêm ' + n + ' dòng và chạy lại đối soát.',changed:true,replays,refunds};
}

export async function mountTables(root, options) {
  const active = () => options.active() && root.isConnected;
  root.innerHTML = `<section class="ps-tables">
    ${uploadBox('table')}
    <div><h2>Dữ liệu đối soát</h2>
    <p>Tải lên sao kê, đơn bán hàng, sổ công nợ hoặc bảng kê đối tác. Finora tự nhận diện cột và đối soát các dòng mới.</p>
    <small>Dòng trùng khớp được bỏ qua. Số liệu đã ghi sẽ được giữ nguyên nếu tệp mới có khác biệt.</small>
    <div role="status" data-upload-feedback></div></div></section>
    <div data-ledger-host></div>
    <details class="sg-files" hidden><summary>Tệp đã tải lên</summary><div data-original-grid></div></details>`;
  const archive = async () => {
    const host = root.querySelector('[data-original-grid]');
    try { await mountSourceGrid(host,{...options,active}); }
    catch { if(active()) host.textContent='Chưa tải được danh sách tệp.'; }
    if (active()) host.parentElement.hidden = !host.textContent;
  };
  const ledger = async () => {
    const {mountOrderLedger} = await import('./order-ledger.js');
    if (active()) await mountOrderLedger(root.querySelector('[data-ledger-host]'), options);
  };
  const box = root.querySelector('[data-drop]');
  function findInLedger(orderId, label) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn';
    button.textContent = label + ' · ' + orderId;
    button.onclick = () => {
      const form = root.querySelector('.ol-ledger form');
      if (!form || !active()) return;
      form.reset();
      form.elements.namedItem('q').value = orderId;
      form.requestSubmit();
      form.scrollIntoView({block:'center'});
    };
    return button;
  }
  bindDrop(box, async files => {
    if (!active() || options.busy()) return;
    const feedback = root.querySelector('[data-upload-feedback]');
    const controls = [...root.closest('[data-policy-library]').querySelectorAll('button:enabled, input:enabled')];
    controls.forEach(b=>b.disabled=true);
    options.lock(true);
    let changed = false;
    feedback.innerHTML = '';
    try {
      for (const file of files) {
        if (!active()) break;
        const line = document.createElement('p');
        feedback.append(line);
        line.textContent = file.name + ' · Đang kiểm tra…';
        try {
          const result = await uploadTable(file,{...options, active});
          line.className = 'ps-success';
          line.textContent = file.name+' · '+result.text;
          const repeated = new Map();
          for (const row of result.replays || []) {
            if (!repeated.has(row.order_id)) repeated.set(row.order_id,new Set());
            repeated.get(row.order_id).add(row.provider_txn_id || row.payment_id);
          }
          for (const [orderId, transactions] of [...repeated].slice(0,3)) {
            line.append(' Lặp mã ' + [...transactions].join(', ') + '. Mỗi giao dịch chỉ tính một lần. ',
              findInLedger(orderId,'Xác minh trùng dữ liệu'));
          }
          for (const row of (result.refunds || []).slice(0,3)) {
            if (window.Finora.identity.roleKey === 'owner') {
              line.append(' ', findInLedger(row.order_id,'Kiểm tra lần thu thừa'));
              continue;
            }
            const link = new URL(location.href);
            link.searchParams.set('shop', options.mid);
            link.searchParams.set('case', row.order_id);
            link.hash = 'workspace';
            const open = document.createElement('a');
            open.href = link.href;
            open.className = 'btn';
            open.textContent = 'Kiểm tra hoàn lần thu thừa · ' + row.order_id;
            line.append(' ', open);
          }
          changed ||= result.changed;
        } catch (error) {
          line.className = 'ps-message';
          line.textContent = file.name+' · '+ (error.status ? options.error(error) : error.message);
        }
      }
      if (active()) await archive();
      if (changed && active()) {
        const link = new URL(location.href);
        link.searchParams.set('shop', options.mid);link.searchParams.delete('case');
        link.hash = window.Finora.identity.roleKey==='owner' ? 'owner' : 'workspace';
        feedback.insertAdjacentHTML('beforeend',`<a class="btn" data-fresh-view href="${esc(link.href)}">Mở kỳ đối soát mới</a>`);
        feedback.querySelector('[data-fresh-view]').onclick = e => {
          e.preventDefault(); history.replaceState(null,'',link); location.reload();
        };
        await ledger();
      }
    } finally {
      options.lock(false);
      controls.forEach(b=>b.disabled=false);
    }
  });
  try { await Promise.all([archive(),ledger()]); }
  catch { if (active()) root.querySelector('[data-ledger-host]').textContent='Chưa tải được bảng đơn hàng. Thử tải lại.'; }
}
