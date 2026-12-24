import { esc, icon, money, rate } from '../views/owner-ui.js';
import { segmentName } from '../views/owner-impact.js';
import { blockedReason, channelSummary, currentState, issueRows, keepReview, planAttributes, proposal, trialFigure, verifiedPlan } from './verified-plan.js';
export { approvedRationale, issueRows, planFees, ruleLabel, trialFigure, verifiedPlan } from './verified-plan.js';
import { bankImpact, bankReference } from './bank-reference.js';
import { agentText } from './agent-text.js';
import { sendControl, suggestionFor } from './improvement-suggestions.js';
export { mountSuggestions, sendControl, suggestionFor } from './improvement-suggestions.js';
export { agentText, agentList, planText } from './agent-text.js';

const cases = {
  claim:['claim','Đề nghị tra soát với','Xác minh khoản thu với','Giá trị tra soát'],
  refund:['refund','Đề nghị hoàn khách','Xác minh trước khi hoàn khách','Hoàn theo giao dịch gốc'],
  wait_and_recheck:['wait','Chờ đến','Chưa cần xử lý · Kiểm lại','Đang về sau phí'],
  request_data:['evidence','Đề nghị','Hỏi','Cần xác minh'],
  book_correction:['books','Đề nghị điều chỉnh sổ','Đối chiếu trước khi sửa sổ','Giá trị điều chỉnh'],
  chargeback_response:['response','Chuẩn bị phản hồi','Xác minh hạn phản hồi','Giá trị tra soát'],
  no_action:['monitor','Chưa cần xử lý','Theo dõi chứng từ mới','Đang theo dõi'],
};
const valid = v => Number.isSafeInteger(v) && v >= 0;
const day = v => /^\d{4}-\d\d-\d\d$/.test(v) && Number.isFinite(Date.parse(v)) &&
  new Date(v).toISOString().startsWith(v) ? v.split('-').reverse().join('/') : '';
const has = (obj,k) => typeof k === 'string' && Object.hasOwn(obj,k);
const source = item => item.source === 'ai' ? 'Đề xuất AI' :
  ['fallback','rules'].includes(item.source) ? 'Theo quy tắc · Không dùng AI' : 'Chưa rõ nguồn';
const teams = {carrier_ops:'Đối soát vận chuyển', payment_ops:'Bộ phận thanh toán',
  merchant_finance:'Kế toán cửa hàng', bank_recon:'Đối soát ngân hàng', marketplace_ops:'Đối soát sàn'};

// Do not print internal trace values, prompts or rejected prose.
export function narrativeSources(plan, report) {
  const reasons = {
    engine_review_facts:'các khoản tiền cần đối chiếu riêng', evidence_hold:'chỉ được xin chứng từ',
    separate_fee_and_penalty:'tách phần phí vượt và phần phạt đang xác minh',
    ungrounded_number:'số liệu thiếu căn cứ', ungrounded_date:'mốc thời gian thiếu căn cứ',
    amount_role_mismatch:'nhầm vai trò của số tiền', unknown_case_reference:'mã không thuộc hồ sơ này',
    premature_collection:'chưa đến hạn tra soát', labels_in_transit_as_loss:'tiền còn trong hạn',
    contradicts_engine_money_state:'không khớp trạng thái tiền', no_valid_claims:'chưa xác thực được căn cứ',
    private_text:'có thông tin riêng tư', invalid_citation:'nguồn chưa được xác nhận',
    asserts_action_taken:'chưa có bằng chứng thực hiện', unsupported_penalty_claim:'chưa đủ căn cứ đòi phạt',
    missing_case_reference_or_amount:'thiếu mã hồ sơ hoặc số tiền', disabled:'đã tắt AI', timeout:'AI phản hồi chậm',
    in_transit:'khoản tiền còn trong hạn', missing:'thiếu nội dung', model_unavailable:'AI chưa sẵn sàng',
  };
  const rows = [];
  const add = (title, source, reason) => {
    if (!source || reason === 'not_applicable') return;
    const value = source === 'ai' ? 'AI' : source === 'human' ? 'Người dùng chỉnh sửa' :
      'Theo chứng từ' + (has(reasons,reason) ? ' · ' + reasons[reason] : reason ? ' · dùng mẫu an toàn' : '');
    rows.push(`<div><dt>${title}</dt><dd>${value}</dd></div>`);
  };
  if (report) {
    const trace = report.trace?.narrative;
    const code = trace?.decision || trace?.['explanation:accountant'];
    add('Diễn giải điều tra', code === 'ai' && !report.trace?.decision_review?.blocking ? 'ai' : 'fallback',
      code || report.trace?.stop_reason);
  }
  for (const [key,label] of [['rationale_vi','Lý do đề xuất'],['draft_message_vi','Thư nháp']]) {
    const field = plan?.narrative?.[key];
    if (key === 'draft_message_vi' && plan?.revised_by) add(label, 'human');
    else add(label, field?.source, field?.reason);
  }
  return rows.length ? `<details class="rb-sources"><summary>Nguồn từng phần · ${rows.length} mục</summary>
    <dl>${rows.join('')}</dl></details>` : '';
}

