import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const js = name => readFileSync(new URL(`../../src/frontend/public/js/${name}.js`, import.meta.url), 'utf8');
const flow = extra => ({ gross_order_vnd: 500e6, valid_fee_vnd: 5e6, valid_refund_vnd: 3e6, expected_net_vnd: 492e6,
  verified_received_vnd: 470e6, pending_vnd: 12e6, outstanding_vnd: 4e6, unverified_vnd: 6e6, confirmed_loss_vnd: null,
  customer_payable_vnd: 0, unallocated_vnd: 0, is_complete: true, reason_codes: [], orders: 2, as_of: '2026-12-02T23:59:59+07:00',
  period_start: '2026-09-01', period_end: '2026-12-02', breakdown: [
    { bucket: 'pending', amount_vnd: 12e6, order_id: 'O1', store_id: 'S1', reason: 'WITHIN_DEADLINE', evidence_ids: ['sales_orders:O1'] }], ...extra });
const overview = (mid, extra = {}) => ({ merchant_id: mid, release_id: `REL-${mid}`, version: 0, source_mode: 'synthetic', cashflow: flow(),
  incidents: [{ incident_id: 'INC-1', bucket: 'unverified', title: 'Chưa đủ bằng chứng', reason: 'PARTNER_REPORTS_PAID_BANK_SILENT', amount_vnd: 6e6,
    order_ids: ['O2'], batch_id: 'B1', due_with_grace: '2026-11-20', missing_evidence: [{ title: 'Sao kê' }] }],
  notices: [{ sample_id: 'n1', recorded_at: '2026-10-05T09:00:00+07:00' }], cases: [], runs: [], ...extra });

function load(search = '?vnpt=1', request = async () => overview('M1')) {
  const calls = [];
  const location = { search, hash: '' };
  const ctx = vm.createContext({ window: { matchMedia: () => ({ matches: false }) }, location, URLSearchParams, crypto: globalThis.crypto });
  for (const name of ['core/namespace', 'core/config', 'lib/format', 'views/assurance']) vm.runInContext(js(name), ctx, { filename: name });
  const { Finora } = ctx.window;
  Finora.api = { request: (path, options) => { calls.push({ path, options }); return request(path, options); } };
  const node = { innerHTML: '', addEventListener() {} };
  return { Finora, view: Finora.views.assurance, node, calls };
}
const fail = status => Object.assign(new Error('x'), { status });

test('the screen is registered only with the flag', () => {
  assert.ok(load().Finora.config.nav.assurance);
  assert.equal(load('').Finora.config.nav.assurance, undefined);
  assert.match(js('boot'), /radar \? \['views\/assurance'\] : \[\]/);
});

test('the bridge shows backend totals, null as unknown and zero as zero', async () => {
  const { view, node } = load();
  await view.mount(node, 'M1');
  for (const text of ['500.000.000 ₫', '470.000.000 ₫', '30.000.000 ₫', '492.000.000 ₫', 'Chưa xác định', '0 ₫', 'Dữ liệu mô phỏng', '02/12/2026'])
    assert.ok(node.innerHTML.includes(text), text);
  view.act('bucket:pending');
  assert.match(node.innerHTML, /O1<\/span>.*Chưa tới hạn chuyển tiền/s);
});

test('an incomplete report says why', async () => {
  const { view, node } = load(undefined, async () => overview('M1', { cashflow: flow({ is_complete: false, unverified_vnd: null, reason_codes: ['UNALLOCATED_BANK_CREDIT'] }) }));
  await view.mount(node, 'M1');
  assert.match(node.innerHTML, /chưa đủ dữ liệu: Có báo Có chưa phân bổ/);
});

test('a slow answer for the previous merchant never replaces the current one', async () => {
  const waiting = {};
  const { view, node } = load(undefined, path => new Promise(done => { waiting[path.split('/')[3]] = done; }));
  const first = view.mount(node, 'M1'), second = view.mount(node, 'M2');
  assert.match(node.innerHTML, /Đang tải/);
  waiting.M2(overview('M2', { cashflow: flow({ gross_order_vnd: 86e6 }) }));
  await second;
  waiting.M1(overview('M1'));
  await first;
  assert.ok(node.innerHTML.includes('86.000.000 ₫') && !node.innerHTML.includes('500.000.000 ₫'));
});

test('an answer for another merchant is refused', async () => {
  const { view, node } = load(undefined, async () => overview('OTHER'));
  await view.mount(node, 'M1');
  assert.match(node.innerHTML, /không thuộc cửa hàng/);
  assert.ok(!node.innerHTML.includes('500.000.000'));
});

test('text read from a document is shown as text', async () => {
  const bad = '<img src=x onerror=alert(1)>';
  const { view, node } = load(undefined, async (path, options) => options?.method === 'POST'
    ? { draft_id: 'D', version: 1, ocr_mode: 'fixture', scan_png: '"><img src=x>', pages: [{ text: bad }], parsed: { fields: { partner_id: `"${bad}` } } } : overview('M1'));
  await view.mount(node, 'M1');
  view.act('tab:prevent');
  await view.act('notice:n1');
  assert.ok(!node.innerHTML.includes('<img') && node.innerHTML.includes('&lt;img'));
  assert.match(node.innerHTML, /Bản nhập sẵn, chưa qua OCR/);
});

