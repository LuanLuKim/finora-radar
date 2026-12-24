(function (Finora) {
'use strict';

const { paintCharts } = Finora.components.scenarioCharts;
const { $, ic } = Finora.components.ui;
const { SHARE_CAP, channelAliases, goalNames, qrRow, scenarioModel, scenarioResult, sourceIndexes } = Finora.state.scenario;
const { log, reportState, shop, state } = Finora.state.store;
const { esc, fraction, money, shortMoney } = Finora.lib.format;

function paintSim() { if (paintCharts() !== false) paintSuggestions(); }

/* ---- Khung chat chỉnh kịch bản ---- */
const chat = { log: [], busy: false, sugg: [] };
function chatPanel() {
  return `<aside class="card rv-card chat" aria-label="Chỉnh kịch bản cùng trợ lý"><header class="chat-head"><span class="chat-ava">${ic('spark')}</span><div><h2>Trợ lý kịch bản</h2><small>Bạn nói giả định, Finora tính lại số</small></div></header>
    <div class="chat-log" id="chat-log" role="log" aria-live="polite" aria-label="Cuộc trò chuyện"></div>
    <div class="chat-foot"><div class="chat-sugg" id="chat-sugg"></div><form class="chat-form" id="chat-form" autocomplete="off"><input id="chat-input" type="text" maxlength="200" placeholder="Thử chuyển 30%…" aria-label="Nhập yêu cầu chỉnh kịch bản"><button type="submit" class="chat-send" aria-label="Gửi">${ic('arrow')}</button></form>
      <p class="chat-note">AI chỉ đổi giả định. Số do Finora tính. Không tự lưu hay gửi gì.</p></div></aside>`;
}
function chatIntro() {
  const r = scenarioResult();
  return { role: 'ai', html: `Mình đang mô phỏng chuyển <b>${state.scenario.share}%</b> giao dịch ${esc(r.srcName)} sang QR cổng. Nếu tránh được toàn bộ phí tương ứng, mức giảm ước tính là <b class="num">${money(r.saving)}</b>. Bạn muốn chỉnh gì?` };
}
function msgHtml(m, index, lastUndo) {
  if (m.role === 'user') return `<div class="msg user"><p>${esc(m.text)}</p></div>`;
  const rows = (m.rows || []).map(([label, from, to, result]) => `<div class="${result ? 'res' : ''}"><dt>${label}</dt><dd>${from === null ? '' : `<s>${from}</s> `}<b>${to}</b></dd></div>`).join('');
  const undo = m.undo && !m.undone && index === lastUndo ? `<button type="button" class="text-btn" data-action="chat-undo:${index}">${ic('reset')}Hoàn tác</button>` : m.undone ? '<small class="msg-undone">Đã hoàn tác</small>' : '';
  return `<div class="msg ai"><span class="msg-ava" aria-hidden="true">${ic('spark')}</span><div class="msg-body"><p>${m.html}</p>${rows ? `<dl class="chg">${rows}</dl>` : ''}${undo}</div></div>`;
}
function renderLog() {
  const log = $('#chat-log');
  if (!log) return;
  if (!chat.log.length) chat.log.push(chatIntro());
  const lastUndo = chat.log.map((m, i) => m.undo && !m.undone ? i : -1).filter(i => i >= 0).pop();
  log.innerHTML = chat.log.map((m, i) => msgHtml(m, i, lastUndo)).join('') + (chat.busy ? '<div class="msg ai typing" aria-label="Trợ lý đang trả lời"><span class="msg-ava" aria-hidden="true">' + ic('spark') + '</span><div class="msg-body"><span class="dots"><i></i><i></i><i></i></span></div></div>' : '');
  log.scrollTop = log.scrollHeight;
}
function paintSuggestions() {
  const box = $('#chat-sugg');
  if (!box) return;
  const sc = state.scenario, s = shop();
  const other = sourceIndexes().find(i => i !== sc.from);
  const maxSaving = scenarioModel({ ...sc, share: SHARE_CAP }).saving;
  const list = [];
  if (sc.share < SHARE_CAP) list.push(`Chuyển ${Math.min(SHARE_CAP, sc.share + 10)}%`);
  list.push(sc.goal === 'fees' ? 'Ưu tiên nhận tiền sớm' : 'Ưu tiên giảm phí');
  if (other !== undefined) list.push(`Lấy từ ${s.channels[other][0]}`);
  list.push(sc.target ? 'Bỏ mục tiêu' : `Tôi muốn giảm ${shortMoney(maxSaving * .6)} phí`);
  list.push('Vì sao giảm được phí?', 'Rủi ro là gì?');
  chat.sugg = list.slice(0, 5);
  box.innerHTML = chat.sugg.map((label, i) => `<button type="button" class="sugg" data-action="say:${i}">${esc(label)}</button>`).join('');
}

const num = text => parseFloat(String(text).replace(',', '.'));
function explainHtml() {
  const s = shop(), r = scenarioResult(), [, sales, fees] = s.channels[state.scenario.from], qrRate = qrRow()[2] / qrRow()[1];
  return `Phí ${esc(r.srcName)} đang là <b>${fraction(fees / sales * 100, 2)}%</b>, QR cổng là <b>${fraction(qrRate * 100, 2)}%</b>. Chuyển ${money(r.moved)} sang QR thì phí đổi từ ${money(r.currentFee)} xuống ${money(r.projected)}, chênh <b>${money(r.saving)}</b>. Tiền về từ ${r.days} xuống ${fraction(r.time)} ngày. Thời gian về và trần ${SHARE_CAP}% là giả định demo.`;
}
function riskHtml() {
  return `Ba giả định cần kiểm: khách chịu trả bằng QR nên doanh số giữ nguyên; tỷ lệ phí QR giữ như mẫu hiện tại; số ngày tiền về là giả định demo. Kịch bản luôn giữ lại ít nhất ${100 - SHARE_CAP}% giao dịch ở kênh cũ.`;
}

function answer(raw) {
  const t = raw.toLocaleLowerCase('vi'), sc = state.scenario, s = shop();
  const reply = (html, extra = {}) => ({ role: 'ai', html, ...extra });
  if (/hoàn tác|quay lại bản|undo/.test(t)) {
    const last = [...chat.log].reverse().find(m => m.undo && !m.undone);
    if (!last) return reply('Chưa có thay đổi nào để hoàn tác.');
    state.scenario = { ...last.undo };
    last.undone = true;
    paintSim();
    return reply(`Đã quay về kịch bản trước: chuyển <b>${state.scenario.share}%</b>, ${goalNames[state.scenario.goal].toLowerCase()}.`);
  }
  if (/vì sao|tại sao|giải thích|cách tính|sao lại/.test(t)) return reply(explainHtml());
  if (/rủi ro|giả định|an toàn|nguy cơ/.test(t)) return reply(riskHtml());
  if (/lưu kế hoạch|lưu lại|triển khai luôn|duyệt luôn|thực hiện luôn|gửi duyệt/.test(t)) return reply('Mình không tự lưu hay triển khai. Khi ưng kịch bản, bấm <b>Lưu kế hoạch</b>. Việc đổi kênh thu tiền bạn làm ngoài Finora.');

  const next = { ...sc }, notes = [];
  let matched = false;
  if (/đặt lại|mặc định|làm lại/.test(t)) { Object.assign(next, { goal: 'fees', share: 20, from: sourceIndexes()[0], target: null }); matched = true; }
  if (/bỏ mục tiêu|xóa mục tiêu/.test(t)) { next.target = null; matched = true; }
  const g = [...t.matchAll(/(sớm|nhanh|nhận tiền|tốc độ)|(giảm phí|rẻ hơn|chi phí|tiết kiệm|phí thấp)/g)].pop();
  if (g) { next.goal = g[1] ? 'speed' : 'fees'; matched = true; }

  const dest = t.match(/sang\s+([^,.]+)/);
  if (dest && !dest[1].includes('qr')) notes.push('Mô phỏng hiện chỉ dùng QR cổng làm kênh nhận, vì chỉ kênh này có đủ số liệu phí và thời gian.');
  const srcText = t.replace(/sang\s+[^,.]+/, '');
  s.channels.forEach((row, i) => {
    if (row[0] === 'QR cổng' || !(channelAliases[row[0]] || [row[0].toLowerCase()]).some(a => srcText.includes(a))) return;
    matched = true;
    if (row[2] > 0) next.from = i; else notes.push(`${row[0]} không mất phí, chuyển từ kênh này không giảm được chi phí.`);
  });

  const up = t.match(/(?:tăng|thêm|nhiều hơn)\s*(\d+(?:[.,]\d+)?)\s*(?:%|phần trăm)/);
  const down = t.match(/(?:bớt|ít hơn|hạ|giảm)\s*(\d+(?:[.,]\d+)?)\s*(?:%|phần trăm)/);
  const abs = t.match(/(\d+(?:[.,]\d+)?)\s*(?:%|phần trăm)/) || t.match(/(?:chuyển|đổi|dời)\s*(\d{1,2})(?![\d.,]*\s*(?:k|nghìn|ngàn|triệu|tr))/u);
  let share = up ? sc.share + num(up[1]) : down ? sc.share - num(down[1]) : abs ? num(abs[1]) : null;
  const unit = t.match(/(\d+(?:[.,]\d+)?)\s*(k|nghìn|ngàn|triệu|tr)(?!\p{L})/u), dotted = t.match(/(\d{1,3}(?:\.\d{3})+)(?!\d)/);
  const money$ = unit ? num(unit[1]) * (/^(k|nghìn|ngàn)$/.test(unit[2]) ? 1e3 : 1e6) : dotted ? Number(dotted[1].replaceAll('.', '')) : null;
  if (share !== null) {
    matched = true;
    const rounded = Math.min(SHARE_CAP, Math.max(0, Math.round(share / 5) * 5));
    if (share > SHARE_CAP) notes.push(`Trần là ${SHARE_CAP}% để giữ lại kênh cũ, nên mình đặt ${SHARE_CAP}%.`);
    else if (rounded !== share) notes.push('Mình làm tròn về bội số của 5%.');
    next.share = rounded;
  }
  if (money$ !== null) {
    matched = true;
    next.target = money$; next.goal = g && g[1] ? 'speed' : 'fees';
    const need = scenarioModel({ ...next, share: SHARE_CAP }).saving;
    if (share === null) {
      let hit = null;
      for (let n = 0; n <= SHARE_CAP; n += 5) if (scenarioModel({ ...next, share: n }).saving >= money$) { hit = n; break; }
      next.share = hit ?? SHARE_CAP;
      if (hit === null) notes.push(`Chuyển tối đa ${SHARE_CAP}% cũng chỉ giảm ${money(need)}, thiếu ${money(money$ - need)} so với mục tiêu.`);
      else notes.push(`Chuyển ${hit}% là mức nhỏ nhất đạt mục tiêu ${money(money$)}.`);
    }
  }
  if (next.goal === 'speed' && sc.goal !== 'speed') notes.push('Nhận sớm có thêm phụ phí 0,15 điểm % trên phần chuyển (giả định demo).');

  if (!matched) return reply('Mình chưa hiểu ý này. Bạn thử nói như: <i>“chuyển 30%”</i>, <i>“lấy từ Thẻ”</i>, <i>“ưu tiên nhận tiền sớm”</i> hoặc <i>“tôi muốn giảm 100 nghìn phí”</i>.');
  const keys = ['share', 'goal', 'from', 'target'];
  if (keys.every(k => next[k] === sc[k])) return reply(`Kịch bản đã đúng như vậy.${notes.length ? ` ${notes.map(esc).join(' ')}` : ''}`);

  const before = scenarioModel(sc), after = scenarioModel(next);
  const rows = [];
  if (next.share !== sc.share) rows.push(['Tỷ trọng chuyển', `${sc.share}%`, `${next.share}%`]);
  if (next.goal !== sc.goal) rows.push(['Mục tiêu', goalNames[sc.goal], goalNames[next.goal]]);
  if (next.from !== sc.from) rows.push(['Chuyển từ', s.channels[sc.from][0], s.channels[next.from][0]]);
  if (next.target !== sc.target) rows.push(['Mục tiêu giảm', sc.target ? money(sc.target) : 'Chưa đặt', next.target ? money(next.target) : 'Bỏ']);
  rows.push(['Phí có thể giảm', money(before.saving), money(after.saving), true], ['Tiền về', `${fraction(before.time)} ngày`, `${fraction(after.time)} ngày`, true]);
  state.scenario = next;
  reportState('scenario-chat');
  paintSim();
  return reply(`Đã chỉnh kịch bản và tính lại.${notes.length ? ` ${notes.map(esc).join(' ')}` : ''}`, { rows, undo: { ...sc } });
}

function say(text) {
  const value = text.trim();
  if (!value || chat.busy) return;
  chat.log.push({ role: 'user', text: value });
  chat.busy = true;
  renderLog();
  setTimeout(() => {
    chat.busy = false;
    chat.log.push(answer(value));
    renderLog();
    $('#chat-input')?.focus({ preventScroll: true });
  }, 520);
}

Finora.components.scenarioChat = { paintSim, chat, chatPanel, renderLog, say };
})(window.Finora);
