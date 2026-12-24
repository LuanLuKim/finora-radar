import { esc, money, icon, date, rate } from './owner-ui.js';
import { segmentName } from './owner-impact.js';

const railName = row => segmentName({focus_segment:row}) || 'Chưa rõ phương thức';


const noSample = 'Chưa có mẫu';
export function railEvidence(rail) {
  if (!rail) return '';
  const m = rail.metrics;
  const match = m.match_rate;
  const fee = m.effective_fee_bps;
  const median = m.settlement_business_days;
  const p90 = m.settlement_business_days_p90?.value;
  const delay = median?.sample_size && Number.isFinite(median.value) ?
    `Trung vị ${median.value}${Number.isFinite(p90) ? ' · P90 ' + p90 : ''} ngày làm việc · ${median.sample_size} đơn` : noSample;
  const cost = fee?.sample_size && fee.denominator > 0 && Number.isFinite(fee.value) ?
    `${money(fee.numerator)} / ${money(fee.denominator)} (${rate(fee.value)}) · ${fee.sample_size} giao dịch` : noSample;
  const fraction = match?.denominator > 0 && Number.isInteger(match.numerator)
    ? `${match.numerator}/${match.denominator} đơn đủ điều kiện` : noSample;
  return `<dl class="oc-sample">
    <dt>Ngày đặt đơn</dt><dd>${rail.start && rail.end ? date(rail.start)+' – '+date(rail.end) : noSample}</dd>
    <dt>Nhận đủ tiền</dt><dd>${fraction}</dd>
    <dt>Phí ghi nhận</dt><dd>${cost}</dd>
    <dt>Tiền về</dt><dd>${delay}</dd>
    ${m.open_shortfall_vnd?.value > 0 ? `<dt>Thiếu cần rà</dt><dd>${money(m.open_shortfall_vnd.value)}</dd>` : ''}
    ${rail.over_20_vnd > 0 ? `<dt>Trong đó, quá 20 ngày làm việc</dt><dd>${money(rail.over_20_vnd)} sau ân hạn</dd>` : ''}
    ${m.open_excess_vnd?.value > 0 ? `<dt>Thu thừa sau phí</dt><dd>${money(m.open_excess_vnd.value)} · Rà riêng trước khi hoàn</dd>` : ''}
  </dl>`;
}

export function observedRails(metric, comparisons) {
  const unmatched = metric.rails?.filter(rail => !comparisons.some(row =>
    row.method === rail.method && row.partner === rail.partner && (!row.channel || row.channel === metric.channel)));
  if (!unmatched?.length) return '';
  return `<section class="ow-card oc-alt">
    <h2>Nhóm chưa có phương án so sánh</h2>
    ${unmatched.map(rail => `<details class="oc-rail"><summary>${esc(railName(rail))}${icon('chevron')}</summary>
      ${railEvidence(rail)}</details>`).join('')}
  </section>`;
}

// Local, hypothetical quote over exactly one observed fee base. No exposure or attribution enters this model.
export function compareQuote(rail, input) {
  const fee = rail?.metrics?.effective_fee_bps;
  const median = rail?.metrics?.settlement_business_days;
  if (!(fee?.sample_size > 0 && fee.denominator > 0 && Number.isSafeInteger(fee.denominator)
        && Number.isSafeInteger(fee.numerator) && fee.numerator >= 0)) return null;
  const day = new Date(input.on);
  if (!Number.isFinite(day.valueOf()) || day.toISOString().slice(0, 10) !== input.on) return null;
  function read(key, max, integer = false) {
    const text = String(input[key] ?? '').trim().replace(',', '.');
    const value = Number(text);
    return /^\d+(?:\.\d{1,4})?$/.test(text) && value <= max && (!integer || Number.isInteger(value)) ? value : NaN;
  }
  const card = rail.method === 'CARD';
  const weight = card ? read('domestic', 100) : 100;
  const first = weight > 0 ? read('fee', 100) : 0;
  const second = weight < 100 ? read('foreign', 100) : 0;
  const cost = read('integration', 1e12, true) + read('lookup', 1e12, true);
  const days = read('days', 365, true);
  if (![cost, days, first, second, weight].every(Number.isFinite)) return null;
  // Percentages have four decimal places. Round once, at the combined VND amount.
  const units = percent => BigInt(Math.round(percent * 10000));
  const all = units(100);
  const blend = units(first) * units(weight) + units(second) * (all - units(weight));
  const quoted = Number((BigInt(fee.denominator) * blend + all * all / 2n) / (all * all));
  if (!Number.isSafeInteger(quoted + cost)) return null;
  const delta = fee.numerator - cost - quoted;
  const needs = [];
  if (input.trace !== 'yes') needs.push('mã tra đến từng đơn');
  if (input.acceptance !== 'yes') needs.push('tỷ lệ thanh toán không giảm');
  if (!median?.sample_size || !Number.isFinite(median.value) || days > median.value)
    needs.push('lịch tiền về không chậm hơn');
  if (rail.assumed_rails) needs.push('loại thẻ thực tế của đơn còn giả định');
  return {quoted, cost, delta, ceiling:fee.numerator-cost, needs};
}

