(function (Finora) {
'use strict';

const { $, ic, iconBox } = Finora.components.ui;
const { money } = Finora.lib.format;
const { totalDue } = Finora.data.demo;
const { types } = Finora.config;
const { shop } = Finora.state.store;
const { release } = Finora.data.fixtures;

const branchCopy = {
  received: 'Tiền mặt và tiền qua ngân hàng đã gắn với đơn.', transit: 'Tiền còn trong hạn. Finora đưa vào lịch theo dõi.',
  short: 'Khoản quá hạn hoặc đã có bằng chứng nhận thiếu.',
};
const flowDefault = 'Chọn một nhánh để xem các khoản và chứng từ liên quan.';
function flow(s) {
  return `<section class="card flow-card" aria-labelledby="flow-title"><div class="panel-head"><div><h2 id="flow-title">Dòng tiền đối soát</h2><small>Đã nhận + đang về + đang thiếu, gồm tiền mặt và các khoản đã thu cần hoàn khách.</small></div>${release.asOf ? `<span class="as-of">Chốt ${Finora.lib.format.esc(release.asOf.split('-').reverse().join('/'))}</span>` : ''}</div>
    <div class="flow-layout"><div class="flow-origin">${iconBox('bank', 'info')}<small>Tổng theo dõi</small><strong class="num">${money(totalDue(s))}</strong></div>
      <svg class="flow-lines" viewBox="0 0 160 170" preserveAspectRatio="none" aria-hidden="true"><path class="received" d="M0 85 C74 85 80 31 160 31"/><path class="transit" d="M0 85 H160"/><path class="short" d="M0 85 C74 85 80 139 160 139"/></svg>
      <div class="flow-targets">${['received', 'transit', 'short'].map(id => `<button type="button" class="flow-target ${id}" data-branch="${id}" data-action="metric:${id}"><small>${types[id][0]}${id === 'received' ? ` · ${s.receivedShare}` : ''}</small><strong class="num">${money(s[id])}</strong></button>`).join('')}</div>
    </div><div class="flow-key">${ic('info')}<span>${flowDefault}</span></div>
  </section>`;
}

function highlightBranch(target, related, active) {
  const button = target.closest('.flow-target');
  if (!button || button.contains(related)) return;
  const card = button.closest('.flow-card');
  const selected = active ? button : $('.flow-target:focus-visible', card) || $('.flow-target:hover', card);
  const branch = selected?.dataset.branch;
  if (branch) card.dataset.branch = branch;
  else delete card.dataset.branch;
  $('.flow-key span', card).textContent = branch ? branchCopy[branch] : flowDefault;
}

function highlightChannel(target, related, active) {
  const item = target.closest('[data-chart-index]');
  if (!item || item.contains(related)) return;
  const chart = item.closest('.channel-breakdown');
  const selected = active ? item : $('.channel-legend-row:focus-visible', chart) || $('[data-chart-index]:hover', chart);
  const [name, sales] = selected ? shop().channels[selected.dataset.chartIndex] : ['Tổng giao dịch', Number(chart.dataset.total)];
  chart.classList.toggle('has-highlight', Boolean(selected));
  for (const mark of chart.querySelectorAll('[data-chart-index]')) mark.classList.toggle('is-highlighted', mark.dataset.chartIndex === selected?.dataset.chartIndex);
  $('.donut-label span', chart).textContent = name;
  $('.donut-label strong', chart).textContent = money(sales);
}

function bindChartHighlights() {
  for (const [eventName, active] of [['pointerover', true], ['pointerout', false], ['focusin', true], ['focusout', false]]) {
    document.addEventListener(eventName, event => {
      highlightBranch(event.target, event.relatedTarget, active);
      highlightChannel(event.target, event.relatedTarget, active);
    });
  }

}

Finora.components.cashFlow = { branchCopy, flow, bindChartHighlights };
})(window.Finora);
