(function (Finora) {
'use strict';

const { SHARE_CAP, feeRows, goalNames, savingAt, scenarioModel, scenarioResult } = Finora.state.scenario;
const { $, ic, pill } = Finora.components.ui;
const { shop, state } = Finora.state.store;
const { fraction, money } = Finora.lib.format;

/* ---- Thẻ biểu đồ ---- */
function feeCard() {
  const rows = feeRows().sort((a, b) => b.row[2] - a.row[2]).map(({ row, i }) => `<li class="fx-row same" data-fx="${i}"><span class="fx-name">${row[0]}<em class="fx-tag" hidden></em></span><span class="fx-track" aria-hidden="true"><i class="fx-base"></i><i class="fx-delta"></i></span><span class="fx-val num"></span><span class="fx-chip num"></span></li>`).join('');
  return `<section class="card rv-card os-card" aria-labelledby="fee-title"><div class="panel-head"><div><h2 id="fee-title">Phí thu theo kênh</h2><small>Mỗi thanh là phí đã thu ở một kênh. Phần kẻ chéo là phần phí đổi theo kịch bản.</small></div>${pill('Mô phỏng', 'info')}</div>
    <div class="fx-sum"><div><small>Phí hiện tại</small><strong class="num" data-bind="feeBefore"></strong></div><span class="fx-arrow" aria-hidden="true">${ic('arrow')}</span><div><small>Phí mô phỏng</small><strong class="num good-text" data-bind="feeAfter"></strong></div><span class="delta-pill" data-bind="feeDelta"></span></div>
    <ul class="fx-list" aria-label="Phí trước và sau theo kênh">${rows}</ul>
    <p class="fx-key"><span><i class="k down"></i>Phí giảm</span><span><i class="k up"></i>Phí tăng</span><span><i class="k same"></i>Không đổi</span></p></section>`;
}
function columnsCard() {
  const cols = Array.from({ length: SHARE_CAP / 5 + 1 }, (_, k) => k * 5).map(n => `<div class="col" role="img" data-share="${n}"><span class="plot"><span class="tip"></span><i class="bar"></i></span><span class="lbl" aria-hidden="true">${n % 10 === 0 ? `${n}%` : ''}</span></div>`).join('');
  return `<section class="saving-chart" aria-labelledby="cols-title"><div class="panel-head"><div><h2 id="cols-title">Mức giảm phí theo tỷ trọng chuyển</h2><small>Cột đậm là kịch bản đang xem. Tối đa ${SHARE_CAP}%.</small></div></div>
    <div class="cols-wrap"><div class="cols" role="group" aria-label="Dùng phím trái và phải để xem mức giảm phí theo tỷ trọng chuyển">${cols}<span class="target-line" hidden><b>Mục tiêu</b></span></div></div></section>`;
}

// Duyệt các mức để so sánh, giữ nguyên kịch bản cho tới khi người dùng yêu cầu đổi.
function bindColumnPreview() {
  const chart = $('.saving-chart .cols');
  if (!chart) return;
  const cols = [...chart.querySelectorAll('.col')];
  chart.addEventListener('focusin', event => {
    for (const col of cols) col.tabIndex = col === event.target ? 0 : -1;
  });
  chart.addEventListener('keydown', event => {
    const i = cols.indexOf(event.target);
    if (i < 0) return;
    const index = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: cols.length - 1 }[event.key];
    if (!Number.isInteger(index)) return;
    event.preventDefault();
    cols[index]?.focus({ preventScroll: true });
  });
}
function gaugeCard() {
  return `<section class="card rv-card os-card" aria-labelledby="gauge-title"><div class="panel-head"><div><h2 id="gauge-title">Tiến tới mục tiêu</h2><small data-bind="gaugeNote"></small></div></div>
    <div class="gauge"><svg viewBox="0 0 200 106" aria-hidden="true"><path class="gauge-track" d="M18 98 A82 82 0 0 1 182 98" pathLength="100"/><path class="gauge-arc" d="M18 98 A82 82 0 0 1 182 98" pathLength="100"/></svg>
      <div class="gauge-read"><strong class="num" data-bind="gaugePct"></strong><span>đã đạt</span></div></div>
    <div class="gauge-legend"><span><i class="sw on"></i>Giảm được <b class="num" data-bind="gaugeAchieved"></b></span><span><i class="sw"></i>Mục tiêu <b class="num" data-bind="gaugeTarget"></b></span></div></section>`;
}
function timingCard() {
  return `<section class="card rv-card os-card" aria-labelledby="time-title"><div class="panel-head"><div><h2 id="time-title">Tiền về sau bao nhiêu ngày?</h2><small>Tính cho phần giao dịch được chuyển. Số ngày là giả định demo.</small></div><span class="delta-pill" data-bind="timeDelta"></span></div>
    <div class="lanes"><div class="lane"><span class="lane-lab">Hiện tại</span><div class="lane-track"><i class="lane-bar" data-lane="now"><b class="lane-dot"></b></i></div><span class="lane-end num" data-bind="laneNow"></span></div>
      <div class="lane"><span class="lane-lab">Mô phỏng</span><div class="lane-track"><i class="lane-bar new" data-lane="new"><b class="lane-dot"></b></i></div><span class="lane-end num" data-bind="laneNew"></span></div>
      <div class="lane-axis" id="time-axis" aria-hidden="true"></div></div>
    <p class="lane-note">Giá trị đang chờ: <b class="num" data-bind="moved"></b></p></section>`;
}

function paintCharts() {
  const root = $('#prevention-sim');
  if (!root) return false;
  const sc = state.scenario, s = shop(), r = scenarioResult();
  const rows = feeRows();
  const total = rows.reduce((n, { row }) => n + row[2], 0);
  const afterFee = i => i === sc.from ? s.channels[i][2] - r.currentFee : s.channels[i][0] === 'QR cổng' ? s.channels[i][2] + r.projected : s.channels[i][2];
  const maxSaving = scenarioModel({ ...sc, share: SHARE_CAP }).saving;
  const targetValue = sc.target || maxSaving;
  const pct = targetValue > 0 ? Math.min(1, Math.max(0, r.saving / targetValue)) : 0;
  const srcFee = s.channels[sc.from][2];
  const gained = r.days - r.time;
  const text = {
    headline: sc.share ? `Chuyển ${sc.share}% giao dịch ${r.srcName} sang QR cổng` : `Chưa chuyển giao dịch nào khỏi ${r.srcName}`,
    goalLabel: goalNames[sc.goal], saving: money(r.saving),
    savingNote: sc.share ? (/COD/i.test(r.srcName) ? 'Giả định tránh được cả phí cố định. Thời gian tiền về là ước tính. Kiểm tra cước trong Đề xuất cải thiện.' :
      `${fraction(r.saving / srcFee * 100, 1)}% phí đang trả ở ${r.srcName}`) : 'Nhắn cho trợ lý để thử tỷ trọng khác',
    moved: money(r.moved), timeText: sc.share ? `${r.days} → ${fraction(r.time)} ngày` : `${r.days} ngày`, srcFee: money(srcFee),
    feeBefore: money(total), feeAfter: money(total - r.saving), feeDelta: sc.share ? `−${money(r.saving)} · −${fraction(r.saving / total * 100, 1)}%` : 'Chưa thay đổi',
    gaugePct: `${Math.round(pct * 100)}%`, gaugeAchieved: money(r.saving), gaugeTarget: money(targetValue),
    gaugeNote: sc.target ? 'Mục tiêu do bạn đặt qua trợ lý' : `Lấy mức giảm tối đa khi chuyển ${SHARE_CAP}% làm mốc`,
    timeDelta: !sc.share ? 'Chưa chuyển' : gained > 0 ? `Về sớm hơn ${fraction(gained)} ngày` : 'Không đổi',
    laneNow: `Ngày ${r.days}`, laneNew: `Ngày ${fraction(r.time)}`,
  };
  for (const [key, value] of Object.entries(text)) for (const el of root.querySelectorAll(`[data-bind="${key}"]`)) el.textContent = value;
  const scale = Math.max(...rows.map(({ i }) => Math.max(s.channels[i][2], afterFee(i))));
  for (const { row, i } of rows) {
    const before = row[2], after = afterFee(i), el = $(`[data-fx="${i}"]`, root), diff = after - before;
    el.className = `fx-row ${diff < 0 ? 'down' : diff > 0 ? 'up' : 'same'}`;
    el.style.setProperty('--b', Math.min(before, after) / scale * 100);
    el.style.setProperty('--d', Math.abs(diff) / scale * 100);
    $('.fx-val', el).textContent = diff ? `${money(before)} → ${money(after)}` : money(before);
    $('.fx-chip', el).textContent = diff ? `${diff < 0 ? '−' : '+'}${money(Math.abs(diff))}` : '—';
    const tag = $('.fx-tag', el), label = diff < 0 ? 'chuyển đi' : diff > 0 ? 'nhận' : '';
    tag.textContent = label; tag.hidden = !label;
  }
  const cols = [...root.querySelectorAll('.col')], vals = cols.map(c => savingAt(Number(c.dataset.share))), top = Math.max(...vals, 1);
  cols.forEach((c, k) => {
    const n = Number(c.dataset.share);
    c.style.setProperty('--h', Math.max(3, vals[k] / top * 100));
    c.classList.toggle('on', n === sc.share);
    c.tabIndex = n === sc.share ? 0 : -1;
    c.setAttribute('aria-label', `Chuyển ${n}%: giảm phí ${money(vals[k])}`);
    $('.tip', c).textContent = `${n}% · ${money(vals[k])}`;
  });
  const line = $('.target-line', root);
  line.hidden = !sc.target;
  line.classList.toggle('at-end', sc.share < SHARE_CAP / 2);
  if (sc.target) line.style.setProperty('--t', Math.min(100, sc.target / top * 100));
  $('.gauge-arc', root).style.strokeDasharray = `${pct * 100} 100`;
  const axisMax = Math.max(2, Math.ceil(r.days));
  $('[data-lane="now"]', root).style.setProperty('--w', r.days / axisMax * 100);
  $('[data-lane="new"]', root).style.setProperty('--w', r.time / axisMax * 100);
  $('#time-axis', root).innerHTML = Array.from({ length: axisMax + 1 }, (_, d) => `<span style="left:${d / axisMax * 100}%">${d}</span>`).join('');
}

Finora.components.scenarioCharts = { bindColumnPreview, feeCard, columnsCard, gaugeCard, timingCard, paintCharts };
})(window.Finora);