export function comparableProduct(row) {
  if (row.status !== 'incomplete' || row.partner === 'VPBANK' || !Array.isArray(row.sources) ||
      !row.sources.some(source => typeof source === 'string' && source.trim())) return false;
  if (row.product === 'MerchantQR') return ['VIETQR', 'TRANSFER'].includes(row.method);
  if (row.product === 'POS/SmartPOS') return row.channel === 'POS' && row.method === 'CARD';
  return row.product === 'EcomPay' && row.channel === 'WEB' && ['CARD', 'EWALLET', 'QR_GATEWAY'].includes(row.method);
}

export function quoteForm(rail, bank, index) {
  if (!rail || !comparableProduct(bank) || rail.method !== bank.method || rail.partner !== bank.partner ||
      !(rail.metrics.effective_fee_bps?.denominator > 0)) return '';
  const card = rail.method === 'CARD';
  const number = (name, title, max = 100, step = '0.0001') =>
    `<label class="ow-field">${title}<input name="${name}" type="number" inputmode="${step === '1' ? 'numeric' : 'decimal'}"
        step="${step}" min="0" max="${max}"></label>`;
  const check = (name, title) => `<label class="ow-field">${title}<select name="${name}">
    <option value="">Chưa xác minh</option><option value="yes">Có</option><option value="no">Không</option></select></label>`;
  return `<details class="oc-quote"><summary>Thử báo giá cùng phương thức ${icon('down')}</summary>
    <p>Giả định cho riêng ${esc(railName(rail))} trên ${money(rail.metrics.effective_fee_bps.denominator)} đã có phí.
      Nhập tổng chi phí phát sinh thêm của cùng kỳ. Dữ liệu chỉ dùng để tính trên trình duyệt.</p>
    <form data-quote="${index}" autocomplete="off">
      <label class="ow-field">Ngày báo giá giả định<input type="date" name="on"></label>
      ${card ? number('domestic','Doanh số thẻ nội địa (%)') + number('fee','Phí nội địa (%)') + number('foreign','Phí quốc tế (%)') : number('fee','Phí trên doanh số (%)')}
      ${number('integration','Phí khác, thuế và tích hợp phân bổ (₫)',1e12,'1')}${number('lookup','Công dò mã tăng thêm (₫)',1e12,'1')}
      ${number('days','Thời gian về (ngày làm việc)',365,'1')}
      ${check('trace','Tra được từng đơn đến sao kê?')}${check('acceptance','Tỷ lệ trả thành công giữ được?')}
      <output aria-live="polite">${quoteResult(null)}</output>
    </form></details>`;
}

export function quoteResult(result) {
  if (!result) return 'Cần ngày báo giá, mức phí theo cơ cấu giao dịch, chi phí và lịch tiền về. Nhập 0 nếu không phát sinh phí.';
  const {quoted, cost, delta, ceiling, needs} = result;
  const conclusion = needs.length ? 'Chưa đủ điều kiện so sánh. Cần xác nhận ' + needs.join(', ') + '.' :
    'Kết quả mô phỏng theo thông tin đã nhập.';
  return `Giả định cùng kỳ · Phí ${money(quoted)} + chi phí thêm ${money(cost)}.
    ${ceiling < 0 ? 'Chi phí thêm đã vượt phí hiện tại.' : 'Phí hòa vốn ' + money(ceiling) + '.'}
    ${delta === 0 ? 'Hòa vốn' : (delta > 0 ? 'Thấp hơn ' : 'Cao hơn ') + money(Math.abs(delta))}. ${conclusion}`;
}
