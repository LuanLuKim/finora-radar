import { esc, icon, money, paymentLabel, rate, decisions } from './owner-ui.js';
import { issueRows, trialFigure, verifiedPlan } from '../components/verified-plan.js';
import { bankReference, feeScenario, lowestFee } from '../components/bank-reference.js';

const short = 'merchant_cash_shortfall';
const excess = 'merchant_cash_excess';
const valid = n => Number.isSafeInteger(n) && n >= 0;
const positive = n => valid(n) && n > 0;
const same = (a,b) => a?.method === b?.method && a?.partner === b?.partner;

function recurring(signal, rail, item, rows) {
  const dimension = signal?.dimension;
  if (typeof signal?.code !== 'string' || !signal.code.trim() ||
      !positive(signal.amount_vnd) || !positive(signal.events) || signal.events < 2 ||
      !positive(signal.affected) || signal.affected < 2 || !signal.event_unit) return null;
  const total = rail.metrics?.order_count?.value ?? signal.total;
  if (!positive(total) || signal.affected > total || (signal.total != null && signal.total !== total)) return null;
  const incidents = signal.events+' '+signal.event_unit;
  const amount = signal.amount_vnd;
  const percentage = (signal.affected / total).toLocaleString('vi-VN',{style:'percent',maximumFractionDigits:1});
  const matches = trial => trial?.code === signal.code && same(trial,rail) &&
    (!trial.channel || trial.channel === item.channel) && trial.total === total &&
    ['affected','events','event_unit','amount_vnd','dimension'].every(k => trial[k] === signal[k]);
  const review = rail.causes && rows.find(row => row.decision === 'process_change' &&
    matches(row.process_trial) && verifiedPlan(row));
  const plan = verifiedPlan(review);
  const title = trialFigure({...signal,total},plan?.current_title);
  if (title === null) return null;
  return {rail, signal, amount, decision:'process_change', priority:dimension===short || dimension===excess ? 0 : 2,
    title, incidents, percentage, selectable:matches(item.process_trial), review, plan};
}

function late(rail) {
  const t = rail.timing;
  if (!t || !positive(t.late_events) || t.late_events < 2 || !positive(t.first_late_orders) ||
      t.first_late_orders < 2 || !positive(t.due_orders) || t.first_late_orders > t.due_orders) return null;
  return {rail, priority:1, amount:0, incidents:t.late_events+' đợt trễ',
    title:`${t.first_late_orders}/${t.due_orders} đơn có tiền về trễ`};
}

// A public tariff alone does not establish a net improvement. The channel review has already
// checked the release, permission, service equivalence and exit constraints.
function economic(item, metric) {
  const choices = (item.alternatives || []).filter(a => ['change_provider','add','drop'].includes(a.decision) &&
    a.eligible === true && a.basis === 'owner_scenario' && valid(a.cost_vnd) && positive(a.benefit_vnd) &&
    positive(a.net_benefit_vnd) && a.net_benefit_vnd === a.benefit_vnd-a.cost_vnd &&
    (!item.options?.length || item.options.includes(a.decision)) &&
    (a.decision !== 'change_provider' || a.from_partner && a.to_partner && a.from_partner !== a.to_partner &&
      positive(a.count) && metric.rails?.some(r=>r.method===a.method && r.partner===a.from_partner)));
  const focus = metric.rails?.find(r => same(r,item.focus_segment));
  // The review picks one strategy. Each other eligible scenario stays a separate
  // set of figures for the owner's manual comparison, even if amounts tie.
  return choices.map(scenario => {
    const {decision, net_benefit_vnd:amount} = scenario;
    const scoped = decision === item.decision && focus && (decision !== 'change_provider' ||
      scenario.method === focus.method && scenario.from_partner === focus.partner);
    const label = decision === 'change_provider' ?
      `${paymentLabel(scenario.from_partner,'partner')} → ${paymentLabel(scenario.to_partner,'partner')}` : decisions[decision];
    return {priority:0, decision, amount, selectable:true, scenario,
      plan:scoped ? verifiedPlan(item) : null, group:scoped ? focus : null,
      title:'Lợi ích ròng ước tính '+money(amount)+' · '+label};
  });
}

