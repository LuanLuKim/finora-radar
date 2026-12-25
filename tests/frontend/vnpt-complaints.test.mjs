import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const js = name => readFileSync(new URL(`../../src/frontend/public/js/${name}.js`, import.meta.url), 'utf8');
const NAMES = { NOTICE_REPEATED: 'Thông báo lặp', DOUBLE_CHARGE: 'Thu hai lần', TWO_OBLIGATIONS: 'Hai nghĩa vụ', REVERSED: 'Đã hoàn' };
const list = extra => ({ merchant_id: 'M1', release_id: 'R', version: 0, hypotheses: NAMES, sources: { LEDGER: 'Sổ giao dịch', ALLOCATION: 'Bảng phân bổ' },
  learned_from: 200, basis: { BANK_LETTER: 'Văn bản ngân hàng' }, templates: {}, trial_cases: 100, lessons: [], cases: ['KN-01', 'KN-02'].map(case_id => ({ case_id, title: 'Hai thông báo', amount_vnd: 5e5, partner_id: 'P01',
    at: '2026-11-18T10:00:00+07:00', gap_seconds: 3, can_wait: true, verdict: null, stop_reason: null, runs: 0 })), ...extra });
const answer = (result, extra) => ({ case_id: 'KN-01', run: 1, version: 1, refuted: false, refutes: null, suspended: [], review_cases: [], cost: 5, minutes: 7, stop_reason: 'ENOUGH_EVIDENCE',
  as_of: '2026-11-20T06:00:03+07:00', created_at: '2026-12-24T09:00:00+00:00', next: null, options: { cross_check: false },
  steps: [{ source: 'LEDGER', title: 'Sổ giao dịch', status: 'OK', cost: 2, minutes: 1, why: 'Để biết số lần thu.', lesson_id: null,
    records: [{ id: 'L:1', text: 'Bút toán <b>1</b>', available_at: '2026-11-19T06:00:00+07:00' }], row_ids: ['L:1'], open_after: [] }],
  result: { verdict: 'DOUBLE_CHARGE', charged_times: 2, returned_vnd: 0, net_vnd: 1e6, review_refund_vnd: 5e5, decisive_ids: ['L:1'], conflicting_ids: [], open: ['DOUBLE_CHARGE'],
    rejected: [{ hypothesis: 'REVERSED', why: 'Không có khoản hoàn.' }], missing: [], could_change: 'Có giao dịch hoàn mới.', two_sources: false, ...result }, ...extra });
const complaint = { title: 'Hai thông báo', amount_vnd: 5e5, partner_id: 'P01', opened_at: '2026-11-19T06:00:03+07:00',
  notices: [['T1', '2026-11-18T10:00:00+07:00', null], ['T2', '2026-11-18T10:00:03+07:00', null]] };

async function open({ run = answer(), lessons = [], reply } = {}) {
  const calls = [], runs = [];
  const ctx = vm.createContext({ window: { matchMedia: () => ({ matches: false }) }, location: { search: '?vnpt=1', hash: '' }, URLSearchParams, crypto: globalThis.crypto, btoa: globalThis.btoa,
    FormData: class { constructor(form) { return Object.entries(form.values); } } });
  for (const name of ['core/namespace', 'core/config', 'lib/format', 'views/complaints', 'views/assurance']) vm.runInContext(js(name), ctx, { filename: name });
  const { Finora } = ctx.window;
  Finora.api = { request: async (path, options) => {
    calls.push({ path, options });
    const custom = reply?.(path, options);
    if (custom) return custom;
    if (path.endsWith('/overview')) return { merchant_id: 'M1', release_id: 'R', version: 0, source_mode: 'synthetic', cashflow: { breakdown: [], reason_codes: [] }, incidents: [], notices: [], cases: [], runs: [] };
    if (path.endsWith('/mei')) return list({ lessons });
    if (path.endsWith('/run')) { runs.push(run); return run; }
    return { case_id: 'KN-01', complaint, runs: [...runs], feedback: [], ...(path.includes('replay') && { replay: { run: 1, same: true } }) };
  } };
  const node = { innerHTML: '', addEventListener() {} }, view = Finora.views.assurance;
  await view.mount(node, 'M1');
  return { view, node, calls };
}

test('the complaint is the first screen and lists look-alike cases', async () => {
  const { node } = await open();
  assert.match(node.innerHTML, /aria-selected="true" data-va="tab:mei"/);
  assert.match(node.innerHTML, /KN-01.*KN-02/s);
});

