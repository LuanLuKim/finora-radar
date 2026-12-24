(function (Finora) {
  'use strict';
  const { esc } = Finora.lib.format;
  const mime = {xlsx:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', zip:'application/zip'};

  function download(result, kind) {
    const bytes = Uint8Array.from(atob(result.content), c => c.charCodeAt(0));
    const anchor = document.createElement('a');
    anchor.href = URL.createObjectURL(new Blob([bytes], {type:mime[kind]}));
    anchor.download = result.filename;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(anchor.href), 30000);
  }

  function open({data, release, path, modal, request, active, err, edited}) {
    const actor = Finora.identity.id;
    const version = data.proposal?.version || 0;
    const count = data.approvals?.length || 0;
    const partner = ['approved','handed_off','sent_simulated','awaiting_response'].includes(data.status) &&
      !data.case.evidence_hold && !data.proposal?.decision_review?.blocking && !data.proposal?.policy_stale &&
      ((data.case.primary_code === 'PAYOUT_NETTING' && data.proposal?.action_kind === 'request_data') ||
       (data.proposal?.action_code === 'claim_payout' && data.proposal.preconditions?.includes('excess_verified')) ||
       (data.case.primary_code === 'COD_NOT_REMITTED' && data.proposal?.action_kind === 'claim'));
    const dialog = modal('Xuất hồ sơ đối soát', `
      <p><b>${esc(data.case.case_key)}${version ? ' · Bản ' + esc(version) : ' · Bản nháp'}</b>
        · ${data.orders.length} đơn liên quan</p>
      <p>Hồ sơ nội bộ gồm biểu mẫu, phép đối chiếu, trích chứng từ, điều khoản, chữ ký và lịch sử xử lý.
        Finora chỉ tạo bản sao, không gửi hồ sơ hay chuyển tiền.</p>
      ${edited ? '<p class="pc-warning">Bản xuất dùng nội dung đã lưu. Những chỉnh sửa chưa lưu sẽ không có trong tệp.</p>' : ''}
      <div class="ac-export">
        <button type="button" class="ac-btn ac-primary" data-export="zip">Tải trọn bộ ZIP</button>
        <button type="button" class="ac-btn" data-export="xlsx">Tải Excel</button>
        <button type="button" class="ac-btn" data-export="print">Xem bản in PDF</button>
      </div>
      <p class="ac-muted">Gói ZIP có bảng Excel, bản in HTML, biểu mẫu và tệp dữ liệu. Muốn lưu PDF, chọn “Lưu dưới dạng PDF” khi in.</p>
      ${partner ? `<p><b>Bản trích cho đối tác</b> chỉ gồm yêu cầu và chứng từ đã lọc, bỏ chữ ký, ghi chú và lịch sử nội bộ. Kiểm lại trước khi gửi.</p>
        ${data.proposal.action_code === 'claim_payout' ? '<p>Chỉ trích dòng phí đã duyệt. Không gửi các khoản phạt hoặc các dòng khác trong lô.</p>' : ''}
        <button type="button" class="ac-btn" data-export="partner">Tải ZIP cho đối tác</button>` : ''}
      <div data-export-preview></div>`);
    dialog.classList.add('ac-export-dialog');
    const feedback = dialog.querySelector('.ac-feedback');
    const preview = dialog.querySelector('[data-export-preview]');
    const controls = [...dialog.querySelectorAll('[data-export]')];
    for (const button of controls) button.addEventListener('click', async () => {
      const kind = button.dataset.export;
      controls.forEach(control => control.disabled = true);
      feedback.textContent = 'Đang kiểm tra phiên bản và chuẩn bị hồ sơ…';
      preview.replaceChildren();
      try {
        if (!active() || Finora.identity.id !== actor) throw {status:409};
        const query = new URLSearchParams({format:kind, release_id:release, version, signatures:count, status:data.status});
        const result = await request(path + '/export?' + query);
        if (!dialog.open || !active() || Finora.identity.id !== actor) return;
        if (kind !== 'print') {
          download(result, kind === 'partner' ? 'zip' : kind);
          feedback.textContent = 'Đã tạo ' + result.filename;
          return;
        }
        const frame = document.createElement('iframe');
        frame.title = 'Bản in hồ sơ đối soát';
        frame.setAttribute('sandbox', 'allow-same-origin allow-modals');
        const print = document.createElement('button');
        print.type = 'button';
        print.className = 'ac-btn ac-primary';
        print.textContent = 'In / Lưu PDF';
        print.disabled = true;
        print.onclick = () => frame.contentWindow.print();
        frame.onload = () => { print.disabled = false; };
        frame.srcdoc = result.html;
        preview.append(print, frame);
        feedback.textContent = '';
        print.scrollIntoView({block:'nearest'});
      } catch (error) {
        feedback.textContent = err(error);
      } finally {
        controls.forEach(control => control.disabled = false);
      }
    });
  }
  Finora.views.dossierExport = {open};
})(window.Finora);
