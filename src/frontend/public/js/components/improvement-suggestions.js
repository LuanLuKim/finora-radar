import { date, esc, icon, paymentLabel } from '../views/owner-ui.js';
import { segmentName } from '../views/owner-impact.js';
import { issueRows, ruleLabel, trialFigure, verifiedPlan } from './verified-plan.js';
import { planText } from './agent-text.js';

// The API binds each id to one release and plan. A channel alone can
// have several plans, even for the same payment partner.
export function suggestionFor(suggestions, plan, decision) {
  if (!plan) return null;
  const matches = suggestions?.filter(s => s.id && s.decision === decision &&
    ['channel','method','partner','code'].every(k => s[k] === plan[k]));
  return matches?.length === 1 ? matches[0] : null;
}

export function ownerQuestion(plan, decision) {
  const partner = paymentLabel(plan.partner,'partner');
  const questions = {
    ENG_BOOKS_MISMATCH: `Bút toán nào đang ghi khác chứng từ?`,
    STALE_FEE_SCHEDULE: `Có nên chốt lãi kênh này khi phí ${partner} còn lệch?`,
    FEE_NOT_ACCRUED: `Làm sao để báo cáo lãi tính đủ phí ${partner}?`,
    COMMISSION_NOT_ACCRUED: 'Làm sao để tính đủ hoa hồng khi xem lãi từng đơn?',
    WITHHOLDING_NOT_ACCRUED: 'Cần thay đổi gì để báo cáo phản ánh đủ khoản bị khấu trừ?',
    PLATFORM_SUBSIDY_MISSING: 'Làm sao để tính đủ phần sàn hỗ trợ khi xem doanh thu?',
    REFUND_NOT_SYNCED: 'Làm sao để báo cáo doanh thu cập nhật kịp các đơn hoàn tiền?',
    COD_NOT_REMITTED: `Làm sao để tiền thu hộ qua ${partner} về đủ và đúng hạn?`,
    SHIPPING_OMITTED: 'Làm sao để cửa hàng nhận đủ phần phí giao hàng?',
    TRANSFER_UNMATCHED: 'Làm sao để biết tiền chuyển khoản thuộc đơn nào?',
    PAYOUT_NETTING: 'Làm sao để kiểm soát khoản bị trừ khi nhận tiền?',
    CHARGEBACK: 'Làm sao để giảm rủi ro bị thu hồi tiền thanh toán?',
    change_provider: 'Đổi đối tác có đáng với chi phí chuyển đổi?',
    add: 'Có nên mở thêm cách thu tiền?',
    drop: 'Có nên thu hẹp cách thu tiền này?',
  };
  const key = plan.code || decision;
  return Object.hasOwn(questions,key) ? questions[key] : 'Cửa hàng nên thay đổi gì trong kỳ tới?';
}

export function byline(entry) {
  const sent = entry?.sent;
  if (!sent) return '';
  return `<div class="is-byline">
    <div><strong data-suggested-by>${icon('brief')} Kế toán ${esc(sent.author_name)} đề xuất</strong>
    <span>${date(sent.at)} · ${sent.seen_at ? 'Bạn đã xem' : 'Chờ bạn xem'}</span></div>
    ${sent.note ? `<p data-suggest-note>${esc(sent.note)}</p>` : ''}
  </div>`;
}

export function sendControl(entry) {
  if (!entry) return '';
  const sent = entry.sent;
  return `<div class="is-send" data-suggest-id="${esc(entry.id)}">
    ${sent ? `<div role="status" data-suggest-status>${icon('check')} <span>Đã gửi · ${esc(sent.author_name)} · ${date(sent.at)}
      <b>${sent.seen_at ? 'Chủ đã xem · '+date(sent.seen_at) : 'Chờ chủ xem'}</b></span></div>
      ${sent.note ? `<details><summary>Lời nhắn đã gửi</summary><p>${esc(sent.note)}</p></details>` : ''}` :
    `<button class="btn primary" type="button" data-suggest-open>Gửi chủ cửa hàng xem ${icon('arrow')}</button>`}
  </div>`;
}

