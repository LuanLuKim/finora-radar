import { esc } from './owner-ui.js';

// Whitespace between cells belongs to the PDF. Only the text inside a cell is editable.
export function pageText(page, values) {
  return page.regions.map((region,i)=>region.before+values[i]).join('')+page.suffix;
}

const normalized = text=>text.normalize('NFC').trim().replace(/\s+/gu,' ');
const pct = n=>(100*n)+'%';

function position(node,[left,top,right,bottom]){
  Object.assign(node.style, {left:pct(left), top:pct(top), width:pct(right-left), height:pct(bottom-top)});
}

function fit(input, region, ratio, ruler){
  const [x,y,r,b]=region.box;
  const vertical=(b-y)*ratio>(r-x)*1.5 && region.text.length>2;
  const height=vertical ? r-x : (b-y)*ratio;
  const bold=height>.036 || /^(Điều \d+\.|HỢP Đ|CHƯƠNG |Phạm vi áp dụng)/iu.test(region.text);
  ruler.font=(bold?'700':'400')+' 100px Arial';
  const width=ruler.measureText(input.value || region.text || ' ').width/100;
  const size=Math.min(height*1.29,(vertical?(b-y)*ratio:r-x)/Math.max(.12,width));
  input.classList.toggle('pt-vertical',vertical);
  input.style.setProperty('--pt-size',100*size+'cqw');
  input.style.fontWeight=bold?'700':'400';
  input.style.setProperty('--pt-space',Math.min(.96,1-x)*100+'cqw');
  input.style.setProperty('--pt-active','min(97cqw,max(100%,240px,'+Math.ceil(18+width*16)+'px))');
  input.style.setProperty('--pt-shift',(1-x*100)+'cqw');
}

