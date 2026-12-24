(function (Finora) {
'use strict';

const { commitCase, getCase, log, ownsCase, reportState, save, shop, state } = Finora.state.store;
const { render, setView } = Finora.state.router;
const { $, toast } = Finora.components.ui;
const { approvalRole } = Finora.components.caseControls;
const { paymentCopy, paymentStatus } = Finora.views.overview;
const { beginRun, closePanel, loadOrders, openPanel } = Finora.components.drawer;
const { filters } = Finora.config;
const { editContact, saveContact, selectStore } = Finora.views.profile;
const { renderChrome } = Finora.components.chrome;
const { chat, paintSim, renderLog, say } = Finora.components.scenarioChat;
const { eligibleExample, goalNames, scenarioResult } = Finora.state.scenario;
const { groupCases, groupsHtml, setFocus, waitingForMe } = Finora.views.recovery;

function updateCase(id, changes, message, actor) {
  commitCase(id, changes, message, actor);
  render();
  toast(message);
}

const caseTransitions = {
  verify(c) {
    if (!['detected', 'unresolved'].includes(c.stage)) return;
    if (c.evidence === 'record') updateCase(c.id, { stage: 'proposed' }, 'Đối chiếu chứng từ và chuẩn bị phương án', 'Finora');
    else updateCase(c.id, { stage: 'needs' }, 'Đặt câu hỏi xác minh cho chủ cửa hàng', 'Finora');
  },
  record(c) {
    if (!['needs', 'unresolved'].includes(c.stage)) return;
    const trail = [['Demo', 'Nạp chứng từ bổ sung', 'Xác nhận thông tin trên bảng kê mô phỏng', 'orders']];
    updateCase(c.id, { stage: 'proposed', evidence: 'record', trail }, 'Bổ sung và đối chiếu chứng từ demo');
  },
  attest(c) {
    if (c.stage === 'needs') updateCase(c.id, { stage: 'proposed', evidence: 'human', draft: 0 }, 'Ghi nhận xác nhận của chủ cửa hàng');
  },
  unknown(c) {
    if (c.stage === 'needs') updateCase(c.id, { stage: 'unresolved' }, 'Giữ trạng thái chưa xác định');
  },
  redraft(c) {
    if (['rejected', 'reopened'].includes(c.stage)) updateCase(c.id, { stage: 'proposed', actors: [], version: c.version + 1 }, `Tạo phương án bản ${c.version + 1}`);
  },
  submit(c) {
    if (c.stage === 'proposed') updateCase(c.id, { stage: 'awaiting', actors: [] }, `Gửi phương án bản ${c.version} đi duyệt`);
  },
  approve(c) {
    if (c.stage !== 'awaiting' || approvalRole(c) !== state.role || c.actors.includes(state.role)) return;
    const actors = [...c.actors, state.role];
    const stage = actors.length === c.approval ? 'approved' : 'awaiting';
    updateCase(c.id, { stage, actors }, `Đã duyệt phương án bản ${c.version} (${actors.length}/${c.approval})`);
  },
  reject(c) {
    if (c.stage === 'awaiting' && approvalRole(c) === state.role) updateCase(c.id, { stage: 'rejected', actors: [] }, `Yêu cầu chỉnh sửa phương án bản ${c.version}`);
  },
  handoff(c) {
    if (c.stage === 'approved' && state.role === 'owner') updateCase(c.id, { stage: 'handed' }, 'Bàn giao hồ sơ demo cho người phụ trách');
  },
  monitor(c) {
    if (c.stage === 'handed') updateCase(c.id, { stage: 'monitoring' }, 'Ghi nhận đã xử lý bên ngoài trong tình huống demo');
  },
  outcome(c) {
    if (c.stage === 'monitoring') updateCase(c.id, { stage: 'resolved' }, 'Đối chiếu chứng từ kết quả demo', 'Finora');
  },
  reopen(c) {
    if (c.stage === 'monitoring') updateCase(c.id, { stage: 'reopened' }, 'Mở lại ca vì chứng từ kết quả chưa khớp', 'Finora');
  },
};


let orderSearchTimer = 0;

const actions = {
  'import-sources'() { if (!Finora.config.extendedTools) return; closePanel(); Finora.views.sourceImport.open(); },
  'payment-status'(status) {
    if (!['transit', 'short'].includes(status) || state.paymentStatus === status) return;
    state.paymentStatus = status;
    for (const tab of document.querySelectorAll('.payment-tab')) tab.setAttribute('aria-pressed', String(tab.classList.contains(status)));
    $('#payment-status').innerHTML = paymentStatus(shop());
    $('#payment-sub').textContent = paymentCopy[status];
  },
  'work-filter'(id) { Finora.views.accountant.selectFilter(id); setView('workspace'); },
  'work-alerts'() { Finora.views.accountant.selectAlerts(); setView('workspace'); },
  'reload-overview'() { location.reload(); },
  go: setView,
  close: closePanel,
  panel(type) { type === 'run' ? beginRun() : openPanel(type); },
  'profile-store': selectStore,
  'contact-edit'() { editContact(true); },
  'contact-cancel'() { editContact(false); },
  'orders-page'(page) { loadOrders({ page: Number(page) }); },
  'order-info'(id) { openPanel('order-info', id); },
  'orders-filter'(key) { openPanel('orders', key); },
  degraded() { beginRun(true); },
  case(id) {
    if (state.role !== 'owner' || state.view === 'workspace') { Finora.views.accountant.selectCase(id); closePanel(); setView('workspace'); return; }
    if (!ownsCase(id)) return;
    state.focus = { kind: 'case', id };
    if (state.view === 'recovery') { closePanel(); render(); } else setView('recovery');
  },
  metric(id) { openPanel('metric', id); },
  channel(index) { if (shop().channels[index]) openPanel('channel', index); },
  filter(id) {
    if (!filters[id]) return;
    state.filter = id;
    render();
    $('.rv-filter-btn')?.focus();
  },
  say(index) { if (chat.sugg[index]) say(chat.sugg[index]); },
  'chat-undo'(index) {
    const m = chat.log[index];
    if (!m?.undo || m.undone) return;
    state.scenario = { ...m.undo };
    m.undone = true;
    chat.log.push({ role: 'ai', html: `Đã quay về kịch bản trước: chuyển <b>${state.scenario.share}%</b>, ${goalNames[state.scenario.goal].toLowerCase()}.` });
    paintSim();
    renderLog();
  },
  'save-plan'() {
    if (!state.scenario.share) {
      toast('Chọn tỷ trọng lớn hơn 0% để lưu kế hoạch chuyển kênh.');
      return;
    }
    const { saving, currentFee } = scenarioResult();
    state.goals[state.store] = { ...state.scenario, saving, baselineFee: currentFee, status: 'saved' };
    log('Lưu kế hoạch cải tiến vận hành minh họa');
    chat.log.push({ role: 'ai', html: `Đã lưu kế hoạch: chuyển <b>${state.scenario.share}%</b>, ${goalNames[state.scenario.goal].toLowerCase()}. Đây là bản mô phỏng. Việc đổi kênh thu tiền bạn làm ngoài Finora.` });
    render();
    $('[data-action="save-plan"]').focus();
    toast('Đã lưu kế hoạch và các giả định mô phỏng.');
  },
  'start-tracking'() {
    state.goals[state.store].status = 'tracking';
    log('Bắt đầu theo dõi sau triển khai demo');
    render();
    openPanel('plan');
  },
  'evaluate-plan'() {
    const plan = state.goals[state.store];
    if (plan?.status !== 'tracking' || !eligibleExample(plan)) return;
    plan.status = 'evaluated';
    log('Đối chiếu ảnh kết quả sau triển khai demo', '', 'Finora');
    render();
    openPanel('plan');
  },
  'focus-clear'() { setFocus(null); },
  'filter-menu'() {
    const box = $('.rv-filter');
    const open = !box.classList.contains('open');
    box.classList.toggle('open', open);
    $('.rv-filter-btn', box).setAttribute('aria-expanded', String(open));
  },
  'group-submit'(key) {
    const list = groupCases(key).filter(c => c.stage === 'proposed');
    for (const c of list) commitCase(c.id, { stage: 'awaiting', actors: [] }, `Gửi phương án bản ${c.version} đi duyệt`);
    render();
    toast(`Đã gửi ${list.length} phương án đi duyệt.`);
  },
  'group-approve'(key) {
    const list = groupCases(key).filter(waitingForMe);
    for (const c of list) {
      const actors = [...c.actors, state.role];
      commitCase(c.id, { stage: actors.length === c.approval ? 'approved' : 'awaiting', actors }, `Đã duyệt phương án bản ${c.version} (${actors.length}/${c.approval})`);
    }
    render();
    toast(`Đã duyệt ${list.length} phương án.`);
  },
  'toggle-consent'() {
    state.consent[state.store] = !state.consent[state.store];
    log(state.consent[state.store] ? 'Ghi nhận đồng ý theo mục đích (demo)' : 'Thu hồi đồng ý theo mục đích (demo)');
    openPanel('consent');
  },
};


function bindActions() {
  document.addEventListener('click', event => {
    const control = event.target.closest('[data-action]');
    if (!control) return;
    if (control instanceof HTMLAnchorElement) event.preventDefault();
    const [action, key] = control.dataset.action.split(':');
    if (Object.hasOwn(actions, action)) {
      actions[action](key);
      reportState(action);
    }
    else if (Object.hasOwn(caseTransitions, action) && ownsCase(key)) caseTransitions[action](getCase(key));
  });

  document.addEventListener('input', event => {
    if (event.target.id === 'case-query') {
      state.query = event.target.value;
      $('#rv-groups').innerHTML = groupsHtml();
      reportState('search');
    }
    if (event.target.id === 'order-query') {
      clearTimeout(orderSearchTimer);
      const q = event.target.value;
      orderSearchTimer = setTimeout(() => loadOrders({ q, page: 1 }), 200);
    }
  });

  document.addEventListener('submit', event => {
    if (event.target.id === 'contact-form') {
      event.preventDefault();
      saveContact(event.target);
      return;
    }
    if (event.target.id !== 'chat-form') return;
    event.preventDefault();
    const input = $('#chat-input');
    const value = input.value;
    input.value = '';
    say(value);
  });

  document.addEventListener('change', event => {
    if (event.target.id === 'order-state') return loadOrders({ state: event.target.value, page: 1 });
    const radio = event.target.dataset?.draft;
    if (radio) {
      const c = getCase(radio);
      if (c.shop !== state.store || c.stage !== 'proposed') return;
      state.cases[radio] = { ...state.cases[radio], draft: Number(event.target.value) };
      save();
      for (const label of event.target.closest('.rv-choices').children) label.classList.toggle('on', label.contains(event.target));
      return;
    }
    if (event.target.id !== 'draft-choice') return;
    const id = event.target.dataset.case;
    const c = getCase(id);
    if (c.shop !== state.store || c.stage !== 'proposed') return;
    state.cases[id] = { ...state.cases[id], draft: Number(event.target.value) };
    save();
  });

}

Finora.events = { bindActions };
})(window.Finora);