test('one run answers the four questions with escaped evidence', async () => {
  const { view, node, calls } = await open();
  await view.act('mei:open:KN-01');
  assert.match(node.innerHTML, /Điều tra giao dịch/);
  await view.act('mei:run:KN-01');
  assert.equal(calls.find(c => c.path.endsWith('/run')).options.payload.cross_check, false);
  assert.match(node.innerHTML, /Có thu trùng không\?.*Có\..*500\.000 ₫.*Bằng chứng quyết định là gì\?.*L:1.*Vì sao dừng ở đây\?.*Điều gì có thể làm thay đổi kết luận\?.*Có giao dịch hoàn mới/s);
  assert.ok(node.innerHTML.includes('Bút toán &lt;b&gt;1') && !node.innerHTML.includes('<b>1'));
});

test('an open case names the source, the reason and who has it', async () => {
  const run = answer({ verdict: null, charged_times: 2, review_refund_vnd: null, could_change: null, open: ['DOUBLE_CHARGE', 'TWO_OBLIGATIONS'],
    missing: [{ source: 'ALLOCATION', ask: 'Bảng phân bổ kỳ 11/2026', provider: 'Bộ phận đối soát', why: 'bản đang có thuộc kỳ khác' }] }, { stop_reason: 'NO_SOURCE_LEFT' });
  const { view, node, calls } = await open({ run });
  await view.act('mei:open:KN-01');
  await view.act('mei:run:KN-01');
  assert.match(node.innerHTML, /Chưa kết luận được.*Bảng phân bổ kỳ 11\/2026.*thuộc kỳ khác.*Bộ phận đối soát/s);
  assert.ok(!/cần xem xét hoàn/i.test(node.innerHTML));
  await view.act('mei:later:KN-01');
  assert.equal(calls.filter(c => c.path.endsWith('/run')).at(-1).options.payload.later, true);
});

test('stepping asks for one more read each time', async () => {
  const { view, calls } = await open({ run: answer({ verdict: null }, { stop_reason: 'WAITING', next: { source: 'ALLOCATION', title: 'Bảng phân bổ', cost: 2, minutes: 5 } }) });
  await view.act('mei:open:KN-01');
  await view.act('mei:step:KN-01');
  await view.act('mei:step:KN-01');
  assert.deepEqual(calls.filter(c => c.path.endsWith('/run')).map(c => c.options.payload.steps), [1, 2]);
});

test('an overruled answer stays visible', async () => {
  const { view, node } = await open({ run: answer({}, { refuted: true, refutes: 1, review_cases: ['KN-06'] }) });
  await view.act('mei:open:KN-01');
  await view.act('mei:run:KN-01');
  assert.match(node.innerHTML, /thay cho lần 1.*KN-06/s);
  assert.match(node.innerHTML, /Đã bị bác bỏ/);
  assert.ok(!node.innerHTML.includes('đã tạm dừng'));            // no lesson was stopped, so none is claimed
  await view.act('mei:replay:1');
  assert.match(node.innerHTML, /<details open><summary>Lịch sử/);
});

test('a correction is sent as a proposal and a lesson needs a trial first', async () => {
  const lesson = status => ({ lesson_id: 'BH-1', partner_id: 'P01', when: 'trong tháng', first: 'ALLOCATION', from_case: 'KN-01', status, trial: null, reason: null });
  const { view, node, calls } = await open({ lessons: [lesson('PROPOSED')] });
  assert.match(node.innerHTML, /mei:shadow:BH-1/);
  assert.ok(!node.innerHTML.includes('mei:activate:BH-1'));
  await view.act('mei:open:KN-01');
  await view.act('mei:run:KN-01');
  await view.submit({ dataset: { vaForm: 'mei' }, values: { verdict: 'TWO_OBLIGATIONS', first_source: '', note: 'x' } });
  const sent = calls.find(c => c.path.endsWith('/KN-01/feedback')).options.payload;
  assert.equal(sent.verdict, 'TWO_OBLIGATIONS');
  assert.equal(sent.first_source, null);
  assert.match(js('boot'), /'views\/complaints', 'views\/assurance'/);
});