test('a conflict asks for a reload and is not sent again', async () => {
  const { view, node, calls } = load(undefined, async (path, options) => { if (options?.method === 'POST') throw fail(409); return overview('M1'); });
  await view.mount(node, 'M1');
  await view.act('open:INC-1');
  assert.match(node.innerHTML, /phiên khác. Hãy tải lại/);
  assert.equal(calls.filter(c => c.options?.method === 'POST').length, 1);
});

test('pressing again after a lost answer keeps the request id', async () => {
  const { view, node, calls } = load(undefined, async (path, options) => { if (options?.method === 'POST') throw new Error('mất kết nối'); return overview('M1'); });
  await view.mount(node, 'M1');
  await view.act('open:INC-1');
  await view.act('open:INC-1');
  const [a, b] = calls.filter(c => c.options?.method === 'POST').map(c => c.options.payload);
  assert.equal(a.request_id, b.request_id);
  assert.equal(a.release_id, 'REL-M1');
});

test('offline and a server without the feature have their own messages', async () => {
  const off = load(undefined, async () => { throw fail(404); });
  await off.view.mount(off.node, 'M1');
  assert.match(off.node.innerHTML, /chưa được bật trên máy chủ/);
  const down = load(undefined, async () => { throw new Error(''); });
  await down.view.mount(down.node, 'M1');
  assert.match(down.node.innerHTML, /Không kết nối được máy chủ/);
});

test('a saved run opens again from the history', async () => {
  const pair = { O2: { status: 'UNPAIRED' } };
  const report = { verdict: 'BLOCKED', touched_ids: ['O2'], changed_ids: ['O2'], changed_without_finding: ['O2'], before: pair, after: { O2: { status: 'PAIRED' } },
    work: { orders_total: 2, full_scan_equal: true }, residual: { receivable_vnd: 10000 }, history: { passes_history: true, different_ids: [] }, limits: ['Mô phỏng.'],
    counterexample: { cases: 1, violation: { code: 'OUTSIDE_SCOPE_CHANGED', expected: 'QR-1', actual: '1' }, input_rows: [{ side: 'partner', partner_id: 'P01', rail: 'CARD', code: 'QR-1', day: '2026-10-01' }] } };
  const { view, node, calls } = load(undefined, async path => path.includes('/runs/') ? { run_id: 'RUN-1', report } : overview('M1', { runs: [{ run_id: 'RUN-1', verdict: 'BLOCKED', is_current: false }] }));
  await view.mount(node, 'M1');
  assert.match(node.innerHTML, /phiên dữ liệu cũ/);
  await view.act('run:RUN-1');
  assert.ok(calls.at(-1).path.endsWith('/runs/RUN-1'));
  assert.match(node.innerHTML, /Phản ví dụ sau 1 ca thử.*Luật sửa cả giao dịch ngoài phạm vi/s);
});

test('a failed scan offers the typed copy and never switches alone', async () => {
  const { view, node, calls } = load(undefined, async (path, options) => {
    if (options?.method !== 'POST') return overview('M1');
    if (!options.payload.typed_copy) throw Object.assign(fail(503), { code: 'notice_unavailable', detail: 'Chưa đọc được.' });
    return { draft_id: 'D', version: 1, ocr_mode: 'fixture', pages: [{ text: 'x' }], parsed: { fields: {} } };
  });
  await view.mount(node, 'M1');
  view.act('tab:prevent');
  await view.act('notice:n1');
  assert.match(node.innerHTML, /Chưa đọc được.*Dùng bản nhập sẵn/s);
  assert.equal(calls.filter(c => c.options?.method === 'POST').length, 1);
  await view.act('typed:n1');
  assert.match(node.innerHTML, /Bản nhập sẵn, chưa qua OCR/);
});

test('AI suggestions are escaped, sourced and marked when the rules disagree', async () => {
  const plan = { read: [{ evidence_id: 'E1', title: 'Sao kê', content: 'x', origin: 'synthetic' }], next: null, stop_reason: 'ENOUGH_EVIDENCE',
    open_hypotheses: [{ id: 'A', text: 'Thiếu dòng' }] };
  const { view, node } = load(undefined, async path => !path.includes('/plan') ? overview('M1') : path.includes('model=1')
    ? { ...plan, model: { model: 'm', reason: null, rejected: 1, names: { A: 'Thiếu dòng', B: 'Bị trả lại' }, suggestions: [
      { hypothesis_id: 'A', evidence_ids: ['E1'], reason: '<b>vì</b>' }, { hypothesis_id: 'B', evidence_ids: ['E1'], reason: 'y' }] } } : plan);
  await view.mount(node, 'M1');
  view.act('tab:detect');
  await view.act('plan:INC-1');
  await view.act('ai:INC-1');
  assert.ok(node.innerHTML.includes('&lt;b&gt;vì') && node.innerHTML.includes('Căn cứ: Sao kê') && node.innerHTML.includes('Đã loại 1'));
  assert.equal(node.innerHTML.split('Quy tắc đã loại').length, 2);
});

test('a case from older data stays visible and asks for a review', async () => {
  const { view, node } = load(undefined, async () => overview('M1', { incidents: [], cases: [
    { case_id: 'ASC-1', incident_id: 'INC-9', title: 'Chưa đủ bằng chứng', amount_vnd: 6e6, release_id: 'REL-old', status: 'OPEN' }] }));
  await view.mount(node, 'M1');
  assert.match(node.innerHTML, /href="#policy-sources"/);
  view.act('tab:detect');
  assert.match(node.innerHTML, /Hồ sơ lập trên dữ liệu cũ.*Cần xem lại.*ASC-1/s);
});