function refundEvidence(charges, signed, records, refLinks, duplicate) {
  const targets = signed?.transactions || charges.filter(t => t.remaining_vnd > 0);
  if (!targets.length) return '';
  const payment = t => {
    const key = 'payments:' + t.payment_id;
    return refLinks && records.includes(key) ? refLinks([key]) : esc(t.payment_id);
  };
  const originals = duplicate ? charges.filter(t => !t.excess_vnd) : [];
  return `<div class="rb-charges">${targets.map(t =>
    `<div><b>${duplicate ? 'Lần thu thừa' : 'Lần cần hoàn'}</b>${payment(t)} · ${esc(t.provider_txn_id)}</div>`).join('')}
    ${originals.length ? `<div><b>Thanh toán đơn</b>${originals.map(payment).join(' · ')}</div>` : ''}</div>`;
}

function layout(item, template, keys) {
  const b = item.source === 'ai' && item.board;
  if (!b || b.template !== template || !Array.isArray(b.blocks) || b.blocks.length > keys.length ||
      !Array.isArray(b.refs) || b.refs.length > 2 || !b.refs.every(ref => typeof ref === 'string') ||
      !b.blocks.every(k => keys.includes(k)) || !keys.includes(b.emphasis) ||
      !['direct','cautious'].includes(b.wording)) return {blocks:keys, refs:[]};
  return {blocks:[...new Set([...b.blocks,...keys])], refs:b.refs, emphasis:b.emphasis, cautious:b.wording === 'cautious'};
}
function cells(style, values) {
  return `<dl class="rb-facts">${style.blocks.map(key => {
    const [label,value] = values[key];
    return `<div class="${style.emphasis === key ? 'rb-focus' : ''}"><dt>${label}</dt><dd>${value}</dd></div>`;
  }).join('')}</dl>`;
}
const reasons = {
  COD_NOT_REMITTED:'Đã quá hạn chuyển tiền thu hộ. Chưa khớp khoản ghi có.',
  FALSE_PAYMENT_SUCCESS:'Đơn báo đã thu nhưng cổng chưa xác nhận. Xin biên nhận và đối chiếu sao kê.',
  DUPLICATE_CAPTURE:'Có lần thu trùng. Kiểm tra yêu cầu hoàn đang chờ để tránh hoàn hai lần.',
  CANCEL_NOT_REFUNDED:'Đơn đã hủy. Đối chiếu giao dịch gốc và các lần hoàn trước.',
  PAYOUT_NETTING:'Bảng kê có khoản khấu trừ. Kiểm tra căn cứ tính phạt trong hợp đồng.',
};
const defaults = {
  claim:'Có chênh lệch cần đối chiếu với bảng kê và sao kê.',
  refund:'Kiểm tra giao dịch gốc và các lần hoàn trước khi lập yêu cầu.',
  request_data:'Chưa đủ chứng từ để kết luận. Đối chiếu giao dịch gốc với sao kê.',
  book_correction:'Bút toán lệch chứng từ gốc. Chưa thể kết luận thiếu tiền.',
  chargeback_response:'Đối chiếu thông báo ghi nợ và chứng từ giao hàng.',
  no_action:'Chưa có căn cứ để can thiệp.',
};
// A batch can contain unrelated sale, fee and commission lines. Only link the
// penalty identified by Investigation and the order used in its comparison.
function penaltyProof({report, case:c}, records) {
  if (c.primary_code !== 'PAYOUT_NETTING') return null;
  if (!report?.trace || ['merchant_id','release_id','case_key'].some(k => report[k] && report[k] !== c[k])) {
    return {refs:[]};
  }
  const rows = value => Array.isArray(value) ? value : [];
  const local = (row, prefix) => rows(row?.source_refs).filter(ref => records.includes(ref) && ref.startsWith(prefix));
  const lines = rows(report.trace.counterevidence).filter(row => row?.kind === 'penalty')
    .flatMap(row => local(row, 'settlement_lines:'));
  const tests = rows(report.trace.hypothesis_tests).filter(row => row?.code === c.primary_code);
  const deliveries = tests.filter(row => row.hypothesis === 'late_delivery');
  const delivery = deliveries.length === 1 ? deliveries[0] : null;
  const orders = local(delivery, 'sales_orders:');
  const refs = [...lines,...orders];
  const {actual,promised} = delivery?.comparison || {};
  const minutes = (Date.parse(promised) - Date.parse(actual)) / 60000;
  if (lines.length !== 1 || orders.length !== 1 || delivery?.observed !== 'on_time' ||
      !Number.isFinite(minutes) || minutes < 0) return {refs};
  const early = minutes >= 1 ? 'sớm hơn cam kết ' + Math.floor(minutes) + ' phút' : 'đúng hạn';
  const missing = tests.some(row => row.hypothesis === 'late_handover' && row.observed === 'unknown' &&
    row.applicability !== 'not_applicable' && rows(row.missing_evidence).includes(row.required_evidence?.[0]));
  return {refs, why:'Khách nhận hàng ' + early + '. ' + (missing
    ? 'Chưa có giờ bàn giao cho hãng. Kiểm tra giờ hẹn trong hợp đồng.'
    : 'Cần đối chiếu căn cứ tính phạt.')};
}

