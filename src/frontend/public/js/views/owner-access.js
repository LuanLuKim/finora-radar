import { esc, icon } from './owner-ui.js';

const permissions = 'Kế toán được xem dữ liệu, đối soát và duyệt hồ sơ theo quy tắc của cửa hàng. Hồ sơ cần chữ ký của chủ vẫn phải qua bạn.';

export function accessList({ accountants, stores }, account) {
  if (!stores.length) return '<p class="ow-empty">Bạn chưa có cửa hàng nào trong danh sách đăng ký.</p>';
  if (!account) return '<p class="ow-empty">Chưa có tài khoản kế toán để phân quyền.</p>';
  const assigned = new Set(account.store_ids);
  const count = stores.filter(shop => assigned.has(shop.id)).length;
  return `<label class="ow-field">Tài khoản kế toán
      <select id="ow-access-account">${accountants.map(person =>
        `<option value="${esc(person.account_id)}" ${person === account ? 'selected' : ''}>${esc(person.name)} · ${esc(person.account_id)}</option>`
      ).join('')}</select>
    </label>
    <p class="ow-access-description">${permissions}</p>
    <div class="ow-section"><h3>Cửa hàng đã đăng ký</h3><span class="ow-meta">Phụ trách ${count}/${stores.length}</span></div>
    <ul class="ow-tool-list" aria-label="Cửa hàng đã đăng ký">${stores.map(shop => {
      const active = assigned.has(shop.id);
      const action = active ? 'Thu hồi' : 'Cấp quyền';
      return `<li><div><strong>${esc(shop.name)}</strong>
        <small>${esc(shop.id)} · <span class="${active ? 'ow-access-active' : ''}">${active ? 'Đang phụ trách' : 'Chưa cấp quyền'}</span></small>
        </div><button type="button" class="ow-btn${active ? '' : ' primary'}" data-access-store="${esc(shop.id)}"
          aria-label="${action} · ${esc(shop.name)}">${action}</button></li>`;
    }).join('')}</ul>`;
}

export function confirmAccess(account, shop, granted) {
  return `<h3 tabindex="-1">${granted ? 'Cấp quyền kế toán' : 'Thu hồi quyền kế toán'}?</h3>
    <dl class="ow-access-summary">
      <div><dt>Tài khoản</dt><dd>${esc(account.name)} · ${esc(account.account_id)}</dd></div>
      <div><dt>Cửa hàng</dt><dd>${esc(shop.name)} · ${esc(shop.id)}</dd></div>
    </dl>
    <p>${granted ? permissions : 'Kế toán sẽ mất quyền truy cập và duyệt hồ sơ tại cửa hàng này. Quyền tại các cửa hàng khác được giữ nguyên.'}</p>
    <div class="ow-actions"><button type="button" class="ow-btn" data-access-cancel>Hủy</button>
      <button type="button" class="ow-btn primary" data-access-confirm>${granted ? 'Xác nhận cấp quyền' : 'Xác nhận thu hồi'}</button>
    </div>`;
}

export function mountStoreAccess(root, api) {
  const dialog = root.closest('dialog');
  const active = () => dialog.open && root.isConnected;
  let model, account, pending;
  dialog.addEventListener('close', () => root.remove(), { once: true });

  function list(message = '', stale = false, restore = '') {
    pending = null;
    root.innerHTML = (message ? `<p class="ow-access-notice" role="${stale ? 'alert' : 'status'}" tabindex="-1" data-access-status>
      ${icon(stale ? 'warn' : 'check')}${esc(message)}</p>` : '') + accessList(model, account);
    const previous = [...root.querySelectorAll('[data-access-store]')].find(b => b.dataset.accessStore === restore);
    (previous || root.querySelector('[data-access-status], #ow-access-account') || dialog.querySelector('.ow-close-tool'))?.focus();
  }

  // A conflict invalidates the entire assignment list. Refresh once, never replay a write.
  async function refresh(stale = false) {
    const change = pending;
    pending = null;
    root.innerHTML = `<p role="status" tabindex="-1">${change ? 'Đang lưu phân quyền…' : 'Đang tải danh sách phân quyền…'}</p>`;
    root.firstElementChild.focus();
    try {
      const next = change ? await api.setStoreAccess(change) : await api.storeAccess();
      if (!active()) return;
      if (!Number.isSafeInteger(next.version) || !Array.isArray(next.accountants) || !Array.isArray(next.stores) ||
          next.accountants.some(person => !Array.isArray(person.store_ids))) throw new Error('invalid access list');
      const selected = next.accountants.find(person => person.account_id === account?.account_id);
      const shop = change && next.stores.find(store => store.id === change.store_id);
      if (change && (!shop || !selected || selected.store_ids.includes(shop.id) !== change.granted)) {
        throw new Error('unconfirmed assignment');
      }
      model = next;
      account = selected || next.accountants[0];
      if (stale) return list('Phân quyền đã thay đổi. Đã tải danh sách mới, vui lòng kiểm tra lại.', true);
      list(change ? `${change.granted ? 'Đã cấp quyền' : 'Đã thu hồi quyền'} · ${account.name} · ${shop.name}` : '');
    } catch (error) {
      if (!active()) return;
      if (change && error.status === 409) return refresh(true);
      const message = error.status === 403 ? 'Bạn không có quyền quản lý phân công này. Hãy kiểm tra lại tài khoản.'
        : change ? 'Chưa xác nhận được kết quả. Tải lại danh sách để kiểm tra trước khi tiếp tục.'
          : 'Không tải được danh sách phân quyền. Kiểm tra kết nối và thử lại.';
      root.innerHTML = `<p role="alert">${message}</p><button type="button" class="ow-btn" data-access-reload>Tải lại danh sách</button>`;
      root.querySelector('button').focus();
    }
  }

  root.addEventListener('change', event => {
    if (event.target.id !== 'ow-access-account') return;
    account = model.accountants.find(person => person.account_id === event.target.value);
    list();
  });
  root.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.hasAttribute('data-access-reload')) return refresh();
    if (pending && button.hasAttribute('data-access-cancel')) return list('', false, pending.store_id);
    if (pending && button.hasAttribute('data-access-confirm')) return refresh();
    const shop = model?.stores.find(row => row.id === button.dataset.accessStore);
    if (!account || !shop) return;
    pending = { account_id: account.account_id, store_id: shop.id,
      granted: !account.store_ids.includes(shop.id), expected_version: model.version };
    root.innerHTML = confirmAccess(account, shop, pending.granted);
    root.querySelector('h3').focus();
  });
  refresh();
}