function preview(plan, row, shop, channel) {
  const scope = [shop,channel,segmentName(row)].filter(Boolean).join(' · ');
  const figure = plan.code && trialFigure(row.process_trial);
  return `<form>
    <div class="drawer-head"><h2 id="is-title">Gửi chủ cửa hàng xem</h2>
      <button type="button" class="icon-btn" data-suggest-cancel aria-label="Đóng">×</button></div>
    <div class="is-preview">
      <small>${esc(scope)}</small><h3>${esc(ownerQuestion(plan,row.decision))}</h3>
      ${figure ? `<strong>${esc(figure)}</strong>` : ''}
      <p>${planText(plan,'current_effect')}</p><p><b>${ruleLabel}</b> · ${planText(plan,'title')}</p>
      <p>${planText(plan,'owner')}</p>
      <label for="is-note">Lời nhắn cho chủ <span>Không bắt buộc · Tối đa 500 ký tự</span></label>
      <textarea id="is-note" name="note" rows="3" maxlength="500" placeholder="Bạn muốn chủ cân nhắc điều gì cho kỳ tới?"></textarea>
      <p>Chủ sẽ thấy tên bạn, lời nhắn và phân tích trong Cải tiến vận hành. Gửi để xem xét, chưa áp dụng thay đổi.</p>
      <p role="alert" hidden></p>
    </div>
    <div class="drawer-actions"><button type="button" class="btn" data-suggest-cancel>Hủy</button>
      <button type="submit" class="btn primary" data-suggest-send>Gửi đề xuất</button></div>
  </form>`;
}

export function mountSuggestions(page, {mid, release, shop, channelNames, active, request, reload}) {
  const dialog = page.querySelector('[data-suggest-dialog]');
  let choices = new Map(), chosen, sending = false;
  page.addEventListener('click', e => {
    if (!active() || sending) return;
    if (e.target.closest('[data-suggest-cancel]')) return dialog.close();
    const open = e.target.closest('[data-suggest-open]');
    if (!open) return;
    chosen = choices.get(open.closest('[data-suggest-id]').dataset.suggestId);
    if (!chosen) return;
    const {plan,row} = chosen;
    dialog.innerHTML = preview(plan,row,shop,channelNames[row.channel] || row.channel);
    dialog.showModal();
  });
  dialog.addEventListener('cancel', e => { if (sending) e.preventDefault(); });
  dialog.addEventListener('submit', async e => {
    e.preventDefault();
    if (!chosen || sending || !active()) return;
    const {entry} = chosen;
    const note = e.target.elements.note.value.trim();
    const alert = dialog.querySelector('[role=alert]');
    const submit = dialog.querySelector('[data-suggest-send]');
    sending = true;
    alert.hidden = true;
    submit.textContent = 'Đang gửi…';
    for (const field of e.target.elements) field.disabled = true;
    try {
      const result = await request(`/api/merchants/${encodeURIComponent(mid)}/recommendations/suggest`,
        {action:'send', release_id:release, id:entry.id, note});
      if (!active()) return;
      if (result?.id !== entry.id || !result.sent) throw new Error('unconfirmed');
      dialog.close();
      entry.sent = result.sent;
      // COD and channel views can show the same proposal.
      for (const host of page.querySelectorAll('[data-suggest-id]')) {
        if (host.dataset.suggestId === entry.id) host.outerHTML = sendControl(entry);
      }
    } catch (error) {
      if (!active()) return;
      if (error.status === 409) {
        dialog.close();
        await reload('Đề xuất đã thay đổi hoặc được gửi từ thiết bị khác. Kiểm tra trạng thái mới.');
      } else {
        alert.textContent = error.status === 403 ? 'Bạn không có quyền gửi cho cửa hàng này.' :
          'Chưa xác nhận được kết quả. Bạn có thể thử lại với cùng lời nhắn.';
        alert.hidden = false;
      }
    } finally {
      sending = false;
      submit.textContent = 'Gửi đề xuất';
      for (const field of e.target.elements) field.disabled = false;
    }
  });
  return (rows, suggestions) => {
    choices = new Map();
    for (const row of rows.flatMap(issueRows)) {
      const plan = verifiedPlan(row);
      const entry = suggestionFor(suggestions, plan, row.decision);
      if (entry && !entry.sent) choices.set(entry.id,{entry,plan,row});
    }
  };
}
