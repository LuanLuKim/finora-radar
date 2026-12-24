import { date, esc, icon, money, row } from './owner-ui.js';

const daysAfter = cut => Array.from({ length: 7 }, (_, i) =>
  new Date(Date.parse(cut) + (i + 1) * 86400000).toISOString().slice(0, 10));

export function parseVnd(text) {
  const raw = text.trim();
  if (!/^(?:\d+|\d{1,3}(?:\.\d{3})+)$/.test(raw)) return null;
  const value = Number(raw.replaceAll('.', ''));
  return Number.isSafeInteger(value) ? value : null;
}

// Require an exact, in-scope breakdown for every contributing day before naming a store.
function largestReceipt(stores, receipts) {
  const amounts = new Map(stores.map(shop => [shop.id, 0]));
  for (const entry of receipts) {
    if (!entry.amount_vnd) continue;
    if (!Array.isArray(entry.stores)) return null;
    let sum = 0;
    for (const item of entry.stores) {
      const id = item?.merchant_id;
      if (!id || !amounts.has(id) || !Number.isSafeInteger(item.amount_vnd) || item.amount_vnd < 0) return null;
      sum += item.amount_vnd;
      amounts.set(id, amounts.get(id) + item.amount_vnd);
    }
    if (sum !== entry.amount_vnd) return null;
  }
  const [id, amount] = [...amounts].sort((a, b) => b[1] - a[1])[0];
  return { name: stores.find(shop => shop.id === id).name || id, amount };
}

// Available cash is already net of reserves. Only dated receipts after the snapshot can add to it.
export function estimateExpense({ as_of, end, position, stores = [] }, day, cash, expense) {
  const days = daysAfter(as_of || end);
  const index = days.indexOf(day);
  if (index < 0 || !Array.isArray(position?.schedule)) return null;
  const eligible = days.slice(0, index + 1);
  const receipts = position.schedule.filter(item => eligible.includes(item.date));
  let incoming = 0;
  for (const item of receipts) {
    if (!Number.isSafeInteger(item.amount_vnd) || item.amount_vnd < 0) return null;
    incoming += item.amount_vnd;
  }
  if (!Number.isSafeInteger(incoming)) return null;
  if (!Number.isSafeInteger(cash) || cash < 0 || !Number.isSafeInteger(expense) || expense <= 0) return { incoming };
  const now = cash - expense;
  if (!Number.isSafeInteger(now + incoming)) return null;
  const plan = { incoming, now, onTime: now + incoming, atRisk: Math.min(incoming, Math.max(0, -now)) };
  if (stores.length > 1 && now < 0 && incoming > 0) {
    const largest = largestReceipt(stores, receipts);
    plan.delay = largest && { ...largest, other: incoming - largest.amount, balance: plan.onTime - largest.amount };
  }
  return plan;
}

const balance = n => n === 0 ? 'Vừa đủ' : n > 0 ? 'Dư ' + money(n) : 'Thiếu ' + money(-n);

function update(dialog, model) {
  const day = dialog.querySelector('select').value;
  const [cash, cost] = Array.from(dialog.querySelectorAll('input'), field => {
    const value = parseVnd(field.value);
    const invalid = field.value !== '' && (value === null || (field.name === 'cost' && value === 0));
    field.setAttribute('aria-invalid', String(invalid));
    field.nextElementSibling.textContent = invalid
      ? (value === 0 ? 'Khoản chi phải lớn hơn 0 ₫' : 'Nhập số nguyên từ 0 ₫')
      : field.value ? money(value) : '';
    return value;
  });
  const answer = dialog.querySelector('[role="status"]');
  const plan = estimateExpense(model, day, cash, cost);
  const meter = dialog.querySelector('.ow-plan-meter');
  meter.hidden = plan?.now == null;
  if (!meter.hidden) {
    // The bar shows only the part of each source needed for this expense.
    meter.style.setProperty('--cash', Math.min(1, cash / cost));
    meter.style.setProperty('--combined', Math.min(1, (cash + plan.incoming) / cost));
  }
  if (!plan) {
    answer.textContent = 'Chưa đủ dữ liệu để tính. Kiểm tra lại lịch và số tiền.';
    return;
  }
  answer.innerHTML = `<p>Dự kiến về đến hết ${date(day).slice(0, 5)}</p><strong>${money(plan.incoming)}</strong>`;
  if (plan.now == null) {
    answer.insertAdjacentHTML('beforeend', '<p>Nhập hai số tiền để xem bạn có đủ tiền chi hay không.</p>');
    return;
  }
  const note = plan.now >= 0 ? 'Tiền sẵn có đủ chi dù tiền về trễ.'
    : plan.onTime < 0 ? 'Ngay cả khi tiền về đúng lịch, bạn vẫn thiếu ' + money(-plan.onTime) + '.'
    : 'Cần ít nhất ' + money(plan.atRisk) + ' về trước giờ chi.';
  const delay = plan.delay;
  const scenario = delay
    ? `<p class="ow-plan-delay">Nếu riêng <strong>${esc(delay.name)}</strong> nhận trễ ${money(delay.amount)}, dự kiến chỉ còn ${money(delay.other)} về kịp. <strong class="${delay.balance < 0 ? 'caution' : 'covered'}">${balance(delay.balance)}</strong>.</p>`
    : delay === null ? '<p>Chưa đủ chi tiết để ước tính riêng từng cửa hàng.</p>' : '';
  answer.insertAdjacentHTML('beforeend',
    row('Nếu chưa có tiền về', balance(plan.now)) +
    row('Nếu tiền về kịp lúc', balance(plan.onTime)) +
    `<p class="${plan.now >= 0 ? 'covered' : 'caution'}">${note}</p>` + scenario);
}