export function improvements(metric, item) {
  if (!item || item.stale || item.freshness==='needs_recheck' || item.channel !== metric?.channel) return [];
  const result = economic(item,metric);
  const allowed = item.questions?.find(q=>q.field==='allow_process_changes')?.answer !== false;
  if (allowed && item.allow_process_suggestions !== false) {
    const rails = metric.rails || [];
    const rows = issueRows(item);
    for (const rail of rails) {
      if (!rail.method || !rail.partner || [rail.method,rail.partner].includes('unknown')) continue;
      for (const cause of rail.causes || []) result.push(recurring(cause,rail,item,rows));
      result.push(late(rail));
    }
    // Retain manual choices for releases without a C02 cause breakdown.
    const trial = item.process_trial;
    if (trial?.method && trial.partner && (!trial.channel || trial.channel===item.channel)) {
      const rail = rails.find(r=>same(r,trial));
      if (!rail?.causes && (rail || !rails.length)) result.push(recurring(trial,rail ||
        {method:trial.method, partner:trial.partner, metrics:same(item.focus_segment,trial) ? item.metrics : {}},item));
    }
  }
  return result.filter(Boolean).sort((a,b)=>
    Number(!!b.plan)-Number(!!a.plan) ||
    a.priority-b.priority || b.amount-a.amount || (b.signal?.events || 0)-(a.signal?.events || 0));
}

export function opportunities(metrics, recs) {
  return metrics.channels.flatMap(metric=>{
    const item = recs.items.find(r=>r.channel===metric.channel);
    const analyses = improvements(metric,item);
    return analyses.length ? [{metric,item,analyses}] : [];
  }).sort((a,b)=>Number(!!b.analyses[0].plan)-Number(!!a.analyses[0].plan) ||
    a.analyses[0].priority-b.analyses[0].priority || b.analyses[0].amount-a.analyses[0].amount);
}

export function financialFacts(analysis) {
  const t = analysis.rail?.timing;
  const facts = [];
  const sales = (analysis.rail || analysis.group)?.metrics?.sales_revenue_vnd?.value;
  if (valid(sales)) facts.push(['Doanh thu nhóm',money(sales)]);
  if (analysis.incidents) facts.push(['Lặp lại',analysis.incidents.replace('lô đối soát','lô thanh toán')]);
  if (analysis.signal && (analysis.signal.dimension !== short || !positive(t?.due_orders))) {
    facts.push(['Đơn bị ảnh hưởng',analysis.percentage]);
  } else if (positive(t?.due_orders)) {
    for (const [label,count] of [['Có tiền đúng hạn',t.first_on_time_orders],['Nhận đủ đúng hạn',t.full_on_time_orders]]) {
      if (valid(count) && count<=t.due_orders) facts.push([label, count+'/'+t.due_orders+' đơn']);
    }
  }
  return facts;
}

// A tariff is secondary context on the same card rail, never a reason to
// create a suggestion or to add fee savings to missing receipts.
export function costComparison(item, rail) {
  if (rail?.method!=='CARD' || item.questions?.some(q=>q.field==='allow_provider_change' && q.answer===false)) return '';
  const bank = [item.vpbank,...(item.vpbank_comparisons || [])].find(b=>b?.channel===item.channel && same(b,rail));
  const sample = bank && feeScenario(bank);
  const fee = rail.metrics?.effective_fee_bps;
  if (!sample || fee?.basis!=='observed' || sample.paid!==fee.numerator || sample.count!==fee.sample_size || sample.volume!==fee.denominator) return '';
  const winners = lowestFee(sample);
  if (!winners.length || winners.includes('current')) return '';

  const card = winners.map(w=>w==='napas' ? 'thẻ ghi nợ Napas' : 'thẻ quốc tế').join(' hoặc ');
  const [low,high] = winners.includes('napas') ? [sample.napas,sample.napas] : sample.other;
  const range = (a,b)=> a===b ? money(a) : money(a)+'–'+money(b);
  const limit = bank.fee_reference.scope==='web_card' ? ' · Dưới 10.000 giao dịch/tháng' : '';
  return `<section class="rb rb-channel oc-cost-comparison" aria-label="So sánh phí thanh toán thẻ">
    <div class="rb-main">
      <div class="rb-kicker">${icon('channels')} Phí thẻ hiện tại · ${esc(paymentLabel(rail.partner,'partner'))}</div>
      <h3>Đã trả ${money(sample.paid)} tiền phí</h3>
      <p>${sample.count} giao dịch · ${money(sample.volume)} · Phí thực tế ${rate(Math.round(sample.paid/sample.volume*10000))}</p>
    </div>
    <div class="rb-bank oc-fee">
      <div class="rb-kicker">${icon('channels')} Nếu dùng VPBank · ${esc(bank.product)}</div>
      <h4>Phí có thể giảm ${range(sample.paid-high,sample.paid-low)}</h4>
      <p>Phí còn <strong>${range(low,high)}</strong> nếu cả ${sample.count} giao dịch dùng ${card} tại Việt Nam.</p>
      <p class="vp-limit">Ước tính${limit}. Chưa tính thuế, phí định kỳ và chuyển đổi.</p>
    </div>
    ${bankReference(bank,'calculator')}
  </section>`;
}
