(function (Finora) {
'use strict';

const { shop, state } = Finora.state.store;
const { outcomeSamples } = Finora.data.fixtures;
const { calculateScenario } = Finora.lib.scenario;

const SHARE_CAP = 60;

const goalNames = { fees: 'Giảm phí', speed: 'Nhận tiền sớm' };
const channelAliases = { 'Thu hộ COD': ['thu hộ cod', 'cod'], 'TikTok Shop': ['tiktok'], 'Shopee': ['shopee'], 'Thẻ': ['thẻ'], 'Ví điện tử': ['ví điện tử', 'momo', 'zalopay'], 'Lazada': ['lazada'], 'GrabFood': ['grab'], 'ShopeeFood': ['shopeefood'], 'QR cổng': ['qr'], 'Chuyển khoản': ['chuyển khoản'], 'Tiền mặt': ['tiền mặt'] };
const qrRow = () => shop().channels.find(row => row[0] === 'QR cổng');
const sourceIndexes = () => shop().channels.flatMap((row, i) => row[2] > 0 && row[0] !== 'QR cổng' ? [i] : []);
const feeRows = () => shop().channels.flatMap((row, i) => row[2] > 0 ? [{ row, i }] : []);


const scenarioResult = () => scenarioModel(state.scenario);
const savingAt = share => scenarioModel({ ...state.scenario, share }).saving;
const shareFor = target => { for (let n = 0; n <= SHARE_CAP; n += 5) if (savingAt(n) >= target) return n; return null; };

function planStatus(plan) {
  return { saved: 'Chờ triển khai', tracking: 'Đang theo dõi', evaluated: 'Đã đối chiếu mẫu' }[plan.status];
}

function eligibleExample(plan) {
  return plan.goal === 'fees' && plan.share === 20 && Boolean(outcomeSamples[state.store]);
}


const scenarioModel = assumptions => calculateScenario(shop().channels, assumptions);

Finora.state.scenario = { SHARE_CAP, goalNames, channelAliases, qrRow, sourceIndexes, feeRows, scenarioResult, savingAt, planStatus, eligibleExample, scenarioModel };
})(window.Finora);