export function mountPlanner(root, getModel) {
  const dialog = document.createElement('dialog');
  dialog.className = 'ow-dialog ow-plan';
  dialog.setAttribute('aria-labelledby', 'ow-plan-title');
  document.body.append(dialog);
  dialog.addEventListener('close', () => dialog.replaceChildren());
  dialog.addEventListener('input', () => update(dialog, getModel()));
  dialog.addEventListener('click', event => {
    if (event.target.closest('[data-close-plan]')) dialog.close();
  });
  window.addEventListener('hashchange', () => { if (dialog.open) dialog.close(); });
  root.addEventListener('click', event => {
    if (!event.target.closest('[data-plan]')) return;
    const model = getModel();
    if (!model?.position || dialog.open) return;
    const cut = model.as_of || model.end;
    const pooled = model.stores.length > 1;
    const scope = pooled ? 'Gộp ' + model.stores.length + ' cửa hàng' : model.stores[0].name;
    const selected = Number(root.querySelector('[data-day][aria-pressed="true"]')?.dataset.day ?? 0);
    const options = daysAfter(cut).map((day, i) =>
      `<option value="${day}" ${i === selected ? 'selected' : ''}>${date(day)}</option>`).join('');
    dialog.innerHTML = `<header class="ow-section"><h2 id="ow-plan-title">${icon('wallet')} Ước tính khoản chi</h2>
        <button type="button" data-close-plan aria-label="Đóng">×</button></header>
      <p class="ow-meta">${esc(scope)} · Dữ liệu đến ${date(cut)}</p>
      <div class="ow-plan-body">
        <div class="ow-plan-inputs">
        <p id="ow-plan-guide">${pooled ? 'Giả sử có thể chuyển tiền giữa các cửa hàng trước giờ chi. ' : ''}Nhập số dư sau khi trừ <strong>${money(model.position.refund_vnd)}</strong> phải hoàn khách và các khoản bắt buộc. Finora không trừ lại.</p>
        <label class="ow-field" for="ow-plan-cash">${pooled ? 'Tổng tiền có thể chi' : 'Tiền sẵn có để chi'} (₫)
          <input id="ow-plan-cash" name="cash" autofocus inputmode="numeric" autocomplete="off" placeholder="Ví dụ 500.000" aria-describedby="ow-plan-guide ow-cash-hint">
          <small id="ow-cash-hint"></small></label>
        <label class="ow-field" for="ow-plan-cost">Khoản cần chi (₫)
          <input id="ow-plan-cost" name="cost" inputmode="numeric" autocomplete="off" placeholder="Ví dụ 900.000" aria-describedby="ow-cost-hint">
          <small id="ow-cost-hint"></small></label>
          <label class="ow-field">Ngày cần chi<select>${options}</select></label>
        </div>
        <div class="ow-plan-result">
          <div role="status" aria-atomic="true"></div>
          <div class="ow-plan-meter" hidden>
            <div aria-hidden="true"><i></i><i></i></div>
            <small>Phần chi từ tiền sẵn có</small><small>Cần tiền về</small><small>Còn thiếu</small>
          </div>
        </div>
      </div>
      <p class="ow-foot">Tính từ ngày sau mốc chốt đến hết ngày chi, giả sử tiền về trước lúc trả. Lịch có thể thay đổi. Số đã nhập sẽ xóa khi đóng.</p>`;
    update(dialog, model);
    dialog.showModal();
  });
}
