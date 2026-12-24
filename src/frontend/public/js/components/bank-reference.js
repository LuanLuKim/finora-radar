import {esc, money, rate} from '../views/owner-ui.js';
import {bankReferences} from '../data/bank-references.js';

function eligible(row, ref) {
  if (!ref || row.partner === 'VPBANK' || row.method === 'CASH' || !Array.isArray(row.sources) ||
      !row.sources.some(s=>typeof s === 'string' ? s.trim() : s?.path?.trim()) ||
      !['incomplete','no_direct_equivalent'].includes(row.status) ||
      typeof ref.url !== 'string' || !ref.url.startsWith('https://www.vpbank.com.vn/')) return false;
  if (ref.scope === 'web_card') return row.product === 'EcomPay' && ref.url.endsWith('#page=2') &&
    ['CARD','ESCROW','EWALLET','QR_GATEWAY'].includes(row.method) && row.channel !== 'POS';
  if (ref.scope === 'pos_card') return row.product === 'POS/SmartPOS' &&
    row.channel === 'POS' && row.method === 'CARD' && ref.url.endsWith('#page=1');
  return ref.scope === 'qr_payment' && row.product === 'MerchantQR' &&
    ['VIETQR','TRANSFER','COD','EWALLET','QR_GATEWAY'].includes(row.method);
}

function row(label, value) {
  return `<div class="vp-row"><span>${label}</span><b>${value}</b></div>`;
}

function external(url, label) {
  return `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>`;
}

// Example for a single card transaction. No merchant amounts, ranking, or quote inputs.
export function cardExample(value, rates) {
  if (/^[1-9]\d{0,2}(\.\d{3}){1,3}$/.test(String(value))) value = String(value).replaceAll('.', '');
  if (!/^[1-9]\d{0,11}$/.test(String(value)) || !Array.isArray(rates) || rates.length !== 5 ||
      !rates.every(n => Number.isSafeInteger(n) && n >= 0 && n < 1000000)) return '';
  const [domestic, fixed, low, high, extra] = rates;
  const charge = (bps, cost) => money(Number((BigInt(value) * BigInt(bps) + 5000n) / 10000n) + cost);
  return `Napas ${charge(domestic,fixed)} · Quốc tế ${charge(low,extra)}–${charge(high,extra)}`;
}

function cardDetails(ref, rates, web, strip, table, sample) {
  const p = ref.partner_example;
  const partner = web && p?.name === 'SePay' && p.url?.startsWith('https://sepay.vn/blog/') &&
    p.settlement === 'T+1' && Number.isInteger(p.bps) && Number.isInteger(p.fixed_vnd);
  const scope = web ? `Áp dụng ví dụ cho đơn vị thông thường dưới ${ref.volume_below.toLocaleString('vi-VN')} giao dịch/tháng.` : '';
  const notes = web
    ? `Thẻ quốc tế còn có phí duy trì ${money(ref.monthly_per_mid_vnd)}/mã đơn vị/tháng. Trên 10.000 giao dịch/tháng, phí xử lý còn ${money(ref.higher_volume_fixed_vnd)}/giao dịch. Cần hỏi mức tại đúng 10.000 và phí lưu mã thẻ nếu dùng.`
    : `Tiền thuê mỗi máy/tháng đã gồm VAT. POS 3G ${money(ref.rental_vnd['POS 3G'])}, SmartPOS ${money(ref.rental_vnd.SmartPOS)}. Kiểm tra điều kiện miễn thuê.`;
  return `<details class="vp-more${strip ? ' vp-strip vp-ref' : ''}">
    <summary>Xem cách tính và biểu phí</summary>
    ${sample ? `<div class="vp-cases">
      ${row(sample.count+' giao dịch · '+money(sample.volume),'Phí hiện tại '+money(sample.paid))}
      ${row('Toàn bộ Napas · '+money(sample.napas),difference(sample.paid,sample.napas))}
      ${row('Toàn bộ thẻ quốc tế · '+money(sample.other[0])+'–'+money(sample.other[1]),difference(sample.paid,...sample.other))}
      <p>Hai ví dụ dùng cùng doanh số. Loại thẻ phụ thuộc khách hàng. Chưa tính VAT, phí duy trì và chuyển đổi.</p></div>` : ''}
    <div class="vp-details"><div>${strip ? table : ''}
    <label>Giá trị một giao dịch (₫)
      <input data-vp-sample="${rates.join(',')}" inputmode="numeric" maxlength="15" autocomplete="off" value="500.000">
    </label>
    <span class="vp-result" role="status">${cardExample('500000', rates)}</span>
    <p>Ước tính làm tròn đến đồng, chưa gồm thuế và chi phí định kỳ. ${scope}</p>
    </div><div><p>${notes}</p>
    <p>${external(ref.url, 'Biểu phí VPBank · 01/08/2024')} dành cho đơn vị triển khai mới. Xác nhận lại phí và lịch ghi Có trong hợp đồng.</p>
    ${partner ? `<p><b>Gói riêng qua SePay</b> · ${rate(p.bps)} + ${money(p.fixed_vnd)} mỗi giao dịch thẻ quốc tế, tiền về T+1 theo ${external(p.url, 'công bố ngày 06/11/2025')}. Chỉ áp dụng cho kết nối này.</p>` : ''}
    </div></div>
  </details>`;
}

