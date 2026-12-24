export const esc = (value) =>
  String(value ?? '').replace(
    /[&<>"']/g,
    (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char],
  );
const number = new Intl.NumberFormat('vi-VN');
export const money = (value) =>
  Number.isFinite(value) ? `${number.format(value)} ₫` : 'Chưa đủ dữ liệu';
export const rate = (value) =>
  Number.isFinite(value) ? `${number.format(value / 100)}%` : 'Chưa đủ dữ liệu';
export const date = (value) =>
  value
    ? new Intl.DateTimeFormat('vi-VN', {
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        timeZone: 'Asia/Ho_Chi_Minh',
      }).format(new Date(value))
    : '—';
export const dateTime = (value) =>
  value
    ? new Intl.DateTimeFormat('vi-VN', { dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Ho_Chi_Minh' }).format(new Date(value))
    : '—';
const paths = {
  plus: 'M12 5v14M5 12h14',
  basket: 'M3 10h18l-2 10H5z M7 10l4-6m6 6-4-6M9 14v3m6-3v3',
  shirt: 'M8 4a4 4 0 0 0 8 0l6 3-2 5-3-1v9H7v-9l-3 1-2-5z',
  pharmacy: 'M9 3h6v6h6v6h-6v6H9v-6H3V9h6z',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
  spark: 'M10 4q1 8 8 9-7 1-8 9-1-8-8-9 7-1 8-9M19 2v6m-3-3h6',
  growth: 'M3 18l7-7 4 4 7-10M14 5h7v7',
  refund: 'M9 9H4V4m0 5a8 8 0 1 1 .8 8M10 13h6m-3-3v6',
  wallet: 'M19 8V5H6a3 3 0 0 0 0 6h14v9H6a3 3 0 0 1-3-3V8 M20 14h-4v3h4',
  down: 'M5 9l7 7 7-7',
  bell: 'M6 10a6 6 0 0 1 12 0v3l2 4H4l2-4v-3 M10 20q2 2 4 0',
  info: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 16v-5 M12 8v-.5',
  expand: 'M9 4H4v5 M15 4h5v5 M4 15v5h5 M20 15v5h-5',
  home: 'M3 10l9-7 9 7v10H3z M9 20v-7h6v7',
  inbox: 'M4 4h16v16H4z M4 14h5l1 2h4l1-2h5',
  channels: 'M3 6h18 M3 12h12 M3 18h7',
  shield: 'M12 3l8 3v6c0 4-3 7-8 9-5-2-8-5-8-9V6z M8.5 12l2.5 2.5 4.5-5',
  shop: 'M4 10v10h16V10 M3 10l2-6h14l2 6 M3 10q2 4 5 0 4 4 8 0 3 4 5 0 M9 20v-6h6v6',
  clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l3 2',
  check: 'M5 12l4 4 10-10',
  arrow: 'M4 12h15 M14 6l6 6-6 6',
  doc: 'M5 3h10l4 4v14H5z M9 11h6 M9 15h6',
  warn: 'M12 3l10 18H2z M12 9v5 M12 17v1',
  coins: 'M3 7q9-8 18 0-9 8-18 0z M3 7v5q9 8 18 0V7 M3 12v5q9 8 18 0v-5',
  calendar: 'M3 6h18v15H3z M7 3v6 M17 3v6 M3 11h18',
  lock: 'M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3 M12 14v3',
  tick: 'M18 8l-8 9-4-4',
  chevron: 'M8 5l7 7-7 7',
  brief: 'M3 7h18v13H3z M8 7V4h8v3 M3 12q9 5 18 0',
  list: 'M4 6h2 M9 6h11 M4 12h2 M9 12h11 M4 18h2 M9 18h11',
};
export const icon = (name) =>
  `<svg class="i" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name] || paths.doc}"/></svg>`;
export const badge = (text, tone = '') => `<span class="ow-badge ${tone}">${esc(text)}</span>`;
export const source = (value) =>
  badge(
    value === 'ai'
      ? 'Giải thích bởi AI'
      : value === 'fallback'
        ? 'Nguồn: quy tắc dự phòng'
        : 'Chưa xác định nguồn',
  );
export const decisions = {
  keep: 'Giữ cách thu hiện tại',
  process_change: 'Điều chỉnh quy trình',
  change_provider: 'Đổi nhà cung cấp',
  add: 'Bổ sung kênh',
  drop: 'Ngừng một kênh',
};
export const purposeNames = {
  financing_share: 'Xem xét nhu cầu tài chính',
  bank_service_offer: 'Gợi ý dịch vụ ngân hàng',
};
export const purposeCopy = {
  financing_share:
    'Cho phép sử dụng doanh thu đã xác minh của cửa hàng để xem xét nhu cầu tài chính. Đây không phải đơn vay.',
  bank_service_offer:
    'Cho phép sử dụng doanh thu đã xác minh để gợi ý dịch vụ ngân hàng phù hợp. Không tự đăng ký sản phẩm.',
};
const methods = {
  CARD:'Thẻ', CASH:'Tiền mặt', COD:'Thu hộ khi giao hàng', ESCROW:'Sàn thu hộ',
  EWALLET:'Ví điện tử', QR_GATEWAY:'QR qua cổng', VIETQR:'Chuyển khoản VietQR',
  TRANSFER:'Chuyển khoản', BANK_TRANSFER:'Chuyển khoản',
};
const partners = {
  ONEPAY:'OnePay', SHOPEE:'Shopee', TIKTOK:'TikTok Shop', MOMO:'MoMo', ZALOPAY:'ZaloPay',
  VIETQR:'VietQR', CASH:'Tiền mặt tại quầy', BANK_TRANSFER:'Ngân hàng', JNT:'J&T',
  SHOPEEFOOD:'ShopeeFood', GRABFOOD:'GrabFood', VIETTELPOST:'Viettel Post',
};

export function paymentLabel(code, field = 'method') {
  if (!code || code === 'unknown') return 'Chưa phân loại';
  const names = field === 'partner' ? partners : methods;
  return Object.hasOwn(names,code) ? names[code] : code;
}

export const empty = (text) => `<p class="ow-empty">${esc(text)}</p>`;
export const head = (title, desc, controls = '') =>
  `<header class="ow-head"><div><h1>${esc(title)}</h1><p>${esc(desc)}</p></div>${controls}</header>`;
export const button = (label, action, tone = '') =>
  `<button type="button" class="ow-btn ${tone}" data-ow="${action}">${esc(label)}</button>`;
export const row = (label, value) =>
  `<div class="ow-line"><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`;
export const card = (title, body, more = '') =>
  `<section class="ow-card"><header class="ow-section"><h2>${esc(title)}</h2>${more}</header>${body}</section>`;
export function spark(values) {
  if (!values || values.length < 2 || values.some((value) => !Number.isFinite(value))) return '—';
  const low = Math.min(...values),
    span = Math.max(...values) - low || 1;
  const points = values
    .map((v, i) => `${2 + (56 * i) / Math.max(1, values.length - 1)},${20 - (16 * (v - low)) / span}`)
    .join(' ');
  return `<svg class="ow-spark" viewBox="0 0 60 24" role="img" aria-label="Doanh thu theo tuần: ${values.map(money).join(', ')}"><polyline points="${points}" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
}
export const art = (kind) =>
  `<svg class="ow-art" aria-hidden="true" viewBox="0 0 156 122" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" stroke-linecap="round">
    <g transform="rotate(-14 68 62)">
      <rect x="34" y="22" width="60" height="80" rx="6" fill="var(--lilac)"/>
      <path d="M44 34h35M44 44h20M44 80h18" />
    </g>
    <g transform="rotate(9 79 62)">
      <path fill="var(--paper)" d="M49 15h62v91l-8-5-7 5-8-5-8 5-8-5-8 5-7-5-8 5z"/>
      <path d="M62 31h14M62 40h34M62 49h27M62 68h16M62 76h11"/>
      <path d="M51 59h58" stroke-dasharray="3 5" opacity=".45"/>
    </g>
    <circle cx="107" cy="81" r="23" fill="var(--mint)"/>
    ${kind === 'lock' ?
      '<path d="M98 79h18v14H98z M101 79v-4a6 6 0 0 1 12 0v4 M107 84v4"/>' :
      '<path class="ow-art-check" pathLength="1" stroke-width="3.5" d="M97 81l7 7 13-15"/>'}
    <path d="M19 15v14m-7-7h14M138 35v9m-4.5-4.5h9" />
  </svg>`;
