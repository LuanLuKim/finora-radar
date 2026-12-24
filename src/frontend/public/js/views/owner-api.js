const segment = encodeURIComponent;
export function createOwnerApi({
  mock = false,
  principal = 'ACC-LEHA',
  transport = fetch,
  storage,
} = {}) {
  let fixture,
    state = {};
  const key = `finora:owner:fixture:v1:${principal}`;
  async function sample(path, body) {
    if (!fixture) {
      try {
        state = JSON.parse(storage?.getItem(key) || '{}') || {};
      } catch {}
      fixture = (await import('../data/mock-api/owner.js')).createOwnerFixture(state);
    }
    const result = fixture(path, body, principal);
    if (body) {
      try {
        storage?.setItem(key, JSON.stringify(state));
      } catch {}
    }
    return structuredClone(result);
  }
  async function request(path, body, {signal} = {}) {
    if (mock) return sample(path, body);
    const response = await transport(path, {
      method: body ? 'POST' : 'GET',
      credentials: 'same-origin',
      cache: 'no-store',
      ...(signal && {signal}),
      headers: {
        Accept: 'application/json',
        ...(body && { 'Content-Type': 'application/json' }),
      },
      body: body && JSON.stringify(body),
    });
    if (response.status === 401) globalThis.window?.Finora?.session?.expired();
    const data = await response.json().catch(() => null);
    if (!response.ok || !data)
      throw Object.assign(new Error(data?.error || 'unavailable'), { status: response.status });
    return data;
  }
  const shop = (mid) => `/api/merchants/${segment(mid)}`;
  return {
    previewFor: () => mock,
    storeAccess: () => request('/api/account/store-access'),
    setStoreAccess: ({ account_id, store_id, granted, expected_version }) =>
      request('/api/account/store-access', { account_id, store_id, granted, expected_version }),
    directory: async (signal) => {
      if (mock) return (await sample('/api/owner/dashboard?period=28d')).directory;
      const data = await request('/api/account', null, {signal});
      const stores = data.stores.filter((shop) => shop.access === 'owner');
      if (!stores.length && data.stores.length)
        throw Object.assign(new Error('forbidden'), { status: 403 });
      return stores.map(({ id, name, location }) => ({ id, name, location }));
    },
    dashboard: (period, mid) =>
      request(
        `/api/owner/dashboard?period=${segment(period)}${mid ? '&merchant_id=' + segment(mid) : ''}`,
      ),
    inbox: (mid) =>
      request(`/api/owner/approvals${mid ? '?merchant_id=' + segment(mid) : ''}`),
    decideAmendment: (mid, agreementId, body) =>
      request(`${shop(mid)}/policy/amendments/${segment(agreementId)}/decision`, body),
    orders: (mid, q, page, { channel, cause } = {}) => {
      const params = new URLSearchParams({ q, page, size: 10 });
      if (channel && cause) {
        params.set('channel', channel);
        params.set('cause', cause);
      }
      const path = `${shop(mid)}/orders?${params}`;
      return mock ? window.Finora.api.orders(mid, { q, page, size: 10 }) : request(path);
    },
    history: (mid) => request(`${shop(mid)}/owner-history`),
    classifyCredit: (mid, statementId, body) =>
      request(`${shop(mid)}/bank-credits/${segment(statementId)}/source`, body),
    approve: (mid, caseKey, body) =>
      request(`${shop(mid)}/cases/${segment(caseKey)}/approvals/step-2`, body),
    handoff: async (mid, caseKey, { proposal_id, version }) =>
      mock ? {} : request(`${shop(mid)}/cases/${segment(caseKey)}/handoff`, { proposal_id, version }),
    channels: (mid, signal) =>
      request(`${shop(mid)}/channels?view=owner`, null, {signal}),
    recommendations: (mid, signal) =>
      request(`${shop(mid)}/recommendations?view=owner`, null, {signal}),
    acknowledgeSuggestion: (mid, release_id, id) =>
      request(`${shop(mid)}/recommendations/suggest`, {action:'seen', release_id, id}),
    context: (mid, body) => request(`${shop(mid)}/context`, body),
    select: (mid, body) => request(`${shop(mid)}/strategy/select`, body),
    consent: (mid) => request(`${shop(mid)}/consent`, null),
    previewConsent: (mid, body) => request(`${shop(mid)}/consent/preview`, body),
    setConsent: (mid, body) => request(`${shop(mid)}/consent`, body),
  };
}