// Compare a single observed group of captures. The fixed fee is per capture,
// never multiplied by order count. Do not net any missing money against fees.
export function feeScenario(bank, ref = bank.fee_reference) {
  const fee = bank.incumbent_fee_bps;
  if (!eligible(bank,ref) || bank.status !== 'incomplete' || bank.method !== 'CARD' ||
      !['WEB','POS'].includes(bank.channel) || fee?.basis !== 'observed' ||
      ![fee.numerator, fee.denominator, fee.sample_size, ref.napas_bps, ref.napas_fixed_vnd,
        ...(ref.international_bps || []), ref.international_fixed_vnd].every(n=>Number.isSafeInteger(n) && n>=0) ||
      !fee.denominator || !fee.sample_size || ref.international_bps?.length !== 2 ||
      (ref.scope === 'web_card' && fee.sample_size >= ref.volume_below)) return null;
  const cost = (bps, fixed) => Number((BigInt(fee.denominator)*BigInt(bps)+5000n)/10000n +
    BigInt(fee.sample_size)*BigInt(fixed));
  const napas = cost(ref.napas_bps,ref.napas_fixed_vnd);
  const other = ref.international_bps.map(bps => cost(bps,ref.international_fixed_vnd));
  if (![napas,...other].every(Number.isSafeInteger)) return null;
  return {napas,other,count:fee.sample_size,volume:fee.denominator,paid:fee.numerator,delta:fee.numerator-napas};
}

// A smaller card charge is better. Overlapping intervals are inconclusive,
// not ties. These apply only to customers able to use the given card.
export function lowestFee(sample) {
  const {paid,napas,other} = sample;
  const candidates = [
    {key:'current',low:paid,high:paid},
    {key:'napas',low:napas,high:napas},
    {key:'international',low:other[0],high:other[1]},
  ];
  if (candidates.some(c=>!Number.isSafeInteger(c.low) || !Number.isSafeInteger(c.high) || c.low<0 || c.high<c.low))
    return [];
  const ceiling = Math.min(...candidates.map(c=>c.high));
  const possible = candidates.filter(c=>c.low<=ceiling);
  if (possible.length>1 && !possible.every(c=>c.high===ceiling && c.low===ceiling)) return [];
  return possible.map(c=>c.key);
}

function difference(paid, low, high=low) {
  if (low===paid && high===paid) return 'Phí bằng hiện tại';
  const range = (a,b) => a===b ? money(a) : money(a)+'–'+money(b);
  if (low>paid) return 'Tốn thêm '+range(low-paid,high-paid);
  if (high<paid) return 'Có thể giảm '+range(paid-high,paid-low);
  return 'Cần xác nhận phí';
}

function cardImpact(sample, web) {
  const {napas,other,paid,count} = sample;
  const winners = lowestFee(sample);
  const names = {current:'Cách thu hiện tại',napas:'Napas',international:'Thẻ quốc tế'};
  if (!winners.length) return '<h4>Chưa rõ chênh lệch phí</h4><p>Khoảng phí tham khảo chưa xác định được mức thấp nhất.</p>';
  if (winners.length>1) return `<h4>Phí giao dịch ngang nhau</h4>
    <p>${winners.map(key=>names[key]).join(' hoặc ')}.</p>`;
  const best = winners[0];
  if (best==='current') return `<h4>Phí hiện tại thấp hơn</h4>
    <p>Phí đang trả thấp hơn cả hai mức phí thẻ tham khảo của VPBank.</p>`;
  const [low,high] = best==='napas' ? [napas,napas] : other;
  const focus = best==='napas' ? 'thẻ Napas' : 'thẻ quốc tế';
  return `<h4>Phí tham khảo · ${focus}</h4>
    <p class="vp-gain">${difference(paid,low,high)} tiền phí</p>
    <p>Nếu cả ${count} giao dịch dùng ${focus}, phí từ ${money(paid)} còn ${low===high ? money(low) : money(low)+'–'+money(high)}.</p>
    <p class="vp-limit">Chỉ tính phí giao dịch tại Việt Nam${web ? ', dưới 10.000 lượt/tháng' : ''}. Cần kiểm tra loại thẻ, thuế và chi phí khác.</p>`;
}