export function caseBoard(data, people = [], actor, refLinks, settlementProof) {
  const c = data.case, p = data.proposal, kind = p?.action_kind;
  // A monitored transfer can outlive its draft. Render current observations
  // only, with no action, signature or evidence borrowed from a prior version.
  if (!p && data.status === 'watching' && c.money_state === 'in_transit' && !c.cod_cleared &&
      !c.evidence_hold && !c.refund_balance && day(c.recheck_on) && valid(c.amount_at_stake_vnd)) {
    const records = Object.keys(data.evidence || {});
    const ref = records.find(key=>key.startsWith('cod_shipments:')) || records[0];
    if (!ref) return '';
    return `<section class="rb rb-case rb-wait" aria-label="Theo dõi tiền về">
      <div class="rb-summary"><div><div class="rb-kicker">${icon('clock')} Theo dõi · ${esc(c.case_key)}</div>
      <h3>Kiểm tra lại ${day(c.recheck_on)}</h3><p>Tiền còn trong hạn. Đối chiếu bảng kê và ghi Có vào ngày kiểm tra.</p></div>
      <div class="rb-money"><span>Đang về</span><strong>${money(c.amount_at_stake_vnd)}</strong></div></div>
      <div class="rb-facts">${refLinks ? refLinks([ref]) : esc(ref)}</div></section>`;
  }
  if (!has(cases,kind) || p.policy_stale || c.cod_cleared || c.evidence_hold ||
      ['open','rejected','reopened','resolved','no_action','handed_off','awaiting_response','sent_simulated','approved'].includes(data.status) ||
      c.refund_balance?.status === 'settled' ||
      (kind === 'refund' && c.refund_balance && (c.refund_balance.pending_vnd ||
        c.refund_balance.max_new_request_vnd !== p.recoverable_vnd)) ||
      (p.case_key && p.case_key !== c.case_key) || (p.release_id && p.release_id !== c.release_id) ||
      (p.merchant_id && p.merchant_id !== c.merchant_id)) return '';
  const [template,direct,cautious,label] = cases[kind];
  const style = layout(p,template,['owner','timing','approval','evidence']);
  const wait = template === 'wait', ask = template === 'evidence', refund = template === 'refund';
  const review = day(p.recheck_on || c.recheck_on), due = day(p.deadline || c.deadline);
  const party = c.partner_name || c.partner || 'bộ phận thanh toán';
  const amount = p.amount_basis === 'none' || wait || ask ? c.amount_at_stake_vnd : p.recoverable_vnd;
  const count = p.approval_requirement?.approvers_required;
  // The demo directory gives names and roles only. Permissions are checked on the server.
  const members = role => people.filter(person =>
    (person.roles ? person.roles[c.merchant_id] : person.role) === role);
  const first = members('accountant').find(person => person.account_id === (data.approvals?.[0]?.actor || actor));
  const owners = members('owner');
  const accountant = first?.name || 'Kế toán cửa hàng';
  const owner = owners.length === 1 ? owners[0].name : 'Chủ cửa hàng';
  const sign = count === 0 ? 'Không cần ký' : count === 1 ? accountant :
    count === 2 ? accountant + ' → ' + owner : 'Xác minh quyền duyệt';
  const records = Object.keys(data.evidence || {});
  const preferred = refund ? 'payments:' : c.primary_code === 'PAYOUT_NETTING' ? 'settlement_lines:' : template === 'books' ? 'ar_subledger:' : 'cod_shipments:';
  const matches = records.filter(key => key.startsWith(preferred));
  const chosen = style.refs.filter(key => records.includes(key));
  const penalty = ask || template === 'claim' ? penaltyProof(data, records) : null;
  const linked = !refund && (ask || template === 'claim') && settlementProof;
  const local = linked ? linked.refs.filter(key => records.includes(key)) : [];
  const refs = [...new Set(penalty ? penalty.refs.length ? penalty.refs : local :
    local.length ? local : [...(refund ? matches : chosen),...matches,...chosen,...records])].slice(0,2);
  const charges = (refund || wait && c.refund_balance?.pending_vnd > 0) &&
    refundEvidence(c.payment_roles || [], c.first?.refund_verification, records, refLinks,
    c.primary_code === 'DUPLICATE_CAPTURE');
  const proof = charges || (refund ? 'Xác minh lần thu gốc trước khi ký' :
    refs.length ? (refLinks ? refLinks(refs) : refs.map(esc).join(' · ')) : 'Cần đối chiếu hồ sơ gốc');
  const transit = c.money_state === 'in_transit';
  const why = wait ? transit ? 'Tiền còn trong hạn. Chưa cần liên hệ ' + party + '.' :
    c.refund_balance?.pending_vnd ? 'Đã có yêu cầu hoàn đang chờ. Không lập thêm yêu cầu.' :
      'Kiểm tra lại chứng từ ở mốc theo dõi. Hạn hợp đồng không thay đổi.' :
    template !== 'books' && has(reasons,c.primary_code) ? reasons[c.primary_code] : defaults[kind];
  let title = style.cautious ? cautious : direct;
  if (wait) title = review ? title + ' ' + review.slice(0,5) : 'Chờ chứng từ mới';
  if (ask) title = penalty && (style.cautious || !p.board) ? 'Xác minh căn cứ phạt của ' + party :
    direct + ' ' + party + ' bổ sung chứng từ' + (penalty ? ' tính phạt' : '');
  if (template === 'claim') title += ' ' + party;
  const timing = due || review || (count === 0 ? 'Khi có chứng từ mới' :
    p.deadline_risk ? 'Cần xác minh hạn' : 'Hợp đồng chưa ghi');
  const checked = p.source === 'ai' && p.narrative?.rationale_vi?.source === 'ai' &&
    p.decision_review?.verdict === 'pass' && !p.decision_review.blocking && p.rationale;
  return `<section class="rb rb-case rb-${template}${p.source === 'ai' ? '' : ' rb-rules'}${p.decision_review?.blocking ? ' rb-blocked' : ''}" aria-label="Đề xuất xử lý">
    <div class="rb-summary">
      <div><div class="rb-kicker">${icon(wait ? 'clock' : refund ? 'warn' : 'doc')} ${p.source === 'ai' && p.narrative?.rationale_vi?.source === 'fallback' ? 'AI hỗ trợ · Lý do theo chứng từ' : source(p)} · ${esc(template === 'books' ? 'Sổ kế toán' : c.case_key)}${refund ? ' · Ưu tiên tiền khách' : wait ? ' · Chờ' : ask && !penalty?.why ? ' · Thiếu chứng từ' : ''}</div>
      <h3>${p.decision_review?.blocking ? 'Tạm dừng ký · ' : data.status === 'awaiting_confirmation' ? 'Bản nháp · ' : ''}${esc(title)}</h3>
      <p>${checked ? agentText(checked) : esc(penalty?.why || (local.length && linked.why) || why)}</p></div>
      <div class="rb-money">${ask || wait && c.refund_balance?.pending_vnd
        ? `<small>${penalty ? 'Đã bị trừ' : ask ? label : 'Đang chờ'} ${money(wait ? c.refund_balance.pending_vnd : amount)}</small>
           <span>${ask ? 'Yêu cầu thanh toán' : 'Được đề nghị thêm'}</span><strong>${money(p.recoverable_vnd)}</strong>`
        : `<span>${wait && !transit ? 'Đang theo dõi' : refund && c.primary_code === 'DUPLICATE_CAPTURE' ? 'Hoàn theo lần thu thừa' : label}</span><strong>${valid(amount) ? money(amount) : 'Chưa rõ'}</strong>`}</div>
    </div>
    ${cells(style,{
      owner:['Phụ trách',esc(has(teams,p.workflow_owner) ? teams[p.workflow_owner] : accountant)],
      timing:[due ? 'Hạn phản hồi' : review ? 'Kiểm tra lại' : 'Hạn phản hồi',timing],
      approval:[count === 2 && p.approval_requirement.reason === 'books_change' ? 'Duyệt · Có sửa sổ' : 'Duyệt',esc(sign)],
      evidence:[charges ? 'Giao dịch đối chiếu' : 'Căn cứ',proof],
    })}
  </section>`;
}

