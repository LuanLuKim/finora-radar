
import { esc, icon, date, decisions, head, money, card, empty } from './owner-ui.js';
import { segmentName } from './owner-impact.js';
import { opportunities, financialFacts } from './owner-improvement.js';
import { approvedRationale, channelSummary, currentState, keepReview, planAttributes, proposal, ruleLabel } from '../components/verified-plan.js';
import { agentText } from '../components/agent-text.js';
import { byline, ownerQuestion, suggestionFor } from '../components/improvement-suggestions.js';

const detail = row => `#owner-prevention/${encodeURIComponent(row.channel)}/plan`;
export const issueKey = plan => plan ? [plan.method,plan.partner,plan.code || 'channel'].map(encodeURIComponent).join('/') : '';
export const scope = (metric, analysis) => [metric.label,
  segmentName({channel:metric.channel,focus_segment:analysis?.rail || analysis?.group})].filter(Boolean).join(' · ');

// Pair each observed issue only with the remedy and outcome from its own analysis.
export function analysisCard(metric, analysis, recs, link = '') {
  const facts = financialFacts(analysis);
  const { plan } = analysis;
  const entry = suggestionFor(recs.suggestions,plan,analysis.decision);
  const compact = !!(link && plan);
  const books = analysis.signal?.dimension === 'accounting_adjustment';
  const item = recs.items.find(row => row.channel === metric.channel);
  const evidence = `${facts.length ? `<dl class="rb-facts">${facts.map(([name,value])=>
    `<div><dt>${esc(name)}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>` : ''}${channelSummary(item)}`;
  const linkToPlan = link ? `<a href="${esc(link)}" class="ow-link oc-plan-link">Xem phân tích ${icon('arrow')}</a>` : '';
  const seen = entry?.sent && !entry.sent.seen_at ? `<button type="button" class="ow-btn" data-ow="seen-suggestion"
    data-suggest-seen="${esc(entry.id)}">${icon('check')} Đánh dấu đã xem</button>` : '';
  return `<section class="rb rb-channel oc-opportunity${compact ? ' od-decision' : ''}"${planAttributes(plan)}>
    ${byline(entry)}
    ${plan ? `<header class="od-heading"><div class="rb-kicker">${icon('shop')} ${esc(scope(metric,analysis))}</div>
      <h2>${esc(ownerQuestion(plan,analysis.decision))}</h2></header>` : ''}
    <div class="rb-main">
      <div class="rb-kicker">${icon('growth')} ${analysis.scenario ? 'Giả định' : books ? 'Độ chính xác của báo cáo' : 'Hiện tại'}${plan ? '' : ' · '+esc(scope(metric,analysis))}</div>
      ${currentState(plan,analysis.title,compact ? {label:analysis.incidents ? ' · '+analysis.incidents : '',html:evidence} : null)}
      ${books ? '<p class="od-note">Khoản lệch trên sổ chưa cho thấy cửa hàng bị mất tiền.</p>' : ''}
      ${compact ? '' : evidence}
    </div>
    ${plan ? proposal(plan,false,compact) : `<div class="rb-improve oc-unavailable">
      <div class="rb-kicker">${icon('info')} Chưa có đề xuất cho khoản này</div>
    </div>`}
    ${linkToPlan || seen ? `<footer class="od-actions">${linkToPlan}${seen}</footer>` : ''}
  </section>`;
}

export function financialEvidence(metric, analysis, item) {
  const rail = analysis.rail;
  const cash = !analysis.signal || analysis.signal.dimension==='merchant_cash_shortfall';
  const m = cash && rail?.metrics, t = cash && rail?.timing;
  const a = analysis.scenario;
  const rationale = analysis.plan && approvedRationale(analysis.review || item);
  const sample = a ? [`${decisions[a.decision]} · ${money(a.benefit_vnd)} lợi ích, ${money(a.cost_vnd)} chi phí`]
    : [analysis.incidents, analysis.signal && analysis.percentage+' đơn bị ảnh hưởng',
        m?.receipts_vnd?.value > 0 && 'Đã nhận '+money(m.receipts_vnd.value)];
  const observed = [t?.first_late_orders != null && t.first_late_orders+' đơn có tiền về trễ',
    t?.no_receipt_orders != null && t.no_receipt_orders+' đơn chưa có tiền về',
    m?.partial_receipt_orders?.value > 0 && m.partial_receipt_orders.value+' đơn nhận một phần'];
  return `<section class="ow-card oc-drivers">
    <h2>Căn cứ từ ${esc(scope(metric,analysis))}${analysis.signal ? ' · '+money(analysis.amount) : ''}</h2>
    <p>${esc(sample.filter(Boolean).join(' · '))}</p>
    ${observed.some(Boolean) ? `<p>${esc(observed.filter(Boolean).join(' · '))}</p>` : ''}
    ${rationale ? `<h3>Lý do đề xuất</h3><p>${agentText(rationale)}</p>` : ''}
    ${analysis.plan ? `<small class="oc-gate">${ruleLabel} · Số liệu từ đối soát</small>` : ''}
  </section>`;
}

export function overview(metrics, recs, shopName) {
  const rows = opportunities(metrics,recs);
  const saved = recs.items.filter(item=>item.selected && !item.stale && item.freshness!=='needs_recheck' && metrics.channels.some(m=>m.channel===item.channel));
  const heading = head('Cải tiến vận hành', `${shopName} · Dữ liệu ${date(metrics.start)} – ${date(metrics.end)}`);
  const extended = globalThis.window?.Finora?.config?.extendedTools;
  const extras = extended ? '<div data-strategy-tracking></div>' : '';
  const cards = rows.flatMap(({metric,item,analyses}) => {
    const approved = analyses.filter(a => a.plan);
    const visible = approved.length ? [...approved] : analyses.slice(0,1);
    // Bookkeeping advice must not displace a separate recurring cash warning.
    if (approved.length && approved.every(a=>a.signal?.dimension==='accounting_adjustment')) {
      const warning = analyses.find(a=>!a.plan && !a.scenario && a.signal?.dimension!=='accounting_adjustment');
      if (warning) visible.push(warning);
    }
    return visible.map(analysis => {
      const link = detail(metric) + (analysis.plan && visible.length > 1 ? '/'+issueKey(analysis.plan) : '');
      const sent = suggestionFor(recs.suggestions,analysis.plan,analysis.decision)?.sent;
      const books = analysis.signal?.dimension === 'accounting_adjustment';
      const focus = item.questions?.some(q=>q.field==='goal' && q.answer==='reconciliation');
      const group = sent ? 'sent' : books && !focus ? 'books' : analysis.scenario || books ? 'change' : 'cash';
      return {group,sent,amount:analysis.amount,html:analysisCard(metric,analysis,recs,link)};
    });
  });
  const titles = {sent:'Kế toán gửi bạn xem', cash:'Dòng tiền cần lưu ý', change:'Phương án vận hành', books:'Sai lệch trên báo cáo'};
  const body = Object.entries(titles).map(([key,title])=>{
    const group = cards.filter(c=>c.group===key);
    if (!group.length) return '';
    group.sort((a,b)=>key==='sent' ? Number(!!a.sent.seen_at)-Number(!!b.sent.seen_at) ||
      b.sent.at.localeCompare(a.sent.at) : b.amount-a.amount);
    const contents = group.map(c=>c.html).join('');
    const label = `${title} <span>${group.length}</span>`;
    return key==='books' && cards.length>group.length ?
      `<details class="od-section od-books"><summary>${label}</summary>${contents}</details>` :
      `<div class="od-section" data-owner-group="${key}"><h2>${label}</h2>${contents}</div>`;
  }).join('');
  const available = metrics.channels.filter(metric=>recs.items.some(item=>item.channel===metric.channel && !item.stale && item.freshness!=='needs_recheck'));
  // A channel can need a process change and still be kept on a condition of its own.
  const kept = available.flatMap(row => {
    const item = recs.items.find(r=>r.channel === row.channel), review = item.keep_review;
    if (!keepReview(item)) return [];
    return [{first:!!review.customer_money, html:`<p><a href="${detail(row)}" class="ow-link">${esc(row.label)}</a> · ${agentText(review.weak_point)}${
      review.review_on ? ' Xem lại '+date(review.review_on)+'.' : ''}</p>`}];
  }).sort((a,b) => Number(b.first)-Number(a.first));
  const keepList = kept.length ? `<details class="ow-card oc-fold" data-kept-channels open>
    <summary>Giữ có điều kiện · ${kept.length} kênh ${icon('chevron')}</summary>
    ${kept.map(row => row.html).join('')}</details>` : '';
  const none = available.length ? card('Chưa có cải tiến đủ căn cứ', empty('Chưa có đề xuất trong phạm vi đã chọn.')) :
    card('Chưa có đề xuất hiện hành',empty('Chưa đủ dữ liệu mới để phân tích.'));
  return heading + `<div id="oo-base">${kept[0]?.first ? keepList + body : body + (keepList || (body ? '' : none))}
  ${saved.length ? `<section class="ow-card oo-saved"><h2>Chiến lược đã lưu</h2>
    ${saved.map(item=>{const row = metrics.channels.find(m=>m.channel===item.channel);
      return `<a href="${detail(row)}">${icon('check')}${esc(row.label)} · ${esc(decisions[item.selected])}${icon('chevron')}</a>`;
    }).join('')}
  </section>` : ''}
  ${available.length ? `<details class="oc-settings"><summary>Ưu tiên và biểu phí theo kênh ${icon('down')}</summary>
    ${available.map(row=>`<a class="ow-link" href="${detail(row)}">${esc(row.label)} ${icon('arrow')}</a>`).join('')}
    </details>` : ''}
  </div>` + extras;
}
