(function (Finora) {
'use strict';

// Dữ liệu tiền, ca, luồng và hóa đơn đến từ engine qua js/data.js (scripts/build_ui_data.py).
// Không suy diễn kết quả sau triển khai từ dữ liệu chốt.
const data = window.FINORA_DATA || { merchants: [], stores: {}, cases: {}, flows: {}, bills: {} };
const { stores, cases, flows, bills } = data;
const merchants = data.merchants?.length ? data.merchants : Object.keys(stores);
// Danh bạ cửa hàng cho bộ chọn: backend gửi kèm; bundle đầy đủ (test) suy ra từ stores.
const directory = data.directory || merchants.filter(id => stores[id]).map(id => ({ id, name: stores[id].name, location: stores[id].location }));

const outcomeSamples = {};

const channelColors = ['var(--mint)', 'var(--apricot)', 'var(--channel-mist)', 'var(--lilac)', 'var(--channel-leaf)', 'var(--channel-clay)', 'var(--channel-slate)', 'var(--channel-plum)'];

const cashNotes = {
  received: 'Tiền mặt và tiền qua ngân hàng đã gắn với đơn',
  transit: 'Còn trong hạn, chưa cần làm gì',
  short: 'Quá hạn hoặc đã có bằng chứng nhận thiếu',
};

const release = { asOf: data.as_of, engineVersion: data.engine_version, releases: data.releases || {} };

Finora.data.fixtures = { directory, merchants, stores, cases, flows, bills, release, outcomeSamples, channelColors, cashNotes };
})(window.Finora);
