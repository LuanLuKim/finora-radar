/* Phân công nội bộ tách biệt với ghi nhận thu/hoàn và khóa sổ. */
(function (Finora) {
  'use strict';
  const { esc, money } = Finora.lib.format;
  const { fold } = Finora.lib.stores;
  const { ic, pill, btn } = Finora.components.ui;
  const daily = Finora.config?.extendedTools && Finora.views.dailyWork || undefined;
  let requestedTab;
  const sessions = new Map();
  const tabs = {
    ...(daily ? { work: ['recovery', 'Việc hôm nay'] } : {}),
    calendar: ['calendar', 'Lịch tiền về'], refund: ['refund', 'Hoàn khách'],
    batch: ['bank', 'Đối soát theo lô'], ...(daily ? { shift: ['book', 'Kết ca'] } : {}),
  };
  const states = {
    received: 'Đã nhận', in_transit: 'Trong hạn', short: 'Thiếu tiền', excess: 'Dư tiền khách',
    realized_loss: 'Đã ghi nhận tổn thất', misallocated: 'Phân bổ sai', unapplied: 'Chưa phân bổ',
    no_capture: 'Chưa ghi nhận thu', unknown: 'Chưa xác minh',
  };
  const books = { consistent: 'Sổ khớp', mismatch: 'Lệch sổ', pending_expected: 'Sổ chờ tiền', unknown: 'Chưa rõ sổ' };
  const statuses = {
    open: 'Đang mở', proposed: 'Có bản nháp', awaiting_confirmation: 'Chờ xác nhận nguyên nhân', awaiting_approval: 'Chờ duyệt', approved: 'Đã duyệt phương án',
    rejected: 'Cần sửa', reopened: 'Mở lại', watching: 'Đang theo dõi', handed_off: 'Đã bàn giao',
    sent_simulated: 'Đã gửi mô phỏng', awaiting_response: 'Chờ phản hồi', resolved: 'Đã đóng', no_action: 'Không xử lý',
  };
  const lineLabels = {
    sale: 'Tiền bán', commission: 'Hoa hồng', payment_fee: 'Phí thanh toán', platform_subsidy: 'Trợ giá',
    shipping_fee: 'Phí giao hàng', adjustment: 'Điều chỉnh', refund: 'Hoàn tiền', penalty: 'Phạt', withholding: 'Khấu trừ',
  };
  const number = Number.isSafeInteger;
  const amount = value => number(value) ? money(value) : 'Chưa rõ';
  const day = value => {
    const d = String(value ?? '').slice(0, 10);
    return /^\d{4}-\d\d-\d\d$/.test(d) && Number.isFinite(Date.parse(d)) &&
      new Date(d).toISOString().startsWith(d) ? d : '';
  };
  const date = value => day(value).split('-').reverse().join('/') || 'Chưa rõ';
  const offset = (d, days) => new Date(Date.parse(d) + days * 86400000).toISOString().slice(0, 10);
  const text = value => esc(value || 'Chưa rõ');
  const label = (names, key) => Object.hasOwn(names, key) ? names[key] : 'Chưa rõ';
  const sum = (rows, read) => rows.reduce((n, row) => {
    const value = read(row);
    return number(n) && number(value) && number(n + value) ? n + value : null;
  }, 0);
  const find = (needle, ...values) => !needle || fold(values.join(' ')).includes(fold(needle));
  const small = content => `<small>${content}</small>`;
  const empty = message => `<p class="fu-empty">${message}</p>`;
  const heading = (name, count) => `<h2>${name} <span>${count}</span></h2>`;
  const field = (name, value) => `<div class="fu-field">${small(name)}<strong>${value}</strong></div>`;
  const stats = (...pairs) => `<div class="fu-stats">${pairs.map(([name, value, icon, tone]) =>
    `<div class="fu-stat"><span class="tone-icon ${tone}">${ic(icon)}</span>${field(name, value)}</div>`).join('')}</div>`;
  const note = message => `<p class="fu-note">${ic('info')}<span>${message}</span></p>`;
  const order = row => `<button type="button" class="fu-link" data-action="order-info:${esc(row.id)}">${text(row.id)}${ic('chev')}</button>`;
  const caseLink = item => `<button class="fu-link" type="button" data-action="case:${esc(item.case_key)}" aria-label="Xem hồ sơ ${text(item.title || item.case_key)}">Xem hồ sơ${ic('chev')}</button>`;
  const partner = row => row.carrier || row.partner_name || row.channel || row.method_code;
  const workflow = row => row.refund.pending ? 'Chờ kết quả hoàn' :
    row.cases.map(item => label(statuses, item.status)).join(' · ') || (row.keys.length ? 'Chưa có trạng thái' : '');
  const review = row => !['received', 'no_capture'].includes(row.money_state) ||
    !['consistent', 'pending_expected'].includes(row.books_state) || row.keys.length || row.refund_due_vnd > 0 || row.refund.pending;
  const lateCodes = ['COD_NOT_REMITTED', 'SETTLEMENT_LATE', 'PROVIDER_HOLD'];
  const latePayment = row => row.money_state === 'short' &&
    [row.primary_code, ...row.cases.map(c => c.primary_code)].some(code => lateCodes.includes(code));

  function model(shop, workspace) {
    const byKey = new Map([...workspace.queue, ...(workspace.closed || [])].map(item => [item.case_key, item]));
    const references = new Map();
    const rows = Object.values(shop.orderFacts).map(row => {
      const keys = [...new Set([...(row.case_keys || []), row.case_key].filter(Boolean))];
      const cases = keys.map(key => byKey.get(key)).filter(Boolean);
      for (const key of keys) {
        if (!references.has(key)) references.set(key, []);
        references.get(key).push(row);
      }
      const balance = row.refund_balance || cases.find(item => item.refund_balance)?.refund_balance;
      const entry = { ...row, keys, cases, refund_balance: balance };
      return { ...entry, refund: refundInfo(entry) };
    });
    const open = workspace.queue
      .filter(item => !['resolved', 'no_action'].includes(item.status))
      .map(item => {
        const orders = new Set([...(references.get(item.case_key) || []),
          ...[...(item.order_ids || []), item.case_key].map(id => shop.orderFacts[id]).filter(Boolean)]);
        return { ...item, orders: [...orders] };
      });
    const reminders = open.filter(item => item.money_state !== 'in_transit')
      .sort((a, b) => (day(a.deadline) || '9999').localeCompare(day(b.deadline) || '9999'));
    const data = { today: day(workspace.as_of), rows, reminders, open };
    data.work = daily?.create(workspace, data, { day, date, offset, amount, caseLink, statuses, label, lateCodes });
    return data;
  }

  const fallsOn = (row, includes) => [row.due_date, row.due_with_grace, row.recheck_on].some(d => includes(day(d)));
  function dayPicker({ rows, reminders, today }) {
    const pending = rows.filter(row => latePayment(row) || row.money_state === 'in_transit');
    const labels = ['CN', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7'];
    const days = Array.from({ length: 7 }, (_, i) => {
      const d = offset(today, i + 1);
      const hasWork = pending.some(row => fallsOn(row, when => when === d)) ||
        reminders.some(item => day(item.deadline) === d);
      const label = `${date(d)}${hasWork ? ' · Có lịch theo dõi' : ''}`;
      return `<button type="button" data-fu-period="${d}" aria-pressed="false" aria-label="${label}" title="${label}" class="${hasWork ? 'has-work' : ''}">
        <span>${labels[new Date(d).getUTCDay()]}</span><b>${date(d).slice(0,5)}</b></button>`;
    });
    return `<div class="fu-days" role="group" aria-label="Chọn một ngày trong 7 ngày tới">${days.join('')}</div>`;
  }

  // An overdue payout and an overdue case deadline can refer to the same order.
  // Keep the two counts separate and never add either to the selected window.
  function outsideWindow({ rows, reminders, today }, schedule, tasks) {
    const past = rows.filter(row => latePayment(row) && !schedule.includes(row));
    const expired = reminders.filter(item => day(item.deadline) && day(item.deadline) < today && !tasks.includes(item));
    const alerts = [
      past.length && `${past.length} khoản quá hạn chuyển tiền (${amount(sum(past, row => row.amount_at_stake_vnd))})`,
      expired.length && `${expired.length} hồ sơ quá hạn đối chiếu`,
    ].filter(Boolean);
    return alerts.length ? `<button type="button" class="fu-outside" data-fu-overdue>${ic('warning')}
      <span>Ngoài bộ lọc còn ${alerts.join(' và ')}.</span><b>Xem quá hạn</b>${ic('chev')}</button>` : '';
  }

  function calendar(data, { period }) {
    const { rows, reminders, today } = data;
    const until = offset(today, 7);
    const inPeriod = d => !!d && (period === 'week' ? d > today && d <= until : d === (period === 'today' ? today : period));
    const schedule = rows.filter(row => {
      const late = latePayment(row);
      if (!late && row.money_state !== 'in_transit') return false;
      if (period === 'all') return true;
      if (period === 'late') return late;
      return fallsOn(row, inPeriod);
    }).sort((a, b) => Number(latePayment(b)) - Number(latePayment(a)) ||
      (day(a.due_date) || '9999').localeCompare(day(b.due_date) || '9999'));
    const tasks = reminders.filter(item => {
      const deadline = day(item.deadline);
      return period === 'all' || (period === 'late' ? deadline && deadline < today : inPeriod(deadline));
    });
    const transit = schedule.filter(row => row.money_state === 'in_transit');
    const late = schedule.filter(row => row.money_state === 'short');
    const payments = schedule.map(row => {
      const past = row.money_state === 'short';
      const grace = day(row.due_date) && day(row.due_date) < today && day(row.due_with_grace) >= today;
      const status = past ? pill('Quá hạn', 'danger') : grace ? pill('Trong ân hạn', 'warn') : pill('Trong hạn', 'info');
      const related = row.cases.filter(item => item.case_key === row.id || lateCodes.includes(item.primary_code) || item.money_state === 'in_transit');
      return `<article class="fu-row fu-payment${past ? ' fu-late' : ''}">
        <div>${order(row)}${small(text(partner(row)))}${status}</div>
        <div>${field(past ? 'Còn thiếu' : 'Dự kiến ròng', amount(past ? row.amount_at_stake_vnd : row.transit_vnd))}
          ${small('Dự kiến về ' + date(row.due_date))}</div>
        <div>${field('Hết ân hạn', date(row.due_with_grace))}
          ${small(past ? esc(workflow(row) || 'Kiểm tra hồ sơ') : 'Kiểm tra lại ' + date(row.recheck_on))}
        </div>
        <div>${related.map(caseLink).join('')}</div>
      </article>`;
    }).join('');
    const todo = tasks.map(item => {
      const d = day(item.deadline);
      const badge = !d ? '' : d < today ? pill('Quá hạn đối chiếu', 'danger')
        : d === today ? pill('Đến hạn hôm nay', 'warn') : pill('Hạn ' + date(d), 'info');
      return `<article class="fu-task">${badge}
        <div class="fu-task-title"><h3>${text(item.title)}</h3>${number(item.amount_at_stake_vnd) ? `<strong>${amount(item.amount_at_stake_vnd)}</strong>` : ''}</div>
        ${small(text(item.partner_name || item.partner) + ' · ' + label(statuses, item.status))}
        ${d && d <= today ? small('Hạn đối chiếu ' + date(d)) : ''}
        <div class="fu-links">${item.orders.length > 1 ? `<details><summary>${item.orders.length} đơn liên quan</summary>${item.orders.map(order).join('')}</details>` : item.orders.map(order).join('')}${caseLink(item)}</div></article>`;
    }).join('');
    return `${stats(['Đang về · ' + transit.length + ' đơn', amount(sum(transit, row => row.transit_vnd)), 'clock', 'good'],
      ['Quá hạn chuyển tiền · ' + late.length + ' đơn', amount(sum(late, row => row.amount_at_stake_vnd)), 'warning', 'warn'],
      ['Hồ sơ nhắc việc', tasks.length, 'calendar', 'info'])}
      ${outsideWindow(data, schedule, tasks)}
      <div class="fu-split">
        <section class="card">${heading('Tiền đối tác chuyển', schedule.length)}
          ${note('Lọc theo ngày dự kiến về, hết ân hạn hoặc kiểm tra lại.')}
          ${payments || empty('Không có khoản chờ chuyển trong bộ lọc này.')}</section>
        <section class="card">${heading('Nhắc việc', tasks.length)}
          ${note('Theo hạn đối chiếu. Hồ sơ chưa có hạn chỉ hiện ở mục Tất cả.')}
          ${todo || empty('Không có hồ sơ trong bộ lọc này.')}</section>
      </div>`;
  }

  // Nghĩa vụ còn lại do máy đối soát cung cấp. Không trừ lại chứng từ đã hoàn.
  function refundInfo(row) {
    const history = row.refunds || [];
    const balance = row.refund_balance;
    const ids = history.map(r => r.id);
    const refs = history.map(r => r.provider_refund_id).filter(Boolean);
    const repeated = ids.some(id => !id) || new Set(ids).size !== ids.length || new Set(refs).size !== refs.length;
    const done = history.filter(r => r.status === 'completed');
    const waiting = history.filter(r => ['pending', 'processing'].includes(r.status));
    const pending = balance?.pending_vnd > 0 || balance?.status === 'pending' || waiting.length > 0;
    const held = balance?.pending_vnd > 0 ? balance.pending_vnd
      : waiting.length && !repeated ? sum(waiting, r => r.amount_vnd) : null;
    const uncertain = history.some(r => !['pending', 'processing', 'completed', 'cancelled', 'canceled', 'failed', 'rejected'].includes(r.status));
    const due = row.refund_due_vnd;
    const completed = repeated ? null : balance?.settled_vnd ?? (Array.isArray(row.refunds) ? sum(done, r => r.amount_vnd) : null);
    const closed = row.cases.some(item => item.customer_money && ['resolved', 'no_action'].includes(item.status));
    const check = repeated || uncertain || !number(due) || !number(completed) || ((closed || completed > 0) && due > 0) ||
      (row.money_state === 'excess' && due === 0) || (!completed && due === 0) || (balance?.max_new_request_vnd === 0 && due > 0);
    const message = repeated ? 'Thiếu hoặc trùng mã hoàn. Kiểm tra chứng từ trước khi xử lý.'
      : pending ? 'Chờ kết quả từ kênh gốc. Không tạo thêm lệnh hoàn.'
      : uncertain ? 'Chưa rõ kết quả. Không tạo thêm lệnh hoàn.'
      : completed > 0 && due > 0 ? 'Đã có giao dịch hoàn. Kiểm tra phần còn lại để tránh hoàn trùng.'
      : closed && due > 0 ? 'Hồ sơ đã kết thúc. Xác minh chứng từ mới trước khi xử lý tiếp.'
      : check ? 'Kiểm tra lại nghĩa vụ và chứng từ hoàn.'
      : due > 0 ? 'Kiểm tra người nhận và lệnh cũ trước khi hoàn.'
      : 'Đã có chứng từ hoàn. Không hoàn lại.';
    return { history, completed, held, pending, message, group: repeated ? 'check' : pending ? 'pending' : check ? 'check' : due > 0 ? 'due' : 'done' };
  }

  function refunds({ rows }, { group, query }) {
    const entries = rows.filter(row => row.refund_due_vnd > 0 || row.money_state === 'excess' || row.refunds?.length ||
      row.refund.pending || row.refund.completed > 0)
      .map(row => ({ row, ...row.refund }))
      .filter(entry => (group === 'all' || group === entry.group) &&
        find(query, entry.row.id, partner(entry.row), ...(entry.row.payments || []).flatMap(p => [p.id,p.txn_ref]),
          ...entry.history.flatMap(r => [r.id, r.provider_refund_id])))
      .sort((a, b) => Number(b.pending) - Number(a.pending) || Number(a.group === 'done') - Number(b.group === 'done'));
    const refundStates = { completed: 'Đã hoàn', pending: 'Đang chờ', processing: 'Đang xử lý',
      failed: 'Không thành công', cancelled: 'Đã hủy', canceled: 'Đã hủy', rejected: 'Bị từ chối' };
    const waiting = entries.filter(entry => entry.pending);
    const list = entries.map(({ row, history, completed, held, pending, group, message }) => `<article class="fu-row fu-refund">
      <div>${order(row)}${small(text(row.method || partner(row)))}${row.case_title ? small(esc(row.case_title)) : ''}</div>
      <div>${field('Còn phải hoàn', amount(row.refund_due_vnd))}${pending ? small('Trong đó đang chờ ' + amount(held)) : ''}${small('Giá trị đơn ' + amount(row.payable))}</div>
      <div>${field('Đã hoàn', amount(completed))}${small('Đã thu ' + amount(row.collected_vnd))}</div>
      <div>${group === 'pending' ? pill('Chờ kết quả', 'info') : group === 'check' ? pill('Cần kiểm tra', 'warn') : group === 'done' ? pill('Đã hoàn', 'good') : pill('Cần hoàn', 'danger')}
        ${small(message)}${!pending && workflow(row) ? small(esc(workflow(row))) : ''}
        ${row.cases.map(caseLink).join('')}</div>
      <details class="fu-history"${pending || group === 'check' ? ' open' : ''}><summary>${ic('down')}${row.payments?.length || 0} giao dịch gốc · ${history.length} chứng từ hoàn</summary>
        ${(row.payments || []).map(item => `<span>Gốc · ${text(item.txn_ref || item.id)}</span>`).join('')}
        ${history.length ? history.map(r =>
        `<span>${text(r.id)}${r.provider_refund_id ? ' · ' + esc(r.provider_refund_id) : ''} · ${date(r.at)} · ${label(refundStates, r.status)} · ${amount(r.amount_vnd)}</span>`).join('') :
        'Chưa thấy dòng chứng từ hoàn chi tiết.'}</details>
    </article>`).join('');
    return `${stats(['Còn phải hoàn khách', amount(sum(entries, e => e.row.refund_due_vnd)), 'refund', 'danger'],
      ['Đang chờ · ' + waiting.length + ' đơn', amount(sum(waiting, e => e.held)), 'clock', 'info'],
      ['Đã hoàn theo chứng từ', amount(sum(entries, e => e.completed)), 'check', 'good'],
      ['Cần kiểm tra', entries.filter(e => e.group === 'check').length + ' đơn', 'search', 'warn'])}
      <section class="card">${heading('Theo dõi hoàn khách', entries.length)}
        ${note('Khoản đang chờ vẫn nằm trong số còn phải hoàn. Chỉ xác nhận đã hoàn khi có chứng từ thành công.')}
        ${list || empty('Không có đơn hoàn khách phù hợp.')}</section>`;
  }

  // Mỗi đơn chứa một phần các dòng bảng kê. Số quyết toán và ghi có thuộc cả lô.
  function groupBatches(rows) {
    const groups = new Map();
    for (const row of rows) {
      for (const part of row.settlements || []) {
        const key = part.id || Symbol();
        if (!groups.has(key)) groups.set(key, { ...part, orders: new Map(), lines: new Map(), conflict: !part.id });
        const batch = groups.get(key);
        batch.orders.set(row.id, row);
        for (const field of ['net_vnd', 'bank_amount_vnd', 'bank_ref', 'bank_id', 'bank_date', 'date', 'provider']) {
          if (part[field] !== batch[field]) {
            batch.conflict = true;
            batch[field] = null;
          }
        }
        for (const line of part.lines || []) {
          if (!line.id || batch.lines.has(line.id)) batch.conflict = true;
          else batch.lines.set(line.id, { ...line, order: row.id });
        }
      }
    }
    return Array.from(groups.values(), b => {
      const lines = [...b.lines.values()], orders = [...b.orders.values()];
      const lineNet = lines.length ? sum(lines, line => line.amount_vnd) : null;
      const diff = !b.conflict && number(b.net_vnd) && number(b.bank_amount_vnd) ? b.bank_amount_vnd - b.net_vnd : null;
      const mismatch = b.conflict || diff !== 0 || lineNet !== b.net_vnd || !day(b.bank_date);
      return { ...b, lines, orders, lineNet, diff, mismatch, attention: mismatch || orders.some(review) };
    }).sort((a, b) => Number(b.attention) - Number(a.attention) || day(b.bank_date).localeCompare(day(a.bank_date)));
  }

  function batches({ rows }, { group, query }) {
    const groups = groupBatches(rows).filter(b =>
      (group === 'all' || (group === 'review' ? b.attention : !b.mismatch)) &&
      find(query, b.provider, b.id, b.bank_ref, b.bank_id, ...b.orders.map(r => r.id), ...b.lines.map(l => l.id),
        ...(b.bank || []).flatMap(item => [item.id, item.ref])));
    const list = groups.map((batch, index) => {
      const issues = batch.orders.filter(review).length;
      const badge = batch.conflict ? pill('Trùng hoặc sai dữ liệu', 'warn') : batch.diff === null ? pill('Chưa đủ số liệu', 'warn')
        : batch.diff !== 0 ? pill('Lệch ghi có', 'danger') : batch.mismatch ? pill('Kiểm tra bảng kê', 'warn') : pill('Khớp lô', 'good');
      return `<details class="fu-batch"${index === 0 ? ' open' : ''}>
        <summary>
          <div><strong>${text(batch.id)}</strong>${small(text(batch.provider) + ' · ' + batch.orders.length + ' đơn')}</div>
          ${field('Ròng theo lô', amount(batch.net_vnd))}
          ${field('Ghi có cho lô', amount(batch.bank_amount_vnd))}
          ${field('Chênh lệch', amount(batch.diff))}
          <div>${badge}${issues ? small(issues + ' đơn cần xem') : ''}</div>${ic('down')}
        </summary>
        <div class="fu-batch-body">
          <p>Quyết toán ${date(batch.date)} · Tham chiếu ${text(batch.bank_ref)}</p>
          ${!batch.conflict && batch.bank?.length ? batch.bank.map(item =>
            `<p>Ghi có ${date(item.date)} · Mã sao kê ${text(item.id)} · Phân bổ ${amount(item.amount_vnd)}</p>`).join('') :
            `<p>Ghi có ${date(batch.bank_date)} · Mã sao kê ${text(batch.bank_id)}</p>`}
          ${batch.conflict ? note('Thiếu mã, trùng dòng hoặc thông tin lô không nhất quán. Đối chiếu lại bảng kê gốc.') : ''}
          ${batch.orders.map(row => `<div class="fu-lines">
            <div>${order(row)}${small(label(states, row.money_state) + ' · ' + label(books, row.books_state))}</div>
            <div>${batch.lines.filter(l => l.order === row.id).map(l =>
              `<div class="fu-line"><span>${text(l.id)} · ${label(lineLabels, l.type)}</span><strong>${amount(l.amount_vnd)}</strong></div>`
            ).join('') || small('Thiếu dòng bảng kê')}</div></div>`).join('')}
          <div class="fu-line"><strong>Tổng ${batch.lines.length} dòng bảng kê</strong><strong>${amount(batch.lineNet)}</strong></div>
        </div>
      </details>`;
    }).join('');
    return `<section class="card">${heading('Lô quyết toán', groups.length)}
      ${note('Chênh lệch bằng ghi có cho lô trừ số ròng trên bảng kê. Lô khớp vẫn có thể chứa đơn thu trùng hoặc bị trừ sai phí.')}
      ${list || empty('Không tìm thấy lô quyết toán phù hợp.')}</section>`;
  }

  const basisLabels = { ordered_at: 'Ngày bán', bank_date: 'Ngày ghi có' };
  function handoff(data, { start, end, basis, group }) {
    const { rows, today, reminders } = data;
    if (!day(start) || !day(end) || start > end || end > today)
      return { html: empty('Chọn khoảng ngày hợp lệ, kết thúc chậm nhất vào ' + date(today) + '.'), rows: [] };
    const dated = rows.filter(row => day(row[basis]) && !(basis === 'bank_date' && row.method_code === 'CASH'));
    const selected = dated.filter(row => day(row[basis]) >= start && day(row[basis]) <= end &&
      (group === 'all' || review(row))).sort((a, b) => day(b[basis]).localeCompare(day(a[basis])));
    const cash = selected.filter(r => r.method_code === 'CASH' && (r.money_state === 'received' || number(r.received_vnd)));
    const bank = selected.filter(r => r.method_code !== 'CASH' && day(r.bank_date));
    const unknown = selected.filter(r => r.method_code !== 'CASH' && !day(r.bank_date) && number(r.received_vnd) && r.received_vnd !== 0);
    const waiting = selected.filter(row => row.refund.pending);
    const ids = new Set(selected.map(row => row.id));
    const excludedCases = data.open.filter(item => !item.orders.length || item.orders.some(row => !ids.has(row.id)));
    const omitted = rows.filter(row => (row.refund_due_vnd > 0 || row.refund.pending) && !ids.has(row.id));
    const outside = excludedCases.length ? `<details class="card fu-carry">
      <summary>${ic('warning')}<span>${excludedCases.length} hồ sơ còn mở ngoài bộ lọc
      ${small('Gồm cả lô có đơn ngoài kỳ hoặc hồ sơ thiếu ngày. Các đơn ngoài bộ lọc không vào tổng hay CSV.')}</span>${ic('down')}</summary>
      ${excludedCases.map(item => `<article><div><b>${text(item.case_key)} · ${text(item.title)}</b>
        ${small(label(statuses, item.status) + (day(item.deadline) ? ' · Hạn đối chiếu ' + date(item.deadline) : ' · Chưa có hạn đối chiếu'))}
        ${data.work?.assigned(item.case_key) || ''}</div>
        ${field(item.money_state === 'books_only' ? 'Sổ sách' : 'Giá trị hồ sơ', item.money_state === 'books_only' ? 'Cần rà soát' : amount(item.amount_at_stake_vnd))}
        ${caseLink(item)}</article>`).join('')}</details>` : '';
    const totals = [
      ['Đang về', sum(selected.filter(r => r.money_state === 'in_transit'), r => r.transit_vnd)],
      ['Thiếu theo hồ sơ', sum(selected.filter(r => r.money_state === 'short'), r => r.amount_at_stake_vnd)],
      ['Cần hoàn khách', sum(selected, r => r.refund_due_vnd)],
      ['Trong đó đang chờ', sum(waiting, row => row.refund.held)],
    ].filter(([, value]) => value !== 0);
    const lines = selected.map(row => `<article class="fu-row fu-order">
        <div>${order(row)}${small(date(row[basis]) + ' · ' + text(partner(row)))}</div>
        ${field('Ròng dự kiến', amount(row.expected_net_vnd))}
        ${field(row.method_code === 'CASH' ? 'Thu tiền mặt' : 'Thực nhận', amount(row.received_vnd))}
        <div>${pill(label(states, row.money_state), review(row) ? 'warn' : 'neutral')}
          ${small(label(books, row.books_state) + (number(row.books_gap_vnd) ? ' · ' + amount(row.books_gap_vnd) : ''))}</div>
        <div>${esc(workflow(row) || (review(row) ? 'Kiểm tra chứng từ' : '—'))}
          ${row.money_state === 'short' ? small('Thiếu ' + amount(row.amount_at_stake_vnd)) : ''}
          ${row.money_state === 'in_transit' ? small('Kiểm tra lại ' + date(row.recheck_on)) : ''}
          ${row.refund_due_vnd > 0 ? small('Còn phải hoàn ' + amount(row.refund_due_vnd)) : ''}
          ${row.refund.pending ? small('Đang chờ kết quả, không lập lệnh mới.') : ''}</div>
      </article>`).join('');
    const excluded = basis === 'bank_date' ? 'đơn tiền mặt hoặc thiếu ngày ghi có' : 'đơn thiếu ngày bán';
    const html = `${stats(
      ['Đơn trong bộ lọc', selected.length, 'orders', 'info'],
      ['Ghi có phân bổ cho đơn', amount(sum(bank, r => r.received_vnd)), 'bank', 'good'],
      ...(basis === 'ordered_at' ? [['Đã thu tiền mặt', amount(sum(cash, r => r.received_vnd)), 'wallet', 'good']] : []),
      ['Cần theo dõi', selected.filter(review).length + ' đơn', 'calendar', 'warn']
    )}
      ${outside}
      ${outsideWindow(data, selected, reminders.filter(item => !excludedCases.includes(item)))}
      ${omitted.length ? `<button type="button" class="fu-outside" data-fu-refunds>${ic('refund')}
        <span>Ngoài bộ lọc còn ${omitted.length} đơn cần theo dõi hoàn khách (${amount(sum(omitted, row => row.refund_due_vnd))}).</span>
        <b>Xem hoàn khách</b>${ic('chev')}</button>` : ''}
      ${data.work?.handover() || ''}
      <section class="card">${heading('Bàn giao theo ' + basisLabels[basis].toLowerCase(), selected.length)}
        ${note('Trạng thái tại ' + date(today) + '. ' + (basis === 'ordered_at' ? 'Tiền của đơn bán trong kỳ có thể về sau kỳ. ' :
          'Mỗi đơn tính theo ngày ghi có cuối cùng. ') +
          (rows.length - dated.length) + ' ' + excluded + ' không thể lọc theo kỳ.' +
          (unknown.length ? ' Có ' + unknown.length + ' đơn có số thực nhận nhưng thiếu ngày ghi có, đã loại khỏi tổng ghi có.' : ''))}
        ${totals.length ? `<div class="fu-totals">${totals.map(([name, value]) => field(name, amount(value))).join('')}</div>` : ''}
        ${lines || empty('Không có đơn trong kỳ và bộ lọc đã chọn.')}</section>`;
    return { html, rows: selected };
  }

  function cell(value) {
    // Chỉ số tiền kiểu số mới được xuất âm trực tiếp. Mã, tên và ghi chú là văn bản.
    if (number(value)) return String(value);
    let str = String(value ?? '').replace(/[\u0000-\u001f\u007f]/g, ' ');
    if (/^\s*[=+\-@＝＋－＠]/u.test(str)) str = "'" + str;
    return '"' + str.replaceAll('"', '""') + '"';
  }

  function download(rows, filter, mid, today) {
    const csv = [['Cửa hàng', 'Dữ liệu đến', 'Theo', 'Từ ngày', 'Đến ngày', 'Lọc', 'Đơn', 'Ngày bán', 'Ngày ghi có',
      'Kênh', 'Đối tác', 'Phương thức', 'Ròng dự kiến (đ)', 'Thực nhận (đ)', 'Trạng thái tiền', 'Trạng thái sổ',
      'Lệch sổ (đ)', 'Đang về (đ)', 'Thiếu theo hồ sơ (đ)', 'Còn phải hoàn (đ)', 'Trong đó đang chờ hoàn (đ)', 'Hết ân hạn', 'Kiểm lại', 'Hồ sơ', 'Xử lý'],
      ...rows.map(row => [mid, today, basisLabels[filter.basis], filter.start, filter.end, filter.group === 'all' ? 'Tất cả' : 'Cần theo dõi',
        row.id, day(row.ordered_at), day(row.bank_date), row.channel, partner(row), row.method_code,
        row.expected_net_vnd, row.received_vnd, label(states, row.money_state), label(books, row.books_state),
        row.books_gap_vnd, row.transit_vnd, row.money_state === 'short' ? row.amount_at_stake_vnd : null,
        row.refund_due_vnd, row.refund.held, day(row.due_with_grace), day(row.recheck_on), row.keys.join(' · '), workflow(row)])];
    const data = csv.map(row => row.map(cell).join(',')).join('\r\n');
    const url = URL.createObjectURL(new Blob(['\uFEFF', data], { type: 'text/csv;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `ban-giao-${mid.replace(/[^\w-]/g, '')}-${filter.start}-${filter.end}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function controls(tab, filter, data) {
    const { today } = data;
    const select = (name, title, options) => `<label>${title}<select data-fu-field="${name}">${Object.entries(options).map(([key, nameText]) =>
      `<option value="${key}"${key === filter[name] ? ' selected' : ''}>${nameText}</option>`).join('')}</select></label>`;
    if (tab === 'work') return data.work.controls(filter, select);
    if (tab === 'calendar') return `<div class="fu-window"><div class="fu-period" role="group" aria-label="Khoảng thời gian">
      ${Object.entries({ all: 'Tất cả', today: 'Hôm nay', week: '7 ngày tới', late: 'Quá hạn' }).map(([key, value]) =>
        `<button type="button" data-fu-period="${key}" aria-pressed="${key === filter.period}">${value}</button>`).join('')}</div>
      <span class="fu-hint" role="status"></span></div>${dayPicker(data)}`;
    if (tab === 'shift') {
      const input = (name, title) => `<label>${title}<input type="date" required data-fu-field="${name}" value="${esc(filter[name])}" max="${today}"></label>`;
      return `${select('basis', 'Theo', basisLabels)}${input('start', 'Từ ngày')}${input('end', 'Đến ngày')}
        ${select('group', 'Phạm vi', { all: 'Tất cả đơn', review: 'Cần theo dõi' })}
        <button class="btn primary" type="button" data-fu-export disabled>${ic('book')}Xuất CSV</button>
        <label class="fu-memo">Ghi chú cho ca sau
          <input type="text" data-fu-field="memo" value="${esc(filter.memo)}" maxlength="350"
            placeholder="${data.work?.canSave ? 'Kèm CSV · Tránh thông tin khách hàng' : 'Chỉ kèm trong CSV, không lưu trên hệ thống'}">
        </label>`;
    }
    const options = tab === 'refund' ? { all: 'Tất cả đơn', due: 'Cần hoàn', pending: 'Chờ kết quả', check: 'Cần kiểm tra', done: 'Đã hoàn' }
      : { all: 'Tất cả lô', review: 'Lô hoặc đơn cần xem', matched: 'Khớp lô' };
    return `<label class="fu-search">Tìm kiếm<input type="search" data-fu-field="query" value="${esc(filter.query)}"
      placeholder="${tab === 'refund' ? 'Mã đơn, giao dịch, mã hoàn, đối tác' : 'Mã lô, đơn, sao kê, đối tác'}"></label>
      ${select('group', 'Trạng thái', options)}`;
  }

  function render() {
    return '<div class="fu"><h1>Theo dõi</h1><p role="status">Đang tải dữ liệu đối soát…</p></div>';
  }

  async function mount(root) {
    const page = root.querySelector('.fu');
    const { state, shop } = Finora.state.store;
    const mid = state.store, store = shop(), user = Finora.identity?.id;
    const requested = requestedTab;
    requestedTab = null;
    const active = () => page.isConnected && state.store === mid && user === Finora.identity?.id && shop()?.releaseId === store.releaseId;
    const error = message => {
      page.innerHTML = `<p role="alert">${message}</p>${btn('Tải lại', 'reload-overview', 'reset')}`;
    };
    let workspace;
    try {
      const query = !Finora.accountantApi.explicit ? '?work=1' : '';
      workspace = await Finora.accountantApi.request(`/api/merchants/${encodeURIComponent(mid)}/workspace` + query);
    } catch {
      if (active()) error('Chưa tải được hồ sơ. Kiểm tra kết nối và thử lại.');
      return;
    }
    if (!active()) return;
    const release = Finora.data?.fixtures?.release;
    if (!store.releaseId || workspace?.merchant_id !== mid || workspace.release_id !== store.releaseId ||
        (release?.releases?.[mid] && release.releases[mid] !== store.releaseId) ||
        !day(workspace.as_of) || (release?.asOf && day(workspace.as_of) !== day(release.asOf)) ||
        !Array.isArray(workspace.queue) || !Array.isArray(workspace.closed ?? []) ||
        [...workspace.queue, ...(workspace.closed || [])].some(item => !item?.case_key ||
          (item.merchant_id && item.merchant_id !== mid) || (item.release_id && item.release_id !== store.releaseId))) {
      error('Hồ sơ và đơn hàng chưa cùng kỳ chốt. Tải lại để đồng bộ.');
      return;
    }
    if (!store.orderFacts || (number(store.orderCount) && Object.keys(store.orderFacts).length !== store.orderCount) ||
        Object.entries(store.orderFacts).some(([id, row]) => row?.id !== id)) {
      error('Thiếu dữ liệu chi tiết đơn hàng. Tải lại để tiếp tục.');
      return;
    }
    const data = model(store, workspace), { today } = data;
    const improvements = workspace.work?.improvements || [];
    const filters = {
      work: { group: 'all', assignee: 'all', query: '' },
      calendar: { period: 'all' }, refund: { group: 'all', query: '' }, batch: { group: 'all', query: '' },
      shift: { basis: 'ordered_at', group: 'all', start: offset(today, -6), end: today, memo: '' },
    };
    // Store only a numeric pointer in history. Draft text stays in this document.
    const scope = JSON.stringify([user, mid, store.releaseId]);
    const saved = sessions.get(window.history?.state?.followup);
    const restore = !requested && saved?.scope === scope;
    if (restore) Object.assign(filters, saved.filters);
    const session = restore ? saved : { scope, filters, id: sessions.size + 1 };
    sessions.set(session.id, session);
    if (window.history && location.hash === '#followup')
      history.replaceState({ ...history.state, followup: session.id }, '');
    page.innerHTML = `<div class="fu-top">
      <div class="fu-title"><h1>Theo dõi</h1><span>${ic('calendar')}Chốt ${date(today)}</span></div>
      <div class="fu-tabs" role="group" aria-label="Nghiệp vụ theo dõi">
        ${Object.entries(tabs).map(([key, [icon, name]]) =>
          `<button type="button" data-fu-tab="${key}" aria-pressed="${key === 'calendar'}">${ic(icon)}${name}</button>`).join('')}</div>
      </div>
        ${improvements.length ? `<section class="card dw-shift" data-dw-improvements>
          <strong>Việc cải tiến chủ cửa hàng giao cho tôi · ${improvements.length}</strong>
          ${improvements.map(({task,author_name,due,stale}) => `<div class="dw-record">
            <small>${esc([author_name,task.channel,task.method,task.partner,...(task.batch_ids || [])].filter(Boolean).join(' · '))}
              · ${due < today ? 'Quá hạn' : 'Hạn nội bộ'} ${date(due)}</small>
            <p>${esc(task.action)} ${Number.isFinite(task.amount_vnd) ? amount(task.amount_vnd) : ''}</p>
            ${stale ? '<small>Đã đổi dữ liệu hoặc khuyến nghị. Xác nhận lại với chủ trước khi làm.</small>' : ''}
          </div>`).join('')}
        </section>` : ''}
      <div class="fu-controls"></div><div class="fu-results"></div>`;
    const bar = page.querySelector('.fu-controls'), results = page.querySelector('.fu-results');
    let current = 'calendar', exported = [];
    function refresh() {
      if (current === 'calendar') {
        bar.querySelector('.fu-hint').textContent = filters.calendar.period === 'week'
          ? `Từ ${date(offset(today, 1))} đến ${date(offset(today, 7))}`
          : day(filters.calendar.period) ? `Lịch ngày ${date(filters.calendar.period)}`
          : filters.calendar.period === 'late' ? 'Hết hạn trước ' + date(today)
          : filters.calendar.period === 'today' ? 'Ngày chốt ' + date(today) : 'Bao gồm các khoản quá hạn từ trước';
      }
      if (current === 'work') {
        results.innerHTML = data.work.render(filters.work);
      } else if (current === 'shift') {
        const report = handoff(data, filters.shift);
        exported = report.rows;
        bar.querySelector('[data-fu-export]').disabled = !exported.length;
        results.innerHTML = report.html;
      } else {
        results.innerHTML = { calendar, refund: refunds, batch: batches }[current](data, filters[current]);
      }
    }
    function show(tab) {
      current = tab;
      session.tab = tab;
      session.filters = filters;
      page.querySelectorAll('[data-fu-tab]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.fuTab === tab)));
      bar.innerHTML = controls(tab, filters[tab], data);
      bar.querySelectorAll('[data-fu-period]').forEach(b =>
        b.setAttribute('aria-pressed', String(b.dataset.fuPeriod === filters.calendar.period)));
      refresh();
    }
    page.addEventListener('click', event => {
      const button = event.target.closest('button');
      if (!button || !active()) return;
      if (button.dataset.action?.startsWith('case:')) {
        session.anchor = button.dataset.action;
        session.carry = !!button.closest('.fu-carry');
      }
      const { fuTab, fuPeriod, fuExport } = button.dataset;
      if (button.dataset.fuOverdue !== undefined) {
        filters.calendar.period = 'late';
        show('calendar');
        bar.querySelector('[data-fu-period="late"]')?.focus?.();
      }
      if (button.dataset.fuRefunds !== undefined) {
        filters.refund = { group: 'all', query: '' };
        show('refund');
        bar.querySelector('[data-fu-field="query"]')?.focus?.();
      }
      if (fuTab) show(fuTab);
      if (fuPeriod) {
        filters.calendar.period = fuPeriod;
        bar.querySelectorAll('[data-fu-period]').forEach(b => b.setAttribute('aria-pressed', String(b === button)));
        refresh();
      }
      if (fuExport !== undefined && current === 'shift' && exported.length)
        download(exported, filters.shift, mid, today);
    });
    bar.addEventListener('input', event => {
      const field = event.target.dataset.fuField;
      if (!field || !active()) return;
      filters[current][field] = event.target.value;
      if (field !== 'memo') refresh();
    });
    data.work?.bind(page, filters, active, refresh);
    show(requested || session.tab || 'calendar');
    if (restore && session.anchor) {
      if (session.carry) page.querySelector('.fu-carry')?.setAttribute('open', '');
      const origin = [...page.querySelectorAll('[data-action]')].find(b => b.dataset.action === session.anchor);
      origin?.focus({ preventScroll: true });
      origin?.scrollIntoView({ block: 'center', behavior: 'instant' });
      delete session.anchor;
    }
  }

  Finora.views.followup = { render, mount, openToday() {
    requestedTab = daily ? 'work' : 'calendar';
    Finora.state.router.setView('followup');
  } };
})(window.Finora);
