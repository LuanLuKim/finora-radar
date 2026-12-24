(function (Finora) {
'use strict';

const { goalNames, planStatus, sourceIndexes } = Finora.state.scenario;
const { btn, head, iconBox, linkBtn, pill } = Finora.components.ui;
const { shop, state } = Finora.state.store;
const { bindColumnPreview, columnsCard, feeCard, gaugeCard, timingCard } = Finora.components.scenarioCharts;
const { chatPanel, paintSim, renderLog } = Finora.components.scenarioChat;

function planCard(s, plan) {
  const at = !plan ? 0 : { saved: 2, tracking: 3, evaluated: 4 }[plan.status];
  const steps = ['Mô phỏng', 'Lưu kế hoạch', 'Bạn triển khai', 'Đối chiếu'].map((label, k) => `<li class="${k < at ? 'done' : k === at ? 'now' : ''}">${label}</li>`).join('');
  return `<section class="card rv-card os-card" aria-labelledby="plan-title"><div class="panel-head"><div><h2 id="plan-title">Kế hoạch và theo dõi</h2><small>${plan ? `${goalNames[plan.goal]} · Chuyển ${plan.share}% · ${planStatus(plan)}` : 'Chưa có kế hoạch cho cửa hàng này.'}</small></div>${plan ? linkBtn('Xem kế hoạch', 'panel:plan') : ''}</div>
    <ol class="rv-steps" aria-label="Các bước của kế hoạch">${steps}</ol>
    <div class="drawer-box vp"><div class="inline">${iconBox('bank', 'info')}<div><h3>${s.provider}</h3><p class="muted small">Phương án so sánh · Cần báo giá và SLA</p></div></div>${linkBtn('Điều kiện áp dụng', 'panel:vpbank')}</div></section>`;
}

/* ---- Màn chính ---- */
function prevention() {
  const s = shop(), sc = state.scenario, plan = state.goals[state.store];
  if (!sourceIndexes().includes(sc.from)) sc.from = sourceIndexes()[0];
  return `${head('Cải tiến vận hành', 'Tính thử phí thu và thời gian tiền về khi chuyển một phần giao dịch sang QR cổng.', btn('Quản lý đồng ý', 'panel:consent', 'shield'))}<div class="prevention-split"><div class="prevention-main" id="prevention-sim">
    <section class="card prevention-hero" aria-labelledby="hero-title"><div class="hero-copy">
        <div class="hero-top">${pill('Mô phỏng', 'info')}<span class="hero-goal" data-bind="goalLabel"></span></div>
        <h2 id="hero-title" data-bind="headline"></h2>
        <div class="hero-big"><small>Phí có thể giảm</small><strong class="num" data-bind="saving"></strong><span data-bind="savingNote"></span></div>
        <div class="hero-actions">${btn('Lưu kế hoạch', 'save-plan', 'check', 'primary')}${btn('Xem giả định', 'panel:assumptions', 'info')}</div>
      </div>
      ${columnsCard()}
      <div class="hero-stats"><div><small>Giá trị chuyển</small><b class="num" data-bind="moved"></b></div><div><small>Tiền về</small><b data-bind="timeText"></b></div><div><small>Phí kênh chuyển đi</small><b class="num" data-bind="srcFee"></b></div></div>
    </section>
    ${feeCard()}
    <div class="os-row">${gaugeCard()}${timingCard()}</div>
    ${planCard(s, plan)}
  </div>${chatPanel()}</div>`;
}


function initPrevention() {
  paintSim();
  bindColumnPreview();
  renderLog();
}

Finora.views.prevention = { prevention, initPrevention };
})(window.Finora);
