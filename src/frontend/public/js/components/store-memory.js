(function (Finora) {
  'use strict';

  const { esc } = Finora.lib.format;
  const request = (...args) => Finora.accountantApi.request(...args);
  const modes = {
    standard: 'Tóm tắt trước',
    guided: 'Hướng dẫn từng bước',
    proof: 'Mở thẳng chứng từ',
  };
  const topics = { goal: 'Mục tiêu', constraint: 'Giới hạn kinh doanh', business_context: 'Bối cảnh', channel_decision: 'Lựa chọn kênh' };
  const date = value => value ? value.slice(0, 10).split('-').reverse().join('/') : 'Chưa đặt ngày';
  const path = mid => '/api/merchants/' + encodeURIComponent(mid);
  const options = (entries, value) => entries.map(([id, label]) =>
    `<option value="${esc(id)}" ${value === id ? 'selected' : ''}>${esc(label)}</option>`).join('');
  const categories = { pending: 'Chờ xác nhận', review: 'Cần xem lại', active: 'Đang dùng', archived: 'Đã ngừng' };
  function category(item) {
    if (item.status === 'pending') return 'pending';
    if (item.status !== 'active') return 'archived';
    return item.usable_as_context ? 'active' : 'review';
  }
  const profilePath = mid => path(mid) + '/work-preferences';
  async function reading(mid) {
    if (Finora.accountantApi.isMock()) return 'standard';
    const prefs = await request(profilePath(mid));
    return prefs.merchant_id === mid && prefs.account_id === Finora.identity.id ? prefs.reading : 'standard';
  }

  function preferenceForm(prefs, owner) {
    const field = owner ?
      `<label>Ngưỡng báo chênh lệch (₫)<input name="alert_vnd" inputmode="numeric" pattern="[1-9][0-9]{0,15}" maxlength="16" placeholder="Chưa đặt" value="${prefs.alert_vnd ?? ''}"></label>`
      : `<label>Khi mở hồ sơ<select name="reading">${options(Object.entries(modes), prefs.reading)}</select></label>`;
    return `<form class="wm-controls" data-form="pref">${field}<button class="btn" type="submit">Lưu tùy chọn</button></form>
      <p class="wm-help">${owner ? 'Báo trên trang Dòng tiền khi một nhóm chênh lệch trong kỳ đạt ngưỡng này. Xóa số tiền để tắt.' :
        'Dùng riêng cho tài khoản này tại cửa hàng. Phím / để tìm hồ sơ, Alt + ↓ hoặc ↑ để chuyển giữa các dòng.'}</p>`;
  }

  function noteForm(profile, owner) {
    const partners = [...new Set(profile.contracts.map(row => row.provider).filter(Boolean))].sort();
    const scope = owner ? Object.entries(topics) :
      [...partners.map(key => ['partner:' + key, 'Đối tác · ' + key]), ...profile.channels.map(key => ['channel:' + key, 'Kênh · ' + key])];
    if (!scope.length) return '';
    return `<details class="wm-create"><summary>Thêm ghi nhớ</summary>
      <form data-form="new"><div class="wm-controls">
        <label>Phạm vi<select name="scope" required><option value="">Chọn phạm vi</option>${options(scope)}</select></label>
        <label>Hiệu lực đến<input name="valid_to" type="date" required></label></div>
        <label>Nội dung<textarea name="statement" required rows="2" maxlength="1000" placeholder="${owner
          ? 'Ví dụ, ưu tiên tiền về nhanh trong tháng cao điểm.'
          : 'Ví dụ, hãng thường gộp tiền của nhiều đơn vào một lô. Không nhập thông tin cá nhân.'}"></textarea></label>
        <button type="submit" class="btn">Lưu chờ xác nhận</button></form></details>`;
  }

  function noteCard(item, owner, mid, index) {
    const subject = item.subject || {};
    const scope = [topics[subject.topic], subject.partner, subject.channel, subject.method, subject.code, subject.case_key].filter(Boolean).join(' · ');
    const key = (item.source_refs || []).find(ref => /^(case|lesson):/.test(ref))?.split(':')[1].split('@')[0];
    const group = category(item);
    const allowed = owner === !!topics[subject.topic || subject.category];
    const buttons = !allowed ? '' : group === 'pending' ?
      '<button class="btn" name="command" value="confirm">Xác nhận dùng lại</button><button class="btn" name="command" value="reject">Bác bỏ</button>' :
      item.status === 'active' && item.tier === 'verified' ? '<button class="btn" name="command" value="withdraw">Ngừng dùng</button>' : '';
    const link = key && !owner ? `<a class="text-btn" href="?shop=${encodeURIComponent(mid)}&amp;case=${encodeURIComponent(key)}#workspace">Mở hồ sơ gốc</a>` : '';
    return `<article class="wm-note">
      <b>${esc(scope || item.about_vi || 'Cửa hàng')}</b>
      <p>${esc(item.statement_vi || item.statement)}</p>
      ${item.review_reason === 'contract_amended' ? '<p class="wm-help">Phụ lục đã thay đổi. Ghi nhớ này tạm ngừng dùng cho đến khi bạn đối chiếu lại điều khoản.</p>' : ''}
      <small>${esc(categories[group])} · Người ghi ${esc(item.created_by)}${item.confirmed_by ? ' · Xác nhận bởi ' + esc(item.confirmed_by) : ''}
        · ${esc(date(item.valid_from))} → ${esc(date(item.valid_to))}</small>
      ${item.confirmed_uses ? `<p class="wm-help">Đã giúp AI đọc đúng ${Number(item.confirmed_uses)} hồ sơ bạn đã duyệt.</p>` : ''}
      ${item.negative_transfer_count ? '<p class="wm-help">AI đã dùng ghi nhớ này và đọc sai một hồ sơ. Đã tạm ngừng, hãy sửa cho rõ rồi xác nhận lại.</p>' : ''}
      <details><summary>Nguồn và phiên bản ${Number(item.version)}</summary><small>${(item.source_refs || []).map(esc).join(' · ')}</small>${link}</details>
      ${buttons ? `<form data-form="review" data-index="${index}" class="wm-controls">${buttons}</form>` : ''}
      ${allowed && item.status === 'active' && item.tier === 'verified' ? `<details><summary>Đính chính ghi nhớ</summary>
        <form data-form="review" data-index="${index}" class="wm-controls">
          <label>Nội dung đã đối chiếu<textarea name="statement" required maxlength="4000" rows="3">${esc(item.statement)}</textarea></label>
          <button class="btn" name="command" value="revise">Xác nhận bản mới</button>
        </form></details>` : ''}
    </article>`;
  }
  async function mount(root, record, owner) {
    const mid = record.merchant_id;
    const actor = Finora.identity.id;
    const live = () => root.isConnected && actor === Finora.identity.id && !root.closest('[aria-busy="true"].profile-layout');
    let filter = '', search = '', open = false, busy = false;
    const requestPath = path(mid) + '/knowledge';
    const retry = () => {
      root.innerHTML = '<p role="alert">Chưa tải được tùy chọn và ghi nhớ của cửa hàng này.</p><button type="button" class="btn">Tải lại</button>';
      root.querySelector('button').onclick = () => load();
    };
    async function load(notice = '') {
      let prefs, notes;
      try {
        [prefs, notes] = await Promise.all([request(profilePath(mid)), request(requestPath)]);
      } catch {
        if (root.isConnected) retry();
        return;
      }
      if (!live()) return;
      if (prefs.merchant_id !== mid || prefs.account_id !== actor || owner !== (prefs.role === 'owner')) return retry();
      const items = notes.items.filter(item => item.merchant_id === mid && ['verified', 'hypothesis'].includes(item.tier));
      const count = name => items.filter(item => category(item) === name).length;
      if (!filter) filter = Object.keys(categories).find(count) || 'pending';
      const waiting = count('pending') + count('review');
      root.innerHTML = `<div class="wm-top"><h2>Tùy chọn của tôi</h2><small>${esc(mid)}</small></div>
        ${preferenceForm(prefs, owner)}
        <p role="status">${esc(notice)}</p>
        <details class="wm-notes" ${open ? 'open' : ''}><summary>Ghi nhớ của cửa hàng · ${waiting ? waiting + ' cần xem' : count('active') + ' đang dùng'}</summary>
          <p class="wm-help">Chỉ dùng làm bối cảnh sau khi đúng người xác nhận. Luôn đối chiếu lại hợp đồng và chứng từ của từng hồ sơ.</p>
          ${notes.ai_record?.reviewed ? `<p class="wm-help">AI điều tra đúng ${Number(notes.ai_record.right)}/${Number(notes.ai_record.reviewed)} hồ sơ kế toán đã đánh giá.</p>` : ''}
          ${notes.degraded?.length ? '<p role="alert">Một số ghi nhớ chưa đọc được. Hãy tải lại trước khi xử lý.</p>' : noteForm(record.profile, owner)}
          <div class="wm-controls">
            <label>Trạng thái<select data-category>${options(Object.entries(categories).map(([id, name]) => [id, name + ' (' + count(id) + ')']), filter)}</select></label>
            <label>Tìm ghi nhớ<input type="search" value="${esc(search)}" placeholder="Đối tác hoặc nội dung"></label>
          </div><div class="wm-list"></div>
        </details>`;
      const list = root.querySelector('.wm-list');
      function render() {
        const needle = search.trim().toLocaleLowerCase('vi');
        list.innerHTML = items.map((item, i) => category(item) === filter &&
          [item.statement, item.statement_vi, item.about_vi, ...Object.values(item.subject)].join(' ').toLocaleLowerCase('vi').includes(needle)
          ? noteCard(item, owner, mid, i) : '').join('') || '<p class="wm-help">Chưa có ghi nhớ phù hợp.</p>';
      }
      render();
      root.querySelector('[data-category]').onchange = event => { filter = event.target.value; render(); };
      root.querySelector('[type="search"]').oninput = event => { search = event.target.value; render(); };
      root.onsubmit = async event => {
        event.preventDefault();
        event.stopPropagation();
        if (busy || !live()) return;
        const form = event.target, type = form.dataset.form;
        const fields = Object.fromEntries(new FormData(form));
        open = root.querySelector('.wm-notes').open;
        const status = root.querySelector('[role="status"]');
        busy = true;
        form.querySelectorAll('button').forEach(button => { button.disabled = true; });
        let message;
        try {
          if (type === 'pref') {
            const changes = owner ? { alert_vnd: fields.alert_vnd ? Number(fields.alert_vnd) : null } : { reading: fields.reading };
            await request(profilePath(mid), { version: prefs.version, ...changes });
            message = owner ? 'Đã lưu. Mở lại Dòng tiền để xem cảnh báo trong kỳ.' : 'Đã lưu cho lần mở hồ sơ tiếp theo.';
            if (owner) window.dispatchEvent(new CustomEvent('finora-preferences', { detail: mid }));
          } else if (type === 'new' && !notes.degraded?.length) {
            const [name, value] = fields.scope.split(':');
            const subject = owner ? { topic: name } : { [name]: value };
            const result = await request(requestPath + '/notes', { subject, statement: fields.statement.trim(), valid_to: fields.valid_to });
            filter = category(result.item);
            search = '';
            message = filter === 'pending' ? 'Đã ghi nhận. Kiểm tra lại nội dung rồi xác nhận để dùng.' : 'Ghi nhớ này đã tồn tại.';
          } else if (type === 'review' && !notes.degraded?.length) {
            const item = items[Number(form.dataset.index)], command = event.submitter.value;
            const body = { version: item.version };
            if (command === 'revise') body.edits = { statement: fields.statement.trim() };
            const result = await request(requestPath + '/' + encodeURIComponent(item.item_id) + '/' + command, body);
            filter = result.item.status === 'active' ? 'active' : 'archived';
            message = filter === 'active' ? 'Đã xác nhận phạm vi sử dụng.' : 'Ghi nhớ sẽ không được dùng lại.';
          }
          if (live()) await load(message);
        } catch (err) {
          if (!live()) return;
          if (err.status === 409) return await load('Dữ liệu vừa thay đổi. Đã tải phiên bản mới để bạn kiểm tra lại.');
          status.textContent = err.status === 400 ? 'Kiểm tra lại nội dung, số tiền hoặc ngày hết hiệu lực trong tương lai.' :
            err.status === 403 ? 'Tài khoản này chưa được quyền xác nhận nội dung đó.' : 'Chưa xác định được kết quả. Tải lại trước khi thử lại.';
          status.scrollIntoView({ block: 'nearest' });
        } finally {
          busy = false;
          form.querySelectorAll('button').forEach(button => { button.disabled = false; });
        }
      };
    }
    await load();
  }
  Finora.components.storeMemory = { reading, mount };
})(window.Finora);