export async function editTranscript(root,{source,data,endpoint,request,active,saved,error}){
  const dialog=document.createElement('dialog');
  const reviewer=source.independent_reviewer;
  const noOwner=data.without_reviewer?.includes(source.id);
  const returned=source.transcription_status==='returned', decided=source.transcription_status==='reviewed';
  const editable=!reviewer && source.release_id===data.release_id && !source.superseded;
  const checking=reviewer && !returned && !decided && !source.superseded;
  const url=endpoint+'/'+encodeURIComponent(source.id);
  const base={version:source.version, release_id:data.release_id, sha256:source.sha256};
  dialog.className='pt-dialog';
  dialog.setAttribute('aria-label','Đối chiếu hợp đồng theo bố cục gốc');
  dialog.innerHTML=`<header class="pt-title"><div>
    <small>Hợp đồng · Bản ${source.version} · ${source.pages} trang</small>
    <h2>${esc(source.title)}</h2></div>
    <div class="pt-commands">
      <button type="button" class="btn" data-history disabled>Lịch sử</button>
      <button type="button" class="btn" data-copy disabled>Tải TXT</button>
      <button type="button" class="btn" data-close>Đóng</button>
    </div></header>
    <div class="pt-history" hidden>
      <label>So với <select data-previous></select></label>
      <div data-diff></div>
    </div>
    <section class="pt-bar">
      <div class="pt-labels"><b>PDF gốc</b><b>${editable?'Bản chỉnh sửa':'Bản chép để rà soát'}</b></div>
      <div class="pt-commands">
        <button type="button" class="btn" data-toggle>Xem bản gốc</button>
        <button type="button" class="btn" data-zoom aria-pressed="false">Phóng to</button>
        <button type="button" class="btn" data-next disabled>Vùng cần rà</button>
      </div>
    </section>
    <div class="pt-guidance"><span data-tip>Đang lấy bố cục hợp đồng…</span>
      <button class="btn" data-suggest hidden></button>
      <button class="btn" data-undo hidden>Hoàn tác</button>
      <button class="btn" data-use-second hidden>Dùng cách đọc 2</button>
      <button type="button" class="btn" data-cloud-read hidden title="Chỉ gửi ảnh vùng đang chọn tới Gemma 26B trên Cloudflare">Đọc vùng qua Cloudflare</button>
      <button type="button" class="btn" data-cloud-use hidden>Dùng cách đọc Gemma</button>
      <button class="btn" data-verify hidden>Đã kiểm tra vùng này</button>
    </div>
    <div class="pt-scroll" tabindex="0" aria-label="Hợp đồng cuộn liên tục">
      <div class="pt-pages"></div>
    </div>
    <footer class="pt-bottom">
      ${noOwner?'<p class="ps-warnings">Chưa có chủ độc lập để duyệt. Chỉ lưu nháp, chưa thể chuyển rà soát.</p>':''}
      ${source.binding_change?`<p class="ps-warnings">Đã ghép lại từ ${esc(source.binding_change.recognized.join(', ')||source.binding_change.previous)} sang ${esc(source.binding_change.corrected)} · ${esc(source.binding_change.reason)}</p>`:''}
      ${source.return_note?`<p>Yêu cầu kiểm tra lại · ${esc(source.return_note)}</p>`:''}
      <div class="pt-actions">
        <label>Hợp đồng <select data-contract ${(source.contract_id && !source.ocr_pages) || !editable?'disabled':''}>
          <option value="">Chọn mã trên bản gốc</option>${data.contracts.map(c=>
            `<option value="${esc(c.contract_id)}" ${c.contract_id===source.contract_id?'selected':''}>${esc(c.contract_id)} · ${esc(c.provider_code)}</option>`).join('')}</select></label>
        ${editable || checking && source.transcript?`<label class="pt-check"><input type="checkbox" data-check disabled>
          Tôi đã so toàn bộ với PDF gốc.</label>
          <button type="button" class="btn primary" disabled data-save>${reviewer?'Xác nhận toàn văn':'Lưu toàn bộ và chuyển rà soát'}</button>`:''}
        ${checking?'<button type="button" class="btn" data-return>Trả lại kế toán</button>':''}
      </div>
      ${editable && source.ocr_pages?'<label data-rebind hidden>Lý do sửa mã trên bản quét <input maxlength="300" placeholder="Đối chiếu mã và ghi lý do (ít nhất 10 ký tự)"></label>':''}
      ${checking?'<div hidden data-note><label>Điểm cần sửa <input maxlength="300" placeholder="Nêu điều khoản cần kiểm tra"></label><button type="button" class="btn" data-send>Gửi lại</button></div>':''}
      <p data-status></p>
      <p role="alert" class="ps-message"></p>
    </footer>`;
  root.append(dialog);
  dialog.showModal();
  const $=s=>dialog.querySelector(s);
  const scroller=$('.pt-scroll'), pages=$('.pt-pages'), notice=$('[role=alert]');
  const select=$('[data-contract]'), check=$('[data-check]'), save=$('[data-save]');
  const tip=$('[data-tip]'), next=$('[data-next]'), suggest=$('[data-suggest]'), undo=$('[data-undo]');
  const ruler=document.createElement('canvas').getContext('2d');
  const valid=()=>dialog.open && active();
  const sheets=[], dirty=new Set(), empty=new Set(), pending=[];
  let doc, busy=false, loaded=0, observer, inFlight=0, selected, cells=0;
  const values=()=>sheets.map(s=>s.nodes.map(n=>n.input.value));
  const verify=$('[data-verify]'), second=$('[data-use-second]'), reason=$('[data-rebind] input');
  const cloudRead=$('[data-cloud-read]'),cloudUse=$('[data-cloud-use]');
  const all=()=>sheets.flatMap(s=>s.nodes);
  const required=n=>n.region.critical || dirty.has(n);
  function needsText(sheet){
    const page=sheet.page;
    if(!page.requires_transcription) return false;
    const current=normalized(pageText(page,sheet.nodes.map(n=>n.input.value)));
    return !current || current===normalized(page.machine ?? page.text);
  }
  const outstanding=()=>sheets.flatMap(sheet=>needsText(sheet)?[sheet.nodes[0]]:
    sheet.nodes.filter(n=>required(n) && n.input.value.trim() && n.confirmed!==n.input.value));
  let draftVersion=0, generation=0, synced=0, timer, saving, draftMessage='', conflict=false;
  function queueDraft(){
    if(!editable || busy || conflict) return;
    generation++;
    draftMessage='Đang lưu nháp…';
    clearTimeout(timer);timer=setTimeout(flush,850);
  }
  async function flush(){
    clearTimeout(timer);
    if(saving) await saving;
    if(!valid() || synced===generation || conflict || busy || !editable) return;
    const at=generation;
    saving=request(url+'/draft',{...base,draft_version:draftVersion,contract_id:select.value,
        reason:reason?.value||'',regions:values()}).then(result=>{
      synced=at;draftVersion=result.draft_version;
      draftMessage=synced===generation?'Đã lưu nháp':'Đang lưu nháp…';
    }).catch(err=>{
      conflict=err.status===409;
      draftMessage=conflict?'Nháp đã đổi ở phiên khác. Tải TXT trước khi mở lại.':'Chưa lưu được nháp. Kiểm tra kết nối.';
    }).finally(()=>{saving=null;if(valid())refresh(false);});
    await saving;
  }

  function refresh(reset=true){
    if(!doc) return;
    const left=outstanding();
    next.textContent=left.length?'Cần rà '+left.length+' vùng':'Đã rà các vùng';
    next.disabled=!left.length;
    const states=[cells+' vùng', dirty.size?dirty.size+' vùng đã sửa':
      decided?'Đã xác nhận toàn văn':returned?'Đã trả lại để sửa':'Bản chép chưa thay đổi biểu phí hoặc thời hạn'];
    if(empty.size) states.push(empty.size+' vùng thiếu nội dung');
    const incomplete=sheets.filter(needsText);
    if(incomplete.length) states.unshift('Cần chép đủ nội dung trang '+incomplete.map(s=>s.number).join(', '));
    if(draftMessage) states.push(draftMessage);
    const newBinding=reason && select.value && ((source.contract_id && source.contract_id!==select.value)
      || doc.pages.some(p=>[...(p.machine||p.text).matchAll(/\bCTR-\d+\b/gi)].some(m=>m[0].toUpperCase()!==select.value)));
    if(reason) reason.parentElement.hidden=!newBinding;
    if(loaded<source.pages) states.push('Cuộn xem bản gốc · '+loaded+'/'+source.pages+' trang');
    $('[data-status]').textContent=states.join(' · ');
    if(!check) return;
    if(reset) check.checked=false;
    check.disabled=busy || conflict || noOwner || loaded!==source.pages || !!empty.size || !!left.length || all().some(n=>n.reading) ||
      !!(newBinding && reason.value.trim().length<10);
    if(selected) verify.disabled=busy || !selected.sheet.loaded || !selected.input.value.trim() || needsText(selected.sheet);
    save.disabled=check.disabled || !check.checked || !select.value || (!dirty.size && !doc.pages.some(p=>p.text.trim())) ||
      (editable && !dirty.size && Boolean(source.transcript) && !returned && !draftVersion);
  }
  async function close(){
    if(busy)return;
    await flush();
    if(synced!==generation && !confirm('Nháp chưa lưu. Đóng và bỏ các thay đổi?'))return;
    dialog.close();
  }
  dialog.oncancel=e=>{e.preventDefault();close();};
  dialog.addEventListener('close',()=>{observer?.disconnect();clearTimeout(timer);dialog.remove();});
  $('[data-close]').onclick=close;
  const toggle=$('[data-toggle]');
  function original(visible){
    dialog.classList.toggle('pt-show-original',visible);
    toggle.textContent=visible?'Bản chỉnh sửa':'Xem bản gốc';
  }
  toggle.onclick=()=>original(!dialog.classList.contains('pt-show-original'));
  $('[data-zoom]').onclick=e=>{
    const ratio=scroller.scrollTop/Math.max(1,scroller.scrollHeight-scroller.clientHeight);
    const large=scroller.classList.toggle('pt-enlarged');
    e.currentTarget.textContent=large?'Thu nhỏ':'Phóng to';
    e.currentTarget.setAttribute('aria-pressed',String(large));
    scroller.scrollTop=ratio*(scroller.scrollHeight-scroller.clientHeight);
    if(selected) selected.input.scrollIntoView({block:'center',inline:'nearest'});
  };
  function highlight(node){
    selected?.mark?.classList.remove('pt-target');
    selected?.input?.classList.remove('pt-selected');
    selected=node;
    const {region,input,sheet,mark}=node;
    mark?.classList.add('pt-target');
    input.classList.add('pt-selected');
    const changed=input.value!==region.text;
    const originalText=region.original ?? region.text;
    const current=changed || region.original?'Máy đọc ban đầu · '+originalText:
      (region.box?'Đối chiếu vùng đánh dấu trên bản gốc':'Chưa định vị được. Kiểm tra cả trang gốc.');
    tip.textContent='Trang '+sheet.number+' · '+current;
    const same=!!node.cloudText && normalized(node.cloudText)===normalized(region.second||'');
    if(region.comparison==='disagree' && !same)tip.textContent+=' · Lần đọc 2 khác · '+region.second;
    if(region.comparison==='unavailable')tip.textContent+=' · Thiếu lần đọc 2, cần kiểm thủ công';
    if(region.comparison==='match')tip.textContent+=' · Hai lần đọc khớp';
    cloudRead.hidden=!editable || !data.cloudflare_ocr || sheet.page.method!=='ocr' || !region.box || !!node.cloudText;
    cloudRead.disabled=!!node.reading || busy || !sheet.loaded;
    cloudRead.textContent=node.reading?'Gemma đang đọc…':'Đọc vùng qua Cloudflare';
    cloudUse.hidden=!editable || !node.cloudText || node.cloudText===input.value;
    if(node.cloudText)tip.textContent+=(same?' · Lần đọc 2 và Gemma 26B cùng đọc · ':' · Gemma 26B · ')+node.cloudText;
    if(node.cloudError)tip.textContent+=' · Gemma chưa đọc được. Kiểm tra ảnh gốc.';
    second.hidden=!editable || same || region.comparison!=='disagree' || input.value===region.second;
    verify.hidden=!check || !required(node) || node.confirmed===input.value;
    verify.disabled=busy || !sheet.loaded || !input.value.trim() || needsText(sheet);
    suggest.hidden=!editable || changed || !region.suggestion || normalized(region.suggestion||'')===normalized(node.cloudText||'');
    if(!suggest.hidden) suggest.textContent='Dùng gợi ý · '+region.suggestion;
    undo.hidden=!editable || !changed;
  }
  function update(node){
    const {region,input,sheet}=node;
    const changed=input.value!==region.text;
    if(changed) dirty.add(node); else dirty.delete(node);
    if(!input.value.trim() && region.text.trim()) empty.add(node); else empty.delete(node);
    input.classList.toggle('pt-edited',changed || !!region.original);
    input.classList.toggle('pt-blank',empty.has(node));
    if(region.box) fit(input,region,sheet.ratio,ruler);
    node.confirmed=null;input.classList.remove('pt-verified');input.classList.toggle('pt-risk',required(node));
    queueDraft();highlight(node);refresh();
  }
  function replace(value){
    if(!selected || busy || !editable) return;
    selected.input.value=value;
    update(selected);selected.input.focus({preventScroll:true});
  }
  suggest.onclick=()=>{if(!suggest.hidden) replace(selected.region.suggestion);};
  undo.onclick=()=>replace(selected.region.text);
  function jump(node){
    original(false);
    node.input.focus({preventScroll:true});
    node.input.scrollIntoView({block:'center',inline:'nearest'});
  }
  second.onclick=()=>{if(!second.hidden)replace(selected.region.second);};
  cloudRead.onclick=async()=>{
    const node=selected;
    if(!node || cloudRead.hidden || cloudRead.disabled || busy)return;
    node.reading=true;node.cloudError=false;highlight(node);refresh();
    try{
      const reply=await request(url+'/compare',{...base,region:node.key});
      if(!valid())return;
      if(reply.sha256!==base.sha256 || reply.region!==node.key || !reply.second_read?.text)node.cloudError=true;
      else {
        node.cloudText=reply.second_read.text;
        if(node.cloudText!==node.input.value){
          node.region.critical=true;
          node.confirmed=null;node.input.classList.remove('pt-verified');node.input.classList.add('pt-risk');
        }
      }
    }catch{node.cloudError=true;}
    finally{
      node.reading=false;
      if(valid()){if(node===selected)highlight(node);refresh();}
    }
  };
  cloudUse.onclick=()=>{if(!cloudUse.hidden)replace(selected.cloudText);};
  verify.onclick=()=>{
    if(!selected || verify.disabled || verify.hidden)return;
    selected.confirmed=selected.input.value;
    selected.input.classList.add('pt-verified');
    highlight(selected);refresh();
    if(outstanding().length) jump(outstanding()[0]);
  };
  next.onclick=()=>{
    const list=outstanding();
    if(list.length)jump(list[(list.indexOf(selected)+1)%list.length]);
  };
  select.onchange=()=>{queueDraft();refresh();};
  if(reason)reason.oninput=()=>{queueDraft();refresh();};
  if(check) check.onchange=()=>refresh(false);

  function buildSheet(page){
    const number=page.page;
    const pair=document.createElement('section');
    pair.className='pt-pair';
    pair.dataset.sheet=number;
    pair.innerHTML=`<div class="pt-source"><span>Đang mở bản gốc…</span></div>
      <div class="pt-paper" aria-label="Bản điện tử trang ${number}"></div>
      <div class="pt-unplaced" hidden><b>Chưa xác định được vị trí · Đối chiếu trang ${number}</b></div>
      <small>Trang ${number} / ${source.pages} · ${page.method==='ocr'?'Bản quét OCR':'PDF có lớp chữ'}</small>`;
    const sourcePage=pair.querySelector('.pt-source'), paper=pair.querySelector('.pt-paper'), loose=pair.querySelector('.pt-unplaced');
    const sheet={page,number,pair,sourcePage,paper,nodes:[],ratio:1.414};
    if(page.requires_transcription) loose.querySelector('b').textContent='Không đọc đủ trang '+number+' · Đối chiếu toàn văn với ảnh gốc';
    sheets.push(sheet);
    for(const [index,region] of page.regions.entries()){
      const input=document.createElement(region.box?'input':'textarea');
      input.value=region.text;
      input.spellcheck=false;
      input.autocomplete='off';
      input.readOnly=!editable;
      input.dataset.cell=index;
      input.setAttribute('aria-label',`Trang ${number} · Vùng ${index+1} · ${region.text.slice(0,90)}`);
      const node={sheet,input,region,key:number+'.'+(index+1)};
      input.classList.toggle('pt-risk',!!region.critical);
      input.classList.toggle('pt-disagree',region.comparison==='disagree');
      sheet.nodes.push(node);
      cells++;
      if(region.box){
        const mark=document.createElement('span'), zone=document.createElement('div');
        mark.className='pt-mark';zone.className='pt-zone';
        node.mark=mark;
        position(mark,region.box);
        position(zone,region.box);
        fit(input,region,sheet.ratio,ruler);
        zone.append(input);
        paper.append(zone);
        sourcePage.append(mark);
        mark.onclick=()=>jump(node);
        zone.onmouseenter=()=>mark.classList.add('pt-over');
        zone.onmouseleave=()=>mark.classList.remove('pt-over');
      }else{
        loose.hidden=false;
        input.rows=page.requires_transcription?12:2;
        input.placeholder='Nhập phần chưa đọc được trên bản gốc';
        loose.append(input);
      }
      if(region.original) input.classList.add('pt-edited');
      if(region.suggestion) input.classList.add('pt-suggested');
      input.onfocus=()=>{
        highlight(node);
        requestAnimationFrame(()=>{
          if(!valid() || document.activeElement!==input) return;
          const clip=scroller.getBoundingClientRect(), rect=input.getBoundingClientRect();
          if(rect.top<clip.top+6 || rect.bottom>clip.bottom-6)
            input.scrollIntoView({block:'center',inline:'nearest'});
        });
      };
      input.oninput=()=>update(node);
    }
    if(!paper.childElementCount){
      pair.classList.add('pt-no-layout');
      paper.append(loose);
    }
    pages.append(pair);
    observer.observe(pair);
  }

  // Images are requested in document order near the viewport, independent of editing.
  async function loadSheet(sheet){
    const {number,sourcePage}=sheet;
    try{
      const pdf=await request(url+'/pages/'+number);
      if(!valid()) return;
      if(pdf.sha256!==source.sha256 || pdf.page!==number || !pdf.image) throw {status:409};
      const img=new Image();
      img.alt='PDF gốc trang '+number;
      img.src='data:image/jpeg;base64,'+pdf.image;
      await img.decode();
      if(!valid()) return;
      sourcePage.firstElementChild.replaceWith(img);
      // The original remains visible under the cells for table rules and graphics.
      // Do not present unlocated lines a second time on this surface.
      if(sheet.nodes.every(n=>n.region.box)){
        const backing=img.cloneNode();
        backing.className='pt-background';backing.alt='';
        sheet.paper.prepend(backing);
      }
      sheet.ratio=img.naturalHeight/img.naturalWidth;
      sheet.pair.style.setProperty('--pt-ratio',1/sheet.ratio);
      for(const {input,region} of sheet.nodes){
        if(region.box) fit(input,region,sheet.ratio,ruler);
      }
      sheet.loaded=true;loaded++;
      refresh(false);
      if(editable && data.vision_available){
        const c=source.clauses.find(c=>c.page===number && c.region && !c.edited_by && c.method==='ocr');
        if(c) void compare(sheet,c);
      }
    }catch(e){
      if(!valid()) return;
      const retry=document.createElement('button');
      retry.className='btn';
      retry.textContent='Thử mở lại trang '+number;
      sourcePage.firstElementChild.replaceWith(retry);
      retry.onclick=()=>{retry.disabled=true;pending.push(sheet);pump();};
    }finally{inFlight--;pump();}
  }
  async function compare(sheet,clause){
    let result;
    try{result=(await request(url+'/compare',{...base,clause_id:clause.id})).second_read;}catch{ /* keep the original */ }
    if(!valid() || dirty.size) return;
    const extra=document.createElement('small');
    extra.textContent='Gemma · '+(!result || result.status==='unavailable'?'Chưa đọc được, cần so với bản gốc.':
      result.status==='match'?'Khớp đoạn đối chiếu.':'Cách đọc khác của đoạn đối chiếu · '+result.text);
    sheet.pair.append(extra);
  }
  function pump(){
    while(valid() && inFlight<2 && pending.length){inFlight++;loadSheet(pending.shift());}
  }
  observer=new IntersectionObserver(entries=>{
    for(const entry of entries) if(entry.isIntersecting){
      observer.unobserve(entry.target);
      pending.push(sheets[Number(entry.target.dataset.sheet)-1]);
    }
    pump();
  },{root:scroller,rootMargin:'600px 0px'});
  try{
    doc=await request(url+'/transcript');
    if(!valid()) return;
    if(doc.sha256!==source.sha256 || doc.version!==source.version || doc.pages.length!==source.pages) throw {status:409};
    doc.pages.forEach(buildSheet);
    if(doc.draft && editable){
      draftVersion=doc.draft.version;
      if(doc.draft.contract_id)select.value=doc.draft.contract_id;
      if(reason)reason.value=doc.draft.reason;
      sheets.forEach((s,i)=>s.nodes.forEach((n,j)=>{
        const t=doc.draft.regions[i][j];
        if(t!==n.region.text){
          n.input.value=t;
          update(n);
        }
      }));
      clearTimeout(timer);synced=generation;
      draftMessage='Đã khôi phục nháp · '+doc.draft.actor;
    }
    const history=$('.pt-history'), previous=$('[data-previous]'), diff=$('[data-diff]');
    for(const v of [...doc.history].reverse()){
      const label={reviewed:'Đã duyệt',returned:'Trả lại',needs_review:'Đã sửa',machine:'Máy đọc'}[v.state]||'Nguồn';
      const when=v.at?new Date(v.at).toLocaleString('vi-VN'):'';
      previous.add(new Option('Bản '+v.version+' · '+label+' · '+v.actor+' · '+when,v.version));
    }
    previous.selectedIndex=Math.min(1,doc.history.length-1);
    $('[data-history]').disabled=false;
    async function compareVersion(){
      const v=previous.value;
      diff.textContent='Đang so…';
      try{
        const other=await request(url+'/versions/'+v);
        if(!valid() || previous.value!==v || other.sha256!==source.sha256)return;
        diff.replaceChildren();
        for(const [i,p] of other.pages.entries()){
          const s=sheets[i];
          if(!s)continue;
          if(p.regions.length!==s.nodes.length){
            const old=document.createElement('pre');old.textContent='Trang '+(i+1)+' · Bố cục bản cũ khác\n'+p.text;
            diff.append(old);continue;
          }
          p.regions.forEach((r,j)=>{
            const n=s.nodes[j];
            if(r.text===n.input.value)return;
            const btn=document.createElement('button');btn.type='button';
            btn.textContent='Trang '+(i+1)+' · '+r.text+' → '+n.input.value;
            btn.onclick=()=>{history.hidden=true;jump(n);};
            diff.append(btn);
          });
        }
        if(!diff.childElementCount)diff.textContent='Không có khác biệt về nội dung chữ.';
      }catch(e){diff.textContent=error(e);}
    }
    previous.onchange=compareVersion;
    $('[data-history]').onclick=()=>{history.hidden=!history.hidden;if(!history.hidden)compareVersion();};
    tip.textContent=editable?'Bấm vào chữ để sửa. Vùng cam có hai cách đọc khác nhau. Kiểm tra các vùng được đánh dấu trước khi lưu.':
      'Chọn từng vùng để so với PDF gốc. Màu xanh đánh dấu nội dung đã sửa.';
    $('[data-copy]').disabled=false;
    $('[data-copy]').onclick=()=>{
      const all=values();
      const text=doc.pages.map((p,i)=>pageText(p,all[i])).join('\n\n');
      const link=document.createElement('a');
      link.href=URL.createObjectURL(new Blob(['\ufeff',text],{type:'text/plain;charset=utf-8'}));
      link.download=source.title+'.txt';link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    };
    refresh();
  }catch(e){tip.textContent='Chưa lấy được bố cục hợp đồng.';notice.textContent=error(e);return;}
  async function submit(back){
    if(!valid() || busy || (!back && (!save || save.disabled))) return;
    const note=back?$('[data-note] input').value.trim():'';
    if(back && !note){notice.textContent='Nhập nội dung cần sửa.';return;}
    await flush();
    if(!valid() || busy || (!back && (save.disabled || conflict || synced!==generation)))return;
    busy=true;pages.inert=true;refresh(false);
    const payload={...base,compared:check?.checked===true};
    if(!back)payload.checked=Object.fromEntries(all().filter(n=>required(n) && n.confirmed===n.input.value)
      .map(n=>[n.key,n.confirmed]));
    if(reviewer) Object.assign(payload,{decision:back?'return_document':'approve_document',note});
    else Object.assign(payload,{contract_id:select.value,regions:values(),draft_version:draftVersion,reason:reason?.value||''});
    try{
      const result=await request(url+(reviewer?'/review':'/corrections'),payload);
      if(!active()) return;
      dialog.close();
      await saved(result.source,reviewer && !back);
    }catch(err){
      busy=false;pages.inert=false;refresh(false);
      notice.textContent=err.status===400?'Kiểm tra mã hợp đồng, mã cửa hàng và phần văn bản bị thiếu.':error(err);
    }
  }
  if(save) save.onclick=()=>submit(false);
  if(checking){
    $('[data-return]').onclick=()=>{ $('[data-note]').hidden=false;$('[data-note] input').focus(); };
    $('[data-send]').onclick=()=>submit(true);
  }
}
