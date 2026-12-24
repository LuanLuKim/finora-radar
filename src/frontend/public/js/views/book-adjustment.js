(function(Finora) {
  'use strict';
  Finora.views.bookAdjustment = async function(slot, {path, detail, request, current, modal}) {
    const {text, money} = Finora.views.accountantCase;
    const bound = plan => current() && plan.release_id === detail.case.release_id && plan.version === detail.proposal.version;
    try {
      const plan = await request(path);
      if (!bound(plan) || !plan.available || !plan.rows?.length) return;
      const summary = plan.rows.map(r=>`<div class="pc-source"><b>${text(r.order_id)} · ${text(r.label)}</b>
        <p>Đã ghi ${money(r.before_vnd)} → Theo bảng kê ${money(r.after_vnd)}</p>
        <p>Phải thu ${money(r.open_ar_before_vnd)} → ${money(r.open_ar_after_vnd)}</p>
        <small>${r.source_refs.map(ref=>text(ref)).join(' · ')}</small></div>`).join('');
      slot.innerHTML = `<section class="rv-sec"><h4>Đề xuất điều chỉnh sổ</h4>${summary}
        <p class="ac-muted">Chỉ cập nhật sổ công nợ trong Finora. Giữ nguyên sao kê, tệp đã tải và số tiền đã nhận.</p>
        ${plan.can_apply ? '<button type="button" class="ac-btn ac-primary" data-book-apply>Áp dụng vào sổ Finora</button>' :
          '<p>' + text(plan.reason || 'Cần hai người duyệt cùng một phiên bản.') + '</p>'}</section>`;
      if (!plan.can_apply) return;
      const apply = () => modal('Xác nhận điều chỉnh sổ',summary +
        '<p>Ghi bản điều chỉnh trong dữ liệu demo, lưu lịch sử và đối soát lại các đơn liên quan.</p>',
        'Ghi điều chỉnh',async () => {
          if (!bound(plan)) throw {status:409};
          const result = await request(path,{version:plan.version,release_id:plan.release_id});
          if (!result.applied && !result.duplicate) throw {status:409};
          if (!current()) return;
          const url = new URL(location.href);
          url.searchParams.delete('case');url.searchParams.set('shop',detail.case.merchant_id);url.hash='workspace';
          const done = modal('Đã điều chỉnh sổ Finora', '<p>Đã đối soát lại ' + plan.rows.length +
            ' đơn. Mã biên nhận ' + text(result.receipt_id) + '.</p>', '', null);
          done.addEventListener('close',()=>{ history.replaceState(null,'',url);location.reload(); });
        }, 'Đang ghi bản điều chỉnh và đối soát lại…');
      slot.querySelector('[data-book-apply]').onclick=apply;
      const primary = slot.closest('.ac-scroll')?.nextElementSibling?.querySelector('[data-cmd="execute"]');
      if (primary) {
        primary.removeAttribute('data-cmd');
        primary.textContent = 'Xem và ghi điều chỉnh';
        primary.onclick = apply;
      }
    } catch (error) {
      if (current() && error.status!==403) slot.textContent = 'Chưa xem được bản điều chỉnh. Tải lại hồ sơ để kiểm tra.';
    }
  };
})(window.Finora);
