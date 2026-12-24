(function (Finora) {
'use strict';

const { belongsToDemoMerchant, demoCase, demoCases, demoMerchant, priority } = Finora.data.demo;
const { people } = Finora.config;
const { stamp } = Finora.lib.format;

const readStore = () => {
  try { return JSON.parse(localStorage.getItem('finora-desktop-preview-v1')) || {}; }
  catch { return {}; }
};
const saved = readStore();
const requestedStore = new URLSearchParams(location.search).get('shop');
// Backend gửi dữ liệu của một cửa hàng; ?shop= ngoài tài khoản đã được boot.js đổi sang cửa hàng đầu.
const loaded = Object.keys(Finora.data.fixtures.stores);
const state = {
  paymentStatus: 'transit',
  store: loaded.includes(requestedStore) ? requestedStore : loaded[0], profileStore: null, role: Finora.identity.roleKey, view: 'overview', filter: 'all', query: '',
  cases: saved.cases || {}, goals: saved.goals || {}, consent: saved.consent || {}, audit: saved.audit || [],
  focus: null, dialog: null, scenario: { goal: 'fees', share: 20, from: 0, target: null }, progress: null, degraded: false,
};
const shop = () => demoMerchant(state.store);
const getCase = id => demoCase(id, state.cases);
const shopCases = () => demoCases(state.store, state.cases);
const ownsCase = id => belongsToDemoMerchant(state.store, id);

const storeName = () => `${shop().name} · ${state.store}`;

const countPriority = () => shopCases().filter(priority).length;

const save = () => {
  reportState('save');
  try { localStorage.setItem('finora-desktop-preview-v1', JSON.stringify({ cases: state.cases, goals: state.goals, consent: state.consent, audit: state.audit })); }
  catch { /* The prototype also works with in-memory state. */ }
};

function log(message, reference = '', actor = people[state.role][0]) {
  state.audit.unshift({ message, reference, actor, at: stamp(new Date()), shop: state.store });
  save();
}

function commitCase(id, changes, message, actor) {
  state.cases[id] = { ...state.cases[id], ...changes };
  log(message, id, actor);
}

function reportState(reason) {
  if (!Finora.debug.enabled) return;
  Finora.debug.log('state', reason, {
    view: state.view, merchant: state.store, role: state.role, filter: state.filter,
    paymentStatus: state.paymentStatus, panel: state.dialog?.type,
    focus: state.focus?.kind, queryLength: state.query.length,
    progress: state.progress, scenario: { ...state.scenario },
  });
}

Finora.state.store = { state, shop, getCase, shopCases, ownsCase, storeName, countPriority, save, log, commitCase, reportState };
})(window.Finora);
