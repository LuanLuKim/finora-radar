(function(Finora) {
  'use strict';
  const {esc} = Finora.lib.format;
  const {money} = Finora.views.orderStatus;
  const {ic} = Finora.components.ui;
  const option = (key, label, selected) =>
    `<option value="${esc(key)}" ${selected ? 'selected' : ''}>${esc(label)}</option>`;
  function encodeFile(file) {
    return new Promise((resolve,reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error('Không thể mở tệp đã chọn.'));
      reader.onload = () => resolve(reader.result.split(',')[1]);
      reader.readAsDataURL(file);
    });
  }
  function impacts(data, sources) {
    const totals = data.summary || [];
    const heading = data.applied ? 'Đã cập nhật kỳ đối soát' : data.duplicate ? 'Dữ liệu đã có. Số dư giữ nguyên.' :
      data.can_apply ? 'Kiểm tra trước khi xác nhận' : 'Cần sửa trước khi nhập';
    const changed = data.changes || [];
    const amount = row => {
      if (!row) return 'Chưa có đơn';
      const values = [
        ['Đã thu tại quầy',row.cash_collected_vnd],['Ngân hàng',row.attributed_receipt_vnd],
        [row.open_exposure_vnd < 0 ? 'Chênh thừa' : 'Chênh thiếu',Math.abs(row.open_exposure_vnd)],
        ['Hoàn khách',row.customer_refund_gross_vnd],['Trong hạn',row.transit_vnd]
      ].filter(([,v]) => v).map(([k,v]) => k + ' ' + money(v));
      const books = {consistent:'Sổ khớp',mismatch:'Lệch sổ',pending_expected:'Chờ ghi sổ'};
      return [Finora.views.orderStatus.states[row.money_state] || 'Cần kiểm tra', ...values,
        books[row.books_state], row.primary_code].filter(Boolean).join(' · ');
    };
    const moneyChange = (changes) => changes.map(change =>
      `<p>Dòng ${change.line} · ${esc(change.key)} ${Object.entries(change.amounts).map(([key,[before,after]]) =>
        esc(key) + ' ' + esc(before) + ' → ' + esc(after)).join(' · ')}</p>`).join('');
    return `<h3>${heading}</h3>
      ${totals.map(s => `<div class="si-total"><strong>${esc(sources[s.source].name)} · Tệp ${s.file}</strong>
        <p>${s.counts.add || 0} mới · ${s.counts.update || 0} sửa · ${s.counts.duplicate || 0} trùng · ${s.counts.error || 0} lỗi</p>
        ${s.payment_replays?.length ? `<details open><summary>Xác minh trùng dữ liệu · Chỉ tính giao dịch gốc</summary>
          ${s.payment_replays.map(r => `<p>Dòng ${r.line} · ${esc(r.order_id)} · ${esc(r.payment_id)} · ${esc(r.provider_txn_id || 'Thiếu mã đối tác')}</p>`).join('')}</details>` : ''}
        ${s.confirmed_until ? `<p>Đã đối chiếu đủ đến ${esc(s.confirmed_from)} → ${esc(s.confirmed_until)} theo xác nhận của bạn.</p>` : ''}
        ${s.changes.length ? '<details><summary>Kiểm tra dòng sửa (tối đa 40)</summary>' + moneyChange(s.changes) + '</details>' : ''}</div>`).join('')}
      ${data.errors?.length ? `<div class="si-error" role="alert"><b>Chưa cập nhật dữ liệu.</b>
        ${data.errors.map(e => `<p>${e.line ? 'Tệp ' + e.file + ', dòng ' + e.line + ' · ' : ''}${esc(e.message)}</p>`).join('')}</div>` : ''}
      ${data.incomplete?.length ? '<p class="si-warn">Chưa đủ dữ liệu đến ngày chốt cho ' + data.incomplete.map(k=>esc(sources[k].name)).join(', ') + '. Cần kiểm tra trước khi kết luận tiền chưa về.</p>' : ''}
      ${changed.length ? `<h4>${changed.length} đơn thay đổi</h4><div class="si-changes">${changed.map(c =>
        `<div><b>${esc(c.order_id)}</b><span>Trước · ${esc(amount(c.before))}</span><span>Sau · ${esc(amount(c.after))}</span></div>`).join('')}</div>` : ''}
      ${data.can_apply ? '<p>Dữ liệu mới sẽ tạo một phiên bản. Phiếu dựa trên dữ liệu cũ cần được kiểm tra lại. Không có lệnh chi tiền.</p>' : ''}
      ${data.applied ? '<p>' + (data.projection_pending ? 'Đã lưu. Tải lại để đồng bộ hồ sơ.' : 'Đã lưu cách ghép cột cho cửa hàng này. Mở đối soát để xem kết quả.') + '</p>' : ''}`;
  }

  async function open() {
    if (Finora.accountantApi.explicit || document.querySelector('.si-dialog')) return;
    const {shop,storeName,state} = Finora.state.store;
    const mid = state.store, release = shop().releaseId, actor = Finora.identity.id;
    const cutoff = Finora.data.fixtures.release.asOf.slice(0,10);
    const dialog = document.createElement('dialog');
    dialog.className='si-dialog';
    dialog.setAttribute('aria-labelledby','si-title');
    dialog.innerHTML=`<header class="drawer-head"><div><h2 id="si-title">Nhập dữ liệu đối soát</h2>
      <p>${esc(storeName())}</p></div><button class="icon-btn" data-si="close" aria-label="Đóng">${ic('close')}</button></header>
      <div class="si-main">
        <div class="si-steps"><b>1. Chọn nguồn</b><b>2. Ghép cột</b><b>3. Kiểm tra</b></div>
        <section class="si-editor">
          <div class="si-controls"><label>Loại nguồn<select name="kind"></select></label>
          <label>Chốt đến hết ngày<input type="date" name="cutoff" min="${cutoff}" value="${cutoff}"></label></div>
          <label class="si-drop">${ic('data')}<b>Thả tệp hoặc bấm để chọn</b>
            <span>Excel .xlsx hoặc CSV UTF-8 · tối đa 2 MB mỗi tệp</span>
            <input type="file" accept=".xlsx,.csv" multiple aria-label="Chọn tệp đối soát"></label>
          <div class="si-help"></div><div class="si-files"></div>
          <p class="si-note">Dùng giờ Việt Nam nếu tệp thiếu múi giờ. Tệp bổ sung không xóa dòng cũ. Nhập biên nhận hoàn tiền riêng tại Đối soát.</p>
        </section>
        <section class="si-result" hidden></section><div class="si-feedback" role="status"></div>
      </div>
      <footer class="drawer-actions"><button class="ac-btn" data-si="back">Hủy</button>
        <button class="ac-btn ac-primary" data-si="next" disabled>Xem trước</button></footer>`;
    document.body.append(dialog);
    const q = s=>dialog.querySelector(s);
    const main = q('.si-main'), output=q('.si-result'), editor=q('.si-editor'), input=q('input[type=file]');
    const feedback=q('.si-feedback'), next=q('[data-si=next]'), back=q('[data-si=back]');
    const kind=q('[name=kind]'), date=q('[name=cutoff]');
    const list=[], sources={};
    let preview=null, applied=false, busy=false;
    function close() {
      if (busy) return;
      dialog.close();
      if (applied) {
        const url = new URL(location.href);
        url.searchParams.delete('case');
        url.searchParams.set('shop',mid);
        url.hash='workspace';
        if (url.search===location.search) {history.replaceState(null,'',url);location.reload();}
        else location.assign(url);
      }
    }
    dialog.oncancel = e=>{ e.preventDefault();close(); };
    dialog.onclose = ()=>dialog.remove();
    dialog.showModal();
    function phase() {
      output.hidden = !preview;
      editor.hidden = !!preview;
      back.textContent=preview && !applied ? 'Quay lại' : 'Đóng';
      next.textContent=applied ? 'Mở đối soát' : preview ? 'Xác nhận cập nhật' : 'Xem trước';
      next.disabled=busy || !list.length || (!!preview && !preview.can_apply && !applied);
      next.hidden=!!preview && !preview.can_apply && !applied;
      q('.si-steps').dataset.step=preview ? 3 : list.length ? 2 : 1;
    }
    async function run(task, description='Đang đọc dữ liệu…') {
      if (busy) return;
      busy=true;
      feedback.textContent=description;
      dialog.setAttribute('aria-busy','true');
      editor.inert=true;
      back.disabled=next.disabled=true;
      try {
        if (mid !== state.store || actor !== Finora.identity.id) throw new Error('Đã đổi tài khoản hoặc cửa hàng. Mở lại cửa sổ này.');
        await task();
        feedback.textContent='';
      } catch(error) {
        feedback.textContent= error.status===413 ? 'Dung lượng quá lớn. Hãy chia nhỏ các tệp.' :
          error.status===409 ? 'Kỳ đối soát vừa thay đổi. Tải lại và kiểm tra dữ liệu mới trước khi nhập.' : error.message;
        feedback.scrollIntoView({block:'nearest'});
      } finally {
        busy=false; back.disabled=false; editor.inert=false;dialog.removeAttribute('aria-busy');phase();
      }
    }
    const request=(op,payload)=>Finora.accountantApi.request('/api/merchants/'+encodeURIComponent(mid)+'/source-import/'+op,payload);
    function help() {
      const fields=sources[kind.value].fields.filter(f=>f.required);
      const content=fields.map(f=>f.label).join(';')+'\r\n';
      q('.si-help').innerHTML=`<a download="${esc(kind.value)}.csv" href="data:text/csv;charset=utf-8,${encodeURIComponent('\ufeff'+content)}">Tải mẫu cột bắt buộc</a>
        <span>${kind.value==='bank_statement' ? 'Dùng cột số tiền có dấu (+ thu, − chi) hoặc hai cột ghi có và ghi nợ riêng.' : 'Mã trạng thái và kênh theo dữ liệu đối soát.'}</span>`;
    }
    const select = (source)=>Object.values(sources).map(s=>option(s.key,s.name,s.key===source)).join('');
    const splitAmount = file => file.source === 'bank_statement' && file.mapping.credit_vnd != null && file.mapping.debit_vnd != null;
    function missingFields(info, file) {
      return info.fields.filter(f => f.required && file.mapping[f.key] == null &&
        !(f.key === 'merchant_id' && file.bind_shop) && !(f.key === 'amount_vnd' && splitAmount(file)));
    }
    function renderFiles() {
      q('.si-files').innerHTML=list.map(({file,info,name},i)=>{
        const mapped=Object.keys(file.mapping);
        const missing=missingFields(info, file);
        const headers=info.headers;
        return `<section class="si-file" data-file="${i}">
          <div class="si-row"><strong>${i+1}. ${esc(name)}</strong><button class="text-btn" data-si="remove">Bỏ tệp</button></div>
          <div class="si-controls"><label>Loại nguồn<select name="source">${select(file.source)}</select></label>
          ${info.sheets.length ? `<label>Trang tính<select name="sheet">${info.sheets.map(s=>option(s,s,s===file.sheet)).join('')}</select></label>` : ''}</div>
          <div class="si-row"><p>${info.count} dòng · ${mapped.length} cột đã ghép${info.saved ? ' · Đã nhớ mẫu' : ''}</p>
          <button data-si="suggest" class="text-btn">${ic('spark')} AI gợi ý cột</button></div>
          <small>Chỉ dùng gợi ý AI nếu tiêu đề cột không chứa thông tin riêng tư. Chỉ gửi tên cột chưa ghép để kiểm tra.</small>
          ${info.guard ? `<p>${info.guard==='pass' ? 'Gợi ý của AI đã qua kiểm tra. Hãy kiểm tra các cột có dấu AI.' : 'Gợi ý của AI chưa qua kiểm tra. Hãy ghép thủ công.'}</p>` : ''}
          <details ${!i || missing.length ? 'open':''}><summary>${missing.length ? 'Còn thiếu ' + missing.length + ' cột bắt buộc' : 'Kiểm tra cách ghép cột'}</summary>
            <div class="si-grid">${info.fields.filter(f=>f.required||mapped.includes(f.key)).map(f=>field(f,file,info)).join('')}</div>
            <details><summary>Ghép thêm cột tùy chọn</summary><div class="si-grid">${info.fields.filter(f=>!f.required&&!mapped.includes(f.key)).map(f=>field(f,file,info)).join('')}</div></details>
          </details>
          ${info.mapping.merchant_id==null ? check('bind_shop',file,'Tệp thiếu mã cửa hàng. Tôi xác nhận mọi dòng thuộc '+mid) : ''}
          ${check('correction',file,'Cho phép sửa các dòng trùng mã đã được đối chiếu')}
          ${info.complete_through ? check('complete',file,'Tôi xác nhận đã xuất đủ nguồn này sau ngày '+info.complete_through+' đến hết ngày chốt mới') :
            '<p class="si-warn">Nguồn chưa có kỳ gốc đầy đủ. Chỉ nhập bổ sung chứng từ.</p>'}
          ${!info.count ? check('empty_period',file,'Tệp chỉ có tiêu đề. Tôi xác nhận cửa hàng '+mid+' không phát sinh giao dịch ở nguồn này trong kỳ bổ sung.') : ''}
        </section>`;
      }).join('');
    }
    function check(key,file,label) {
      return `<label class="si-check"><input type="checkbox" name="${key}" ${file[key]?'checked':''}>${esc(label)}</label>`;
    }
    function field(f,file,info) {
      return `<label>${esc(f.label)}${f.required && !(f.key === 'amount_vnd' && splitAmount(file)) ? ' *':''}${info.suggested.includes(f.key)?' · AI':''}
        <select data-map="${esc(f.key)}"><option value="">Bỏ qua</option>${info.headers.map((h,j)=>option(String(j),h,file.mapping[f.key]===j)).join('')}</select></label>`;
    }
    async function inspect(row,suggest=false) {
      const info=await request('inspect',{file:row.file,suggest});
      if (info.errors?.length) throw new Error(info.errors[0].message);
      const old=suggest ? row.file.mapping : null;
      row.info=info;
      row.file.mapping={...info.mapping,...old};
      row.file.sheet=row.file.sheet || info.sheets[0] || '';
    }
    async function add(batch) {
      if (batch.length+list.length>12 || batch.reduce((s,f)=>s+f.size,0)+list.reduce((s,r)=>s+r.size,0)>5*1024**2)
        throw new Error('Chọn tối đa 12 tệp, tổng 5 MB.');
      const rows=[];
      for (const f of batch) {
        if (!/\.(xlsx|csv)$/i.test(f.name) || f.size>2*1024**2) throw new Error('Chỉ hỗ trợ CSV và XLSX tối đa 2 MB mỗi tệp.');
        const row={file:{source:kind.value,data:await encodeFile(f)},name:f.name,size:f.size};
        await inspect(row);
        rows.push(row);
      }
      list.push(...rows);
      renderFiles();
      q('.si-files').lastElementChild?.scrollIntoView({block:'nearest'});
    }
    kind.onchange=help;
    input.onchange=()=>{const batch=[...input.files]; input.value='';run(()=>add(batch));};
    const drop=q('.si-drop');
    drop.ondragover=e=>{e.preventDefault();drop.classList.add('active');};
    drop.ondragleave=()=>drop.classList.remove('active');
    drop.ondrop=e=>{e.preventDefault();drop.classList.remove('active');run(()=>add([...e.dataTransfer.files]));};
    dialog.addEventListener('change', e=>{
      const card=e.target.closest('[data-file]');
      if (!card || busy) return;
      const row=list[Number(card.dataset.file)], control=e.target;
      if (control.dataset.map) {
        if (!control.value) delete row.file.mapping[control.dataset.map];
        else row.file.mapping[control.dataset.map]=Number(control.value);
        const pending=missingFields(row.info, row.file);
        card.querySelector('summary').textContent=pending.length?'Còn thiếu '+pending.length+' cột bắt buộc':'Kiểm tra cách ghép cột';
      } else if (control.type==='checkbox') row.file[control.name]=control.checked;
      else run(async()=>{
        const revised={...row,file:{data:row.file.data,source:row.file.source,sheet:row.file.sheet,[control.name]:control.value}};
        try { await inspect(revised); Object.assign(row,revised); } finally { renderFiles(); }
      });
    });
    dialog.addEventListener('click',e=>{
      const button=e.target.closest('[data-si]');
      if (!button || busy) return;
      const action=button.dataset.si, idx=Number(button.closest('[data-file]')?.dataset.file);
      if (action==='close' || applied || (action==='back' && !preview)) return close();
      if (action==='back') {preview=null; feedback.textContent='';phase();return;}
      if (action==='remove') {list.splice(idx,1);renderFiles();phase();return;}
      if (action==='suggest') return run(async()=>{await inspect(list[idx],true);renderFiles();},'AI đang kiểm tra ý nghĩa tên cột…');
      if (action==='next') run(async()=>{
        if (!date.reportValidity()||!date.value) throw new Error('Chọn ngày chốt hợp lệ.');
        const body={release_id:release, cutoff:date.value,files:list.map(r=>r.file)};
        if (preview) Object.assign(body,{confirm:true,preview_id:preview.preview_id});
        const answer=await request(preview?'apply':'preview',body);
        if (answer.merchant_id!==mid) throw new Error('Không khớp cửa hàng.');
        applied=!!answer.applied || !!(answer.duplicate && preview);
        preview=answer;
        output.innerHTML=impacts(answer,sources);
        main.scrollTop=0;
      },preview?'Đang ghi nhận phiên bản đã xác nhận…':'Đang đối chiếu lại với chứng từ hiện tại…');
    });
    await run(async()=>{
      const catalog=await request('catalog');
      for(const source of catalog.sources) sources[source.key]=source;
      kind.innerHTML=select('bank_statement');
      help();
    });
  }
  Finora.views.sourceImport={open,impacts};
})(window.Finora);
