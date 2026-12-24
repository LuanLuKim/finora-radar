
import { channelAge } from '../components/recommendation-board.js';
import { blockedReason, keepReview, planFees } from '../components/verified-plan.js';
import { agentList, planText } from '../components/agent-text.js';
import { bankReference } from '../components/bank-reference.js';
import { overview, analysisCard, financialEvidence, issueKey, scope } from './owner-opportunities.js';
import { improvements, opportunities, costComparison } from './owner-improvement.js';
import { segmentName } from './owner-impact.js';
import { badge, card, date, decisions, empty, esc, head, icon, rate } from './owner-ui.js';
import { matchingSummary, timingSummary } from './owner-timing.js';
import { comparableProduct, observedRails, quoteForm, railEvidence } from './owner-comparison.js';

export function trialPlan(item, label, shop, metrics, choice) {
  const metric = metrics.channels.find(m=>m.channel===item.channel);
  const analyses = improvements(metric,item).filter(a=>a.selectable);
  const decision = choice ?? item.selected ?? analyses.find(a=>a.plan)?.decision;
  if (!Object.hasOwn(decisions, decision) || !item.options?.includes(decision)) return '';
  const analysis = analyses.find(a=>a.decision===decision);
  const plan = analysis?.plan;
  const note = [shop,analysis ? scope(metric,analysis) : label,date(metrics.start)+' – '+date(metrics.end),
    decisions[decision],plan?.current_title,plan?.code && analysis.title,plan?.current,plan?.current_effect,plan?.title,plan?.owner,plan?.impact,plan?.comparison,
    plan?.tradeoff,planFees(plan),plan?.measure,plan?.vpbank].filter(Boolean).join('\n');
  return `<div class="oc-trial">
    <h2>${esc(decisions[decision])}</h2>
    ${plan ? `<p>${esc(scope(metric,analysis))} · ${planText(plan,'title')}</p><p>${planText(plan,'measure')}</p>` : ''}
    <button type="button" class="ow-link" data-copy-request="${esc(note)}">${icon('doc')} Sao chép lựa chọn</button>
    <div class="oc-copy" role="status"></div>
  </div>`;
}

function publishedRates(row) {
  const terms = row.public_terms;
  const kind = {CARD: 'tariff', VIETQR: 'promotion'}[row.method];
  if (!kind || !comparableProduct(row) || terms?.kind !== kind || typeof terms.url !== 'string' ||
      !terms.url.startsWith('https://www.vpbank.com.vn/') || !Array.isArray(terms.notes) || !terms.notes.length) return '';
  return `<details class="oc-quote"><summary>${esc(terms.title)} · Tham khảo ${icon('down')}</summary>
    ${terms.notes.map(note=>`<p>${esc(note)}</p>`).join('')}
    <p><a href="${esc(terms.url)}" target="_blank" rel="noopener noreferrer">Xem công bố của VPBank ↗</a></p>
    <small>Cần xác nhận mức hiện hành cho cửa hàng. Khi thử báo giá, cộng phí cố định, phí xử lý và thuế cùng kỳ vào chi phí thêm.</small>
  </details>`;
}

export function compareProviders(metric) {
  const byMethod = new Map();
  for (const rail of metric.rails || []) {
    const fee = rail.metrics?.effective_fee_bps;
    if (!rail.partner || rail.partner==='unknown' || !rail.method || ['unknown','ESCROW','CASH'].includes(rail.method) ||
        fee?.basis!=='observed' || !(fee.sample_size>0 && fee.denominator>0) || !Number.isFinite(fee.value)) continue;
    if (!byMethod.has(rail.method)) byMethod.set(rail.method,new Map());
    byMethod.get(rail.method).set(rail.partner,rail);
  }
  const groups = [...byMethod.values()].filter(group=>group.size>1);
  if (!groups.length) return '';
  return `<details class="oc-more oc-peers"><summary>So sánh thêm các đối tác đang dùng ${icon('chevron')}</summary>
    <p class="ow-sub">Chỉ so cùng cách thu trong kỳ. Số giao dịch và cơ cấu đơn có thể khác nhau.</p>
    ${groups.map(group=>`<dl class="oc-sample">${[...group.values()].map(rail=>{
      const fee = rail.metrics.effective_fee_bps, days = rail.metrics.settlement_business_days;
      const delay = days?.sample_size && Number.isFinite(days.value) ? ' · Trung vị '+days.value+' ngày làm việc' : '';
      return `<dt>${esc(segmentName({focus_segment:rail}))}</dt><dd>${rate(fee.value)} · ${fee.sample_size} giao dịch${delay}</dd>`;
    }).join('')}</dl>`).join('')}
  </details>`;
}

