/* Màn Đối soát của kế toán: trái là vấn đề (gom theo cùng đối tác, cùng nguyên nhân), phải là cách xử lý. */
(function (Finora) {
  'use strict';
  const api = Finora.accountantApi,
    pieces = Finora.views.accountantCase,
    { text, money, date, btn, label } = pieces,
    { ic, toast, canHover } = Finora.components.ui;
  const encode = encodeURIComponent;
  let requested = null, requestedFilter = null, requestedAlerts = false;
  const fold = Finora.lib.stores.fold;
  const err = (error) => {
    if (error.code === 'review_blocked') return 'Tạm dừng ký và bàn giao. Xem lại chứng từ rồi lập lại đề xuất.';
    if (error.code === 'confirmation_required') return 'Cần xác nhận nguyên nhân theo chứng từ hiện tại trước khi ký hoặc bàn giao.';
    if (error.code === 'invalid_lesson') return text(error.detail);
    if (error.code === 'reason_required') return 'Ghi lý do khi sửa hoặc bác bỏ nguyên nhân.';
    if (error.code === 'fixture_transition') return 'API thao tác chưa sẵn sàng. Chưa ghi thay đổi. Tải lại để xem dữ liệu mẫu.';
    return {
      400: 'Nội dung chưa hợp lệ. Kiểm tra các trường rồi thử lại.',
      403: 'Bạn không có quyền thực hiện thao tác này. Kiểm tra cửa hàng và danh tính đang dùng.',
      404: 'Không tìm thấy hồ sơ trong cửa hàng này.',
      409: 'Hồ sơ đã thay đổi. Tải lại dữ liệu và kiểm tra phiên bản trước khi tiếp tục.',
    }[error.status] || 'Không tải được dữ liệu. Kiểm tra kết nối rồi thử lại.';
  };
  // Trạng thái xử lý và trạng thái tiền là hai chiều khác nhau.
  function phase(row) {
    if (['resolved', 'no_action'].includes(row.status)) return 'closed';
    if (row.reminder_due_on) return 'todo';
    if (row.refund_balance?.pending_vnd || row.money_state === 'in_transit' || ['watching', 'handed_off', 'sent_simulated', 'awaiting_response'].includes(row.status))
      return 'follow';
    if (row.review_blocked || row.policy_stale) return 'todo';
    if (row.status === 'awaiting_approval' && row.approvers_required !== 1)
      return row.approvalPhase || 'unknown';
    return ['open', 'reopened', 'proposed', 'rejected', 'approved', 'awaiting_confirmation', 'awaiting_approval'].includes(row.status) ? 'todo' : 'unknown';
  }
  const filters = {
    all: ['Tất cả', () => true],
    todo: ['Cần bạn xử lý', (row) => phase(row) === 'todo'],
    owner: ['Chờ chủ duyệt', (row) => phase(row) === 'owner'],
    follow: ['Theo dõi', (row) => phase(row) === 'follow'],
    closed: ['Đã kết thúc', (row) => phase(row) === 'closed'],
    unknown: ['Chưa xác minh', (row) => phase(row) === 'unknown'],
    review: ['Cần kiểm tra', (row) => row.money_state !== 'in_transit'],
    owed: ['Đang thiếu', (row) => ['short','realized_loss'].includes(row.money_state) && !row.customer_money && phase(row) !== 'closed'],
    books: ['Lệch sổ', (row) => row.money_state === 'books_only' && phase(row) !== 'closed'],
    customer: ['Tiền khách', (row) => (row.customer_money || row.unlinked_refunds?.length) && phase(row) !== 'closed'],
    awaiting: ['Chờ duyệt', (row) => row.status === 'awaiting_approval' && !row.review_blocked && !row.policy_stale],
    pending: ['Trong hạn', (row) => row.money_state === 'in_transit' && phase(row) !== 'closed'],
  };
  function filtered(queue, needle, filter) {
    const match = filters[filter][1], query = fold(needle);
    return queue.filter((row) => match(row) &&
      fold([row.case_key, row.title, row.partner, row.partner_name, row.primary_code,
        ...(row.order_ids || []).flatMap(id => [id, Finora.views.orderStatus?.search(Finora.views.orderStatus.fact(id))])].join(' ')).includes(query));
  }
  // Hàng đợi có số người cần duyệt, nhưng chỉ hồ sơ cho biết đã ký bước đầu hay chưa.
  // Tổng quan và Đối soát dùng chung cách phân loại, không suy ra người duyệt từ số tiền.
  async function classify(queue, read) {
    const all = await Promise.all(queue.map(async (row) => {
      if (row.status !== 'awaiting_approval' || row.approvers_required === 1 || row.review_blocked || row.policy_stale) return row;
      try {
        const data = await (read ? read(row.case_key) :
          api.request(`/api/merchants/${encode(row.merchant_id)}/cases/${encode(row.case_key)}/workspace`));
        if (data.status === row.status && data.case.release_id === row.release_id &&
            data.case.case_key === row.case_key && data.case.merchant_id === row.merchant_id && Array.isArray(data.approvals))
          return { ...row, review_blocked: !!data.proposal?.decision_review?.blocking,
            policy_stale: !!data.proposal?.policy_stale, approvalPhase: pieces.waitsForOwner(data) ? 'owner' : 'todo' };
      } catch {
        // Giữ hồ sơ ở nhóm chưa xác minh cho đến khi đọc được người đã ký.
      }
      return { ...row, approvalPhase: 'unknown' };
    }));
    return Object.fromEntries(Object.entries(filters).map(([key, [, match]]) => [key, all.filter(match)]));
  }
  function statusText(row) {
    if (phase(row) === 'owner') return 'Chờ chủ duyệt';
    if (phase(row) === 'closed') return row.status === 'resolved' ? 'Đã đóng' : 'Không cần xử lý';
    if (row.reminder_due_on) return 'Nhắc đối tác';
    if (row.refund_balance?.pending_vnd) return 'Chờ hoàn';
    if (phase(row) === 'follow') return row.money_state === 'in_transit' ? 'Trong hạn' : 'Theo dõi';
    if (row.policy_stale) return 'Đổi điều khoản';
    if (row.review_blocked) return 'Đang kiểm tra';
    if (row.status === 'awaiting_confirmation') return 'Cần xác nhận';
    if (row.status === 'awaiting_approval') return phase(row) === 'todo' ? 'Chờ bạn duyệt' : 'Chờ duyệt';
    if (row.status === 'approved') return 'Bàn giao';
    if (row.status === 'rejected') return 'Cần sửa';
    if (row.status === 'open') {
      if (row.cause_status !== 'verified') return 'Xác minh';
      if (row.customer_money) return 'Kiểm tra hoàn';
      if (row.money_state === 'books_only') return 'Rà soát sổ';
      if (row.primary_code === 'PAYOUT_NETTING') return 'Xem điều khoản';
      if (row.primary_code === 'COD_NOT_REMITTED') return 'Tra soát COD';
      return 'Xem phương án';
    }
    if (row.status === 'proposed') return 'Xem bản nháp';
    if (row.status === 'reopened') return 'Kiểm tra lại';
    return '';
  }
  function monitoringText(monitoring) {
    if (monitoring?.failures?.some(item => item.gave_up)) return 'Kiểm lại tự động gặp lỗi, cần tải lại dữ liệu';
    const due = monitoring?.waiting_evidence;
    return Number.isSafeInteger(due) && due > 0 && monitoring.evidence_needed_on
      ? `${due.toLocaleString('vi-VN')} hồ sơ đến hẹn kiểm lại, cần sao kê và bảng kê đến ${date(monitoring.evidence_needed_on)}`
      : '';
  }
  function progressText(status) {
    const label = status.failed ? 'Không thể hoàn tất phân tích' :
      status.unavailable && status.pending ? 'AI chưa phản hồi, vẫn đang thử' :
      status.unavailable ? 'AI không phản hồi' :
      status.pending ? status.slow ? 'AI vẫn đang xử lý, lâu hơn dự kiến' : 'AI đang xử lý…' : '';
    const count = (n, title) => Number.isSafeInteger(n) && n > 0 ? n.toLocaleString('vi-VN') + ' ' + title : '';
    return [status.published === false && 'Đang chờ bản chốt', label,
      status.pending && count(status.pending_seconds, 'giây chờ'),
      count(status.ai, 'kết quả AI'), count(status.rules, 'chỉ dùng quy tắc'),
      count(status.review?.passed, 'đề xuất đã qua kiểm duyệt'),
      count(status.review?.held, 'đề xuất đang giữ ký'),
      count(status.projection_pending_count, 'bản chốt cần đồng bộ kết quả'),
      monitoringText(status.monitoring)].filter(Boolean).join(' · ');
  }
  function mount(root) {
    const state = Finora.state.store.state,
      mid = state.store,
      base = `/api/merchants/${encode(mid)}`,
      readPath = `${base}/workspace`;
    let progressTimer, snapshot = null,
      detail = null,
      selected = requested || (requestedFilter ? null : new URLSearchParams(location.search).get('case')),
      group = null,
      query = '',
      filter = requestedFilter || 'all',
      reading = 'standard',
      section = 'summary',
      pinned = !!selected,
      ticket = 0,
      busy = false,
      hoverTimer;
    const cache = new Map(), drafts = new Map(), openAlerts = requestedAlerts;
    requested = requestedFilter = null;
    requestedAlerts = false;
    const find = (selector) => root.querySelector(selector),
      active = () => root.isConnected;
    const casePath = (key = selected) => `${base}/cases/${encode(key)}`;
    // Chỉ ghi hồ sơ đã ghim. Rê chuột trên danh sách vẫn giữ nguyên đường dẫn.
    function syncCaseLink() {
      if (!active() || location.hash !== '#workspace' || !location.href) return;
      const url = new URL(location.href);
      if (pinned && selected) {
        url.searchParams.set('shop', mid);
        url.searchParams.set('case', selected);
      } else url.searchParams.delete('case');
      if (url.href !== location.href) history.replaceState(history.state, '', url);
    }
    const showError = (error, inDetail = false) =>
      `<div class="ac-error" role="alert">${err(error)} ${inDetail ? btn('back', 'Quay lại') : ''} ${btn('reload', 'Tải lại')}</div>`;
    const pageTitle = () => {
      const count = snapshot.queue.filter(filters.todo[1]).length;
      return `<header class="ac-heading"><div><h1>Đối soát</h1>
        <button type="button" class="ac-priority" data-cmd="filter" data-id="todo" aria-pressed="${filter === 'todo'}" aria-controls="ac-results">${count} hồ sơ cần bạn xử lý ${ic('arrow')}</button></div>
        <div class="ac-head-meta">${!api.explicit && Finora.views.receipts ? btn('receipts', 'Nhập biên nhận hoàn') : ''}
          ${snapshot.as_of ? `<span>${ic('calendar')} Chốt ${date(snapshot.as_of)}</span>` : ''}</div></header>`;
    };
    function alerts() {
      const rows = snapshot.alerts;
      if (!rows.length) return '';
      const types = { recurring: 'Lặp lại', channel_concentration: 'Tập trung theo kênh', major_incident: 'Sự cố lớn' };
      const ids = new Set(snapshot.queue.map((row) => row.case_key));
      const articles = rows.map((row) => {
        const related = (row.case_keys || []).filter((key) => ids.has(key));
        const links = related.map((key) => btn('case', pieces.caseName(key), '', `data-id="${text(key)}"`)).join('');
        const escalate = row.escalated_to_owner_by ? pieces.chip('Đã báo chủ cửa hàng', 'green')
          : btn('escalate', 'Báo chủ cửa hàng', '', `data-id="${text(row.alert_id)}"`);
        return `<article><small>${text(types[row.type])}</small><b>${text(row.title)}</b>
          <p>${text(row.summary)}</p><div class="ac-actions">${links}${escalate}</div></article>`;
      });
      return `<details class="ac-alerts"><summary><span class="ac-alert-icon">${ic('warning')}</span>
        <span><b>Cảnh báo đầu ca</b><small>${text(rows[0].title || 'Có tín hiệu cần rà soát')}</small></span>
        <em>${rows.length}</em>${ic('down')}</summary>${articles.join('')}</details>`;
    }
    const groupKey = (row) => row.customer_money || phase(row) === 'closed' || row.group === 'follow' && row.money_state !== 'in_transit'
      ? row.case_key : row.group || row.case_key;
    const members = (key) => snapshot.queue.filter((row) => groupKey(row) === key);
    const total = (list) => list.every((row) => Number.isSafeInteger(row.amount_at_stake_vnd))
      ? list.reduce((sum, row) => sum + row.amount_at_stake_vnd, 0)
      : null;
    const box = (icon, iconTone) => `<span class="tone-icon ${iconTone}">${ic(icon)}</span>`;
    const rowValue = (amount, label, row) =>
      `<span class="ac-row-value"><span class="row-amount num">${amount == null && row.money_state === 'books_only' ? 'Lệch sổ' : money(amount)}</span>${label ? `<span class="ac-state ${phase(row)} ${filters.awaiting[1](row) ? 'awaiting' : ''}">${label}</span>` : ''}</span>`;
    const caseLine = (row) =>
      `${text(row.partner_name || row.partner)} · ${pieces.caseName(row.case_key)}${row.money_state === 'books_only' ? ' · ' + (row.order_ids || []).map(text).join(', ') : ''}${row.deadline ? ' · Hạn ' + date(row.deadline) : ''}`;
    function rowHtml(row, style = 'rv-row') {
      const [icon, iconTone] = pieces.toneIcon(row),
        on = selected === row.case_key;
      return `<button type="button" class="${style}${on ? ' is-focus' : ''}" data-cmd="case" data-id="${text(row.case_key)}" data-phase="${phase(row)}" aria-pressed="${on}">${box(icon, iconTone)}<span class="rv-row-copy"><strong>${text(row.title)}</strong><small>${caseLine(row)}</small></span>${rowValue(row.amount_at_stake_vnd, statusText(row), row)}${ic('chev')}</button>`;
    }
    const groupHead = (key, list) => {
      if (key === 'follow')
        return { icon: 'clock', tone: 'info', title: 'Đang theo dõi', note: `${list.length} đơn còn trong hạn, chưa cần làm gì` };
      const [icon, tone] = pieces.toneIcon(list[0]);
      return { icon, tone, title: list[0].title, note: `${list[0].partner_name || list[0].partner || 'Cửa hàng'} · ${list.length} đơn, chung một biểu mẫu` };
    };
    function clusterHtml(key, list) {
      const head = groupHead(key, list),
        on = group === key && !selected;
      const status = list.every((row) => statusText(row) === statusText(list[0])) ? statusText(list[0]) : '';
      return `<button type="button" class="rv-row${on ? ' is-focus' : ''}" data-cmd="group" data-id="${text(key)}" data-phase="${phase(list[0])}" aria-pressed="${on}">${box(head.icon, head.tone)}<span class="rv-row-copy"><strong>${text(head.title)}</strong><small>${text(head.note)}</small></span>${rowValue(total(list), status, list[0])}${ic('chev')}</button>`;
    }
    function visibleRows() {
      // Backend đã xếp theo quy tắc ưu tiên R07. Ở đây chỉ dồn việc không cần làm ngay xuống dưới.
      const rank = row => filters.todo[1](row) ? 0 : { owner: 1, closed: 3 }[phase(row)] || 2;
      return filtered(snapshot.queue, query, filter).sort((a,b) => rank(a) - rank(b));
    }
    function rows() {
      const matches = visibleRows(),
        seen = new Set(),
        html = [];
      for (const row of matches) {
        const key = groupKey(row),
          list = members(key);
        // Không để nút xử lý cả cụm tác động tới hồ sơ nằm ngoài bộ lọc.
        if (query.trim() || list.length < 2 || !list.every((item) => filters[filter][1](item) && phase(item) === phase(row))) html.push(rowHtml(row));
        else if (!seen.has(key)) html.push(clusterHtml(key, list));
        seen.add(key);
      }
      return html.length
        ? `<section class="rv-card rv-group">${html.join('')}</section>`
        : `<div class="rv-card ac-empty" role="status"><p>Không có hồ sơ phù hợp.</p>
            ${filter !== 'all' || query ? btn('reset-results','Xóa bộ lọc và tìm kiếm') : ''}</div>`;
    }
    function counts(list, interactive = false) {
      const activeStages = ['todo', 'owner', 'follow', 'closed', 'unknown']
        .map((key) => [key, list.filter((row) => phase(row) === key).length])
        .filter(([, count]) => count);
      if (!activeStages.length) return '<p class="rv-note">Chưa có việc nào đang chạy.</p>';
      const line = ([key, count]) => {
        const content = `<span><i class="ac-stage-${key}" aria-hidden="true"></i>${filters[key][0]}</span><b class="num">${count}</b>`;
        return interactive
          ? `<button type="button" class="metric-line" data-cmd="filter" data-id="${key}" aria-controls="ac-results" aria-pressed="${filter === key}">${content}${ic('chev')}</button>`
          : `<div class="metric-line">${content}</div>`;
      };
      return `<div class="ac-meter" aria-hidden="true">${activeStages.map(([key, count]) => `<i class="ac-stage-${key}" style="flex:${count}"></i>`).join('')}</div>
        ${activeStages.map(line).join('')}`;
    }
    const sideFoot = (body) => `<footer class="rv-side-foot">${body}</footer>`;
    function priorityCase(row) {
      if (!row) return '';
      const reason = row.review_blocked || row.policy_stale ? 'Tạm dừng ký. Kiểm tra chứng từ và lập lại đề xuất.' :
        row.reminder_due_on ? `Đối tác chưa phản hồi. Nhắc lại${row.escalate_to ? `, chuyển cấp cho ${text(row.escalate_to)} nếu vẫn im lặng` : ''}.` :
        row.status === 'approved' ? 'Đã đủ chữ ký. Kiểm tra nội dung trước khi bàn giao.' :
        row.status === 'awaiting_confirmation' ? 'Đối chiếu chứng từ và xác nhận nguyên nhân để mở bước ký.' :
        row.status === 'awaiting_approval' ? 'Kiểm tra số tiền và chứng từ trước khi ký.' :
        row.customer_money ? 'Ưu tiên tiền khách. Đối chiếu từng lần thu với yêu cầu hoàn tại cổng.' :
        row.deadline ? `Hạn xử lý ${date(row.deadline)}. Kiểm tra mốc thời gian và điều khoản áp dụng.` :
        row.money_state === 'books_only' ? 'Đối chiếu bút toán với tiền đã ghi có trước khi điều chỉnh sổ.' :
        row.primary_code === 'COD_NOT_REMITTED' ? 'Đối chiếu ngày giao hàng với bảng kê thu hộ và sao kê.' :
        'Kiểm tra chênh lệch và các chứng từ còn thiếu trước khi lập đề xuất.';
      return `<div class="ac-priority-case">
        <div class="ac-lead"><span>${ic('orders')} Nên xem trước</span><b class="num">${money(row.amount_at_stake_vnd)}</b></div>
        <h3>${text(row.title)}</h3><small>${caseLine(row)}</small>
        <p>${reason}</p>
        <button type="button" class="ac-btn" data-cmd="case" data-id="${text(row.case_key)}">Mở hồ sơ ${ic('arrow')}</button>
      </div>`;
    }
    function idleSide() {
      const visible = visibleRows();
      const first = visible.find(filters.todo[1]);
      const pending = visible.filter((row) => filters.todo[1](row) && filters.awaiting[1](row) && row !== first);
      return `<div class="rv-side-body ac-scroll ac-progress" tabindex="0">
        ${priorityCase(first)}
        <section><h2>Tiến độ đối soát<span>${snapshot.queue.length} hồ sơ</span></h2>${counts(snapshot.queue, true)}</section>
        ${pending.length ? `<section><h3>Chờ bạn duyệt<span>${pending.length}</span></h3>${pending.map((row) => `<button type="button" class="rv-mini" data-cmd="case" data-id="${text(row.case_key)}">${ic('orders')}<span><strong>${text(row.title)}</strong><small>${caseLine(row)}</small></span><span class="rv-mini-meta"><b class="num">${money(row.amount_at_stake_vnd)}</b></span>${ic('chev')}</button>`).join('')}</section>` : ''}
      </div>${sideFoot(`<p class="rv-note">${ic('info')}Chọn một hồ sơ để xem chứng từ và cách xử lý.</p>`)}`;
    }
    const readCase = (key) => {
      if (!cache.has(key))
        cache.set(
          key,
          api.request(`${casePath(key)}/workspace`).catch((error) => {
            cache.delete(key);
            throw error;
          }),
        );
      return cache.get(key);
    };
    // Đơn trong cụm còn cần bấm xử lý: chưa thực hiện và không phải đang đợi chủ duyệt.
    const actionable = (data) =>
      !pieces.isFollow(data) &&
      !data.proposal?.policy_stale &&
      !data.proposal?.decision_review?.blocking &&
      ['open', 'proposed', 'reopened', 'rejected', 'awaiting_approval', 'approved'].includes(data.status) &&
      !pieces.waitsForOwner(data);
    const needsDraft = data => !data.proposal || ['open','reopened','rejected'].includes(data.status);
    function groupSide(key, list, loaded) {
      const head = groupHead(key, list);
      const header = `<header class="rv-side-head">${box(head.icon, head.tone)}<div><h2>${text(head.title)}</h2><small>${text(head.note)} · ${money(total(list))}</small></div><button type="button" class="text-btn" data-cmd="back">Đóng</button></header>`;
      const orders = `<section class="rv-sec"><h4>Đơn trong cụm · ${list.length}</h4><div class="rv-orderlist">${list.map((row) => rowHtml(row, 'rv-order')).join('')}</div></section>`;
      const body = (middle) => `<div class="rv-side-body ac-scroll" tabindex="0">${header}${middle}</div>`;
      if (key === 'follow')
        return body(`<p class="rv-text">Đối chiếu từng hồ sơ theo lịch hẹn hoặc khi có chứng từ mới. Chưa lập yêu cầu thanh toán thêm.</p>${orders}`);
      if (!loaded) return body(`${orders}<p class="ac-empty" role="status">Đang soạn biểu mẫu chung…</p>`);
      const todo = loaded.filter(actionable),
        reviewed = loaded.filter(data => data.proposal?.decision_review && !pieces.isFollow(data)),
        blocked = loaded.some(data => data.proposal?.policy_stale) || reviewed.some(data => data.proposal.decision_review.blocking),
        included = todo.length || blocked ? todo : loaded,
        form = included.find((data) => data.form)?.form,
        editable = todo.length > 0,
        lines = included.flatMap((data) => data.form?.lines || []),
        toOwner = todo.filter((data) => data.status !== 'approved' && pieces.required(data) > 1).length;
      const letter = form
        ? `<section class="rv-sec"><h4>Biểu mẫu chung gửi ${text(form.party)}</h4><div class="ac-letter">${editable ? `<textarea name="message" rows="7" maxlength="2000" aria-label="Nội dung gửi ${text(form.party)}">${text(form.message)}</textarea>` : `<p>${text(form.message).replaceAll('\n', '<br>')}</p>`}<ul class="ac-lines">${lines.map((line) => `<li>${text(line.replace(/^- /, '')).replaceAll(' ₫', 'đ')}</li>`).join('')}</ul>${editable ? `<div class="ac-letter-foot"><small>Sửa một lần, áp dụng cho ${todo.length} đơn.</small>${btn('save-group', 'Lưu chỉnh sửa', '', 'hidden')}</div>` : ''}</div></section>`
        : '';
      const preparing = todo.filter(needsDraft).length;
      const title = preparing ? `Lập nháp cho ${preparing} đơn` : `Xem trước ${todo.length} đơn`;
      const foot = todo.length
        ? `${btn('execute-group', title, 'ac-primary ac-wide')}<p class="rv-note">${toOwner ? `${toOwner} đơn cần chủ cửa hàng duyệt. ` : ''}${preparing ? 'Lập nháp chưa ký hay bàn giao.' : 'Bàn giao mô phỏng, không gửi cho đối tác.'}</p>`
        : blocked ? '<p class="rv-note">Mở từng hồ sơ cần xem lại để lập đề xuất mới.</p>'
          : loaded.some(pieces.unconfirmed) ? '<p class="rv-note">Mở từng đơn để xác nhận nguyên nhân trước khi ký.</p>'
          : '<p class="rv-note">Cả cụm đã xử lý hoặc đang chờ chủ cửa hàng duyệt.</p>';
      const reviews = reviewed.map(data => `<section class="rv-sec"><h4>${pieces.caseName(data.case.case_key)}</h4>
        ${Finora.components.decisionReview(data.proposal.decision_review, text)}</section>`).join('');
      return `${body(`${reviews}${letter}${orders}<section class="rv-sec"><h4>Tình trạng</h4>${counts(list)}</section>`)}${sideFoot(foot)}`;
    }
    // Giữ nguyên nút trong danh sách để không mất focus khi xem trước hồ sơ.
    function syncSelection() {
      syncCaseLink();
      root.classList.toggle('ac-inspecting', !!(selected || group));
      if (!selected) root.classList.remove('os-expanded');
      const expand = find('.os-expand');
      if (expand) expand.textContent = root.classList.contains('os-expanded') ? 'Thu gọn' : 'Mở rộng';
      for (const row of root.querySelectorAll('.ac-rows .rv-row')) {
        const on = row.dataset.cmd === 'case' ? row.dataset.id === selected : !selected && row.dataset.id === group;
        row.classList.toggle('is-focus', on);
        row.setAttribute('aria-pressed', String(on));
        const edited = drafts.has(row.dataset.cmd + ':' + row.dataset.id);
        const marker = row.querySelector('.ac-draft');
        if (edited && !marker) row.querySelector('.rv-row-copy').insertAdjacentHTML('beforeend', '<small class="ac-draft">Nháp chưa lưu</small>');
        if (!edited) marker?.remove();
      }
      const tabs = find('.ac-tabs');
      if (tabs && !tabs.querySelector('.ac-next'))
        tabs.insertAdjacentHTML('beforeend', `<button type="button" class="ac-next" data-cmd="next" title="Hồ sơ cần xử lý tiếp theo" aria-label="Hồ sơ cần xử lý tiếp theo"><span>Hồ sơ tiếp</span>${ic('arrow')}</button>`);
      if (tabs) tabs.querySelector('.ac-next').hidden = !nextTask();
    }
    function nextTask() {
      const buttons = [...root.querySelectorAll('.ac-rows .rv-row')];
      const current = buttons.findIndex((button) => button.classList.contains('is-focus') || button.dataset.id === group);
      return [...buttons.slice(current + 1), ...buttons.slice(0, Math.max(0, current))]
        .find((button) => button.dataset.phase === 'todo');
    }
    const draftKey = () => selected ? 'case:' + selected : 'group:' + group;
    const paint = (html) => {
      find('.ac-dossier').innerHTML = html;
      const field = find('.ac-dossier textarea[name="message"]');
      const draft = drafts.get(draftKey());
      if (field && draft && field.defaultValue === draft.original) {
        field.value = draft.value;
        find('.ac-dossier [data-cmd^="save"]').hidden = false;
      }
      syncSelection();
    };
    async function showGroup(key) {
      const seq = ++ticket;
      group = key;
      selected = null;
      detail = null;
      const list = key ? members(key) : [];
      if (!list.length) {
        group = null;
        return paint(idleSide());
      }
      paint(groupSide(key, list));
      if (key === 'follow') return;
      try {
        const loaded = await Promise.all(list.map((row) => readCase(row.case_key)));
        if (!active() || seq !== ticket) return;
        detail = loaded;
        paint(groupSide(key, list, loaded));
      } catch (error) {
        if (active() && seq === ticket) find('.ac-dossier').innerHTML = showError(error, true);
      }
    }
    function noteHtml(note) {
      function card(item, status) {
        const attrs = `data-id="${text(item.item_id)}" data-version="${Number(item.version)}"`;
        const scope = [item.about_vi, item.valid_to && `đến ${date(item.valid_to)}`]
          .filter(Boolean).map(text).join(' · ');
        const actions = status === 'pending'
          ? btn('kreject', 'Bác bỏ', '', attrs) + btn('confirm', 'Xác nhận dùng lại', '', attrs)
          : item.confirmed_by ? btn('withdraw', 'Ngừng dùng', '', attrs) : '';
        const heading = { pending: 'Chờ xác nhận', confirmed: 'Đang áp dụng', review: 'Tạm ngừng · Cần rà soát' }[status];
        return `<div class="ac-pending"><small>${heading} · ${scope}</small><p>${text(item.statement_vi)}</p><div class="ac-actions">${actions}</div></div>`;
      }
      const cards = ['pending', 'review', 'confirmed'].flatMap(status => (note[status] || []).map(item => card(item, status)));
      const warning = note.degraded?.length ? '<p class="ac-muted" role="status">Chưa tải được đầy đủ kinh nghiệm của cửa hàng.</p>' : '';
      const checked = note.source === 'ai' && note.decision_review?.verdict === 'pass' && !note.decision_review.blocking;
      const summary = note.note ? `<p class="ac-note">${checked
        ? `<em class="ai-note">${Finora.components.boards.agentText(note.note)}</em>` : text(note.note)}</p>` : '';
      return warning + cards.join('') + summary || '<p class="ac-muted">Chưa có ghi chú phù hợp với hồ sơ này.</p>';
    }
    async function loadNote(key, seq) {
      const slot = find('[data-note]');
      // Ghi chú nằm trong Cách xử lý. Không gọi dịch vụ khi chỉ lướt hồ sơ
      // hoặc xem chứng từ. Mỗi lần dựng hồ sơ chỉ đọc một lần.
      if (!slot || section !== 'plan' || !key || slot.dataset.requested) return;
      slot.dataset.requested = 'true';
      slot.setAttribute('aria-busy', 'true');
      slot.innerHTML = '<p class="ac-muted" role="status">Đang tải ghi chú…</p>';
      try {
        const note = await api.request(`${casePath(key)}/note`);
        if (active() && seq === ticket) slot.innerHTML = noteHtml(note);
      } catch {
        if (active() && seq === ticket && api.isMock?.()) {
          slot.innerHTML = '<p class="ac-muted">Bản minh họa chưa có dữ liệu ghi chú.</p>';
        } else if (active() && seq === ticket) {
          delete slot.dataset.requested;
          slot.innerHTML = '<p class="ac-muted">Chưa tải được ghi chú.</p>' + btn('retry-note', 'Thử lại', 'ac-ref');
        }
      } finally {
        slot.removeAttribute('aria-busy');
      }
    }
    function loadPolicy() {
      const slot = section === 'policy' && find('[data-policy]');
      if (!slot || !selected || !detail || slot.dataset.requested) return;
      slot.dataset.requested = 'true';
      if (api.isMock()) {
        slot.innerHTML = '<p class="ac-muted">Bản minh họa chưa có dữ liệu hợp đồng.</p>';
        return;
      }
      Finora.views.mountPolicy(slot, { path: casePath() + '/policy', request: api.request, row: detail.case, modal });
    }
    async function deferDraft(button) {
      const key = selected, data = detail, actor = Finora.identity.id;
      if (!key || data?.proposal?.action_kind !== 'request_data' || button.disabled) return;
      const current = () => active() && detail === data && selected === key && actor === Finora.identity.id;
      pinned = true;
      button.disabled = true;
      try {
        const board = await api.request(readPath + '?work=1');
        if (!current()) return;
        const latest = await api.request(casePath(key) + '/workspace');
        if (!current()) return;
        if (board.merchant_id !== mid || board.release_id !== snapshot.release_id ||
            !Number.isInteger(board.work?.cases?.[key]) || latest.case.release_id !== board.release_id ||
            latest.status !== data.status || latest.proposal?.version !== data.proposal.version ||
            latest.proposal?.proposal_id !== data.proposal.proposal_id) return toast(err({status:409}));
        const daily = Finora.views.dailyWork.create(board, {today:board.as_of, open:[]}, {date});
        if (!daily.canSave) return toast('Cần tài khoản kế toán và dữ liệu đồng bộ để phân công.');
        const dialog = document.createElement('dialog');
        dialog.className = 'ac-dialog ac-defer';
        dialog.setAttribute('aria-labelledby','ac-defer-title');
        dialog.innerHTML = `<div class="ac-rowhead"><h2 id="ac-defer-title">Để theo dõi</h2>
          <button type="button" class="ac-close" aria-label="Đóng">×</button></div>
          <p><b>${text(key)} · Bản ${text(data.proposal.version)}</b></p>
          <p>Giữ bản nháp và hẹn kiểm tra nội bộ. Chưa ký, chưa gửi cho đối tác. Hạn hợp đồng giữ nguyên.</p>
          ${daily.editor(key,true)}`;
        root.append(dialog);
        dialog.onclose = () => dialog.remove();
        dialog.querySelector('.ac-close').onclick = () => dialog.close();
        daily.bind(dialog,{shift:{}}, () => current() && dialog.open, () => {
          data.assignment = board.work.assignments[key];
          dialog.close();
          showCase(key);
        });
        dialog.showModal();
      } finally { button.disabled = false; }
    }
    async function showCase(key) {
      const seq = ++ticket;
      if (selected !== key) section = reading === 'proof' ? 'proof' : 'summary';
      selected = key;
      detail = null;
      const target = find('.ac-dossier');
      if (!target) return;
      if (!cache.has(key)) target.innerHTML = '<p class="ac-empty" role="status">Đang mở hồ sơ…</p>';
      syncSelection();
      try {
        const data = await readCase(key);
        if (!active() || seq !== ticket) return;
        if (data.case.merchant_id !== mid || (data.case.release_id !== snapshot.release_id && data.status !== 'resolved')) throw Object.assign(new Error(), {status: 409});
        detail = data;
        if (!find('.ac-rows .is-focus') && pinned) root.classList.add('os-expanded');
        paint(pieces.render(data, section, reading));
        const slot = find('[data-adjustment]');
        if (slot && !api.isMock?.()) {
          Finora.views.bookAdjustment(slot, {
            path:casePath() + '/book-adjustment', detail:data, request:api.request, modal,
            current:()=>active() && slot.isConnected && seq===ticket && selected===key,
          });
        }
        loadNote(key, seq);
        loadPolicy();
      } catch (error) {
        if (active() && seq === ticket) target.innerHTML = showError(error, true);
      }
    }
    function kpis() {
      return [
        ['owed', snapshot.queue.some(r => r.money_state === 'realized_loss') ? 'Thiếu và đã mất' : 'Tiền đang thiếu', 'wallet', 'warn'],
        ['customer', 'Phải hoàn khách', 'refund', 'danger'],
        ['books', 'Lệch sổ', 'book', 'info'],
        ['pending', 'Đang trong hạn', 'clock', 'good'],
      ]
        .map(([key, name, icon, tone]) => {
          const list = snapshot.queue.filter(filters[key][1]);
          const amount = money(total(list));
          const count = `${list.length} hồ sơ`;
          const orderCount = new Set(list.flatMap(row => row.order_ids || [])).size;
          return `<button type="button" class="rv-card rv-kpi${key !== 'books' && amount.length > 13 ? ' ac-large-money' : ''}" data-cmd="filter" data-id="${key}" aria-pressed="${key === filter}" aria-controls="ac-results">
            <span class="rv-kpi-top">${box(icon, tone)}<small>${name}</small>${ic('chev')}</span>
            <span class="ac-kpi-value"><strong class="num">${key === 'books' ? count : amount}</strong>
              <span class="sub">${key === 'books' ? orderCount + ' đơn liên quan' : count}</span></span>
          </button>`;
        })
        .join('');
    }
    function queueShell() {
      const options = Object.entries(filters)
        .map(([value, [name]]) => `<option value="${value}" ${value === filter ? 'selected' : ''}>${name}</option>`)
        .join('');
      return `${pageTitle()}<div class="rv">
        <div class="ac-ai-status" hidden>
          <span role="status" aria-atomic="true" data-ai-progress></span>
          <button type="button" class="text-btn" data-cmd="ai-update" hidden>Xem bản mới</button>
        </div>
        <div class="rv-kpis" role="group" aria-label="Lọc nhanh hồ sơ">${kpis()}</div>
        <div class="rv-layout">
          <div class="rv-main">
            ${alerts()}
            <div class="rv-toolbar">
              <label class="rv-search">${ic('search')}<input type="search" id="ac-query" aria-keyshortcuts="/" aria-label="Tìm hồ sơ" placeholder="Mã đơn, giao dịch, lô, vận đơn…" value="${text(query)}"><span class="wm-keys" title="Tìm hồ sơ bằng phím /. Chuyển dòng bằng Alt + ↑ hoặc ↓.">/</span></label>
              <select aria-label="Lọc hàng đợi" id="ac-filter" class="rv-filter-btn">${options}</select>
            </div>
            <div class="rv-groups ac-rows" id="ac-results">${rows()}</div>
          </div>
          <aside class="card rv-card rv-side ac-dossier" aria-label="Hồ sơ đang xem"></aside>
        </div>
      </div>`;
    }
    function updateResults() {
      clearTimeout(hoverTimer);
      for (const button of root.querySelectorAll('[data-cmd="filter"]')) {
        button.setAttribute('aria-pressed', String(filter === button.dataset.id));
      }
      find('#ac-filter').value = filter;
      find('.ac-rows').innerHTML = rows();
      if (!selected && !group && !busy) return paint(idleSide());
      if (!busy && (selected || group) && !find('.ac-rows .is-focus')) {
        pinned = false;
        showGroup(null);
      } else syncSelection();
    }
    function watchProgress(status) {
      clearTimeout(progressTimer);
      const slot = find('[data-ai-progress]');
      if (!status || !active() || !slot || status.release_id !== snapshot.release_id) return;
      const changed = status.revision !== snapshot.ai_progress?.revision;
      const text = progressText(status);
      const strip = slot.parentElement;
      strip.hidden = !text && !changed && !snapshot.ai_progress.pending;
      slot.textContent = text || 'Đã kiểm tra xong';
      strip.classList.toggle('is-live', Boolean(snapshot.ai_progress.pending));
      strip.querySelector('button').hidden = !changed && !status.projection_pending_count;
      // Never replace the open dossier, unsaved fields or a focused queue row under the user.
      if (changed && !selected && !group && !busy && !drafts.size &&
          !find(':focus, dialog[open]') && !document.querySelector('dialog[open]')) return refresh();
      if (status.pending || (status.published === undefined && !Finora.accountantApi.isMock())) progressTimer = setTimeout(async () => {
        if (!active() || slot !== find('[data-ai-progress]')) return;
        const next = await api.request(base + '/ai-progress').catch(() => null);
        if (!active() || slot !== find('[data-ai-progress]')) return;
        if (next) return watchProgress(next);
        slot.textContent = 'Chưa tải được tiến độ. Đang thử lại…';
        progressTimer = setTimeout(() => watchProgress(status), 3000);
      }, 1500);
    }
    async function refresh() {
      const seq = ++ticket;
      cache.clear();
      if (!snapshot) root.innerHTML = '<div class="ac-empty ac-card" role="status">Đang tải dữ liệu cửa hàng…</div>';
      try {
        const [data, mode] = await Promise.all([api.request(readPath),
          Finora.components.storeMemory?.reading(mid).catch(() => 'standard')]);
        if (!active() || seq !== ticket) return;
        reading = mode || 'standard';
        if (!snapshot && reading === 'proof') section = 'proof';
        const expected = Finora.state.store.shop()?.releaseId;
        if (data.merchant_id !== mid || (expected && data.release_id !== expected && !api.isMock(readPath))) {
          root.innerHTML = '<p class="ac-error">Dữ liệu chốt đã thay đổi. Tải lại trang để đối chiếu đúng kỳ.</p><button class="ac-btn" data-action="reload-overview">Tải lại trang</button>';
          return;
        }
        const { all } = await classify([...data.queue, ...(data.closed || [])], readCase);
        if (!active() || seq !== ticket) return;
        snapshot = { ...data, queue: all };
        root.innerHTML = queueShell();
        watchProgress(data.ai_progress);
        if (selected) await showCase(selected);
        else await showGroup(group);
      } catch (error) {
        Finora.debug.error('workspace', error);
        if (active() && seq === ticket) {
          root.classList.remove('ac-inspecting');
          root.innerHTML = showError(error);
        }
      }
    }
    function syncFinding(form) {
      const { disposition, corrected_code: code, note } = form.elements;
      code.disabled = disposition.value !== 'corrected';
      code.required = !code.disabled;
      code.closest('label').hidden = code.disabled;
      note.required = disposition.value !== 'confirmed';
      form.querySelector('[data-learn]').hidden = !['corrected', 'rejected'].includes(disposition.value);
      form.querySelector('[data-note-label]').textContent = note.required ? 'Lý do' : 'Ghi chú (nếu có)';
    }
    const noteInput = (required = true) =>
      `<label><span data-note-label>Ghi chú</span><textarea name="note" rows="3" maxlength="2000" ${required ? 'required' : ''} placeholder="Không nhập tên, số điện thoại hay địa chỉ người mua"></textarea></label>`;
    function modal(title, html, submit, handler, progressText = '') {
      const dialog = document.createElement('dialog');
      dialog.className = 'ac-dialog';
      dialog.setAttribute('aria-labelledby', 'ac-modal-title');
      dialog.innerHTML = `<form><div class="ac-rowhead"><h2 id="ac-modal-title">${title}</h2><button type="button" aria-label="Đóng" class="ac-close">×</button></div>${html}<div class="ac-feedback" role="alert"></div><div class="ac-dialog-actions"><button type="button" class="ac-btn ac-cancel">${submit ? 'Hủy' : 'Đóng'}</button>${submit ? `<button class="ac-btn ac-primary" type="submit">${submit}</button>` : ''}</div></form>`;
      root.append(dialog);
      dialog.onclose = () => dialog.remove();
      dialog
        .querySelectorAll('.ac-close,.ac-cancel')
        .forEach((control) => (control.onclick = () => dialog.close()));
      dialog.querySelector('form').onsubmit = async (event) => {
        event.preventDefault();
        if (!handler) return;
        const submitter = event.submitter || dialog.querySelector('[type="submit"]');
        if (!submitter || submitter.disabled) return;
        submitter.disabled = true;
        const dismiss = dialog.querySelector('.ac-cancel');
        if (progressText) {
          dialog.querySelector('.ac-feedback').textContent = progressText;
          submitter.textContent = 'Đang xử lý…';
          dismiss.textContent = 'Ẩn và tiếp tục';
        }
        try {
          await handler(Object.fromEntries(new FormData(event.target)));
          dialog.close();
        } catch (error) {
          const feedback = dialog.querySelector('.ac-feedback');
          if (error.policyMessage) feedback.textContent = error.policyMessage;
          else feedback.innerHTML = showError(error);
          submitter.disabled = error.status === 409;
          if (progressText) {
            submitter.textContent = submit;
            dismiss.textContent = 'Hủy';
            if (!dialog.open && active()) toast('Chưa lập được đề xuất. Tải lại hồ sơ để kiểm tra.');
          }
        }
      };
      dialog.showModal();
      return dialog;
    }
    // Bài học đã viết lại chỉ được dùng sau khi kế toán đọc và xác nhận.
    function keepLesson(result) {
      if (!active()) return;
      modal('Ghi nhớ này đúng chưa?',
        `<div class="ac-sign-step"><b>${text(result.item.statement)}</b></div>
        ${result.missed ? `<p><b>Lúc đầu AI bỏ sót gì:</b> ${text(result.missed)}</p>` : ''}
        <p>${result.check === 'solved' ? 'Đã thử lại: với ghi nhớ này, AI tìm ra cùng kết quả với bạn.'
          : 'Ghi nhớ này nói về nguyên nhân nên chưa có phép thử. Hãy đọc kỹ trước khi xác nhận.'}</p>
        <p>AI chỉ dùng làm gợi ý cho đơn sau. Mỗi đơn vẫn chờ kế toán xác nhận.</p>`,
        'Xác nhận dùng cho đơn sau',
        () => write(`${base}/knowledge/${encode(result.item.item_id)}/confirm`, { version: result.item.version },
          'Đã ghi nhớ. AI sẽ dùng từ đơn sau.'));
    }
    // Lý do sửa hoặc bác bỏ là phản hồi: viết lại thành ghi nhớ chung rồi hỏi kế toán, không chặn việc đang làm.
    async function learnFrom(path, release_id, note) {
      try {
        const result = await api.request(path, { release_id, note });
        if (result.status === 'ready') keepLesson(result);
        else if (active() && result.status !== 'already_solved') toast(pieces.LESSON_SAYS[result.status](result));
      } catch {
        if (active()) toast('Đã lưu đánh giá. Chưa rút được ghi nhớ từ lý do này.');
      }
    }
    async function write(path, body, message) {
      if (busy) return;
      busy = true;
      root.setAttribute('aria-busy', 'true');
      try {
        await api.request(path, body);
        if (active()) {
          toast(message);
          await refresh();
        }
      } finally {
        busy = false;
        root.removeAttribute('aria-busy');
      }
    }
    // Chạy cùng một thao tác cho một hay nhiều đơn; đơn lỗi không chặn đơn còn lại.
    async function act(keys, saveOnly, refundVerification) {
      if (busy) return;
      busy = true;
      root.setAttribute('aria-busy', 'true');
      root.querySelectorAll('[data-cmd^="execute"],[data-cmd^="save"]').forEach((button) => (button.disabled = true));
      const field = find('.ac-dossier textarea[name="message"]'),
        message = Array.isArray(detail) && field?.value === field?.defaultValue ? undefined : field?.value,
        done = [],
        failed = [];
      const progress = find('.ac-dossier [data-cmd^="execute"]');
      for (const [index, key] of keys.entries()) {
        if (progress) progress.textContent = keys.length > 1 ? `Đang xử lý ${index + 1}/${keys.length} đơn…` : 'Đang xử lý…';
        try {
          done.push(
            await pieces.execute(api.request, mid, key, { me: Finora.identity.id, message, saveOnly, refundVerification,
              reviewed: Array.isArray(detail) ? detail.find(d => d.case.case_key === key) : detail }),
          );
        } catch (error) {
          Finora.debug.error('execute', error);
          failed.push({ key, error });
        }
      }
      busy = false;
      root.removeAttribute('aria-busy');
      if (!active()) return;
      if (!failed.length) drafts.delete(draftKey());
      const count = (value) => done.filter((result) => result === value).length;
      toast(
        saveOnly
          ? `Đã lưu biểu mẫu cho ${done.length} đơn.`
          : [count('done') && `Đã bàn giao mô phỏng ${count('done')} đơn`, count('sent') && `Đã gửi chủ duyệt ${count('sent')} đơn`,
             count('recheck') && `Xem lại ${count('recheck')} đề xuất vừa kiểm tra trước khi ký.`]
              .filter(Boolean)
              .join(' · ') || 'Chưa đơn nào thay đổi.',
      );
      await refresh();
      if (failed.length)
        find('.ac-dossier')?.insertAdjacentHTML(
          'afterbegin',
          `<div class="ac-error" role="alert">${failed.map(({ key, error }) => `${pieces.caseName(key)}: ${err(error)}`).join('<br>')}</div>`,
        );
    }
    function reviewGroup(save) {
      const all = detail.filter(actionable);
      const draftsOnly = all.filter(needsDraft);
      const field = find('.ac-dossier textarea[name="message"]');
      const edited = field && field.value !== field.defaultValue;
      if (edited && !field.value.trim()) return toast('Nhập nội dung trước khi lưu.');
      const saveOnly = save || edited;
      const preparing = !saveOnly && draftsOnly.length > 0;
      const targets = preparing ? draftsOnly : all;
      if (!targets.length) return;
      const rows = targets.map(data => {
        const version = data.proposal?.version;
        const action = saveOnly ? 'Lưu bản sửa để duyệt lại' : preparing ? 'Lập bản nháp' :
          data.status === 'approved' ? 'Bàn giao mô phỏng bản đã ký' :
          pieces.required(data) > 1 ? 'Ký bước 1, chờ chủ duyệt' : 'Ký và bàn giao mô phỏng';
        const letter = pieces.draftText(data);
        return `<li><span><b>${pieces.caseName(data.case.case_key)}${version ? ' · Bản ' + text(version) : ''}</b>
          <small>${action}</small>${letter && !preparing && !saveOnly ?
            `<details class="ac-sources"><summary>Xem nội dung</summary><p class="os-pre">${text(letter)}</p></details>` : ''}
          </span><b>${pieces.decisionAmount(data)}</b></li>`;
      }).join('');
      const description = preparing || saveOnly ? 'Chưa ký hoặc bàn giao. Bạn sẽ xem lại từng bản trước khi ký.' :
        'Xác nhận chỉ áp dụng cho các bản dưới đây. Bàn giao là mô phỏng, không gửi ra ngoài hay chuyển tiền.';
      const submit = saveOnly ? 'Lưu và kiểm tra lại' : preparing ? 'Lập bản nháp' :
        targets.every(d => d.status === 'approved') ? 'Bàn giao mô phỏng' : 'Xác nhận ký theo danh sách';
      const reviewed = detail;
      return modal(`Kiểm tra ${targets.length} đơn`,
        `<p>${description}</p><ul class="ac-items">${rows}</ul>${edited ? `<p class="os-pre">${text(field.value)}</p>` : ''}`,
        submit, () => {
          if (reviewed !== detail) throw Object.assign(new Error(), {status: 409});
          return act(targets.map(d => d.case.case_key), saveOnly);
        }, 'Đang kiểm tra phiên bản từng đơn…');
    }
    function review(refund) {
      if (detail.proposal?.policy_stale || detail.proposal?.decision_review?.blocking) return toast(err({code: 'review_blocked'}));
      const advice = Finora.views.accountantProposal;
      const order = Finora.views.orderStatus.fact(detail.orders?.[0]?.order_id);
      const mode = refund ? find('[name="refund-status"]:checked')?.value || 'unknown' : null;
      if (mode === 'clear' && !advice.refundable(order, detail).length)
        return toast('Chưa khớp giao dịch hoàn. Tải lại hồ sơ và kiểm tra chứng từ.');
      const requestEvidence = detail.proposal?.action_kind === 'request_data';
      const title = mode ? advice.decisions[mode][1] : requestEvidence ? 'Yêu cầu bổ sung chứng từ' : 'Kiểm tra trước khi duyệt';
      const instructions = mode ? advice.preview(order, mode) : '';
      if (mode && mode !== 'clear') {
        const dialog = modal(title, instructions, 'Tải phiếu đối chiếu', values => {
          const content = [title, dialog.querySelector('.os-review').innerText,
            ...Array.from(dialog.querySelectorAll('input'), input => input.labels[0].innerText + ' · ' + values[input.name])].join('\n');
          const anchor = document.createElement('a');
          anchor.download = 'Finora-' + selected + '-' + mode + '.txt';
          anchor.href = URL.createObjectURL(new Blob(['\uFEFF', content], {type: 'text/plain;charset=utf-8'}));
          anchor.click();
          setTimeout(() => URL.revokeObjectURL(anchor.href), 1000);
        });
        advice.previewFields(dialog, order, mode);
        return;
      }
      if (!detail.proposal || ['open', 'reopened', 'rejected'].includes(detail.status)) {
        const generate = find('[data-cmd="propose"]');
        if (generate) return generate.click();
      }
      const field = find('textarea[name="message"]');
      if (field && !field.value.trim()) return toast('Nhập nội dung trước khi trình duyệt.');
      const changed = field && field.value !== field.defaultValue;
      const approved = detail.status === 'approved' && !changed;
      const key = selected;
      const body = field?.value || pieces.draftText(detail);
      const amount = pieces.decisionAmount(detail);
      if (detail.proposal?.decision_review && pieces.needsRevision(detail, body)) {
        return modal('Kiểm tra lại nội dung trước khi ký',
          `<p class="os-pre">${text(body)}</p><p>Nội dung này sẽ tạo phiên bản mới. Hãy xem kết quả kiểm tra trên bản mới trước khi ký.</p>`,
          'Lưu và kiểm tra lại', () => {
            if (key !== selected) throw Object.assign(new Error(), {status: 409});
            return act([key], true);
          }, 'Đang kiểm tra bản mới. Chưa ký hay bàn giao.');
      }
      const submit = approved ? 'Bàn giao mô phỏng' : pieces.required(detail) > 1 ? 'Ký và gửi chủ duyệt' :
        requestEvidence ? 'Ký yêu cầu chứng từ' : 'Ký và bàn giao mô phỏng';
      const first = !approved && pieces.required(detail) > 1;
      const effect = first ? 'Bạn ký bước 1. Hồ sơ sẽ vào Hộp duyệt của chủ cửa hàng để ký bước 2.'
        : approved ? 'Bạn xác nhận bàn giao mô phỏng bản đã đủ chữ ký.' : 'Bạn ký và xác nhận bàn giao mô phỏng cho bộ phận phụ trách.';
      const signedBody = approved && !detail.proposal.draft_package?.message ? detail.proposal.draft_package?.body : body;
      const current = detail;
      const actor = Finora.identity.id;
      modal(title, `<div class="ac-sign-review">
        <div class="ac-sign-step"><b>${pieces.caseName(key)} · Bản ${text(detail.proposal.version)}${amount ? ' · ' + amount : ''}</b>
        <p>${effect} Finora không gửi yêu cầu ra ngoài hay chuyển tiền.</p></div>
        ${pieces.confirmedBy(detail) ? `<p class="ac-signed">${ic('check')}${pieces.confirmedBy(detail)}</p>` : ''}
        ${instructions}
        ${Finora.components.decisionReview(detail.proposal?.decision_review, text)}
        ${Finora.components.boards?.narrativeSources?.(detail.proposal, detail.report) || ''}
        <div class="os-review">
        ${changed ? `<details><summary>Xem nội dung trước khi sửa</summary><p class="os-pre">${text(field.defaultValue)}</p></details>
          <p>Lưu bản sửa sẽ tạo phiên bản mới và yêu cầu duyệt lại.</p>` : ''}
        <b>Nội dung cho ${text(detail.form?.party || detail.owner_party)}</b>
        <p class="os-pre">${text(signedBody)}</p>
        ${detail.form?.lines?.length ? `<details><summary>Đối chiếu thông tin đơn hàng</summary>${detail.form.lines.map(line => `<p>${text(line)}</p>`).join('')}</details>` : ''}
        </div></div>`,
        submit, async values => {
          if (key !== selected || actor !== Finora.identity.id || current !== detail)
            throw Object.assign(new Error(), {status: 409});
          await act([key], false, mode ? advice.verification(order, detail, values) : undefined);
        });
    }
    // Rê chuột để xem trước. Bấm chọn hoặc tương tác với hồ sơ để ghim.
    const split = matchMedia('(min-width: 1024px)');
    function hover(event) {
      const row = split.matches && canHover?.matches && event.target.closest?.('.ac-rows .rv-row');
      clearTimeout(hoverTimer);
      if (!row) return;
      hoverTimer = setTimeout(() => {
        if (!row.isConnected || !row.matches(':hover') || busy || pinned || root.querySelector('dialog')) return;
        if (document.activeElement?.matches?.('textarea')) return;
        const { cmd, id } = row.dataset;
        if (cmd === 'case' && id !== selected) {
          group = null;
          showCase(id);
        } else if (cmd === 'group' && (id !== group || selected)) showGroup(id);
      }, 200);
    }
    root.addEventListener('pointerover', hover);
    root.addEventListener('pointerdown', (event) => {
      if (event.target.closest('.ac-dossier')) {
        pinned = !!(selected || group);
        syncCaseLink();
      }
    });
    root.addEventListener('input', (event) => {
      if (event.target.id === 'ac-query') {
        query = event.target.value;
        updateResults();
      }
      if (event.target.name === 'message') {
        pinned = true;
        const { defaultValue: original, value } = event.target;
        if (value === original) drafts.delete(draftKey());
        else drafts.set(draftKey(), { original, value });
        find('.ac-dossier [data-cmd^="save"]').hidden = value === original;
        syncSelection();
      }
    });
    root.addEventListener('change', (event) => {
      if (event.target.id === 'ac-filter') {
        filter = event.target.value;
        updateResults();
      }
      if (event.target.name === 'refund-status') {
        pinned = true;
        find('[data-cmd="refund-preview"]').textContent = Finora.views.accountantProposal.decisions[event.target.value][1];
      }
      if (event.target.name === 'disposition') syncFinding(event.target.form);
    });
    root.addEventListener('click', async (event) => {
      const button = event.target.closest('button');
      if (!button || busy) return;
      const cmd = button.dataset.cmd,
        id = button.dataset.id;
      if (!cmd) return;
      clearTimeout(hoverTimer);
      try {
        if (cmd === 'defer') return await deferDraft(button);
        if (cmd === 'receipts') return Finora.views.receipts.open(mid, snapshot.release_id, err);
        if (cmd === 'export') {
          pinned = true;
          const data = detail;
          const field = find('.ac-dossier textarea[name="message"]');
          return Finora.views.dossierExport.open({data, path:casePath(), release:snapshot.release_id, modal, err,
            request:api.request, active:() => active() && data === detail, edited:field && field.value !== field.defaultValue});
        }
        if (cmd === 'reset-results') {
          query = find('#ac-query').value = '';
          filter = 'all';
          updateResults();
          return find('#ac-query').focus();
        }
        if (cmd === 'ai-update' && drafts.size) return toast('Hãy lưu bản sửa trước khi xem kết quả mới.');
        if (cmd === 'reload' || cmd === 'ai-update') {
          button.disabled = true;
          await refresh();
          if (active() && section === 'policy') find('.ac-tabs [data-id="policy"]')?.focus({preventScroll:true});
          return;
        }
        if (cmd === 'filter') {
          filter = filter === id ? 'all' : id;
          return updateResults();
        }
        if (cmd === 'next') {
          const next = nextTask();
          next?.click();
          if (split.matches) next?.scrollIntoView({ block: 'nearest' });
          return;
        }
        if (cmd === 'expand') {
          pinned = true;
          root.classList.toggle('os-expanded');
          syncSelection();
          find('.ac-dossier').scrollIntoView({block: 'nearest'});
          return;
        }
        if (cmd === 'jump-question') {
          find('.os-choice').scrollIntoView({block:'center'});
          find('.os-choice input:checked')?.focus({preventScroll:true});
          return;
        }
        if (cmd === 'propose') {
          const key = selected;
          const propose = async () => {
            if (selected !== key) return;
            const latest = await api.request(casePath(key) + '/workspace');
            if (!active() || selected !== key || busy || latest.case.release_id !== snapshot.release_id || latest.proposal?.version !== detail.proposal?.version || latest.status !== detail.status)
              throw Object.assign(new Error(), {status: 409});
            const editing = draftKey();
            const draft = drafts.get(editing);
            drafts.delete(editing);
            section = 'summary';
            const controls = Array.from(root.querySelectorAll('[data-cmd="propose"]'), el => [el, el.innerHTML]);
            for (const [el] of controls) {
              el.disabled = true;
              el.textContent = 'Đang lập đề xuất…';
            }
            const slow = setTimeout(() => {
              const feedback = find('dialog[open] .ac-feedback');
              if (feedback) feedback.textContent = 'AI phản hồi chậm, vẫn đang chờ. Bạn có thể ẩn hộp thoại và xem hồ sơ khác.';
            }, 6000);
            try {
              await write(casePath(key) + '/propose', {}, 'Đã lập đề xuất để kiểm tra. Chưa ký hay bàn giao.');
            } catch (error) {
              for (const [el, content] of controls) {
                el.disabled = false;
                el.innerHTML = content;
              }
              if (draft) drafts.set(editing, draft);
              throw error;
            } finally {
              clearTimeout(slow);
            }
          };
          return modal('Lập đề xuất cho ' + pieces.caseName(key),
            `<p>Finora sẽ lưu bản nháp từ chứng từ và kết quả điều tra. Lớp kiểm tra đầu ra AI chỉ xét nội dung.</p>
             <p>${pieces.required(detail) > 1 ? 'Trên web, kế toán ký trước, chủ cửa hàng duyệt sau.' : 'Kế toán cần kiểm tra và ký.'} Lập nháp không ký, gửi yêu cầu hay chuyển tiền.</p>
             ${detail.proposal || drafts.has(draftKey()) ? '<p>Bản mới thay nội dung hiện tại và cần được duyệt lại. Hãy lưu riêng phần chỉnh sửa cần giữ.</p>' : ''}`,
            'Lập đề xuất', propose, 'Đang đối chiếu chứng từ và lập đề xuất. Chưa có thao tác ký hoặc bàn giao.');
        }
        if (cmd === 'view-plan') return find('[data-cmd="section"][data-id="plan"]').click();
        if (cmd === 'show-contract') return find('[data-cmd="section"][data-id="policy"]').click();
        if (cmd === 'retry-note') return loadNote(selected, ticket);
        if (cmd === 'refund-preview') return review(true);
        if (cmd === 'section') {
          pinned = true;
          syncCaseLink();
          section = id;
          for (const option of root.querySelectorAll('.ac-tabs [data-cmd="section"]')) {
            const current = option.dataset.id === section;
            option.setAttribute('aria-pressed', String(current));
            find('#' + option.getAttribute('aria-controls')).hidden = !current;
          }
          find('.ac-scroll').scrollTop = 0;
          loadNote(selected, ticket);
          loadPolicy();
          return;
        }
        if (cmd === 'back') {
          const from = selected && group && members(group).length > 1 ? group : null;
          pinned = !!from;
          const previous = find('.ac-rows .is-focus') || find('#ac-query');
          await showGroup(from);
          const target = from ? find('.ac-scroll') : previous;
          target?.focus({ preventScroll: true });
          if (!split.matches) target?.scrollIntoView({ block: from ? 'start' : 'center' });
          return;
        }
        if (cmd === 'group' || cmd === 'case') {
          pinned = true;
          if (cmd === 'case' && button.closest('.ac-priority-case')) root.classList.add('os-expanded');
          if (button.getAttribute('aria-pressed') !== 'true') {
            if (cmd === 'case' && !button.closest('.rv-orderlist')) group = null;
            if (cmd === 'group') await showGroup(id);
            else await showCase(id);
          } else syncCaseLink();
          if (!split.matches) root.scrollIntoView({ block: 'start' });
          if (!split.matches || !event.detail) find('.ac-scroll')?.focus({ preventScroll: true });
          return;
        }
        if (cmd === 'execute') return review(false);
        if (cmd === 'save') {
          const field = find('textarea[name="message"]');
          if (!field.value.trim()) return toast('Nhập nội dung trước khi lưu.');
          return modal('Kiểm tra thay đổi',
            `<h3>Trước khi sửa</h3><p class="os-pre">${text(field.defaultValue)}</p><h3>Bản mới</h3><p class="os-pre">${text(field.value)}</p>
            <p>Bản mới sẽ cần duyệt lại.</p>`, 'Lưu phiên bản mới', () => act([selected], true));
        }
        if (cmd === 'execute-group' || cmd === 'save-group') {
          return reviewGroup(cmd === 'save-group');
        }
        if (cmd === 'ref') {
          const ref = button.dataset.ref,
            record = detail?.evidence?.[ref];
          modal(
            'Tham chiếu chứng từ',
            `<p class="os-pre">${text(record?.detail || 'Chưa có chứng từ chi tiết trong dữ liệu.')}</p>`,
            null,
          );
          return;
        }
        if (cmd === 'escalate')
          return await write(
            `${base}/alerts/${encode(id)}/escalate`,
            {},
            api.isMock(readPath) ? 'MÔ PHỎNG · Đã báo chủ shop.' : 'Đã báo chủ shop.',
          );
        if (cmd === 'run') {
          button.disabled = true;
          button.textContent = 'Đang điều tra…';
          const oldSection = section;
          section = 'proof';
          try {
            return await write(casePath() + '/investigation/run', {}, 'Đã cập nhật báo cáo điều tra.');
          } catch (error) {
            section = oldSection;
            button.disabled = false;
            button.textContent = 'Thử điều tra lại';
            throw error;
          }
        }
        if (cmd === 'disposition') {
          const hold = ['disputed', 'reported_remittance'].includes(detail.human_review?.status);
          const cod = detail.case.primary_code === 'COD_NOT_REMITTED';
          const opens = pieces.unconfirmed(detail);
          const causes = (detail.cause_options || []).filter(row => row.code !== detail.case.primary_code);
          const dialog = modal(
            'Xác nhận nguyên nhân',
            `<div class="ac-sign-step"><b>${text(detail.case.title)}</b>
              <p>${pieces.caseName(detail.case.case_key)}${detail.case.amount_at_stake_vnd == null ? '' : ' · ' + money(detail.case.amount_at_stake_vnd)}</p></div>
              <p>Sửa hoặc bác bỏ sẽ đóng bản nháp, chỉ còn yêu cầu chứng từ 0 đồng hoặc hẹn kiểm lại. Đánh giá này không đổi số tiền.</p>
              <label>Đánh giá<select name="disposition">
              <option value="confirmed">${hold ? 'Giữ tạm dừng, bổ sung ghi chú' : 'Xác nhận nguyên nhân'}</option>
              ${cod ? '<option value="reported_remittance">Hãng báo đã chuyển COD, cần khớp sao kê</option>' : ''}
              ${causes.length ? '<option value="corrected">Sửa nguyên nhân</option>' : ''}<option value="rejected">Bác bỏ</option>
              ${hold ? '<option value="reviewed_original">Đã đối chiếu lại, giữ kết luận ban đầu và nêu căn cứ</option>' : ''}
              </select></label><label>Nguyên nhân đúng<select name="corrected_code"><option value="">Chọn nguyên nhân</option>${
                causes.map(row => `<option value="${text(row.code)}">${text(row.name)}</option>`).join('')}</select></label>${noteInput()}<label class="ac-check" data-learn><input type="checkbox" name="learn" checked>Rút kinh nghiệm cho đơn sau</label>`,
            'Lưu đánh giá',
            async ({ learn, ...values }) => {
              const path = casePath() + '/lesson', release = detail.case.release_id;
              await write(
                casePath() + '/disposition',
                {
                  ...values,
                  release_id: detail.case.release_id,
                  ...(values.disposition === 'reported_remittance' ? { disposition: 'rejected', evidence_status: 'reported_remittance' } : {}),
                  ...(values.disposition === 'reviewed_original' ? { disposition: 'confirmed', evidence_status: 'reviewed_original', reviewed_version: detail.human_review.version } : {}),
                  corrected_code: values.disposition === 'corrected' ? values.corrected_code : null,
                  save_as_knowledge: false,
                },
                opens && values.disposition === 'confirmed' ? 'Đã xác nhận nguyên nhân. Kiểm tra đề nghị rồi ký.' : 'Đã lưu đánh giá nguyên nhân.',
              );
              if (learn && ['corrected', 'rejected'].includes(values.disposition)) learnFrom(path, release, values.note);
            },
          );
          const form = dialog.querySelector('form');
          if (id && [...form.elements.disposition.options].some(option => option.value === id)) form.elements.disposition.value = id;
          syncFinding(form);
          return;
        }
        if (cmd === 'teach') {
          const shown = detail;
          const dialog = modal('Chỉ cho Finora cách nhận ra', pieces.lessonForm(shown), 'Thử bài học', async (values) => {
            const picked = (name) => [...dialog.querySelectorAll(`[name="${name}"]:checked`)].map((input) => input.value);
            const credits = picked('credit'), payments = picked('payment');
            if (!credits.length || !payments.length)
              throw Object.assign(new Error(), { policyMessage: 'Chọn ít nhất một khoản báo có và một đơn.' });
            const result = await api.request(casePath() + '/lesson', {
              release_id: shown.case.release_id, note: values.note, reach: values.reach,
              links: credits.flatMap((source) => payments.map((target) => ({ source, target }))),
            });
            if (result.status !== 'ready')
              throw Object.assign(new Error(), { policyMessage: pieces.LESSON_SAYS[result.status](result) });
            keepLesson(result);
          }, 'Đang viết lại rồi giải lại đơn này để kiểm bài học. Mất khoảng một phút, bạn có thể ẩn để làm việc khác.');
          const way = shown.report?.trace?.settling?.ways[button.dataset.way];
          if (way) {
            const picked = new Set(way.pairs.flat());
            for (const input of dialog.querySelectorAll('[name="credit"], [name="payment"]')) {
              input.checked = picked.has(input.value);
              if (input.checked && input.closest('details')) input.closest('details').open = true;
            }
          }
          return;
        }
        if (cmd === 'letter') {
          const path = casePath(), release_id = detail.case.release_id;
          modal('Nhập thư trả lời', pieces.letterForm(), 'Lưu và điều tra lại', async (values) => {
            await api.request(path + '/letters', { release_id, sender: values.sender, subject: values.subject, text: values.text });
            await write(path + '/investigation/run', {}, 'Đã đọc thư và cập nhật báo cáo.');
          }, 'Đang đọc thư và điều tra lại. Có thể mất khoảng một phút.');
          return;
        }
        if (cmd === 'note') {
          const key = detail.case.case_key;
          modal(
            'Đề nghị dùng lại kinh nghiệm',
            `<p>Finora sẽ lấy phạm vi từ hồ sơ ${text(key)}. Bạn có thể xem lại trước khi xác nhận dùng cho lần sau.</p>${noteInput()}<label>Dùng đến ngày (nếu có)<input type="date" name="valid_to"></label>`,
            'Lưu chờ xác nhận',
            (values) =>
              write(`${base}/knowledge/notes`, { statement: values.note, case_key: key, valid_to: values.valid_to || null }, 'Đã lưu đề nghị. Xem lại phạm vi trước khi xác nhận.'),
          );
          return;
        }
        if (cmd === 'confirm' || cmd === 'kreject' || cmd === 'withdraw') {
          const reject = cmd === 'kreject',
            withdraw = cmd === 'withdraw',
            card = button.closest('.ac-pending'),
            version = Number(button.dataset.version);
          modal(
            reject ? 'Bác bỏ ghi chú' : withdraw ? 'Ngừng dùng ghi chú' : 'Xác nhận ghi chú',
            `<small>${text(card.querySelector('small').textContent)}</small><p>${text(card.querySelector('p').textContent)}</p>${reject ? noteInput(false) : withdraw ? '<p>Finora sẽ ngừng gợi ý ghi chú này và giữ lịch sử đã dùng.</p>' : `<p>Xác nhận dưới tài khoản ${text(Finora.identity.id)}.</p>`}`,
            reject ? 'Bác bỏ' : withdraw ? 'Ngừng dùng' : 'Xác nhận',
            (values) =>
              write(
                `${base}/knowledge/${encode(id)}/${reject ? 'reject' : cmd}`,
                reject ? { version, reason: values.note } : { version },
                'Đã cập nhật ghi chú.',
              ),
          );
          return;
        }
        if (cmd === 'progress') {
          const sources = detail.progress_sources, handoff = detail.handoff, target = casePath();
          const credits = (sources?.groups || []).flatMap(group => group.credits.map(credit =>
            `<option value="${text(credit.ref)}">${text(credit.ref.slice('bank_statement:'.length))} · ${date(credit.booking_date)} · ${money(credit.amount_vnd)}${group.batch_ref ? ' · Lô ' + text(group.batch_ref.slice('settlements:'.length)) : ''}</option>`));
          modal(
            'Ghi phản hồi · MÔ PHỎNG',
            `<label>Phản hồi<select name="status">${['submitted', 'partner_acknowledged', 'partner_requested_evidence', 'partner_declined', 'partner_reported_paid', 'no_response'].map((key) => `<option value="${key}">${label(key)}</option>`).join('')}</select></label>
              <label>Mã tiếp nhận của đối tác (nếu có)<input name="partner_reference" maxlength="64" placeholder="Ví dụ JNT-12345" pattern="(?=.*[0-9])(?!.*[0-9]{9})[A-Za-z][A-Za-z0-9_\\-]{2,63}"></label>
              <small>Để trống khi chưa có mã. Kiểm tra lần gửi trước khi liên hệ lại.</small>
              ${credits.length ? `<label>Ghi Có đối tác nhắc đến (nếu xác minh được)<select name="credit_ref"><option value="">Chưa xác định dòng cụ thể</option>${credits.join('')}</select></label>
                <small>Chỉ gắn chứng từ để tra cứu. Ghi Có cả lô có thể gồm nhiều đơn.</small>` : ''}${noteInput(false)}`,
            'Ghi nhận',
            (values) => {
              if (!values.partner_reference) delete values.partner_reference;
              if (!values.credit_ref) delete values.credit_ref;
              if (sources) Object.assign(values, {handoff_id:handoff.handoff_id, release_id:sources.release_id});
              return write(target + '/progress', values, 'Đã lưu phản hồi. Số dư chỉ thay đổi theo chứng từ đã đối soát.');
            },
          );
        }
      } catch (error) {
        find('.ac-inline-error')?.remove();
        const box = document.createElement('div');
        box.className = 'ac-inline-error';
        box.innerHTML = showError(error);
        root.prepend(box);
        button.disabled = false;
      }
    });
    if (selected) root.classList.add('os-expanded');
    refresh().then(() => {
      if (active() && selected && !split.matches) root.scrollIntoView({ block: 'start' });
      if (active() && openAlerts) {
        const panel = find('.ac-alerts');
        if (!panel) return toast('Không có cảnh báo đầu ca.');
        panel.open = true;
        panel.querySelector('summary').focus({ preventScroll: true });
        if (!split.matches) panel.scrollIntoView({ block: 'start' });
      }
    });
  }
  // These shortcuts navigate the visible queue only. Never submit a form or sign a decision.
  if (typeof document !== 'undefined') document.addEventListener?.('keydown', event => {
    if (location.hash !== '#workspace' || event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey ||
      event.shiftKey || document.querySelector('dialog[open]') ||
      event.target.closest('input, select, textarea, [contenteditable]')) return;
    const search = document.getElementById('ac-query');
    if (!search) return;
    if (event.key === '/' && !event.altKey) {
      if (!search.getClientRects().length) document.querySelector('.os-expanded [data-cmd="expand"]')?.click();
      if (!search.getClientRects().length) return;
      event.preventDefault();
      search.focus();
      search.select();
      return;
    }
    if (!event.altKey || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
    const rows = [...document.querySelectorAll('#ac-results button.rv-row:not(:disabled)')].filter(row => row.getClientRects().length);
    const current = rows.findIndex(row => row.classList.contains('is-focus'));
    const next = current < 0 ? (event.key === 'ArrowDown' ? 0 : rows.length - 1) : current + (event.key === 'ArrowDown' ? 1 : -1);
    if (rows[next]) {
      event.preventDefault();
      rows[next].scrollIntoView({ block: 'nearest' });
      rows[next].click();
    }
  });
  Finora.views.accountant = {
    mount,
    progressText,
    classify,
    phase,
    statusText,
    filtered,
    selectCase: (key) => {
      requested = key;
      requestedFilter = null;
      requestedAlerts = false;
    },
    selectFilter: (id) => {
      requested = null;
      requestedFilter = Object.hasOwn(filters, id) ? id : 'all';
      requestedAlerts = false;
    },
    selectAlerts: () => {
      requested = null;
      requestedFilter = 'all';
      requestedAlerts = true;
    },
  };
})(window.Finora);
