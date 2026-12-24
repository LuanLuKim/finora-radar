(function (Finora) {
  'use strict';

  const { esc, money } = Finora.lib.format;
  const { ic } = Finora.components.ui;
  const formatter = new Intl.DateTimeFormat('vi-VN', {
    day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit',
    second: '2-digit', timeZone: 'Asia/Ho_Chi_Minh',
  });
  const states = {
    partial: ['Mới thu một phần', 'Số tiền đã thu chưa đủ giá trị đơn.'],
    matched: ['Đã thu đủ', 'Tổng tiền khách trả đã khớp với giá trị đơn.'],
    excess: ['Phát hiện thu dư', 'Đối chiếu giao dịch gốc với cổng thanh toán trước khi đề nghị hoàn.'],
  };
  const playIcon = '<svg class="i" aria-hidden="true" viewBox="0 0 24 24" fill="currentColor"><path d="M7 4.8a1 1 0 0 1 1.5-.86l11 7.2a1 1 0 0 1 0 1.72l-11 7.2A1 1 0 0 1 7 19.2Z"/></svg>';

  function control(row) {
    const balance = row.refund_balance;
    if (row.primary_code !== 'DUPLICATE_CAPTURE' || !row.merchant_id || !row.case_key || !row.release_id ||
        balance?.status !== 'open' || balance.settled_vnd !== 0 || balance.pending_vnd !== 0 ||
        !(balance.remaining_vnd > 0) || Finora.accountantApi.isMock()) return '';
    return `<finora-capture data-shop="${esc(row.merchant_id)}" data-case="${esc(row.case_key)}"
      data-release="${esc(row.release_id)}" data-excess="${esc(balance.remaining_vnd)}"></finora-capture>`;
  }

  const vnd = value => Number.isSafeInteger(value) && value >= 0;
  function matches(data, scope) {
    return data?.simulated === true && data.merchant_id === scope.shop &&
      data.case_key === scope.case && data.release_id === scope.release && vnd(data.payable_vnd) &&
      Array.isArray(data.frames) && data.frames.length > 1 &&
      data.frames.every(frame => frame && Object.hasOwn(states, frame.status) && Number.isFinite(Date.parse(frame.at)) &&
        typeof frame.payment_id === 'string' && typeof frame.provider_txn_id === 'string' &&
        vnd(frame.amount_vnd) && vnd(frame.captured_vnd) && vnd(frame.excess_vnd)) &&
      data.frames.at(-1).status === 'excess' && String(data.frames.at(-1).excess_vnd) === scope.excess;
  }

  function playback(data) {
    const { frames } = data;
    const dialog = document.createElement('dialog');
    dialog.className = 'cr-player';
    dialog.setAttribute('aria-labelledby', 'cr-title');
    dialog.setAttribute('aria-describedby', 'cr-note');
    dialog.innerHTML = `<header>
        <h2 id="cr-title">Phát lại giao dịch <span><span class="cr-separator">· </span>Dữ liệu mô phỏng</span></h2>
        <button type="button" class="cr-x" aria-label="Đóng" data-exit>${ic('close')}</button>
      </header>
      <div class="cr-context"><span>Đơn <b translate="no">${esc(data.case_key)}</b></span>
        <span>Khách phải trả <b>${money(data.payable_vnd)}</b></span></div>
      <ol aria-label="Lần thu theo giờ Việt Nam">${frames.map((frame,i) => `
        <li class="cr-pending">
          <span class="cr-marker" aria-hidden="true">${i+1}</span>
          <div><time datetime="${esc(frame.at)}">${esc(formatter.format(new Date(frame.at)))}</time>
            <small translate="no">${esc(frame.payment_id)} · ${esc(frame.provider_txn_id)}</small></div>
          <strong>${money(frame.amount_vnd)}</strong>
        </li>`).join('')}</ol>
      <section class="cr-result" role="status" aria-atomic="true"></section>
      <p id="cr-note">Giờ Việt Nam · Phát lại chứng từ đã chốt. Không chuyển tiền hay cập nhật hồ sơ.</p>
      <footer>
        <button type="button" class="cr-play" autofocus>Phát</button>
        <button type="button" class="cr-step">Từng bước</button>
        <button type="button" class="cr-back" data-exit>Về hồ sơ</button>
      </footer>`;
    const rows = dialog.querySelectorAll('li');
    const report = dialog.querySelector('.cr-result');
    const play = dialog.querySelector('.cr-play');
    const step = dialog.querySelector('.cr-step');
    let cursor = -1, timer;
    function pause() {
      clearTimeout(timer);
      timer = null;
      play.textContent = cursor === frames.length - 1 ? 'Phát lại' : cursor < 0 ? 'Phát' : 'Tiếp tục';
    }
    function advance(running) {
      if (cursor === frames.length - 1) cursor = -1;
      const frame = frames[++cursor];
      rows.forEach((row, i) => {
        row.className = i > cursor ? 'cr-pending' : i < cursor ? '' : 'cr-current';
        row.setAttribute('aria-current', i === cursor ? 'step' : 'false');
      });
      const [title, explanation] = states[frame.status];
      report.dataset.state = frame.status;
      report.innerHTML = `<h3>${title}</h3>
        <dl><div><dt>Tổng đã thu</dt><dd>${money(frame.captured_vnd)}</dd></div>
          <div><dt>Thu dư</dt><dd>${money(frame.excess_vnd)}</dd></div></dl>
        <p>${explanation}</p>`;
      const finished = cursor === frames.length - 1;
      if (finished && document.activeElement === step) play.focus();
      step.disabled = finished;
      pause();
      if (running && !step.disabled) {
        play.textContent = 'Tạm dừng';
        timer = setTimeout(() => advance(true), 3000);
      }
    }
    report.innerHTML = '<h3>Sẵn sàng đối chiếu</h3><p>Chọn Phát để xem số tiền thay đổi sau mỗi lần thu.</p>';
    play.onclick = () => timer ? pause() : advance(true);
    step.onclick = () => advance(false);
    dialog.querySelectorAll('[data-exit]').forEach(button => { button.onclick = () => dialog.close(); });
    const hide = () => { if (document.hidden) pause(); };
    document.addEventListener('visibilitychange', hide);
    dialog.onclose = () => {
      pause();
      document.removeEventListener('visibilitychange', hide);
      dialog.remove();
    };
    document.body.append(dialog);
    dialog.showModal();
    return dialog;
  }

  // The endpoint is demo-only. A missing or ambiguous sequence leaves the original dossier unchanged.
  class CaptureControl extends HTMLElement {
    async connectedCallback() {
      const token = this.token = Symbol();
      const account = Finora.identity.id;
      const current = () => this.isConnected && this.token === token && account === Finora.identity.id;
      const { shop, case: key } = this.dataset;
      const read = () => Finora.accountantApi.request(
        `/api/merchants/${encodeURIComponent(shop)}/cases/${encodeURIComponent(key)}/capture-replay`);
      this.innerHTML = `<button type="button" aria-haspopup="dialog" style="visibility:hidden">${playIcon}Phát lại giao dịch</button>
        <span role="status"></span>`;
      const button = this.querySelector('button');
      const note = this.querySelector('span');
      try {
        const data = await read();
        if (!current()) return;
        if (!matches(data, this.dataset)) return this.remove();
      } catch {
        if (current()) this.remove();
        return;
      }
      button.style.visibility = '';
      button.onclick = async () => {
        if (button.getAttribute('aria-busy') === 'true') return;
        button.setAttribute('aria-busy', 'true');
        note.textContent = 'Đang kiểm tra chứng từ…';
        try {
          const data = await read();
          if (!current()) return;
          if (!matches(data, this.dataset)) throw new Error();
          note.textContent = '';
          this.dialog = playback(data);
        } catch {
          if (current()) note.textContent = 'Chưa thể phát lại. Tải lại hồ sơ để kiểm tra chứng từ.';
        } finally {
          button.removeAttribute('aria-busy');
        }
      };
    }
    disconnectedCallback() {
      this.dialog?.close();
    }
  }
  customElements.define('finora-capture', CaptureControl);
  Finora.views.captureReplay = { control };
})(window.Finora);