function alternative(item, metric) {
  const focus = item.focus_segment;
  const primary = item.vpbank;
  const rows = item.vpbank_comparisons ?? (primary ? [primary] : []);
  const same = row => focus && row.method === focus.method && row.partner === focus.partner;
  const cash = focus?.method === 'CASH';
  const details = rows.filter(row => !row.channel || row.channel === item.channel).sort((a,b)=>Number(!!same(b))-Number(!!same(a))).map(row => {
    const fee = row.incumbent_fee_bps;
    const days = row.incumbent_settlement_days;
    const observed = [Number.isFinite(fee?.value) && Number.isInteger(fee.sample_size) && `Phí ${rate(fee.value)} trên ${fee.sample_size} giao dịch`,
      Number.isFinite(days?.value) && Number.isInteger(days.sample_size) && `tiền về sau ${days.value} ngày làm việc (trung vị ${days.sample_size} đơn)`]
      .filter(Boolean).join(' · ');
    const mixed = row.break_even?.scope === 'channel_product';
    const conditions = Array.isArray(row.when_better) ? row.when_better.join(' ') : row.when_better;
    const sources = (row.sources ?? []).map(s => typeof s === 'string' ? s : `${s.path} (${s.observed_on})`);
    const rail = segmentName({focus_segment:row});
    const railIndex = metric.rails?.findIndex(r => r.method === row.method && r.partner === row.partner) ?? -1;
    const cohort = metric.rails?.[railIndex];
    const count = Number.isInteger(row.order_count) ? ` · ${row.order_count} đơn` : '';
    const title = [rail + count, row.product].filter(Boolean).join(' ↔ ');
    return `<details class="oc-rail">
      <summary>${esc(title)}${icon('chevron')}</summary>
      ${cohort ? railEvidence(cohort) : observed ? `<p><b>Nhóm hiện tại</b> · ${esc(observed)}</p>` : ''}
      <p>${esc(row.comparison)}</p>
      ${conditions ? `<p><b>Điều kiện so sánh</b> ${esc(conditions)}</p>` : ''}
      ${mixed ? `<p>Phí hợp đồng chung ${rate(row.break_even.percent*100)} của ${row.break_even.count} đơn thuộc các nhóm có thể so với ${esc(row.product)}. Mức này gộp nhiều nhóm, chưa phải báo giá riêng.</p>` : ''}
      ${Object.hasOwn(row,'fee_reference') || !row.public_terms ? bankReference(row) : publishedRates(row)}
      ${quoteForm(cohort, row, railIndex)}
      <small>${sources.map(esc).join(' · ')}</small>
    </details>`;
  }).join('');
  const additional = observedRails(metric, rows);
  if (!details && !cash) return card('Biểu phí VPBank tham khảo', empty('Chưa có biểu phí tương ứng cho kênh này.')) + additional;
  return `<section class="ow-card ow-bank oc-alt">
    <div class="ow-section"><h2>Biểu phí VPBank tham khảo</h2>${badge('Chưa có báo giá riêng')}</div>
    ${cash ? `<p><b>Tiền mặt · ${esc(item.metrics?.order_count?.value)} đơn</b> · Cửa hàng tự thu tiền. Không so với dịch vụ số.</p>` : ''}
    ${details ? '<p class="ow-sub">Phí và thời gian tiền về của VPBank chưa được xác nhận cho cửa hàng.</p>' : ''}
    ${details}
    ${compareProviders(metric)}
  </section>` + additional;
}

