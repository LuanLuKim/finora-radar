(function (Finora) {
'use strict';

function calculateScenario(channels, { goal, share, from = 0 }) {
  const [srcName, sales, fees, days] = channels[from];
  const [, qrSales, qrFees, qrDays, qrBps = 0] = channels.find(row => row[0] === 'QR cổng');
  // Chưa có doanh số QR: dùng biểu phí hợp đồng QR hiện hành (bps) thay cho tỷ lệ quan sát.
  const qrRate = qrSales ? qrFees / qrSales : qrBps / 10000;
  const destination = goal === 'speed' ? { label: 'QR ưu tiên nhận sớm', rate: qrRate + .0015, time: Math.max(.5, qrDays / 2) } : { label: 'QR theo phí hiện tại', rate: qrRate, time: qrDays };
  const moved = Math.round(sales * share / 100);
  const currentFee = Math.round(moved * fees / sales);
  const projected = Math.round(moved * destination.rate);
  return { srcName, destination, moved, currentFee, projected, saving: currentFee - projected, days, time: share ? destination.time : days };
}

Finora.lib.scenario = { calculateScenario };
})(window.Finora);
