(function (Finora) {
'use strict';

const { stages, types } = Finora.config;
const { caseAmount, esc } = Finora.lib.format;

const $ = (selector, root = document) => root.querySelector(selector);
const paths = {
  help: '<path d="M8.4 8.8a3.7 3.7 0 1 1 5.5 3.1q-2 1.1-2 3.2"/><circle cx="11.9" cy="19" r=".6" fill="currentColor"/>',
  fullscreen: '<path d="M8 4H5a1 1 0 0 0-1 1v3m12-4h3a1 1 0 0 1 1 1v3M4 16v3a1 1 0 0 0 1 1h3m8 0h3a1 1 0 0 0 1-1v-3"/>',
  shrink: '<path d="M4 8h4V4m8 0v4h4M8 20v-4H4m16 0h-4v4"/>',
  settings: '<path d="M10 3h4l.7 2.1 1.8 1 2.2-.4 2 3.5-1.5 1.7v2.2l1.5 1.7-2 3.5-2.2-.4-1.8 1-.7 2.1h-4l-.7-2.1-1.8-1-2.2.4-2-3.5 1.5-1.7v-2.2L3.3 9.2l2-3.5 2.2.4 1.8-1z"/><circle cx="12" cy="12" r="3"/>',
  shop: '<path d="M4 11v9h16v-9M3 9l2-5h14l2 5M3 9a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0M9 20v-5h6v5"/>',
  inbox: '<path d="M5 4h14l3 10v5a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1v-5L5 4Zm-3 10h6l1.5 2h5l1.5-2h6"/>',
  channels: '<path d="M4 20v-8m6 8V4m6 16V8m5 12H2"/>',
  overview: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  recovery: '<path d="M9 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-3"/><rect x="9" y="3" width="6" height="5" rx="1"/><path d="m8 14 2.5 2.5L16 11"/>',
  prevention: '<path d="M3 18 9 12l4 4 7-9M15 7h5v5"/>',
  data: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 4 16 4 16 0V5M4 12c0 4 16 4 16 0"/>',
  audit: '<path d="M4 12a8 8 0 1 1 2.2 5.5M4 12V7m0 5h5m3-4v5l3 2"/>',
  chev: '<path d="m9 6 6 6-6 6"/>', down: '<path d="m6 9 6 6 6-6"/>',
  bank: '<path d="m3 9 9-5 9 5v2H3zm2 10h14M7 11v6m5-6v6m5-6v6M3 21h18"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  warning: '<path d="m10.3 4.5-7.8 14A1.7 1.7 0 0 0 4 21h16a1.7 1.7 0 0 0 1.5-2.5l-7.8-14a2 2 0 0 0-3.4 0ZM12 10v4m0 3h.01"/>',
  refund: '<path d="M9 9H4V4m0 5a8 8 0 1 1 .8 8m6-4h6m-3-3v6"/>',
  spark: '<path d="M12 3 14 9l6 3-6 2-2 7-3-7-6-2 6-3zM20 2v4m-2-2h4"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18"/>',
  truck: '<path d="M2 5h13v12H2zM15 10h4l3 4v3h-7M7 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4Zm11 0a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z"/>',
  wallet: '<path d="M19 8V6a2 2 0 0 0-2-2H6a3 3 0 0 0 0 6h13m-16-3v11a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-8h-5a3 3 0 0 0 0 6h5m-5-3h.01"/>',
  card: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18m-14 5h4"/>',
  book: '<path d="M6 3h13v18H6a3 3 0 0 1-3-3V6a3 3 0 0 1 3-3Zm-3 15a3 3 0 0 1 3-3h13M8 7h7m-7 4h6"/>',
  arrow: '<path d="M4 12h15m-6-6 6 6-6 6"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  sliders: '<path d="M4 7h9M19 7h1M4 17h1M11 17h9"/><circle cx="16" cy="7" r="2.4"/><circle cx="8" cy="17" r="2.4"/>',
  search: '<circle cx="10.5" cy="10.5" r="6"/><path d="m15 15 5 5"/>',
  shield: '<path d="m12 3 8 3v6c0 5-4 8-8 10-4-2-8-5-8-10V6zm-4 9 3 3 5-6"/>',
  orders: '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2zm3 5h6m-6 4h6"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  reset: '<path d="M5 9a8 8 0 1 1 1 9M5 4v5h5"/>',
  person: '<circle cx="12" cy="7" r="3"/><path d="M5 20a7 7 0 0 1 14 0"/>',
};
const ic = name => `<svg class="i" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name]}</svg>`;

const pill = (label, tone = 'neutral') => `<span class="pill ${tone}">${label}</span>`;
const iconBox = (name, tone) => `<span class="tone-icon ${tone}">${ic(name)}</span>`;
const btn = (label, action, icon = '', variant = '', attrs = '') => `<button type="button" class="btn ${variant}" data-action="${action}" ${attrs}>${icon ? ic(icon) : ''}${label}</button>`;
const linkBtn = (label, action) => `<button type="button" class="text-btn" data-action="${action}">${label}${ic('arrow')}</button>`;

const stagePill = c => pill(...stages[c.stage]);

let toastTimer;
function toast(message) {
  const el = $('#toast');
  el.textContent = message;
  el.classList.add('on');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('on'), 2800);
}

function head(title, description, actions = '') {
  return `<div class="page-head"><div><h1>${title}</h1><p>${description}</p></div>${actions ? `<div class="head-tools">${actions}</div>` : ''}</div>`;
}

function compactCase(c, badge = false) {
  const [, tone] = types[c.type];
  return `<button class="row" type="button" data-action="case:${esc(c.id)}">${iconBox(c.icon, tone)}<span class="row-copy"><strong>${esc(c.title)}</strong><small>${esc(c.party)} · ${esc(c.id)}</small></span><span class="row-meta"><span class="row-amount num">${caseAmount(c)}</span>${badge ? stagePill(c) : ''}</span>${ic('chev')}</button>`;
}

const canHover = window.matchMedia('(hover: hover) and (min-width: 900px)');

Finora.components.ui = { $, ic, pill, iconBox, btn, linkBtn, stagePill, toast, head, compactCase, canHover };
})(window.Finora);
