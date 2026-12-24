(function (Finora) {
'use strict';

const { bills, cases, merchants, stores } = Finora.data.fixtures;
const { sortKey } = Finora.lib.format;

const demoMerchant = id => stores[id];
// Cửa hàng có dữ liệu đã nạp (qua API chỉ có cửa hàng đang xem).
const demoMerchants = () => merchants.filter(id => stores[id]);
const demoCase = (id, overrides = {}) => ({ id, ...cases[id], actors: [], draft: 0, version: 1, ...overrides[id] });
const belongsToDemoMerchant = (merchantId, caseId) => cases[caseId]?.shop === merchantId;
const demoCases = (merchantId, overrides) => Object.keys(cases).filter(id => belongsToDemoMerchant(merchantId, id)).map(id => demoCase(id, overrides));

const priority = c => !['watch', 'handed', 'monitoring', 'resolved'].includes(c.stage);

const totalDue = s => s.received + s.transit + s.short;

const billRow = (id, bill, amount) => ({ id, date: bill[0], time: bill[1], summary: bill[2], method: bill[3], note: bill[4] || '', amount, key: sortKey(bill[0], bill[1]) });
// Đơn đã nhận: lấy từ release (tiền gắn được vào đơn), không sinh ngẫu nhiên.
const receivedOrders = s => (s.receivedRows || []).map(([id, date, time, summary, method, amount]) => billRow(id, [date, time, summary, method], amount));
function demoCashOrders(storeId, id, overrides) {
  const s = demoMerchant(storeId);
  if (id === 'received') return receivedOrders(s).sort((a, b) => b.key - a.key);
  const rows = id === 'transit'
    ? s.waits.map(([orderId, label, amount]) => billRow(orderId, bills[orderId] || ['', '', label, ''], amount))
    : demoCases(storeId, overrides).filter(c => (c.type === 'short' || c.type === 'loss') && c.amount).map(c => billRow(c.id, bills[c.id] || ['', '', c.title, c.party], c.amount));
  return rows.sort((a, b) => b.key - a.key);
}

Finora.data.demo = { demoMerchant, demoMerchants, demoCase, belongsToDemoMerchant, demoCases, priority, totalDue, demoCashOrders };
})(window.Finora);
