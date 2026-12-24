import { date, decisions, esc, money, paymentLabel } from './owner-ui.js';

const actions = { start: 'Đã bắt đầu', continue: 'Tiếp tục', pause: 'Tạm dừng', stop: 'Dừng', time: 'Ghi thời gian' };
const metrics = { fee: 'Phí bình quân mỗi đơn', days: 'Ngày nhận đủ tiền · trung vị',
  late: 'Tỷ lệ trễ sau ân hạn', open: 'Tổng còn thiếu sau ân hạn' };
function display(key, value, change = false) {
  if (!Number.isFinite(value)) return change ? 'Chưa đủ dữ liệu' : '—';
  const unit = key === 'days' ? ' ngày' : key === 'late' ? change ? ' điểm %' : '%' : '';
  return (change && value > 0 ? '+' : '') + (unit ? value.toLocaleString('vi-VN') + unit : money(value));
}
export function comparison({ before, after, changes, complete, min_sample }) {
  const period = side => `<small>${date(side.start)} – ${date(side.end)} · ${side.orders} đơn</small>`;
  return `<div class="st-sides"><div>Trước ${period(before)}</div><div>Sau ${period(after)}</div></div>
    ${!complete ? '<p class="st-alert">Chưa đủ hai kỳ trọn vẹn. Chỉ hiển thị các đơn đã có dữ liệu.</p>' : ''}
    <div class="st-grid"><div class="st-head"><span>Chỉ số</span><span>Trước</span><span>Sau</span><span>Thay đổi</span></div>
    ${Object.entries(metrics).map(([key, label]) => `<div><span>${label}</span>
      ${[before, after].map(side => `<span>${display(key, side[key].value)}<small>${side[key].sample} đơn</small></span>`).join('')}
      <strong>${display(key, changes[key], true)}</strong></div>`).join('')}</div>
    <small>So sánh khi mỗi kỳ có ít nhất ${min_sample} đơn đủ dữ liệu cho từng chỉ số. Biến động quan sát được chưa chứng minh tác động của chiến lược hay số tiền tiết kiệm.</small>
    <details class="st-method"><summary>Cách tính và phạm vi</summary>
      <p>Cùng cửa hàng, kênh bán và phương thức, chia theo ngày bán. Loại đơn hủy, còn phải hoàn khách, thanh toán tách nhiều phần và tiền mặt. Cơ cấu đơn và nhà cung cấp có thể thay đổi.</p>
      <p>Chỉ dùng đơn nhận đủ để đo số ngày từ lúc bán đến ghi có và phí thanh toán trên bảng kê hoặc phí thu hộ COD trên vận đơn. Không cộng hoa hồng, không quy đổi theo năm.</p>
      <p>Với đơn đã hết ân hạn, xem ngày nhận đủ hoặc tình trạng còn thiếu tại ngày chốt. Tổng còn thiếu phụ thuộc số đơn và thời gian đã qua, không cộng với tiền về hoặc số tiền thu hồi.</p>
    </details>`;
}

const activeTrial = item => ['start', 'continue'].includes(item?.action);
const scope = item => esc(item.label + ' · ' + paymentLabel(item.method));
const sides = { before: 'Kỳ trước', after: 'Kỳ sau' };
const duration = minutes => Math.floor(minutes / 60) + ' giờ ' + minutes % 60 + ' phút';

function timeReport(item, owner) {
  const logs = item.time_logs || {}, delta = item.weekly_hours_delta;
  const periods = Object.entries(sides);
  const elapsed = periods.filter(([side]) => item.metrics[side].end <= item.measured_on);
  const summary = Number.isFinite(delta)
    ? (delta === 0 ? 'Không đổi' : (delta < 0 ? 'Giảm ' : 'Tăng ') +
      Math.abs(delta).toLocaleString('vi-VN', { maximumFractionDigits: 3 }) + ' giờ/tuần')
    : 'Chưa đủ dữ liệu so sánh';
  const report = periods.map(([side, title]) => {
    const log = logs[side];
    return `<div>${title} · ${log ? duration(log.minutes) : 'Chưa ghi'}
      ${log ? `<small>${esc(log.actor_name)} khai báo ngày ${date(log.at)}</small>` : ''}</div>`;
  }).join('');
  const fields = elapsed.map(([side, title]) => `<fieldset>
    <legend>${title} · ${date(item.metrics[side].start)} – ${date(item.metrics[side].end)}</legend>
    <label>Giờ<input type="number" min="0" max="${24 * item.days}" step="1" name="${side}Hours" inputmode="numeric"></label>
    <label>Phút<input type="number" min="0" max="59" step="1" name="${side}Minutes" inputmode="numeric"></label>
    </fieldset>`).join('');
  return `<section class="st-time">
    <h3>Thời gian đối soát do chủ cửa hàng khai báo</h3>
    <div class="st-sides">${report}</div><b>${summary}</b>
    <small>Chỉ tính khi đủ hai kỳ, mỗi kỳ có ít nhất ${item.metrics.min_sample} đơn cùng phạm vi và có thời gian đã khai. Không quy thành tiền hoặc kết luận nguyên nhân.</small>
    ${owner && fields ? `<details class="st-method"><summary>Ghi thời gian đối soát</summary>
      <form data-st-time="${esc(item.channel)}">
        <small>Nhập tổng thời gian thực tế cho ${scope(item)}. Bỏ trống cả hai ô để giữ số cũ của kỳ đó. Chỉ ghi cho kỳ đã kết thúc.</small>
        ${fields}<label class="st-confirm"><input type="checkbox" required>Tôi xác nhận thời gian đã ghi.</label>
        <button type="submit">Lưu thời gian</button>
      </form></details>` : ''}
    </section>`;
}

