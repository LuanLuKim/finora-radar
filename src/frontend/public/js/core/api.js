(function (Finora) {
'use strict';

// Client cho backend API. Frontend server proxy /api/* sang backend nên chỉ cần đường dẫn tương đối.
const base = window.FINORA_API_BASE || '';

async function request(path, { method = 'GET', payload } = {}) {
  const headers = { Accept: 'application/json', ...(payload && { 'Content-Type': 'application/json' }) };
  const response = await fetch(base + path, {
    method, headers, credentials: 'same-origin', cache: 'no-store', body: payload && JSON.stringify(payload),
  });
  if (response.status === 401) Finora.session?.expired();
  if (response.status === 403 && path.startsWith('/api/merchants/')) Finora.session?.verifyAccess?.();
  if (response.status === 204) return null;
  let body = null;
  try { body = await response.json(); } catch { /* body không phải JSON */ }
  if (!response.ok) throw Object.assign(new Error(response.status === 403 ? 'Bạn không có quyền trên cửa hàng hoặc thao tác này.' : response.status === 409 ? 'Hồ sơ vừa thay đổi. Tải lại trước khi xử lý tiếp.' : `Không thể tải dữ liệu (HTTP ${response.status}).`), {status:response.status, code:body?.error, detail:body?.message});
  return body;
}

const id = value => encodeURIComponent(value);
const merchants = () => request('/api/merchants');
const merchantView = merchantId => request(`/api/merchants/${id(merchantId)}/view`);
const account = () => request('/api/account');
const profile = merchantId => request(`/api/merchants/${id(merchantId)}/profile`);
const saveContact = (merchantId, contact) => request(`/api/merchants/${id(merchantId)}/contact`, { method: 'PUT', payload: contact });
function orders(merchantId, { q = '', state = '', page = 1, size = 20 } = {}) {
  const query = new URLSearchParams({ q, state, page: String(page), size: String(size) });
  return request(`/api/merchants/${id(merchantId)}/orders?${query}`);
}

Finora.api = { request, account, merchants, merchantView, orders, profile, saveContact };
})(window.Finora);