test('a new complaint is sent with Vietnam time and opens at once', async () => {
  const { view, node, calls } = await open({ reply: (path, options) => path.endsWith('/mei/cases') && options?.method === 'POST' ? { case_id: 'KN-NEW', version: 1 } : null });
  view.act('mei:new:');
  assert.match(node.innerHTML, /data-va-form="mei-new"/);
  await view.submit({ dataset: { vaForm: 'mei-new' }, values: { title: 'x', amount: '750.000', account: 'A', partner_id: 'P01', at1: '2026-12-10T08:00', at2: '2026-12-10T08:00:04', ref2: 'T2' } });
  const sent = calls.find(c => c.options?.method === 'POST').options.payload;
  assert.equal(sent.amount_vnd, 750000);
  assert.equal(JSON.stringify(sent.notices), JSON.stringify([{ at: '2026-12-10T08:00:00+07:00' }, { at: '2026-12-10T08:00:04+07:00', txn_ref: 'T2' }]));
  assert.ok(calls.some(c => c.path.endsWith('/mei/cases/KN-NEW')));
});

test('a file goes with its cover date and a refusal is shown without losing the case', async () => {
  const refuse = Object.assign(new Error('x'), { status: 400, detail: 'Dòng 2: thiếu "Số tiền".' });
  const { view, node, calls } = await open({ reply: path => { if (path.endsWith('/sources')) throw refuse; return null; } });
  await view.act('mei:open:KN-01');
  const file = { name: 'a.csv', size: 3, arrayBuffer: async () => new Uint8Array([97, 98, 99]).buffer };
  await view.submit({ dataset: { vaForm: 'mei-source' }, values: { source: 'LEDGER', file, synced_to: '2026-12-31T00:00', period: '' } });
  const sent = calls.find(c => c.path.endsWith('/sources')).options.payload;
  assert.deepEqual([sent.data, sent.synced_to, sent.period], ['YWJj', '2026-12-31T00:00:00+07:00', undefined]);
  assert.match(node.innerHTML, /Dòng 2: thiếu &quot;Số tiền&quot;/);
  assert.match(node.innerHTML, /Điều tra giao dịch/);
});

test('scores keep AI, person and verified outcome apart', async () => {
  const s = { cases: 1, unverified: 2, ai_first_right: 0, ai_last_right: 1, person_right: 0, person_given: 1, both_wrong: 1, cost_per_correct: null,
    rows: [{ case_id: 'KN-08', verified: 'DOUBLE_CHARGE', ai_first: 'TWO_OBLIGATIONS', ai_last: 'DOUBLE_CHARGE', person: 'TWO_OBLIGATIONS' }] };
  const { node } = await open({ reply: path => path.endsWith('/mei') ? list({ scores: s }) : null });
  assert.match(node.innerHTML, /AI và người cùng sai<\/dt><dd>1.*Chưa tính được.*KN-08.*Thu trùng.*Hai khoản khác nhau/s);
  assert.match(node.innerHTML, /2 ca đã điều tra nhưng chưa xác minh/);
});

const passage = extra => ({ passage_id: 'P', title: 'Thông tư 15/2024', where: 'Điều 6 khoản 3 điểm c', text: 'không quá 30 ngày <b>làm việc</b>', synthetic: false, source_url: 'https://example.vn/a.pdf', ...extra });
const deadline = clock => ({ clock: { status: 'ON_TIME', received: '2026-11-19', today: '2026-12-02', due: '2027-01-04', days_left: 22, agree_by: null, calendar: 'Lịch công chức.', ...clock },
  clause: passage(), notices: [], reviewed: false });
const withPolicy = policy => (path, options) => path.includes('/policy?q=') ? { query: 'phân bổ', passages: [passage({ where: 'Mục 1', synthetic: true, source_url: 'javascript:alert(1)' })] } :
  path.endsWith('/cases/KN-01') ? { case_id: 'KN-01', complaint, runs: [], feedback: [], policy } : undefined;

test('a complaint shows its deadline, the clause and that nobody approved it yet', async () => {
  const { view, node } = await open({ reply: withPolicy(deadline()) });
  await view.act('mei:open:KN-01');
  assert.match(node.innerHTML, /Còn 22 ngày làm việc.*04\/01\/2027.*Điều 6 khoản 3 điểm c.*chưa được bộ phận pháp chế duyệt/s);
  assert.ok(node.innerHTML.includes('30 ngày &lt;b&gt;làm việc'));
});

test('without a holiday calendar no date is shown', async () => {
  const { view, node } = await open({ reply: withPolicy(deadline({ status: 'NO_CALENDAR', due: null, days_left: null })) });
  await view.act('mei:open:KN-01');
  assert.match(node.innerHTML, /Chưa tính được hạn.*không đoán hạn/s);
  assert.doesNotMatch(node.innerHTML, /Hạn xử lý: /);
});