function result(item, owner) {
  return `<section class="st-result"><h3>${scope(item)} · ${esc(decisions[item.decision] || item.decision)}</h3>
    <p>${actions[item.action]} · ${esc(item.started_by)} xác nhận bắt đầu ${date(item.start)} · Dữ liệu đến ${date(item.measured_on)}</p>
    ${item.monitoring ? '<small>Đã cập nhật từ dữ liệu mới nhập. Chênh lệch giữa hai kỳ chưa chứng minh nguyên nhân.</small>' : ''}
    ${comparison(item.metrics)}
    ${timeReport(item, owner)}
    <details class="st-method"><summary>Lịch sử theo dõi (${item.history.length})</summary>
      ${item.history.map(row => `<p>${date(row.at)} · ${esc(row.actor_name)} · ${actions[row.action]} · ${esc(paymentLabel(row.method))} · Từ ${date(row.start)}
        ${Object.entries(row.logged || {}).map(([side, value]) => ' · ' + sides[side] + ' ' + duration(value)).join('')}</p>`).join('')}
    </details>
    ${owner && activeTrial(item) ? `<form data-st-decision="${esc(item.channel)}">
      <label>Ghi nhận quyết định<select required name="action"><option value="">Chọn quyết định</option>
        <option value="continue">Tiếp tục</option><option value="pause">Tạm dừng</option><option value="stop">Dừng</option></select></label>
      <button type="submit">Lưu quyết định</button><small>Chỉ ghi nhận trong Finora. Khi tạm dừng hoặc dừng, kết quả được chốt. Thử lại cần xác nhận ngày mới.</small></form>` : ''}
  </section>`;
}