function preferences(item, label) {
  // Keep the original indices for the owner context command.
  const ordered = item.questions.map((question, index) => ({ question, index }))
    .sort((a, b) => Number(b.question.field === 'goal') - Number(a.question.field === 'goal'));
  const fields = ordered.map(({ question, index }) => `
    <label class="ow-field">${esc(question.label)}
      <select name="answer-${index}">
        ${question.choices.some(choice => choice.value === null) ? '' : `<option value="" ${question.answer != null ? 'disabled' : ''}>Chưa xác nhận</option>`}
        ${question.choices.map((choice, option) => `<option value="${option}" ${choice.value === question.answer ? 'selected' : ''}>${esc(choice.label)}</option>`).join('')}
      </select>
    </label>`);
  return `<section class="ow-card oc-options">
    <div class="ow-section"><h2>Ưu tiên của cửa hàng</h2>${badge(label)}</div>
    <form id="ow-context">
      ${fields[0] || ''}
      ${fields.length > 1 ? `<details class="oc-constraints"><summary>Điều kiện có thể thay đổi${icon('chevron')}</summary>
        <div class="oc-fields">${fields.slice(1).join('')}</div></details>` : ''}
      <button class="ow-btn" ${!item.questions.length ? 'disabled' : ''}>Cập nhật đề xuất</button>
    </form>
    <details class="oc-more">
      <summary>Điều Finora không biết${icon('chevron')}</summary>
      <p class="ow-foot">Chi phí chuyển đổi và khả năng đối chiếu từng giao dịch cần được xác nhận riêng.</p>
      ${agentList(item.questions_for_owner)}
    </details>
  </section>`;
}

function strategy(item, label) {
  const preference = item.selected || (item.options.includes(item.decision) ? item.decision : '');
  return `<section class="ow-card oc-strategy">
    <header class="ow-section"><h2>Quyết định của bạn</h2></header>
    <form id="ow-strategy">
      ${item.selected ? badge(`Đã chọn: ${decisions[item.selected]}`, 'green') : ''}
      <label class="ow-field">Chiến lược cho ${esc(label)}
        <select name="decision" required ${item.options.length ? '' : 'disabled'}>
          <option value="">${item.options.length ? 'Chọn một chiến lược' : 'Cần cập nhật đề xuất'}</option>
          ${item.options.map(value => `<option value="${esc(value)}" ${value === preference ? 'selected' : ''}>${esc(decisions[value] || value)}</option>`).join('')}
        </select>
      </label>
      <p class="ow-sub">Lựa chọn chỉ được lưu trong Finora. Kênh thu và dịch vụ hiện tại vẫn giữ nguyên.</p>
      <button class="ow-btn primary" ${item.options.length ? '' : 'disabled'}>Lưu chiến lược${icon('check')}</button>
    </form>
  </section>`;
}


export function preferredChannel(metrics, recs, key) {
  return metrics.channels.find(channel=>channel.channel===key) ||
    opportunities(metrics,recs)[0]?.metric || metrics.channels[0];
}

