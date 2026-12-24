(function (Finora) {
'use strict';

// Lấy dữ liệu cửa hàng từ backend rồi mới nạp các module giao diện theo đúng thứ tự phụ thuộc.
// Các module đọc window.FINORA_DATA ngay khi nạp, nên dữ liệu phải có trước.
const common = ['components/store-picker', 'components/chrome', 'components/store-memory'];
const modules = [
  'data/demo-fixtures', 'data/demo-selectors', 'data/generated',
  'state/store', 'state/scenario',
  ...common, 'components/cash-flow', 'components/case-controls',
  'components/scenario-charts', 'components/scenario-chat',
  'views/overview', 'views/recovery', 'views/prevention', 'views/profile',
  'views/order-status', 'views/source-import', 'components/drawer', 'components/overlays',
  'views/receipts', 'views/dossier-export', 'views/accountant-proposal', 'views/accountant-case', 'views/book-adjustment', 'views/accountant',
  'views/daily-work', 'views/followup', 'views/improvements',
  ...(Finora.config.radar ? ['views/complaints', 'views/assurance'] : []),
  'state/router', 'core/events', 'main',
];

function loadScript(name) {
  return new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = `js/${name}.js`;
    // Download together, execute classic scripts in insertion order.
    script.async = false;
    script.onload = resolve;
    script.onerror = () => reject(new Error(`Không nạp được js/${name}.js`));
    document.head.append(script);
  });
}

function showError(error) {
  const content = document.getElementById('content');
  content.innerHTML = `<section class="card panel-pad" role="alert"><h2>Không tải được dữ liệu</h2><p class="result-text">${String(error.message).replace(/[<>&]/g, '')}</p><p class="callout">Kiểm tra backend và database đang chạy: <code>python -B scripts/run_services.py</code>, rồi tải lại trang.</p></section>`;
}

function normalizeRoute() {
  const hash = Finora.config.canonicalHash(location.hash);
  if (hash !== location.hash) history.replaceState(history.state, '', hash);
}

async function boot() {
  if (await Finora.session.start() === false) return;
  normalizeRoute();
  window.addEventListener('hashchange', normalizeRoute);
  // Vai quyết định giao diện: chủ chỉ thấy màn chủ, kế toán chỉ thấy không gian kế toán.
  const ownerRoute = Finora.config.isOwnerRoute(location.hash);
  const owner = Finora.identity.roleKey === 'owner';
  if (owner) {
    if (!ownerRoute) history.replaceState(null, '', '#owner');
    const [ownerView] = await Promise.all([
      import('./views/owner.js'), ...[...common, 'views/profile'].map(loadScript),
    ]);
    return ownerView.mountOwner();
  }
  if (ownerRoute || !location.hash) history.replaceState(null, '', '#workspace');
  const [{ accounts }, { stores, principal }, { decisionReview }, { mountPolicy }, boards, sources] = await Promise.all([
    Finora.accountantApi.request('/api/session/accounts'), Finora.api.account(), import('./components/decision-review.js'),
    import('./views/policy.js'), import('./components/recommendation-board.js'), import('./views/policy-sources.js'),
  ]);
  Finora.components.boards = boards;
  Finora.components.decisionReview = decisionReview;
  Finora.views.mountPolicy = mountPolicy;
  Finora.views.mountPolicySources = sources.mountPolicySources;
  if (principal.account_id !== Finora.identity.id) return location.reload();
  Finora.demoPrincipals = accounts.map(person => person.account_id === principal.account_id ? principal : person);
  if (!stores.length) {
    if (!Object.keys(principal.roles).length) return location.replace(location.pathname);
    throw new Error('Chưa tải được danh sách cửa hàng.');
  }
  const url = new URL(location.href);
  const requested = url.searchParams.get('shop');
  const allowed = stores.some(s => s.id === requested);
  if (requested && !allowed) {
    url.searchParams.delete('shop');
    url.searchParams.delete('case');
    history.replaceState(null, '', url);
  }
  const shop = allowed ? requested : stores[0].id;
  window.FINORA_DATA = await Finora.api.merchantView(shop);
  await Promise.all(modules.map(loadScript));
}

Finora.boot = { modules, ready: boot().catch(error => { showError(error); throw error; }) };
})(window.Finora);