export async function mountTracking(host, mid, release, owner, channel = '') {
  const api = window.Finora.accountantApi;
  const path = '/api/merchants/' + encodeURIComponent(mid) + '/strategy/trials';
  const user = window.Finora.identity.id;
  const active = () => root.isConnected && window.Finora.identity.id === user;
  const root = document.createElement('details');
  root.className = 'st-panel';
  root.open = !owner || !!channel;
  root.innerHTML = '<summary>Kết quả thực tế</summary><p role="status">Đang tải số liệu…</p>';
  host.replaceChildren(root);
  let model, options, trials, sequence = 0;
  async function read(suffix, body) {
    const value = await api.request(path + suffix, body);
    if (value.merchant_id !== mid || value.release_id !== release) throw Object.assign(Error(), { status: 409 });
    return value;
  }
  const current = code => model.trials.find(t => t.channel === code);
  function show(data, message = '') {
    model = data;
    options = model.options.filter(o => !channel || o.channel === channel)
      .sort((a, b) => Number(!!b.decision) - Number(!!a.decision) || b.orders - a.orders);
    trials = model.trials.filter(t => !channel || t.channel === channel);
    root.innerHTML = `<summary>Kết quả thực tế · ${trials.length ? trials.length + ' chiến lược đã ghi nhận' : 'So sánh hai kỳ'}</summary>
      <div class="st-body"><div role="status">${esc(message)}</div>
        ${trials.map(item => result(item, owner)).join('')}
        ${!trials.length ? '<p>Chưa có ngày bắt đầu được xác nhận. Lưu chiến lược chưa đồng nghĩa với đã triển khai.</p>' : ''}
        ${options.length ? `<h3>Đối chiếu theo ngày bắt đầu</h3>
          <form data-st-compare><label>Kênh và cách thu<select name="scope">
            ${options.map((o, i) => `<option value="${i}">${scope(o)} · ${o.orders} đơn</option>`).join('')}</select></label>
            <label>Ngày bắt đầu<input type="date" required max="${model.as_of}" name="start"></label>
            <label>Mỗi kỳ<select name="days"><option value="14">14 ngày</option><option value="28">28 ngày</option></select></label>
            <button type="submit">Xem trước</button></form><div data-st-preview></div>`
          : '<p>Chưa có đơn đủ điều kiện so sánh trong phạm vi này.</p>'}</div>`;
  }
  function failure(error, target) {
    if (!active() || !target.isConnected) return;
    target.innerHTML = `<p role="alert">${error.status === 409 ? 'Dữ liệu hoặc lựa chọn đã đổi. Tải lại trang trước khi tiếp tục.' :
      error.status === 403 ? 'Tài khoản chưa có quyền ghi nhận.' :
      error.status === 400 ? 'Kiểm tra ngày và phạm vi đối chiếu.' : 'Chưa xác nhận được kết quả. Tải lại để kiểm tra.'}</p>`;
  }
  try {
    const data = await read('');
    if (!active() || !root.isConnected) return;
    show(data);
  } catch (error) {
    failure(error, root.querySelector('[role=status]'));
    return;
  }
  const find = name => root.querySelector(name);
  root.addEventListener('input', event => {
    if (event.target.closest('[data-st-compare]')) {
      sequence++;
      find('[data-st-preview]').replaceChildren();
    }
  });
  root.addEventListener('submit', async event => {
    event.preventDefault();
    event.stopPropagation();
    if (!active() || root.dataset.busy) return;
    const form = event.target, time = form.dataset.stTime, act = form.dataset.stDecision || time, source = find('[data-st-compare]');
    const entry = act ? current(act) : options[Number(source.elements.scope.value)];
    const scopeFields = act ? {} : { method: entry.method, start: source.elements.start.value, days: Number(source.elements.days.value) };
    const fields = { channel: entry.channel, release_id: release, ...scopeFields };
    const submit = form.querySelector('button'), token = ++sequence;
    const errorHost = document.createElement('div');
    form.querySelector('[data-st-error]')?.remove();
    errorHost.dataset.stError = '';
    form.append(errorHost);
    submit.disabled = true;
    try {
      if (form === source) {
        const preview = find('[data-st-preview]');
        preview.innerHTML = '<p role="status">Đang so sánh…</p>';
        const { metrics } = await read('/compare', fields);
        if (!active() || token !== sequence || !form.isConnected) return;
        const allowed = owner && entry.decision && !activeTrial(current(entry.channel));
        preview.innerHTML = `<h3>Xem trước · ${scope(entry)}</h3>${comparison(metrics)}
          ${allowed ? `<form data-st-start>
            <label class="st-confirm"><input type="checkbox" required>Tôi xác nhận đã áp dụng “${esc(decisions[entry.decision] || entry.decision)}” cho ${scope(entry)} từ ${date(fields.start)}.</label>
            <button type="submit">Ghi nhận bắt đầu</button><small>Chỉ lưu mốc theo dõi, không thay đổi dịch vụ thanh toán.</small></form>`
            : `<small>${!owner ? 'Chủ cửa hàng xác nhận ngày triển khai và quyết định tiếp tục.' :
              !entry.decision ? 'Cần lưu chiến lược cho kênh này trước khi ghi nhận bắt đầu.' : 'Kênh đang được theo dõi. Xem kết quả ở trên.'}</small>`}`;
        return;
      }
      if (!owner) return;
      const minutes = {};
      if (time) {
        for (const side of Object.keys(sides)) {
          const hours = form.elements[side + 'Hours']?.value;
          const mins = form.elements[side + 'Minutes']?.value;
          if (hours || mins) minutes[side] = Number(hours || 0) * 60 + Number(mins || 0);
        }
        if (!Object.keys(minutes).length || Object.values(minutes).some(n => n > entry.days * 24 * 60)) {
          errorHost.innerHTML = '<p role="alert">Nhập thời gian cho ít nhất một kỳ, tối đa 24 giờ mỗi ngày.</p>';
          return;
        }
      }
      root.dataset.busy = 'true';
      root.inert = true;
      const command = time ? { minutes } : act ? { action: form.elements.action.value } :
        { action: 'start', selection_version: entry.selection_version };
      const next = await read(time ? '/time' : '', { ...fields, confirmed: true, ...command,
        version: current(entry.channel)?.version || 0 });
      if (active() && form.isConnected) {
        show(next, time ? 'Đã lưu thời gian đối soát.' : 'Đã lưu quyết định nội bộ.');
        root.scrollIntoView({ block: 'start' });
      }
    } catch (error) {
      if (form === source && token === sequence) find('[data-st-preview]').replaceChildren();
      if (token === sequence) failure(error, errorHost);
    } finally {
      submit.disabled = false;
      root.inert = false;
      delete root.dataset.busy;
    }
  });
}