export function approvalBoard(item) {
  if (!item.owner_name || !has(cases,item.next_action)) return '';
  const refs = (item.evidence_refs || []).flatMap(group => group.refs).filter(Boolean);
  return caseBoard({case:{...item,amount_at_stake_vnd:item.amount_under_review_vnd ?? item.amount_vnd},
    proposal:{...item,action_kind:item.next_action,recoverable_vnd:item.amount_vnd,
      approval_requirement:{approvers_required:2,reason:item.reason}},evidence:Object.fromEntries(refs.map(key => [key,true]))},
    [{roles:{[item.merchant_id]:'accountant'},name:item.first.name,account_id:item.first.actor},
     {roles:{[item.merchant_id]:'owner'},name:item.owner_name}],item.first.actor);
}

function bankPanel(item) {
  const f = item.focus_segment, bank = item.vpbank || item.vpbank_alternative;
  if (!f || !bank || bank.channel !== item.channel || bank.partner !== f.partner || bank.method !== f.method ||
      f.method === 'CASH' || f.partner === 'VPBANK')
    return '';
  const impact = bankImpact(bank);
  return `<div class="rb-bank"><div class="rb-kicker">${icon('channels')} Nếu dùng VPBank · ${esc(bank.product)}</div>
    ${impact || `<h4>Cần xác nhận mức phí</h4><p>${esc(bank.comparison)}</p>`}
    ${bankReference(bank,'fees')}</div>${bankReference(bank,'calculator')}`;
}