test('an overdue complaint names the next deadline', async () => {
  const { view, node } = await open({ reply: withPolicy(deadline({ status: 'OVERDUE', days_left: -3, agree_by: '2027-01-25' })) });
  await view.act('mei:open:KN-01');
  assert.match(node.innerHTML, /Quá hạn 3 ngày làm việc.*25\/01\/2027/s);
});

test('a search shows labelled passages and never links to a script', async () => {
  const { view, node, calls } = await open({ reply: withPolicy(deadline()) });
  await view.act('mei:open:KN-01');
  await view.submit({ dataset: { vaForm: 'mei-policy' }, values: { q: 'phân bổ & kỳ' } });
  assert.ok(calls.at(-1).path.endsWith(`/policy?q=${encodeURIComponent('phân bổ & kỳ')}`));
  assert.match(node.innerHTML, /Mục 1.*Mô phỏng/s);
  assert.ok(!node.innerHTML.includes('javascript:'));
});

const shared = { rule_scopes: { exact: 'Đúng phạm vi', any_partner: 'Mọi đối tác' },
  groups: [{ partner_id: 'P04', period: '2026-11', source: 'ALLOCATION', title: 'Bảng phân bổ', provider: 'Đối soát', cases: ['KN-10', 'KN-11'], open: ['KN-10', 'KN-11'], saved: 2 }],
  patterns: [{ partner_id: 'P05', channel: 'VI', prefix: 'VQ-', cases: ['KN-14', 'KN-15', 'KN-16'], first_seen: '2026-11-18', sample: { notice: 'VQ-<i>1', ledger: '1' } }],
  rules: [{ rule_id: 'LG-1', partner_id: 'P05', prefix: 'VQ-', scope: 'any_partner', status: 'BLOCKED', reason: 'Có lỗi.', reference: 'CV', effective_from: '2026-11-01', from_cases: [], trial: null,
    attack: { cases: 1, violation: { expected: 'VQ-9', actual: '9' }, input_rows: [{ side: 'partner', partner_id: 'KHAC', day: '2026-11-01', code: 'VQ-9' }] } }] };
const together = path => path.endsWith('/mei') ? list(shared) : path.includes('/groups/request') ? { file_name: 'a.txt', text: 'x' } : undefined;

test('shared causes offer one request and show why a rule is blocked', async () => {
  const { node } = await open({ reply: together });
  assert.match(node.innerHTML, /Nguyên nhân chung \(2\).*2 ca đang chờ.*Tải một yêu cầu chung.*đổi cách ghi mã.*Bị chặn.*VQ-9/s);
  assert.ok(node.innerHTML.includes('VQ-&lt;i&gt;1'));
  assert.doesNotMatch(node.innerHTML, /rule-activate/);
});

test('a proposed rule carries what the partner confirmed', async () => {
  const { view, calls } = await open({ reply: together });
  await view.submit({ dataset: { vaForm: 'mei-rule:P05|VI|VQ-' }, values: { effective_from: '2026-11-01', reference: 'CV-05', scope: 'exact' } });
  const { payload } = calls.find(c => c.path.endsWith('/mei/rules')).options;
  assert.deepEqual([payload.partner_id, payload.channel, payload.prefix, payload.effective_from, payload.scope], ['P05', 'VI', 'VQ-', '2026-11-01', 'exact']);
});

test('a source skipped because of other cases can be read again', async () => {
  const { view, node, calls } = await open({ run: answer({}, { skipped: [{ source: 'LEDGER', title: 'Sổ giao dịch', cost: 2, from_cases: ['KN-10', 'KN-11'] }], rewritten: [] }) });
  await view.act('mei:open:KN-01');
  await view.act('mei:run:KN-01');
  assert.match(node.innerHTML, /Không đọc Sổ giao dịch: .*KN-10, KN-11 cũng vừa gặp/);
  await view.act('mei:reread:KN-01');
  assert.equal(calls.filter(c => c.path.endsWith('/run')).at(-1).options.payload.reread, true);
});

test('an older case says why it is alike, what helped and that it proves nothing', async () => {
  const similar = { cases: [{ case_id: 'KN-02', verdict: 'DOUBLE_CHARGE', verified: null, overturned: true, helped_by: ['ALLOCATION'],
    relations: [{ kind: 'SOURCE', source: 'ALLOCATION', status: 'STALE' }, { kind: 'PARTNER', partner_id: '<P01>' }] }], precedent: { cases: 7, verdicts: { DOUBLE_CHARGE: 5, REVERSED: 2 } } };
  const { view, node } = await open({ reply: path => path.endsWith('/cases/KN-01') ? { case_id: 'KN-01', complaint, runs: [answer()], feedback: [], similar } : undefined });
  await view.act('mei:open:KN-01');
  assert.match(node.innerHTML, /không phải bằng chứng.*KN-02.*Từng kết luận sai.*Bảng phân bổ: khác kỳ.*&lt;P01&gt;.*có thêm: Bảng phân bổ.*7 ca.*thu trùng 5 ca/s);
});

