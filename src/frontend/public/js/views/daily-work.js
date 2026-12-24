/* Việc theo ngày chốt. Không tự tạo hạn đối chiếu hay thay đổi trạng thái hồ sơ. */
(function (Finora) {
  'use strict';
  const { esc } = Finora.lib.format;
  const { ic, pill, toast } = Finora.components.ui;
  const { fold } = Finora.lib.stores;
  const groups = {
    all: 'Tất cả việc mở', overdue: 'Quá hạn', soon: 'Đến hạn trong 2 ngày', risk: 'Tiền có rủi ro',
    internal: 'Chờ nội bộ', external: 'Chờ đối tác', recheck: 'Kiểm tra lại', carried: 'Tồn từ trước',
  };

  function guidance(item, pending) {
    const books = item.money_state === 'books_only', transit = item.money_state === 'in_transit';
    const close = books ? 'Bút toán điều chỉnh đã được duyệt và sổ mới khớp chứng từ.'
      : item.customer_money ? 'Chứng từ hoàn thành công khớp giao dịch gốc và không còn số dư phải hoàn.'
      : transit ? 'Sao kê ghi có đủ tiền và khớp bảng kê.'
      : 'Chứng từ mới giải thích đủ chênh lệch và số dư cần đối chiếu đã hết.';
    const next = pending ? 'Chờ kết quả hoàn ở kênh gốc, tránh lập lệnh trùng.'
      : item.review_blocked || item.policy_stale ? 'Tạm dừng ký. Kiểm tra chứng từ và lập lại đề xuất.'
      : item.status === 'awaiting_confirmation' ? 'Đối chiếu chứng từ và xác nhận nguyên nhân để mở bước ký.'
      : item.status === 'awaiting_approval' ? 'Kiểm tra chữ ký còn thiếu trong hồ sơ.'
      : item.status === 'approved' ? 'Kiểm tra bản đã duyệt trước khi bàn giao mô phỏng.'
      : ['awaiting_response', 'sent_simulated'].includes(item.status) ? 'Kiểm tra và ghi nhận phản hồi của đối tác.'
      : item.status === 'handed_off' ? 'Xác nhận tiến độ xử lý ngoài Finora.'
      : item.status === 'rejected' ? 'Đọc lý do từ chối rồi sửa phương án.'
      : item.status === 'proposed' ? 'Rà soát bản nháp và chứng từ trước khi trình duyệt.'
      : transit || item.status === 'watching' ? 'Kiểm tra lại bảng kê và sao kê khi đến lịch.'
      : books ? 'Đối chiếu bút toán với bảng kê gốc.'
      : item.customer_money ? 'Kiểm tra giao dịch gốc và các lần hoàn trước.'
      : item.primary_code === 'PAYOUT_NETTING' ? 'Kiểm tra điều khoản bù trừ và bảng kê.'
      : item.primary_code === 'PARTIAL_PAYMENT' ? 'Đối chiếu số phải thu với giao dịch đã thanh toán.'
      : item.primary_code === 'COD_NOT_REMITTED' ? 'Đối chiếu xác nhận giao hàng với tiền COD đã chuyển.'
      : 'Kiểm tra chênh lệch trên chứng từ gốc.';
    return { close, next };
  }

  function create(workspace, { today, open }, { day, date, offset, amount, caseLink, statuses, label, lateCodes }) {
    const { merchant_id: mid, release_id: release, work } = workspace;
    const me = Finora.identity?.id, path = `/api/merchants/${encodeURIComponent(mid)}/assignments`;
    const assignments = work?.assignments || {}, cases = work?.cases || {};
    const team = Array.isArray(work?.recipients) ? work.recipients :
      (Finora.demoPrincipals || []).filter(p => p.roles?.[mid] === 'accountant');
    const canSave = !!work && !workspace.degraded?.length && team.some(p => p.account_id === me);
    const names = Object.fromEntries(team.map(p => [p.account_id, p.name + (p.account_id === me ? ' (tôi)' : '')]));
    const drafts = new Map();
    const saved = key => Object.hasOwn(assignments, key) ? assignments[key] : null;
    const assigned = key => {
      const entry = saved(key);
      return entry ? `<small>${esc(entry.recipient_name)} · Hạn nội bộ ${date(entry.due)}</small>` : '';
    };
    function describe(item) {
      const key = item.case_key, assignment = saved(key);
      const transit = item.money_state === 'in_transit';
      const payout = item.money_state === 'short' && lateCodes.includes(item.primary_code);
      const pending = item.refund_balance?.pending_vnd > 0;
      const first = field => item.orders.map(o => day(o[field])).filter(Boolean).sort()[0];
      const recheck = day(item.recheck_on) || (transit ? first('recheck_on') : '');
      const deadlines = [
        ['Đối chiếu', day(item.deadline)], ['Nội bộ', day(assignment?.due)],
        ['Hết ân hạn', payout && first('due_with_grace')], ['Kiểm tra lại', recheck],
      ].filter(([, d]) => d).sort((a, b) => a[1].localeCompare(b[1]));
      const due = deadlines[0]?.[1];
      const flags = {
        all: true, overdue: payout || due < today, soon: !!due && due >= today && due <= offset(today, 2),
        risk: !transit && (item.customer_money || ['short', 'excess', 'unapplied', 'misallocated'].includes(item.money_state)),
        internal: ['awaiting_confirmation', 'awaiting_approval', 'handed_off'].includes(item.status),
        external: pending || ['sent_simulated', 'awaiting_response'].includes(item.status),
        recheck: !!recheck || transit || ['watching', 'reopened'].includes(item.status),
        carried: (!transit && first('ordered_at') < today) || assignment?.as_of < today,
      };
      const priority = flags.overdue ? 0 : due === today ? 1 : flags.soon ? 2 : item.customer_money ? 3 :
        flags.risk ? 4 : flags.internal || flags.external ? 5 : transit ? 7 : 6;
      return { item, key, assignment, deadlines, due, flags, priority, payout, ...guidance(item, pending) };
    }

    function controls(filter, select) {
      return `<label class="fu-search">Tìm việc<input type="search" data-fu-field="query" value="${esc(filter.query)}"
        placeholder="Mã hồ sơ, đơn, đối tác hoặc vấn đề"></label>
        ${select('group', 'Lọc theo việc', groups)}
        ${work ? select('assignee', 'Phụ trách', { all: 'Mọi người', none: 'Chưa phân công', ...names, [me]: 'Việc của tôi' }) : ''}`;
    }

    const record = entry => {
      const time = new Date(entry.at).toLocaleString('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', dateStyle: 'short', timeStyle: 'short' });
      const scope = entry.case_key === 'shift'
        ? `${entry.basis === 'bank_date' ? 'Ghi có' : 'Ngày bán'} ${date(entry.start)} – ${date(entry.end)} · ${entry.group === 'review' ? 'Cần theo dõi' : 'Tất cả đơn'}`
        : 'Hạn nội bộ ' + date(entry.due);
      return `<div class="dw-record"><small>${esc(time)} · ${esc(entry.author_name)} → ${esc(entry.recipient_name)}
        · ${scope}</small><p>${esc(entry.note)}</p></div>`;
    };

    function editor(key, update = false) {
      const shift = key === 'shift', prev = saved(key);
      const draft = drafts.get(key) || (update && prev ? prev : {});
      const recipient = draft.recipient || prev?.recipient || '';
      const due = draft.due ?? (prev?.due >= today ? prev.due : today);
      const history = prev ? `<button type="button" class="fu-link" data-dw-history="${esc(key)}">Lịch sử (${prev.version})${ic('down')}</button>
        <div class="dw-history" role="status"></div>` : '';
      if (!canSave) return history;
      return `<form data-dw-key="${esc(key)}" class="dw-form">
        <label>${shift ? 'Người nhận ca' : 'Người phụ trách'}
          <select required name="recipient"><option value="">Chọn kế toán</option>${Object.entries(names).map(([id, name]) =>
            `<option value="${esc(id)}"${id === recipient ? ' selected' : ''}>${esc(name)}</option>`).join('')}</select></label>
        ${shift ? '' : `<label>Hạn nội bộ<input required type="date" name="due" value="${esc(due)}" min="${today}"></label>
           <label class="dw-note">Việc cần làm<input required type="text" name="note" maxlength="350" placeholder="Không nhập thông tin khách hàng" value="${esc(draft.note || '')}"></label>`}
        <button class="btn primary" type="submit">${shift ? 'Lưu bàn giao' : 'Lưu phân công'}</button>
        <span role="status"></span>
      </form>${history}`;
    }

    function handover() {
      const prev = saved('shift');
      return !canSave && !prev ? '' : `<section class="card dw-shift"><strong>Sổ bàn giao nội bộ</strong>
        <small>Lưu ghi chú trên cho cửa hàng và người nhận ca. Không gửi ra ngoài hoặc khóa sổ.</small>
        ${prev ? record(prev) : ''}${editor('shift')}</section>`;
    }

    function row({ item, key, flags, deadlines, assignment, payout, next, close }) {
      const badge = payout ? 'Quá hạn chuyển tiền' : flags.overdue ? 'Quá hạn' : deadlines[0]?.[1] === today ? 'Đến hạn hôm nay' : flags.soon ? 'Sắp đến hạn'
        : flags.external ? 'Chờ đối tác' : flags.internal ? 'Chờ nội bộ' : flags.recheck ? 'Kiểm tra lại'
        : item.customer_money ? 'Tiền khách' : item.money_state === 'books_only' ? 'Sổ sách' : 'Cần đối chiếu';
      const previous = assignment && (assignment.release_id !== release || assignment.case_version !== cases[key]);
      return `<article class="dw-item" data-dw-item="${esc(key)}">
        <div class="dw-main">
          <div><strong>${esc(item.title || key)}</strong>
            <small>${esc([key, item.partner_name || item.partner, label(statuses, item.status)].filter(Boolean).join(' · '))}</small>
            <p>${esc(next)}</p></div>
          <div>${pill(badge, flags.overdue ? 'danger' : flags.soon || item.customer_money ? 'warn' : 'neutral')}
            ${deadlines.map(([name, d]) => `<small>${name} ${date(d)}</small>`).join('') || '<small>Chưa có hạn</small>'}</div>
          <div><strong class="num">${amount(item.amount_at_stake_vnd)}</strong>
            <small>${item.money_state === 'books_only' ? 'Giá trị lệch sổ' : item.money_state === 'in_transit' ? 'Đang về' : 'Giá trị hồ sơ'}</small></div>
          <div>${caseLink(item)}<small>${assignment ? esc(assignment.recipient_name) : 'Chưa phân công'}</small></div>
        </div>
        <details><summary>${ic('down')}${canSave ? 'Phân công và điều kiện đóng' : 'Điều kiện đóng'}</summary>
          <p><b>Điều kiện đóng</b> · ${esc(close)}</p>
          ${previous ? '<p>Hồ sơ đã thay đổi từ lần phân công trước. Rà lại ghi chú trước khi tiếp tục.</p>' : ''}
          ${assignment ? record(assignment) : ''}${editor(key)}
        </details>
      </article>`;
    }

    function render({ group, assignee, query }) {
      const needle = fold(query.trim());
      const all = open.map(describe).filter(({ key, item, assignment }) =>
        (assignee === 'all' || (assignment?.recipient || 'none') === assignee) &&
        (!needle || fold([key, item.title, item.partner_name, item.partner, ...item.orders.map(o => o.id)].join(' ')).includes(needle)));
      const visible = all.filter(entry => entry.flags[group]).sort((a, b) =>
        a.priority - b.priority || (a.due || '9999').localeCompare(b.due || '9999') ||
        (b.item.amount_at_stake_vnd || 0) - (a.item.amount_at_stake_vnd || 0));
      const shortcuts = ['overdue', 'soon', 'risk', 'carried'].map(id => `<button type="button"
        data-dw-group="${id}" aria-pressed="${id === group}"><b>${all.filter(entry => entry.flags[id]).length}</b>${groups[id]}</button>`).join('');
      return `<div class="dw-shortcuts">${shortcuts}</div>
        ${saved('shift') ? `<details class="card dw-shift"><summary>Bàn giao gần nhất · ${esc(saved('shift').recipient_name)}</summary>${record(saved('shift'))}</details>` : ''}
        <section class="card dw-list"><h2>${groups[group]} <span role="status">${visible.length}</span></h2>
          <small>Ưu tiên quá hạn, sắp đến hạn rồi tiền khách. Một hồ sơ có thể thuộc nhiều nhóm. Ngày chốt ${date(today)}.</small>
          ${!canSave ? '<small>Chế độ chỉ xem. Tính năng phân công cần dữ liệu đồng bộ và tài khoản kế toán.</small>' : ''}
          ${visible.map(row).join('') || '<p class="fu-empty">Không có việc trong bộ lọc này.</p>'}</section>`;
    }

    function bind(page, filters, active, refresh) {
      page.addEventListener('click', async event => {
        const button = event.target.closest('button');
        if (!button || !active()) return;
        const { dwGroup, dwHistory } = button.dataset;
        if (dwGroup) {
          const select = page.querySelector('[data-fu-field="group"]');
          select.value = filters.work.group = dwGroup === filters.work.group ? 'all' : dwGroup;
          refresh();
          page.querySelector(`[data-dw-group="${dwGroup}"]`)?.focus({ preventScroll: true });
        }
        if (dwHistory) {
          const target = button.nextElementSibling;
          if (target.childElementCount) { target.replaceChildren(); return; }
          target.textContent = 'Đang tải…';
          try {
            const result = await Finora.accountantApi.request(path + '/' + encodeURIComponent(dwHistory));
            if (!active() || !target.isConnected) return;
            if (result.history.some(entry => entry.merchant_id !== mid || entry.case_key !== dwHistory)) throw Error();
            target.innerHTML = result.history.map(record).join('');
          } catch {
            target.textContent = 'Chưa tải được lịch sử. Thử lại sau.';
          }
        }
      });
      page.addEventListener('input', event => {
        const form = event.target.closest('form[data-dw-key]');
        if (form && active()) drafts.set(form.dataset.dwKey, Object.fromEntries(new FormData(form)));
      });
      page.addEventListener('submit', async event => {
        const form = event.target;
        if (!form.matches('form[data-dw-key]')) return;
        event.preventDefault();
        if (!active() || !canSave) return;
        const key = form.dataset.dwKey, shift = key === 'shift';
        const status = form.querySelector('[role=status]'), button = form.querySelector('button');
        const { start, end, group, basis, memo } = filters.shift;
        const body = { release_id: release, version: saved(key)?.version || 0, case_key: key,
          ...Object.fromEntries(new FormData(form)),
          ...(shift ? { start, end, group, basis, note: memo } : { case_version: cases[key] }) };
        if (!body.note.trim()) {
          status.textContent = shift ? 'Nhập ghi chú cho ca sau ở trên.' : 'Nhập việc cần làm.';
          (shift ? page.querySelector('[data-fu-field=memo]') : form.elements.note)?.focus();
          return;
        }
        if (button.disabled) return;
        button.disabled = true;
        status.textContent = 'Đang lưu…';
        try {
          const result = await Finora.accountantApi.request(path, body);
          if (!active()) return;
          if (result.merchant_id !== mid || result.case_key !== key || result.release_id !== release ||
              result.version !== body.version + 1) throw Error();
          assignments[key] = result;
          drafts.delete(key);
          refresh();
          toast(shift ? 'Đã lưu ghi chú bàn giao nội bộ.' : 'Đã lưu phân công cho ' + key + '.');
        } catch (error) {
          button.disabled = false;
          status.textContent = error.status === 409 ? 'Hồ sơ hoặc phân công đã thay đổi. Tải lại để xem bản mới.' :
            error.status === 403 ? 'Kiểm tra quyền của bạn và người nhận trong cửa hàng.' :
            error.status === 400 ? 'Kiểm tra ngày và bỏ thông tin cá nhân khỏi ghi chú.' :
            'Chưa xác nhận được kết quả. Kiểm tra lịch sử trước khi lưu lại.';
          if (error.status === 409) {
            button.disabled = true;
            status.insertAdjacentHTML('beforeend', '<button type="button" class="fu-link" data-action="reload-overview">Tải lại</button>');
          }
        }
      });
    }
    return { controls, render, canSave, bind, assigned, handover, editor };
  }
  Finora.views.dailyWork = { create };
})(window.Finora);