export function channelBoard(item,label,nextStep='',suggestions=[]) {
  const rows = issueRows(item);
  if (!rows.length) return '';
  const rates = bankPanel(item);
  const issues = rows.map(row => channelIssue(row,label,row === item ? nextStep : '',item.segments,suggestions)).join('');
  const review = keepReview(item);
  return (item.keep_review?.customer_money ? review + issues : issues + review) +
    (rates ? `<details class="rb-details"><summary>Biểu phí tham khảo · ${esc(label)}</summary>${rates}</details>` : '');
}

// These links are only for accounting. A related issue may use a different
// partner and different orders from the channel's primary recommendation.
function affectedOrders(segments, plan, trial) {
  if (!plan?.code || !trial) return '';
  const matches = (segments || []).filter(s => s.channel === plan.channel && s.method === plan.method &&
    s.partner === plan.partner).flatMap(s => s.signals || [s.signal]).filter(s => s?.code === plan.code &&
      ['dimension','affected','amount_vnd','total','events'].every(k => s[k] === trial[k]));
  if (matches.length !== 1) return '';
  const signal = matches[0], orders = signal.order_refs;
  if (!Array.isArray(orders) || !orders.length || new Set(orders).size !== signal.affected ||
      orders.some(id => typeof id !== 'string' || !id)) return '';
  const links = orders.map(id => `<button type="button" class="ip-order" data-action="order-info:${esc(id)}">${esc(id)} ${icon('arrow')}</button>`).join('');
  const batches = signal.batch_ids?.length ? `<small>Lô đối soát · ${signal.batch_ids.map(esc).join(', ')}</small>` : '';
  return `<details class="ip-affected" ${orders.length <= 4 ? 'open' : ''}><summary>${orders.length} đơn cần đối chiếu</summary>
    <div>${links}</div>${batches}</details>`;
}

