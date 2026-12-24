(function (Finora) {
'use strict';

const { $ } = Finora.components.ui;
const { reportState, state } = Finora.state.store;
const { initPrevention } = Finora.views.prevention;
const { renderChrome } = Finora.components.chrome;
const { closePanel } = Finora.components.drawer;

function render() {
  const content = $('#content');
  try {
    content.innerHTML = `<div class="page">${views[state.view]()}</div>`;
    if (state.view === 'overview') Finora.views.overview.mount(content.querySelector('.bento'));
    if (state.view === 'workspace') Finora.views.accountant.mount(content.querySelector('[data-accountant]'));
    if (state.view === 'policy-sources') Finora.views.mountPolicySources(content.querySelector('[data-policy-library]'), {
      mid: state.store, shop: Finora.state.store.shop().name,
    });
    if (['followup', 'improvements'].includes(state.view)) Finora.views[state.view].mount(content.querySelector('.page'));
    if (state.view === 'assurance') Finora.views.assurance.mount(content.querySelector('[data-assurance]'));
    if (state.view === 'prevention') initPrevention();
    if (state.view === 'profile') Finora.views.profile.initProfile();
    const search = $('#case-query');
    if (search) search.value = state.query;
  } catch (error) {
    Finora.debug.error('render', state.view, error);
    content.innerHTML = '<div class="page"><section class="card panel-pad" role="alert"><h2>Không thể hiển thị màn hình này</h2><p class="muted">Hãy thử chuyển sang mục khác hoặc tải lại trang.</p></section></div>';
  }
  renderChrome();
  reportState('render');
}

function setView(view) {
  if (!Finora.config.extendedTools && ['recovery','prevention'].includes(view)) view = 'workspace';
  if (!Object.hasOwn(views, view)) return;
  closePanel();
  Finora.debug.log('route', 'navigate', view);
  if (location.hash !== `#${view}`) {
    location.hash = view;
    return;
  }
  const changed = $('#nav').dataset.route !== view;
  if (view !== 'workspace' && new URLSearchParams(location.search).has('case')) {
    const url = new URL(location.href);
    url.searchParams.delete('case');
    history.replaceState(history.state, '', url);
  }
  state.view = view;
  render();
  if (changed) $('.page')?.classList.add('route-enter');
  window.scrollTo(0, 0);
  $('#content').focus({ preventScroll: true });
}


function route(event) {
  const view = location.hash.slice(1);
  if (Finora.config.isOwnerRoute(location.hash)) return location.reload();
  Finora.debug.log('route', view);
  if (view === 'content') return;
  // A history entry with both query and hash changes can emit popstate alone.
  // If both events arrive, mount the asynchronous view only once.
  if (event?.type === 'hashchange' && state.view === view && $('#nav').dataset.route === view) return;
  setView(Object.hasOwn(views, view) ? view : 'overview');
}

const views = {
  'policy-sources': () => '<div data-policy-library></div>',
  workspace: () => '<div data-accountant></div>',
  followup: () => Finora.views.followup.render(),
  improvements: () => Finora.views.improvements.render(),
  overview: () => Finora.views.overview.overview(),
  recovery: () => Finora.views.recovery.recovery(),
  prevention: () => Finora.views.prevention.prevention(),
  profile: () => Finora.views.profile.profile(),
  ...(Finora.config.radar && { assurance: () => Finora.views.assurance.render() }),
};

Finora.state.router = { render, setView, route };
})(window.Finora);
