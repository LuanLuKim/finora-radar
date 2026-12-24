(function (Finora) {
  'use strict';

  const { esc } = Finora.lib.format;
  const { avatar } = Finora.components.identity;
  const { ic } = Finora.components.ui;
  const accounts = document.getElementById('session-accounts');
  const message = document.getElementById('session-message');
  const updates = 'BroadcastChannel' in window ? new BroadcastChannel('finora-session') : null;
  let leaving = false;

  // Drop the entire in-memory workspace, including open dialogs and pending reads.
  function leave(expired) {
    if (leaving) return;
    leaving = true;
    document.body.replaceChildren();
    location.replace(location.pathname + (expired ? '?signin=expired' : '?signin=out'));
  }
  function expired() {
    if (Finora.identity.id) leave(true);
  }
  // The API rechecks membership on every request. Clear already rendered data
  // when a running session loses a store, even if the user has no new requests.
  let checkAccess;
  function watchMembership(person) {
    if (Finora.identity.roleKey === 'owner') return;
    let checking = false;
    checkAccess = async () => {
      if (checking || leaving) return;
      checking = true;
      try {
        const { principal } = await Finora.api.request('/api/session');
        const changed = principal.account_id !== person.account_id ||
          Object.entries(person.roles).some(([mid, role]) => principal.roles[mid] !== role);
        const firstStore = !Object.keys(person.roles).length && Object.keys(principal.roles).length;
        if ((changed || firstStore) && !leaving) {
          leaving = true;
          document.body.replaceChildren();
          location.replace(location.pathname + (changed ? '?access=changed' : ''));
        }
      } catch {
        // A 401 is handled centrally. Never infer that a failed read grants access.
      } finally {
        checking = false;
      }
    };
    const visible = () => { if (!document.hidden) checkAccess(); };
    document.addEventListener('visibilitychange', visible);
    window.addEventListener('focus', visible);
    window.setInterval(visible, 5000);
  }

  function accessNotice(person, empty) {
    const title = document.getElementById('session-title');
    title.textContent = empty ? 'Chưa được phân công cửa hàng' : 'Quyền cửa hàng đã thay đổi';
    title.nextElementSibling.textContent = empty
      ? person.name + ', hãy liên hệ chủ doanh nghiệp để được cấp quyền kế toán. Trang sẽ tự cập nhật khi bạn có quyền.'
      : person.name + ', phiên trước đã đóng để bảo vệ dữ liệu. Mở lại để xem các cửa hàng bạn còn phụ trách.';
    accounts.replaceChildren();
    accounts.classList.add('session-access');
    const reopen = document.createElement('button');
    reopen.type = 'button';
    reopen.textContent = empty ? 'Kiểm tra lại' : 'Mở danh sách mới';
    reopen.addEventListener('click', () => location.replace(location.pathname));
    const logout = document.createElement('button');
    logout.type = 'button';
    logout.dataset.signOut = '';
    logout.textContent = 'Đăng xuất';
    message.textContent = '';
    message.dataset.signOutMessage = '';
    accounts.append(reopen, logout, message);
    reopen.focus();
  }

  if (updates) updates.onmessage = () => location.reload();
  window.addEventListener('pageshow', e => { if (e.persisted) location.reload(); });
  document.addEventListener('click', async e => {
    const button = e.target.closest('[data-sign-out]');
    if (!button || button.disabled) return;
    button.disabled = true;
    const status = button.parentElement.querySelector('[data-sign-out-message]');
    status.textContent = 'Đang đăng xuất…';
    try {
      await Finora.api.request('/api/session', { method: 'DELETE' });
      updates?.postMessage('changed');
      leave(false);
    } catch {
      status.textContent = 'Chưa đăng xuất được. Kiểm tra kết nối rồi thử lại.';
      button.disabled = false;
    }
  });

  function option({ account_id: id, name, role_label: label }) {
    const key = Finora.identity.keyFor(id);
    if (!key || !name?.trim()) return '';
    const [, role, initials] = Finora.config.people[key];
    return `<button type="button" data-account-id="${esc(id)}">${avatar(initials)}
      <span><strong>${esc(name)}</strong><small>${esc(key === 'accountant2' ? role : label || role)}</small></span>
      ${ic('arrow')}</button>`;
  }

  async function start() {
    const url = new URL(location.href);
    const ended = url.searchParams.get('signin') === 'expired';
    const changed = url.searchParams.get('access') === 'changed';
    url.searchParams.delete('access');
    for (const param of ['principal', 'mock', 'signin']) url.searchParams.delete(param);
    history.replaceState(history.state, '', url);
    let resolve;
    const ready = new Promise(done => { resolve = done; });
    function open(person) {
      Finora.identity.identify(person);
      watchMembership(person);
      const empty = !Object.keys(person.roles).length;
      if (empty || changed) {
        history.replaceState(null, '', location.pathname);
        accessNotice(person, empty);
        resolve(false);
        return;
      }
      document.body.classList.remove('session-pending');
      document.getElementById('sign-in').remove();
      resolve(true);
    }
    async function load() {
      message.textContent = 'Đang kiểm tra phiên…';
      accounts.replaceChildren();
      try {
        if (!ended) {
          try {
            const { principal } = await Finora.api.request('/api/session');
            return open(principal);
          } catch (error) {
            if (error.status !== 401) throw error;
          }
        }
        const { accounts: list } = await Finora.api.request('/api/session/accounts');
        accounts.innerHTML = list.map(option).join('');
        if (!accounts.childElementCount) throw new Error();
        message.textContent = ended ? 'Phiên đã hết hạn. Chọn tài khoản để đăng nhập lại.' : '';
      } catch {
        accounts.innerHTML = '<button type="button" data-retry>Thử lại</button>';
        message.textContent = 'Chưa tải được tài khoản. Kiểm tra kết nối rồi thử lại.';
      }
    }
    accounts.addEventListener('click', async event => {
      const button = event.target.closest('button');
      if (!button || button.disabled) return;
      if (button.hasAttribute('data-retry')) return load();
      const id = button.dataset.accountId;
      for (const item of accounts.children) item.disabled = true;
      message.textContent = 'Đang đăng nhập…';
      try {
        const { principal } = await Finora.api.request('/api/session', {
          method: 'POST', payload: { account_id: id },
        });
        if (principal.account_id !== id) throw new Error();
        open(principal);
        updates?.postMessage('changed');
      } catch (error) {
        message.textContent = error.status === 403 ? 'Tài khoản chưa được cấp quyền. Chọn tài khoản khác.'
          : 'Chưa đăng nhập được. Kiểm tra kết nối rồi thử lại.';
        for (const item of accounts.children) item.disabled = false;
        button.focus();
      }
    });
    await load();
    return ready;
  }
  Finora.session = { start, expired, verifyAccess: () => checkAccess?.() };
})(window.Finora);
