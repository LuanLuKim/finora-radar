(function (Finora) {
  'use strict';
  const { esc } = Finora.lib.format;
  const { money } = Finora.views.orderStatus;
  const columns = 'Mã cửa hàng;Mã đơn;Mã thanh toán;Mã hoàn;Số tiền;Trạng thái;Thời điểm';
  const labels = { add: 'Thêm mới', update: 'Cập nhật', duplicate: 'Đã có', error: 'Cần sửa' };
  const measures = [
    ['settled_vnd', 'Đã hoàn'], ['remaining_vnd', 'Còn phải hoàn'],
    ['pending_vnd', 'Đang chờ'], ['max_new_request_vnd', 'Có thể đề nghị mới'],
  ];

  function comparison(changes) {
    return changes.map(({order_id, before, after}) =>
      `<table class="rc-table"><caption>${esc(order_id)}</caption>
        <thead><tr><th scope="col">Tiền khách</th><th scope="col">Trước</th><th scope="col">Sau</th></tr></thead>
        <tbody>${measures.map(([key, name]) => `<tr><th scope="row">${name}</th>
          <td>${money(before[key])}</td><td>${money(after[key])}</td></tr>`).join('')}</tbody></table>`).join('');
  }

  function preview(result) {
    const invalid = result.rows.filter(r => r.action === 'error').length;
    const heading = invalid ? `Có ${invalid} dòng cần sửa. Chưa ghi nhận dòng nào.`
      : result.duplicate ? 'Tất cả biên nhận đã có. Số dư giữ nguyên.'
        : result.can_apply ? `${result.changes.length} đơn sẽ thay đổi khi xác nhận` : 'Chưa có biên nhận hợp lệ.';
    const rows = result.rows.map(row => `<li class="${row.action === 'error' ? 'rc-error' : ''}">
      <b>Dòng ${esc(row.line)} · ${labels[row.action] || 'Kiểm tra'}</b>
      ${[row.order_id, row.payment_id, row.refund_id, Number.isSafeInteger(row.amount_vnd) ? money(row.amount_vnd) : '']
        .filter(Boolean).map(esc).join(' · ')}
      ${row.message ? `<span>${esc(row.message)}</span>` : ''}
      ${row.unlinked ? `<span>Đối chiếu mã hoàn với cổng, sửa tệp nguồn và tải lại. Không tự ghép theo số tiền.</span>
        ${(row.verify_charges || []).map(charge => `<span>Lần thu cần kiểm tra · ${esc(charge.payment_id)} · ${esc(charge.provider_txn_id)} · còn ${money(charge.remaining_vnd)}</span>`).join('')}` : ''}</li>`).join('');
    return `<h3>${heading}</h3>${result.can_apply ? comparison(result.changes) : ''}
      <details ${invalid || !result.can_apply ? 'open' : ''}><summary>Kiểm tra ${result.rows.length} dòng</summary>
      <ul>${rows}</ul></details>${result.can_apply ?
        '<p>Chỉ xác nhận sau khi đối chiếu biên nhận gốc. Các phiếu dùng dữ liệu cũ phải được kiểm tra lại. Thao tác này không chuyển tiền.</p>' : ''}`;
  }

  function open(mid, release, errorText) {
    if (document.querySelector('dialog.rc-import')) return;
    const dialog = document.createElement('dialog');
    dialog.className = 'ac-dialog rc-import';
    dialog.setAttribute('aria-labelledby', 'rc-title');
    dialog.innerHTML = `<div class="ac-rowhead"><h2 id="rc-title">Nhập biên nhận hoàn tiền</h2>
      <button type="button" class="ac-close" aria-label="Đóng">×</button></div>
      <p>Cửa hàng <b>${esc(mid)}</b> · Chọn CSV UTF-8 tối đa 48 KB. Finora kiểm tra từng dòng trước khi cập nhật.</p>
      <details><summary>Cấu trúc tệp và mẫu trống</summary>
        <p>${columns.replaceAll(';', ' · ')}</p>
        <p>Trạng thái gồm Đã hoàn, Đang chờ hoặc Thất bại. Dùng số tiền nguyên theo đồng và thời điểm dạng ngày/tháng/năm giờ:phút. Mỗi dòng cần mã hoàn của cổng thanh toán.</p>
        <a class="text-btn" href="data:text/csv;charset=utf-8,${encodeURIComponent('\uFEFF' + columns + '\r\n')}" download="refund-receipts.csv">Tải CSV trống</a>
      </details>
      <label>Biên nhận từ cổng hoặc sàn<input type="file" accept=".csv,text/csv"></label>
      <div class="rc-results" aria-live="polite"></div>
      <div class="ac-feedback" role="alert"></div>
      <div class="ac-dialog-actions"><button type="button" class="ac-btn rc-cancel">Hủy</button>
      <button type="button" class="ac-btn ac-primary rc-submit" disabled>Xem trước</button></div>`;
    document.body.append(dialog);
    const find = selector => dialog.querySelector(selector);
    const file = find('input'), submit = find('.rc-submit'), alert = find('[role=alert]'), results = find('.rc-results');
    const path = '/api/merchants/' + encodeURIComponent(mid) + '/receipts/';
    const identity = Finora.identity.id;
    let reviewed = null, busy = false, committed = false;
    const close = () => {
      if (busy) return;
      dialog.close();
      if (committed) {
        const url = new URL(location.href);
        url.searchParams.set('shop', mid);
        url.searchParams.delete('case');
        if (url.href === location.href) location.reload();
        else location.replace(url.href);
      }
    };
    dialog.addEventListener('close', () => dialog.remove(), { once: true });
    dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
    find('.ac-close').onclick = find('.rc-cancel').onclick = close;
    file.onchange = () => {
      reviewed = null;
      results.textContent = '';
      alert.textContent = '';
      submit.textContent = 'Xem trước';
      submit.disabled = !file.files.length;
    };
    submit.onclick = async () => {
      if (busy || !file.files.length) return;
      if (committed) return close();
      const confirm = Boolean(reviewed);
      busy = file.disabled = submit.disabled = true;
      submit.textContent = confirm ? 'Đang cập nhật…' : 'Đang đối chiếu…';
      alert.textContent = '';
      try {
        if (identity !== Finora.identity.id || Finora.state.store.state.store !== mid) throw {status: 409};
        const selected = file.files[0];
        if (!selected.size || selected.size > 48 * 1024) throw {status: 413};
        let csv;
        try {
          csv = reviewed?.csv ?? new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(await selected.arrayBuffer());
        } catch {
          throw { invalidEncoding: true };
        }
        const payload = {csv, release_id: release};
        if (confirm) Object.assign(payload, {preview_id: reviewed.id, confirm: true});
        const data = await Finora.accountantApi.request(path + (confirm ? 'apply' : 'preview'), payload);
        if (data.merchant_id !== mid || (!confirm && data.release_id !== release)) throw {status: 409};
        if (confirm && (data.applied || data.duplicate)) {
          committed = true;
          results.innerHTML = `<h3>${data.applied ? 'Đã cập nhật chứng từ' : 'Biên nhận đã được ghi nhận'}</h3>
            ${comparison(data.changes)}<p>${data.projection_pending ? 'Đã lưu. Cần tải lại để đồng bộ hồ sơ.' :
              'Mở lại danh sách để xem số dư và việc cần làm theo chứng từ mới.'}</p>`;
          find('.rc-cancel').hidden = true;
        } else {
          results.innerHTML = preview(data);
          reviewed = data.can_apply && data.preview_id ? {id: data.preview_id, csv} : null;
        }
      } catch (error) {
        if (error.status === 409) reviewed = null;
        alert.textContent = error.status === 413 ? 'Chọn tệp có dữ liệu, tối đa 48 KB.' :
          error.invalidEncoding ? 'Không đọc được tệp. Hãy lưu thành CSV UTF-8.' : errorText(error);
      } finally {
        busy = false;
        file.disabled = committed;
        submit.textContent = committed ? 'Mở lại danh sách' : reviewed ? 'Xác nhận cập nhật' : 'Xem trước';
        submit.disabled = !committed && !reviewed && !alert.textContent;
        (alert.textContent ? alert : results).scrollIntoView({block: 'nearest'});
      }
    };
    dialog.showModal();
  }

  function balances(data, order) {
    const {refund_balance: balance, batch} = data.case;
    let content = '';
    const prior = data.prior_proposal || (balance?.pending_vnd && data.proposal_history?.find(item =>
      item.action_kind === 'refund' && item.release_id !== data.case.release_id &&
      item.decisions.some(d => d.decision === 'approve') && !item.decisions.some(d => d.decision === 'reject')));
    if (prior) content = `<p class="rc-hold">Bản ${esc(prior.version)} đã dừng sau khi cập nhật chứng từ. Lượt duyệt cũ không áp dụng cho bản mới.</p>`;
    if (balance) {
      const waiting = balance.pending_vnd > 0;
      const settled = balance.status === 'settled';
      const unknown = balance.status === 'unverified';
      const sent = ['handed_off', 'sent_simulated', 'awaiting_response'].includes(data.status);
      const caption = settled ? 'Đã hoàn đủ' : waiting ? 'Đang chờ hoàn' :
        unknown ? 'Cần kiểm tra' : sent ? 'Còn phải xác minh' : 'Có thể đề nghị hoàn';
      const amount = settled ? balance.settled_vnd : waiting ? balance.pending_vnd :
        sent ? balance.remaining_vnd : balance.max_new_request_vnd;
      const tip = waiting ? 'Đã có yêu cầu đang chờ. Chưa lập thêm yêu cầu hoàn.'
        : unknown ? 'Kiểm tra lại mã hoàn và lần thu gốc.'
          : settled ? 'Đã khớp biên nhận với giao dịch gốc.'
            : sent ? 'Đã bàn giao. Kiểm tra kết quả tại cổng trước khi xử lý tiếp.'
              : 'Kiểm tra trạng thái tại cổng trước khi trình duyệt.';
      const cancelled = data.case.primary_code === 'CANCEL_NOT_REFUNDED';
      const lines = order ? [
        ['Khách đã trả', order.collected_vnd], [cancelled ? 'Phải trả sau hủy' : 'Khách phải trả', cancelled ? 0 : order.payable],
        ['Đã hoàn', balance.settled_vnd], ['Còn phải hoàn', balance.remaining_vnd],
      ] : measures.map(([key, name]) => [name, balance[key]]);
      const note = !settled && data.case.recheck_on ? ' Kiểm lại ' + Finora.views.orderStatus.when(data.case.recheck_on) + '.' : '';
      content += `<section class="rc-balances rc-summary ${waiting || sent || unknown ? 'rc-wait' : ''}" aria-label="Đối chiếu tiền hoàn">
        <div class="rc-limit">
          <div><span>${caption}</span><strong class="num">${money(amount)}</strong></div>
          ${!Finora.accountantApi.explicit && !settled ? '<button class="ac-btn" type="button" data-cmd="receipts">Nhập biên nhận</button>' : ''}
          <p>${tip}${esc(note)}</p>
        </div>
        <div class="rc-breakdown"><dl>${lines.map(([label, value]) => `<div><dt>${label}</dt><dd>${money(value)}</dd></div>`).join('')}</dl>
        ${waiting ? `<p>Có thể đề nghị mới <b>${money(balance.max_new_request_vnd)}</b></p>` : ''}
        ${!settled ? Finora.views.captureReplay?.control(data.case) || '' : ''}</div>
      </section>`;
    }
    if (batch) {
      content += `<section class="rc-balances"><h4>Đối chiếu lô chuyển tiền</h4>
        <dl>${[['Tổng dòng', batch.lines_vnd], ['Tổng lô', batch.header_vnd], ['Sao kê',batch.bank_vnd]]
          .map(([name, amount]) => `<div><dt>${name}</dt><dd>${money(amount)}</dd></div>`).join('')}</dl>
        ${batch.gaps.map(g => `<p>${g.stage === 'header_minus_bank' ? 'Tổng lô − sao kê' : 'Tổng dòng − tổng lô'} · ${money(g.amount_vnd)}</p>`).join('')}
        <p>Giữ riêng từng chênh lệch đến khi có chứng từ phân bổ theo đơn.</p></section>`;
    }
    return content;
  }

  Finora.views.receipts = {open, balances, preview};
})(window.Finora);