export function bankImpact(bank) {
  const ref = Object.hasOwn(bank,'fee_reference') ? bank.fee_reference : bankReferences[bank.product];
  if (!eligible(bank,ref)) return '';
  const sample = feeScenario(bank,ref);
  if (sample) return cardImpact(sample,ref.scope==='web_card');
  if (bank.method === 'ESCROW') return `<h4>Nhận thẻ trên website riêng</h4>
    <p>EcomPay không thay được sàn thu hộ. Đổi cổng thanh toán không giải quyết khoản lệch trên sàn.</p>
    <div class="vp-cases">${row('Đơn web 500.000 ₫',`Phí Napas ${money(50*ref.napas_bps+ref.napas_fixed_vnd)}`)}</div>
    <p class="vp-limit">Ví dụ trước VAT, chưa phải báo giá của cửa hàng.</p>`;
  return '';
}

export function bankReference(bank, part = 'inline') {
  const ref = Object.hasOwn(bank,'fee_reference') ? bank.fee_reference : bankReferences[bank.product];
  if (!eligible(bank, ref)) return '';
  if (ref.scope === 'qr_payment') {
    if (part === 'calculator') return '';
    return `<div class="vp-ref">
      ${row('QR Payment', 'Ưu đãi Zero Fee · 2026')}
      <p>Cho đơn vị đăng ký trong năm 2026. Xác minh nguồn tiền và loại phí được miễn. VietQR chuyển khoản, ví và COD có điều kiện riêng.</p>
      ${external(ref.url, 'Điều kiện ưu đãi VPBank')}
    </div>`;
  }
  const web = ref.scope === 'web_card';
  const rates = [ref.napas_bps, ref.napas_fixed_vnd, ...(ref.international_bps || []), ref.international_fixed_vnd];
  const example = cardExample('500000', rates);
  if (!example || (web ? !Number.isInteger(ref.volume_below) : !ref.rental_vnd)) return '';
  const [domestic, fixed, low, high, extra] = rates;
  const plus = n => n ? ' + ' + money(n) : '';
  const table = `<div class="vp-ref">
    <div class="vp-scope">${web ? 'Thẻ trên web riêng' : 'Thẻ tại quầy'} · Tại Việt Nam · Chưa VAT</div>
    ${row('Ghi nợ Napas', rate(domestic) + plus(fixed))}
    ${row('Thẻ quốc tế', rate(low).slice(0,-1) + '–' + rate(high) + plus(extra))}
    ${web ? row('Duy trì thẻ quốc tế',money(ref.monthly_per_mid_vnd) + '/MID/tháng')
          : row('Thuê máy/tháng', money(ref.rental_vnd['POS 3G']) + '–' + money(ref.rental_vnd.SmartPOS))}
    <div class="vp-caption">${web ? 'Dưới 10.000 giao dịch/tháng · Lịch về theo hợp đồng' : 'Tiền thuê đã gồm VAT · Lịch về theo hợp đồng'}</div>
  </div>`;
  if (part === 'calculator') return cardDetails(ref,rates,web,true,table,feeScenario(bank,ref));
  if (part === 'fees') return '';
  return `<div class="vp-ref">${table}${cardDetails(ref,rates,web,false,'')}</div>`;
}

if (typeof document !== 'undefined') document.addEventListener?.('input', event => {
  const input = event.target;
  if (!input.matches?.('.vp-ref input[data-vp-sample]')) return;
  const panel = input.closest('.vp-more');
  const output = panel.querySelector('.vp-result');
  output.textContent = cardExample(input.value.trim(), input.dataset.vpSample.split(',').map(Number))
    || 'Nhập số tiền nguyên dương, tối đa 12 chữ số.';
});
