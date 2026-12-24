import { esc, money, rate, paymentLabel } from './owner-ui.js';

export function segmentName(item) {
  const focus = item.focus_segment;
  if (!focus) return '';
  const partner = focus.partner !== focus.method && focus.partner !== item.channel && focus.partner !== 'unknown' && focus.partner;
  return [focus.method && focus.method !== 'unknown' && paymentLabel(focus.method),
    partner && paymentLabel(partner, 'partner')].filter(Boolean).join(' · ');
}

export function evidence(item) {
  const m = item.metrics || {};
  const data = [];
  const match = m.match_rate;
  if (match?.denominator > 0 && Number.isFinite(match.numerator))
    data.push(['Đơn nhận đủ tiền', `${match.numerator}/${match.denominator}`]);
  if (m.partial_receipt_orders?.value > 0)
    data.push(['Nhận một phần', `${m.partial_receipt_orders.value} đơn`]);
  if (m.open_shortfall_vnd?.value > 0) data.push(['Còn thiếu', money(m.open_shortfall_vnd.value)]);
  if (m.open_excess_vnd?.value > 0) data.push(['Thu thừa sau phí', money(m.open_excess_vnd.value)]);
  if (data.length < 3 && Number.isFinite(m.effective_fee_bps?.value))
    data.push(['Phí thực tế', rate(m.effective_fee_bps.value)]);
  if (data.length < 3 && Number.isFinite(m.sales_revenue_vnd?.value))
    data.push(['Doanh thu', money(m.sales_revenue_vnd.value)]);
  return !data.length ? '' : `<div class="oi-stats">${data.map(([label,value]) =>
    `<div><small>${label}</small><strong>${esc(value)}</strong></div>`).join('')}</div>`;
}
