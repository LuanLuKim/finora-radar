(function (Finora) {
'use strict';

const { getCase, ownsCase, reportState, shopCases, state } = Finora.state.store;
const { approvalRole, caseApprovers, caseControls, flowBlock } = Finora.components.caseControls;
const { $, btn, canHover, head, ic, iconBox, pill, stagePill } = Finora.components.ui;
const { evidenceNames, filters, people, types } = Finora.config;
const { caseAmount, money } = Finora.lib.format;
const { priority } = Finora.data.demo;
const { flows } = Finora.data.fixtures;

/* ===== Màn Xử lý: hai cột. Trái = vấn đề theo nhóm. Phải = cách xử lý và người duyệt của vấn đề hoặc nhóm đang rê tới. ===== */
const groupDefs = {
  partner: { cluster: true, title: 'Đối tác chưa trả đủ tiền', icon: 'wallet', tone: 'warn', plan: 'Soạn hồ sơ tra soát gửi từng đối tác. Finora đề xuất, bạn duyệt, rồi người phụ trách gửi đi.' },
  refund: { cluster: true, title: 'Tiền cần hoàn cho khách', icon: 'refund', tone: 'danger', plan: 'Lập hồ sơ hoàn tiền kèm rà soát sổ. Đây là tiền của khách nên làm trước các khoản khác.' },
  books: { cluster: true, title: 'Lệch sổ kế toán', icon: 'book', tone: 'neutral', plan: 'Tiền không thiếu. Lệch nằm ở sổ, nên cần kế toán rà soát ghi nhận và hai người duyệt độc lập.' },
  other: { cluster: true, title: 'Khoản cần đối chiếu', icon: 'search', tone: 'neutral', plan: 'Đối chiếu với chứng từ rồi mới chọn cách xử lý.' },
  follow: { cluster: false, title: 'Đang theo dõi', icon: 'clock', tone: 'info', plan: 'Chưa cần làm gì. Finora kiểm lại khi đến hạn hoặc khi có chứng từ kết quả.' },
};
const groupOrder = ['partner', 'refund', 'books', 'other', 'follow'];
const followStages = ['watch', 'handed', 'monitoring', 'resolved'];
const isUnresolved = c => c.evidence === 'none' || ['needs', 'unresolved'].includes(c.stage);
const groupOf = c => followStages.includes(c.stage) ? 'follow' : ({ short: 'partner', refund: 'refund', books: 'books' })[c.type] || 'other';
const groupCases = key => shopCases().filter(c => groupOf(c) === key);
const sumAmount = list => list.reduce((total, c) => total + (c.amount || 0), 0);
const focusKey = () => state.focus ? `${state.focus.kind}:${state.focus.id}` : '';
const focusClass = key => focusKey() === key ? ' is-focus' : '';
const phaseOf = c => ({ detected: 0, needs: 0, unresolved: 0, proposed: 1, rejected: 1, reopened: 1, awaiting: 1, approved: 2, handed: 2, monitoring: 3, resolved: 4 })[c.stage];
const phaseNames = ['Xác minh', 'Duyệt', 'Bàn giao', 'Kiểm chứng'];
const waitingForMe = c => c.stage === 'awaiting' && approvalRole(c) === state.role && !c.actors.includes(state.role);

const rvSub = c => c.orders ? `${c.party} · ${c.orders.length ? `${c.orders.length} đơn bị ảnh hưởng` : 'Chưa gắn với đơn nào'}` : `${c.party} · ${c.id}`;
const rvStage = c => isUnresolved(c) ? pill('Cần xác minh', 'warn') : c.stage === 'proposed' ? '' : stagePill(c);
function rvRow(c) {
  const key = `case:${c.id}`;
  return `<button type="button" class="rv-row${focusClass(key)}" data-focus="${key}" aria-pressed="${focusKey() === key}">${iconBox(c.icon, types[c.type][1])}<span class="rv-row-copy"><strong>${c.title}</strong><small>${rvSub(c)}</small></span>${rvStage(c)}${c.amount === null ? '' : `<span class="row-amount num">${caseAmount(c)}</span>`}${ic('chev')}</button>`;
}

function clusterRow(key, members) {
  const def = groupDefs[key], total = sumAmount(members), gKey = `group:${key}`;
  const waiting = members.some(waitingForMe);
  return `<button type="button" class="rv-row${focusClass(gKey)}" data-focus="${gKey}" aria-pressed="${focusKey() === gKey}">${iconBox(def.icon, def.tone)}<span class="rv-row-copy"><strong>${def.title}</strong><small>${members.length} đơn cùng vấn đề, xử lý chung</small></span>${waiting ? pill('Chờ bạn duyệt', 'warn') : ''}${total ? `<span class="row-amount num">${money(total)}</span>` : ''}${ic('chev')}</button>`;
}

function groupsHtml() {
  const query = state.query.trim().toLocaleLowerCase('vi');
  const visible = shopCases().filter(c => filters[state.filter][1].includes(c.stage) && `${c.title} ${c.id} ${c.party}`.toLocaleLowerCase('vi').includes(query));
  // Từ hai đơn trở lên cùng một vấn đề thì gom thành một dòng, các đơn hiện ở cột phải. Đơn lẻ hiện thẳng như một dòng.
  const rows = [];
  for (const key of groupOrder) {
    const members = visible.filter(c => groupOf(c) === key);
    if (!members.length) continue;
    if (groupDefs[key].cluster && groupCases(key).length >= 2) rows.push(clusterRow(key, members));
    else rows.push(...members.map(rvRow));
  }
  return rows.length ? `<section class="rv-card rv-group">${rows.join('')}</section>` : '<p class="rv-card empty">Không có vấn đề phù hợp với bộ lọc.</p>';
}

function kpiHtml() {
  const all = shopCases();
  const owed = all.filter(c => c.type === 'short' && priority(c) && !isUnresolved(c));
  const awaiting = all.filter(c => c.stage === 'awaiting');
  const mine = awaiting.filter(waitingForMe);
  const follow = all.filter(c => groupOf(c) === 'follow');
  const stuck = all.filter(isUnresolved);
  const tile = (label, value, sub, icon, tone, attrs = '') => `<${attrs ? 'button type="button"' : 'div'} class="rv-card rv-kpi ${tone}" ${attrs}><span class="rv-kpi-top"><small>${label}</small>${iconBox(icon, tone)}</span><strong class="num">${value}</strong><span class="sub">${sub}</span></${attrs ? 'button' : 'div'}>`;
  return tile('Tiền đang thiếu', money(sumAmount(owed)), `${owed.length} khoản đối tác chưa trả`, 'wallet', 'warn')
    + tile('Chờ duyệt', awaiting.length, mine.length ? `${mine.length} đến lượt bạn` : 'Chưa đến lượt bạn', 'shield', 'info')
    + tile('Đang theo dõi', follow.length, follow.length ? `${money(sumAmount(follow))} còn trong hạn` : 'Không có khoản nào', 'clock', 'good')
    + tile('Cần xác minh', stuck.length, stuck.length ? 'Cần bạn bổ sung chứng từ' : 'Mọi khoản đã có căn cứ', 'info', stuck.length ? 'warn' : 'neutral', stuck.length ? `data-focus="case:${stuck[0].id}"` : '');
}

function planBlock(c) {
  const options = c.evidence === 'human' ? ['Yêu cầu đối tác cung cấp chứng từ'] : c.choices || [];
  if (!options.length) return `<section class="rv-sec"><h4>Cách xử lý</h4><p class="rv-note">${c.stage === 'watch' ? 'Chưa cần làm gì. Finora kiểm lại khi đến hạn.' : 'Chưa có phương án cho khoản này.'}</p></section>`;
  const verifying = ['detected', 'needs', 'unresolved'].includes(c.stage);
  if (c.stage === 'proposed') return `<section class="rv-sec"><h4>Chọn cách xử lý · Bản ${c.version}</h4><div class="rv-choices">${options.map((label, i) => `<label class="rv-choice${i === c.draft ? ' on' : ''}"><input type="radio" name="draft-${c.id}" data-draft="${c.id}" value="${i}" ${i === c.draft ? 'checked' : ''}><span>${label}</span></label>`).join('')}</div></section>`;
  if (verifying) return `<section class="rv-sec"><h4>Phương án dự kiến sau khi xác minh</h4><div class="rv-choices">${options.map(label => `<div class="rv-choice static"><span>${label}</span></div>`).join('')}</div></section>`;
  return `<section class="rv-sec"><h4>Phương án đã chọn · Bản ${c.version}</h4><div class="rv-choices"><div class="rv-choice static on"><span>${options[c.draft] || options[0]}</span></div></div></section>`;
}

function caseSide(c) {
  const [typeName, tone] = types[c.type];
  const phase = phaseOf(c);
  const stepper = phase === undefined ? '' : `<ol class="rv-steps" aria-label="Tiến độ xử lý">${phaseNames.map((name, i) => `<li class="${i < phase ? 'done' : i === phase ? 'now' : ''}">${name}</li>`).join('')}</ol>`;
  const approvers = c.approval
    ? `<section class="rv-sec"><h4>Người duyệt</h4>${caseApprovers(c)}${c.stage === 'awaiting' ? `<p class="small muted">Lượt tiếp theo: ${people[approvalRole(c)][0]} · ${people[approvalRole(c)][1]}.</p>` : ''}</section>`
    : '<section class="rv-sec"><h4>Người duyệt</h4><p class="rv-note">Không cần duyệt vì chưa có việc phải làm.</p></section>';
  const affected = !c.orders ? '' : c.orders.length
    ? `<section class="rv-sec"><h4>Đơn bị ảnh hưởng · ${c.orders.length}</h4><ul class="rv-orders">${c.orders.map(([id, title, method, value]) => `<li class="rv-order static">${iconBox('orders', 'neutral')}<span class="rv-row-copy"><strong>${title}</strong><small>${method} · ${id}</small></span><span class="row-amount num">${money(value)}</span></li>`).join('')}</ul></section>`
    : '<section class="rv-sec"><h4>Đơn bị ảnh hưởng</h4><p class="callout">Chưa gắn với đơn nào, nên chưa có đơn để xử lý. Cần xác minh khoản này thuộc đơn nào trước.</p></section>';
  const gap = isUnresolved(c) ? `<p class="callout rv-need"><b>Cần:</b> ${c.need || 'thêm chứng từ hoặc xác nhận của bạn'}</p>` : '';
  const stuck = flows[c.id] ? `<details class="rv-sec rv-trail"><summary>Đơn đang kẹt ở đâu</summary>${flowBlock(c)}</details>` : '';
  return `<div class="rv-side-body"><header class="rv-side-head">${iconBox(c.icon, tone)}<div><h2>${c.title}</h2><small>${c.party} · ${c.id}</small></div><button type="button" class="text-btn" data-action="focus-clear">Tổng quan</button></header>
    <div class="rv-amount ${tone}"><span>${typeName}</span><strong class="num">${caseAmount(c)}</strong></div>
    <div class="rv-meta">${rvStage(c)}${pill(...evidenceNames[c.evidence])}</div>
    <p class="rv-text">${c.description}</p>${gap}${affected}${stepper}${planBlock(c)}${approvers}${stuck}</div>
    <footer class="rv-side-foot">${caseControls(c)}</footer>`;
}

function groupSide(key) {
  const def = groupDefs[key];
  if (!def) return idleSide();
  const members = groupCases(key);
  const total = sumAmount(members);
  const submittable = members.filter(c => c.stage === 'proposed');
  const approvable = members.filter(waitingForMe);
  const bulk = (submittable.length ? btn(`Gửi ${submittable.length} phương án đi duyệt`, `group-submit:${key}`, 'shield', 'primary') : '') + (approvable.length ? btn(`Duyệt ${approvable.length} phương án`, `group-approve:${key}`, 'check', 'primary') : '');
  return `<div class="rv-side-body"><header class="rv-side-head">${iconBox(def.icon, def.tone)}<div><h2>${def.title}</h2><small>${members.length} vấn đề${total ? ` · ${money(total)}` : ''}</small></div><button type="button" class="text-btn" data-action="focus-clear">Tổng quan</button></header>
    <section class="rv-sec"><h4>Cách xử lý chung</h4><p class="rv-text">${def.plan}</p></section>
    <section class="rv-sec"><h4>Đơn trong cụm · ${members.length}</h4><div class="rv-orderlist">${members.map(c => `<button type="button" class="rv-order" data-action="case:${c.id}">${iconBox(c.icon, types[c.type][1])}<span class="rv-row-copy"><strong>${c.title}</strong><small>${c.party} · ${c.id}</small></span>${rvStage(c)}<span class="row-amount num">${caseAmount(c)}</span></button>`).join('')}</div></section>
    <section class="rv-sec"><h4>Tình trạng</h4>${[['Chưa gửi duyệt', members.filter(c => ['proposed', 'rejected', 'reopened'].includes(c.stage)).length], ['Chờ duyệt', members.filter(c => c.stage === 'awaiting').length], ['Cần xác minh', members.filter(c => ['detected', 'needs', 'unresolved'].includes(c.stage)).length], ['Đã bàn giao, đang theo dõi', members.filter(c => ['handed', 'monitoring'].includes(c.stage)).length]].filter(([, n]) => n).map(([label, n]) => `<div class="metric-line"><span>${label}</span><span class="count">${n}</span></div>`).join('') || '<p class="rv-note">Chưa có việc nào đang chạy.</p>'}</section></div>
    <footer class="rv-side-foot">${bulk || '<p class="rv-note">Chưa có phương án nào để gửi hoặc duyệt cùng lúc. Chọn từng vấn đề để xem việc cần làm.</p>'}</footer>`;
}

function idleSide() {
  const all = shopCases();
  const mine = all.filter(waitingForMe);
  const lines = [['Cần xác minh', all.filter(c => isUnresolved(c) || ['detected', 'needs', 'unresolved'].includes(c.stage)).length], ['Chưa gửi duyệt', all.filter(c => ['proposed', 'rejected', 'reopened'].includes(c.stage)).length], ['Đã gửi, chờ duyệt', all.filter(c => c.stage === 'awaiting').length], ['Đã bàn giao, đang theo dõi', all.filter(c => ['handed', 'monitoring'].includes(c.stage)).length]];
  return `<div class="rv-side-body"><div class="rv-idle">${iconBox('spark', 'info')}<h2>Cách xử lý đề xuất</h2><p>Chọn một vấn đề hoặc một nhóm để xem Finora đề xuất xử lý thế nào và ai cần duyệt.</p></div>
    <section class="rv-sec"><h4>Đến lượt ${people[state.role][0]} duyệt</h4>${mine.length ? mine.map(c => `<button type="button" class="rv-mini" data-focus="case:${c.id}"><span><strong>${c.title}</strong><small>${c.party} · ${c.id}</small></span><span class="rv-mini-meta"><b class="num">${caseAmount(c)}</b></span></button>`).join('') : '<p class="rv-note">Chưa có phương án nào chờ bạn duyệt.</p>'}</section>
    <section class="rv-sec"><h4>Tiến độ các vấn đề</h4>${lines.map(([label, n]) => `<div class="metric-line"><span>${label}</span><span class="count">${n}</span></div>`).join('')}</section></div>
    <footer class="rv-side-foot"><p class="rv-note">Finora chỉ đề xuất. Bạn duyệt trước khi thực hiện. Việc gửi hồ sơ và thu tiền diễn ra ngoài Finora.</p></footer>`;
}

function sideHtml() {
  const f = state.focus;
  if (f?.kind === 'case' && ownsCase(f.id)) return caseSide(getCase(f.id));
  if (f?.kind === 'group') return groupSide(f.id);
  return idleSide();
}

function recovery() {
  const items = shopCases();
  const options = Object.entries(filters).map(([id, [label, includes]]) => `<button class="rv-opt" type="button" role="menuitemradio" aria-checked="${id === state.filter}" data-action="filter:${id}"><span>${label}</span><span class="rv-opt-n num">${items.filter(c => includes.includes(c.stage)).length}</span></button>`).join('');
  return head('Xử lý chênh lệch', 'Chọn một vấn đề để xem cách xử lý và người duyệt.', btn('Nhật ký xử lý', 'panel:audit', 'audit')) + `<div class="rv">
    <div class="rv-kpis">${kpiHtml()}</div>
    <div class="rv-layout">
      <div class="rv-main">
        <div class="rv-toolbar"><label class="rv-search">${ic('search')}<input type="search" id="case-query" placeholder="Tìm vấn đề hoặc mã đơn" aria-label="Tìm vấn đề hoặc mã đơn"></label>
          <div class="rv-filter"><button type="button" class="rv-filter-btn${state.filter === 'all' ? '' : ' active'}" data-action="filter-menu" aria-haspopup="menu" aria-expanded="false" aria-label="Lọc theo trạng thái: ${filters[state.filter][0]}">${ic('sliders')}<b>${filters[state.filter][0]}</b>${ic('down')}</button><div class="rv-menu" role="menu" aria-label="Lọc theo trạng thái">${options}</div></div></div>
        <div class="rv-groups" id="rv-groups">${groupsHtml()}</div>
      </div>
      <aside class="card rv-card rv-side" id="rv-side" aria-label="Cách xử lý đề xuất" aria-live="polite">${sideHtml()}</aside>
    </div></div>`;
}



/* Màn Xử lý: rê chuột (hoặc focus, hoặc bấm) vào vấn đề / nhóm thì cột phải đổi theo. Rời chuột không đổi lại, để bấm được nút duyệt. */
function setFocus(kind, id) {
  state.focus = kind ? { kind, id } : null;
  reportState('recovery-focus');
  const side = $('#rv-side');
  if (!side) return;
  side.innerHTML = sideHtml();
  const key = focusKey();
  for (const el of document.querySelectorAll('.rv-main [data-focus]')) {
    const on = el.dataset.focus === key;
    el.classList.toggle('is-focus', on);
    el.setAttribute('aria-pressed', String(on));
  }
}
const focusFrom = el => {
  const [kind, id] = el.dataset.focus.split(':');
  if (focusKey() !== el.dataset.focus) setFocus(kind, id);
};
let focusTimer;
function bindRecoveryFocus() {
  document.addEventListener('pointerover', event => {
    const el = canHover.matches && event.target.closest?.('.rv-main [data-focus]');
    if (!el) return;
    clearTimeout(focusTimer);
    focusTimer = setTimeout(() => focusFrom(el), 90);
  });
  document.addEventListener('pointerout', event => { if (event.target.closest?.('.rv-main [data-focus]')) clearTimeout(focusTimer); });
  document.addEventListener('focusin', event => { const el = event.target.closest?.('.rv-main [data-focus]'); if (el) focusFrom(el); });
  document.addEventListener('click', event => {
    const el = event.target.closest?.('[data-focus]');
    if (!el) return;
    focusFrom(el);
    if (!matchMedia('(min-width: 1101px)').matches) $('#rv-side')?.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth', block: 'start' });
  });
}

Finora.views.recovery = { groupCases, waitingForMe, groupsHtml, recovery, setFocus, bindRecoveryFocus };
})(window.Finora);
