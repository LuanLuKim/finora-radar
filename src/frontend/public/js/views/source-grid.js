import { esc, icon } from './owner-ui.js';

export async function mountSourceGrid(root, {mid,request,active}) {
  const endpoint = '/api/merchants/'+encodeURIComponent(mid)+'/source-import/files';
  const valid = () => active() && root.isConnected;
  const result = await request(endpoint);
  if (!valid() || result.merchant_id!==mid) return;
  const files = result.files.filter(row => row.merchant_id===mid);
  if (!files.length) {root.innerHTML='';return;}
  const opt = (i,label) => `<option value="${i}">${esc(label)}</option>`;
  root.innerHTML = `<section class="sg-table"><div class="sg-top">
    <h2>Bảng gốc</h2><select aria-label="Tệp đã lưu" name="source-file">
    ${files.map((r,i)=>opt(i,r.filename+' · '+r.count+' dòng')).join('')}</select></div>
    <div data-sheet></div></section>`;
  const host = root.querySelector('[data-sheet]');
  let generation = 0;
  function open(i) {
    const file = files[i], labels = file.headers;
    let revision = ++generation;
    let page=1, order=null, direction='asc', answer, timer;
    const visible = new Set(labels.map((_,i)=>i));
    host.innerHTML = `<p class="sg-caption">${esc(file.source_name || 'Chỉ lưu tra cứu')} · ${labels.length} cột · ${file.extra.length} cột riêng
      ${file.issue ? ' · '+esc(file.issue) : ''}</p>
      <div class="sg-bar"><label>${icon('search')}<input type="search" maxlength="160" placeholder="Tìm trong bảng gốc" aria-label="Tìm trong bảng gốc"></label>
      <select name="column" aria-label="Lọc theo cột"><option value="">Tất cả cột</option>${labels.map((h,j)=>opt(j,h)).join('')}</select>
      <details class="sg-columns"><summary>Chọn cột</summary>
      <div><button type="button" class="btn" data-show-all>Hiện tất cả</button>
      ${labels.map((h,j)=>`<label><input type="checkbox" checked data-column="${j}">${esc(h)}</label>`).join('')}</div></details>
      <button class="btn" type="button" data-reset>Đặt lại</button></div>
      <div data-cells aria-live="polite"></div>`;
    const box = host.querySelector('[data-cells]'), q=host.querySelector('[type=search]'), filter=host.querySelector('select');
    const present = () => valid() && revision === generation && box.isConnected;
    function render(){
      if (!answer || !present()) return;
      const columns = labels.map((_,j)=>j).filter(j=>visible.has(j));
      box.innerHTML = `<div class="sg-scroll" tabindex="0"><table aria-label="Bảng gốc">
      <thead><tr>${columns.map(j=>`<th scope="col" aria-sort="${order===j?(direction==='asc'?'ascending':'descending'):'none'}">
        <button type="button" data-sort="${j}">${esc(labels[j])} ${order===j?(direction==='asc'?'↑':'↓'):'↕'}</button>
        ${file.extra.includes(j)?'<small>Cột riêng</small>':''}</th>`).join('')}</tr></thead>
      <tbody>${answer.rows.map(row=>`<tr>${columns.map(j=>`<td>${esc(row[j] || '—')}</td>`).join('')}</tr>`).join('')}</tbody>
      </table></div>${answer.count?'':'<p>Không có dòng phù hợp.</p>'}
      <div class="sg-foot"><span>${answer.count} dòng · Trang ${page}/${answer.pages}</span>
      <button type="button" class="btn" data-go="-1" ${page===1?'disabled':''}>Trước</button>
      <button type="button" class="btn" data-go="1" ${page===answer.pages?'disabled':''}>Sau</button></div>`;
    }
    async function read() {
      if (!present()) return;
      const token = ++generation;
      revision = token;
      const params=new URLSearchParams({page,q:q.value});
      if (filter.value!=='') params.set('column',filter.value);
      if (order!==null) {params.set('sort',order);params.set('dir',direction);}
      try {
        const result = await request(endpoint+'/'+encodeURIComponent(file.id)+'?'+params);
        if (token!==generation || !present()) return;
        if (result.merchant_id!==mid || result.file?.id!==file.id) throw Error();
        answer=result;page=answer.page;
        render();
      } catch {
        if (token===generation && present()) {answer=null;box.textContent='Chưa tải được dữ liệu cho tệp này.';}
      }
    }
    host.oninput = event => {
      if(event.target===q) {clearTimeout(timer);page=1;timer=setTimeout(read,240);}
    };
    host.onchange = event => {
      const el=event.target;
      if(el===filter) {page=1;return read();}
      if(!el.matches('[data-column]')) return;
      const key=Number(el.dataset.column);
      if(el.checked) visible.add(key);
      else if(visible.size>1) visible.delete(key);
      else el.checked=true;
      render();
    };
    host.onclick = event => {
      const b=event.target.closest('button');
      if(!b) return;
      if(b.hasAttribute('data-reset')) return open(i);
      if(b.hasAttribute('data-show-all')) {
        host.querySelectorAll('[data-column]').forEach((c,j)=>{c.checked=true;visible.add(j);});
        return render();
      }
      if(b.hasAttribute('data-go')) page+=Number(b.dataset.go);
      else if(b.hasAttribute('data-sort')) {
        const key = Number(b.dataset.sort);
        direction = key===order && direction==='asc'?'desc':'asc'; order=key;page=1;
      } else return;
      read();
    };
    read();
  }
  root.querySelector('[name=source-file]').onchange = e=>open(Number(e.target.value));
  open(0);
}
