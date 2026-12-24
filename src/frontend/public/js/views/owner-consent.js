import { esc, icon, date, badge, head, empty, purposeNames, purposeCopy, art } from './owner-ui.js';

const enabled = ({ record }) => !!record && !record.revoked_at;
const time = new Intl.DateTimeFormat('vi-VN', {
  hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Ho_Chi_Minh',
});

function purpose(row, index, releaseId) {
  const on = enabled(row);
  const title = purposeNames[row.purpose] || row.purpose;
  const status = on ? 'Đã đồng ý' : row.record ? 'Đã thu hồi' : 'Chưa đồng ý';
  const stamp = row.record ? `${on ? 'Cấp' : 'Thu hồi'} ngày ${date(row.record.revoked_at || row.record.granted_at)}` : '';
  const action = on ? 'Thu hồi quyền' : 'Xem và cấp quyền';
  return `<article class="ow-card ow-purpose" aria-labelledby="ow-use-${index}">
    <div class="ow-section">
      <span class="ow-use-icon">${icon(row.purpose === 'financing_share' ? 'coins' : 'brief')}</span>
      ${badge(status, on ? 'green' : '')}
    </div>
    <h3 id="ow-use-${index}">${esc(title)}</h3>
    <p>${esc(purposeCopy[row.purpose])}</p>
    <div class="ow-permission-control">
      <button type="button" class="ow-btn" data-ow="permission" data-index="${index}"
        aria-label="${action} · ${esc(title)}">${action}${icon(on ? 'lock' : 'arrow')}</button>
      ${stamp ? `<small>${stamp}</small>` : ''}
    </div>
    ${on && releaseId ? `<button type="button" class="ow-btn" data-ow="consent-preview" data-index="${index}">
      Xem phạm vi dữ liệu</button><p role="status"></p>` : ''}
  </article>`;
}

function eventRow(event) {
  const granted = event.action === 'grant';
  return `<li class="ow-event">
    <span class="ow-event-icon ${granted ? 'granted' : ''}">${icon(granted ? 'check' : 'lock')}</span>
    <div><strong>${granted ? 'Đã cấp quyền' : 'Đã thu hồi quyền'}</strong>
      <span>${esc(purposeNames[event.purpose] || event.purpose)}</span></div>
    <small>${esc(event.actor)}</small>
    <time datetime="${esc(event.at)}">${time.format(new Date(event.at))} · ${date(event.at)}</time>
  </li>`;
}

export function consent(data, shopName) {
  const active = data.purposes.filter(enabled).length;
  return head('Quyền sử dụng dữ liệu', `${shopName} · Bạn có thể cấp hoặc thu hồi riêng từng quyền.`) +
    `<div class="ow-consent ow-privacy">
      <section class="ow-action ow-permission">
        <div>${icon('shield')} Quyền đang cấp</div>
        ${art('lock')}
        <h2>${active} / ${data.purposes.length} <small>mục đích</small></h2>
        <p>Bạn vẫn có thể đối soát, xử lý chênh lệch và xem dòng tiền khi chưa cấp quyền.</p>
        <div class="ow-boundary">
          <strong>${icon('shop')} ${esc(shopName)}</strong>
          <p>Chỉ dùng doanh thu đã xác minh của cửa hàng này. Không bao gồm thông tin người mua.</p>
        </div>
      </section>
      <section class="ow-purposes" aria-label="Chọn mục đích sử dụng dữ liệu">
        ${data.purposes.map((row, index) => purpose(row, index, data.release_id)).join('') || empty('Chưa có mục đích nào cần bạn cho phép.')}
        <p class="ow-privacy-note">${icon('info')}<span>Finora chỉ ghi nhận lựa chọn của bạn, chưa gửi dữ liệu cho ngân hàng.
          Khi thu hồi, quyền sử dụng cho những lần tiếp theo sẽ dừng và lịch sử được giữ lại.</span></p>
      </section>
      <section class="ow-card ow-permission-history">
        <header class="ow-section"><h2>Lịch sử thay đổi quyền</h2>
          <span class="ow-meta">${esc(shopName)}</span></header>
        ${data.history.length ? `<ol role="list">${data.history.map(eventRow).join('')}</ol>` :
          empty('Chưa có lần cấp hoặc thu hồi quyền nào cho cửa hàng này.')}
      </section>
    </div>`;
}