test('a provisional answer and the reason for a second source are plain to see', async () => {
  const { view, node } = await open({ run: answer({ provisional: 'links' }, { second: { reason: 'DOUBT', after: 'ALLOCATION', doubt: 0.09, slips: [2, 22], says: 'ONE' } }) });
  await view.act('mei:open:KN-01'); await view.act('mei:run:KN-01');
  assert.match(node.innerHTML, /Kết luận tạm/);
  assert.ok(!node.innerHTML.includes('Đã đủ bằng chứng'));
  assert.match(node.innerHTML, /Bảng phân bổ: khả năng nguồn này sai khoảng 9%.*Lời khách không khớp.*từng sai 2\/22 ca/s);
});

test('the words of a customer are escaped and wait for a person', async () => {
  const says = { ONE: 'Một khoản', TWO: 'Hai khoản' }, statements = [{ statement_id: 'LK-1', text: 'Tôi mua <b>một</b> đơn', says: 'ONE', quote: 'mua <b>một</b> đơn', reason: null, confirmed: null }];
  const { view, node, calls } = await open({ reply: (path, options) => path.endsWith('/mei') ? list({ says }) : path.endsWith('/confirm') ? { version: 1 } :
    path.endsWith('/cases/KN-01') ? { case_id: 'KN-01', complaint, runs: [], feedback: [], statements } : undefined });
  await view.act('mei:open:KN-01');
  assert.match(node.innerHTML, /AI đọc: <strong>Một khoản/);
  assert.ok(!node.innerHTML.includes('<b>một</b>'));
  await view.submit({ dataset: { vaForm: 'mei-words-ok:LK-1' }, values: { says: '' } });
  const sent = calls.find(c => c.path.endsWith('/statements/LK-1/confirm'));
  assert.equal(sent.options.payload.says, null);
});

test('new cases run together and the saving from shared tables is shown', async () => {
  const done = { cases: [{ case_id: 'KN-01', verdict: 'DOUBLE_CHARGE' }, { case_id: 'KN-02', verdict: null }], cost: 9, saved: 4, version: 1 };
  const { view, node, calls } = await open({ reply: path => path.endsWith('/mei/batch') ? done : null });
  assert.match(node.innerHTML, /Điều tra 2 ca mới/);
  await view.act('mei:batch:new');
  assert.equal(JSON.stringify(calls.find(c => c.path.endsWith('/mei/batch')).options.payload.cases), '["KN-01","KN-02"]');
  assert.match(node.innerHTML, /Đã chạy 2 ca, 1 ca có kết luận\. Phí đọc 9 đơn vị, bớt 4 nhờ dùng chung sổ/);
});

test('a waiting case says what it waits for and runs by itself after the file arrives', async () => {
  const row = extra => ({ ...list().cases[0], runs: 1, stop_reason: 'NO_SOURCE_LEFT', next_step: 'WAIT', waits_for: ['ALLOCATION'], recheck: [], ...extra });
  let sent = false;
  const { view, node, calls } = await open({ reply: (path, options) => {
    if (path.endsWith('/sources')) { sent = true; return { version: 1 }; }
    if (path.endsWith('/mei/batch')) return { cases: [{ case_id: 'KN-01', verdict: 'DOUBLE_CHARGE' }], cost: 2, saved: 0, version: 2 };
    return path.endsWith('/mei') ? list({ cases: [row(sent ? { recheck: ['ALLOCATION'] } : {})] }) : null;
  } });
  assert.match(node.innerHTML, /Tự chạy lại khi có: Bảng phân bổ/);
  await view.act('mei:open:KN-01');
  const file = { name: 'a.csv', size: 3, arrayBuffer: async () => new Uint8Array([97, 98, 99]).buffer };
  await view.submit({ dataset: { vaForm: 'mei-source' }, values: { source: 'ALLOCATION', file, period: '11/2026', synced_to: '' } });
  assert.equal(calls.filter(c => c.path.endsWith('/mei/batch')).length, 1);
  assert.match(node.innerHTML, /Đã chạy 1 ca, 1 ca có kết luận/);
});