function channelIssue(item,label,nextStep,segments,suggestions) {
  const m = item.metrics || {}, match = m.match_rate, fee = m.effective_fee_bps, f = item.focus_segment;
  const scope = [label,segmentName(item)].filter(Boolean).join(' · ');
  const plan = verifiedPlan(item);
  const trial = item.process_trial;
  const observed = (!plan || plan.code) && trial && trial.partner === f?.partner && trial.method === f?.method &&
    (!trial.channel || trial.channel === item.channel) && valid(trial.amount_vnd) &&
    valid(trial.affected) && valid(trial.total) && trial.affected > 0 && trial.affected <= trial.total;
  const gap = m.open_shortfall_vnd?.value, excess = m.open_excess_vnd?.value;
  const task = item.review_priorities?.find(t=>t.channel===item.channel && t.partner===f?.partner &&
    t.method===f?.method && t.kind==='shortfall' && t.amount_vnd===gap);
  const count = valid(task?.affected) && task.affected > 0 ? task.affected+' đơn còn thiếu ' : 'Còn thiếu ';
  const issue = (observed && trialFigure(trial,plan?.current_title)) ||
    (plan ? '' : excess > 0 ? 'Thu thừa sau phí '+money(excess) : gap > 0 ? count+money(gap) : '');
  const bank = item.vpbank || item.vpbank_alternative;
  const days = m.settlement_business_days?.value ?? (bank && bank.channel===item.channel &&
    bank.partner===f?.partner && bank.method===f?.method ? bank.incumbent_settlement_days?.value : null);
  const facts = [];
  if (observed && plan?.code) {
    facts.push(['Đơn bị ảnh hưởng',(trial.affected / trial.total).toLocaleString('vi-VN',{style:'percent',maximumFractionDigits:1})]);
    if (valid(trial.events) && trial.events && trial.event_unit) facts.push(['Lặp lại',trial.events+' '+trial.event_unit]);
  } else if (valid(match?.numerator) && valid(match.denominator) && match.denominator>0) {
    facts.push(['Nhận đủ tiền · '+Math.round(100*match.numerator/match.denominator)+'%',match.numerator+'/'+match.denominator+' đơn']);
  }
  if (!plan && Number.isFinite(fee?.value))
    facts.push([valid(fee.numerator) ? 'Phí · '+rate(Math.round(fee.value)) : 'Phí đã trả',valid(fee.numerator) ? money(fee.numerator) : rate(fee.value)]);
  if (!plan && Number.isFinite(days)) facts.push(['Tiền về',days.toLocaleString('vi-VN')+' ngày làm việc']);
  if (!facts.length && valid(m.order_count?.value)) facts.push(['Đơn trong nhóm',m.order_count.value]);
  if (valid(m.sales_revenue_vnd?.value)) facts.push(['Doanh thu nhóm',money(m.sales_revenue_vnd.value)]);
  return `<section class="rb rb-channel oc-opportunity"${planAttributes(plan)}><div class="rb-main">
    <div class="rb-kicker">${icon('doc')} Đối soát · ${esc(scope)}</div>
    ${currentState(plan,issue)}
    ${affectedOrders(segments,plan,trial)}
    ${facts.length ? `<dl class="rb-facts">${facts.map(([k,v])=>`<div><dt${k==='Tiền về'?' title="Trung vị thời gian tiền về"':''}>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>` : ''}
    ${channelSummary(item)}${nextStep}
  </div>
  ${plan ? proposal(plan,true) : item.decision === 'keep' ? '' :
    `<div class="rb-improve oc-unavailable"><div class="rb-kicker">${icon('info')} Chưa có đề xuất</div>
      ${blockedReason(item) ? `<p>${esc(blockedReason(item))}</p>` : ''}</div>`}
  ${plan ? sendControl(suggestionFor(suggestions,plan,item.decision)) : ''}
  </section>`;
}

const buckets = {'0-5':'0–5 ngày','6-20':'6–20 ngày','>20':'Trên 20 ngày',unknown:'Chưa rõ hạn'};
function ageing(rows) {
  const segments = rows.flatMap(r => r.ageing || r.segments || []);
  const totals = key => Object.keys(buckets).map(b => segments.length && segments.every(s => valid(s[key]?.[b])) ?
    segments.reduce((sum,s) => sum + s[key][b],0) : null);
  return [totals('shortfall_ageing_vnd'),totals('excess_ageing_vnd')];
}

export function channelAge(item,label) {
  if (!item || item.stale || item.freshness === 'needs_recheck') return '';
  const [short,excess] = ageing([item]);
  if (![...short,...excess].some(v => v > 0)) return '';
  const rows = Object.values(buckets).map((name,i) =>
    `<div><span>${name}</span><b>${money(short[i])}</b><small>Thừa ${money(excess[i])}</small></div>`);
  return `<details class="rb-details rb-breakdown"><summary>Tuổi khoản thiếu và thu thừa · Toàn kênh ${esc(label)}</summary>
    <div class="rb-age">${rows.join('')}</div><p>Tính theo ngày làm việc sau ân hạn. Thu thừa sau phí cần đối chiếu với giao dịch gốc.</p></details>`;
}

export function portfolio(rows, total, timing = '') {
  const current = rows.filter(r => !r.stale && r.freshness !== 'needs_recheck');
  if (!current.length) return timing;
  const complete = current.length === total && new Set(current.map(r => r.channel)).size === total;
  const [short,excess] = ageing(current);
  const available = complete && current.every(r => (r.ageing || r.segments)?.length) && [...short,...excess].every(valid);
  const title = complete ? `Đã đối chiếu ${total} kênh` : 'Chưa đủ dữ liệu cho toàn cửa hàng';
  return `<section class="rb rb-store"><div class="rb-kicker">${icon('channels')} Toàn cửa hàng · Tuổi khoản thiếu</div>
    <h3>${title}</h3>
    ${timing}
    ${timing ? '<details class="rb-totals"><summary>Tổng khoản thiếu và thu thừa</summary>' : ''}
    ${available ? `<div class="rb-age">${Object.values(buckets).map((label,i) =>
      `<div><span>${label}</span><b>${money(short[i])}</b>${excess[i] > 0 ? `<small>Thừa ${money(excess[i])}</small>` : ''}</div>`).join('')}</div>
    <small>Tính theo ngày làm việc từ cuối ân hạn.${excess.some(v => v > 0) ? ' Thu thừa sau phí chưa phải số cần hoàn.' : ''}</small>` :
      '<p>Chưa đủ dữ liệu để chia tuổi khoản thiếu.</p>'}${timing ? '</details>' : ''}</section>`;
}