export function prevention(metrics, recs, key, shopName, view = 'overview', requestedIssue = '') {
  const metric = preferredChannel(metrics, recs, key);
  if (view === 'overview' || !metric || metric.channel !== key)
    return overview(metrics, recs, shopName);
  const back = `<a class="ow-link oo-back" href="#owner-prevention">${icon('arrow')} Tất cả phương án</a>`;
  const title = 'Phân tích và cải tiến · ' + metric.label;
  const heading = back + head(title, `${shopName} · ${date(metrics.start)} – ${date(metrics.end)}`);
  const item = recs.items.find(row => row.channel === metric.channel);
  const fold = (id, title, content) => content ? `<details class="ow-card oc-fold" data-section="${id}">
    <summary>${title} ${icon('chevron')}</summary>${content}</details>` : '';
  let plan;
  if (!item || item.stale || item.freshness === 'needs_recheck') {
    plan = card('Chưa có đề xuất hiện hành', empty(item?.stale
      ? 'Dữ liệu đã thay đổi. Tải lại trước khi chọn chiến lược.'
      : 'Chưa đủ dữ liệu để đưa ra đề xuất cho kênh này.')) + observedRails(metric, []);
  } else {

    const analyses = improvements(metric,item);
    const selectable = analyses.filter(a=>a.selectable);
    const choices = new Set(['keep',...selectable.map(a=>a.decision)]);
    const options = (item.options || []).filter(option=>choices.has(option));
    const strategyItem = {...item, options, selected:options.includes(item.selected) ? item.selected : null,
      decision:selectable.find(a=>a.plan)?.decision};
    const decision = selectable.length && strategyItem.options.length
      ? `<div class="ow-stack">${strategy(strategyItem,metric.label)}
        <div id="oc-trial">${trialPlan(item,metric.label,shopName,metrics,strategyItem.selected || strategyItem.decision || '')}</div></div>` : '';
    const settings = `<div class="oc-decision">${preferences(item,metric.label)}${decision}</div>`;
    const timing = timingSummary([metric]) + channelAge(item, metric.label);
    // Open the requested issue first without changing the channel's strategy.
    const requested = requestedIssue && analyses.find(a => issueKey(a.plan) === requestedIssue);
    if (requested) analyses.unshift(...analyses.splice(analyses.indexOf(requested),1));
    const boards = analyses.map(analysis=>analysisCard(metric,analysis,recs)+financialEvidence(metric,analysis,item)).join('');
    // A fee scenario compares the same observed payments once, even when several
    // independent causes affect those payments. It never replaces a remedy.
    const rails = new Set(analyses.map(a=>a.rail).filter(Boolean));
    const fees = [...rails].map(rail=>costComparison(item,rail)).join('');
    // The owner's own limits can leave no option. Say which way out exists.
    const review = blockedReason(item) ? card('Chưa có lựa chọn phù hợp',empty(blockedReason(item))) : keepReview(item);
    // Money that may belong to a customer comes before any plan for the shop.
    const first = review && item.keep_review?.customer_money;
    plan = ((first ? review + boards : boards + review) || card('Chưa có cải tiến đủ căn cứ',empty('Chưa có đề xuất cho kênh này.')))
      + fold('decision',decision ? 'Mục tiêu và lựa chọn của cửa hàng' : 'Ưu tiên của cửa hàng',settings)
      + fold('timing','Lịch tiền về và các khoản quá hạn',timing)
      + fold('compare','Biểu phí và so sánh theo phương thức',fees + alternative(item,metric));
  }
  // A new financial release can retire an opportunity while its earlier trial is still being measured.
  plan += fold('tracking','So sánh trước và sau cải tiến','<div data-strategy-tracking></div>');
  const reminders = recs.reminders?.length ? `<details class="ow-card wm-box" open>
    <summary>Ghi nhớ khi chọn phương án · ${esc(shopName)}</summary>
    ${recs.reminders.map(row => `<div><p>${esc(row.statement)}</p><small class="wm-help">Đã xác nhận bởi ${esc(row.confirmed_by)}${row.valid_to ? ' · Đến ' + date(row.valid_to.slice(0, 10)) : ''}</small></div>`).join('')}
    <p class="wm-help">Ghi nhớ để bạn tham khảo. Chọn mục tiêu trong Ưu tiên của cửa hàng để thay đổi đề xuất.</p>
  </details>` : '';
  return heading + reminders + `<div class="ow-split oc-view"><div class="ow-stack" id="oc-plan">${matchingSummary(metric)}${plan}</div></div>`;
}
