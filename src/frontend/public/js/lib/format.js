(function (Finora) {
'use strict';

const money = value => `${new Intl.NumberFormat('vi-VN').format(value)} ₫`;
const fraction = (value, decimals = 1) => new Intl.NumberFormat('vi-VN', { maximumFractionDigits: decimals }).format(value);

const caseAmount = c => c.amount === null ? (c.type === 'books' ? '—' : 'Chưa rõ') : money(c.amount);

const stamp = date => new Intl.DateTimeFormat('vi-VN', { dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Ho_Chi_Minh' }).format(date);

const sortKey = (date, time = '') => {
  const [d, m] = date.split('–')[0].trim().split('/').map(Number);
  const [h = 0, mi = 0] = time.split(':').map(Number);
  return (m * 100 + d) * 10000 + h * 100 + mi;
};

const esc = text => String(text).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

const shortMoney = v => v >= 1e6 ? `${fraction(Math.round(v / 1e5) / 10)} triệu` : `${Math.max(10, Math.round(v / 1e4) * 10)} nghìn`;

Finora.lib.format = { money, fraction, caseAmount, stamp, sortKey, esc, shortMoney };
})(window.Finora);
