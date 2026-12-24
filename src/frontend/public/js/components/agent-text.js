import { esc } from '../views/owner-ui.js';

const currency = /(?<![\d.,])(\d{1,3}(?:[. \u00a0\u202f]\d{3})+|\d+)[ \u00a0\u202f]*(?:đồng|đ|₫|VND)(?![\p{L}\p{N}])/giu;
export const mentionsAmount = (text, amount) => Number.isSafeInteger(amount) &&
  Array.from(text.matchAll(currency)).some(m => Number(m[1].replace(/\D/g,'')) === amount);

// Keep an amount and its currency on one line. Everything else stays literal text.
export function agentText(value) {
  const text = String(value ?? '');
  let html = '', at = 0;
  for (const match of text.matchAll(currency)) {
    html += esc(text.slice(at,match.index)) + `<span class="rb-sum">${esc(match[0])}</span>`;
    at = match.index + match[0].length;
  }
  return html + esc(text.slice(at));
}

export const planText = (plan,field) => agentText(plan[field]);

export function agentList(items) {
  return Array.isArray(items) && items.length ? `<ul class="ai-list">${items.map(item => `<li>${agentText(item)}</li>`).join('')}</ul>` : '';
}
