(function (Finora) {
'use strict';

// Hợp đồng dữ liệu của js/data.js (schema finora-ui/2, sinh bởi scripts/build_ui_data.py từ release engine).
const source = () => window.FINORA_DATA;

const storeShape = {
  name: 'string', initials: 'string', location: 'string', releaseId: 'string',
  received: 'integer', transit: 'integer', short: 'integer', loss: 'integer', refund: 'integer',
  receivedShare: 'string', provider: 'string', expensive: 'string',
  waits: ['array'], channels: ['array'], receivedRows: ['array'],
};
const caseShape = {
  shop: 'string', title: 'string', party: 'string', type: 'string', icon: 'string', amount: 'integer or null',
  stage: 'string', approval: 'integer', evidence: 'string', description: 'string', code: 'string',
};
const shape = {
  schema: 'string', as_of: 'string', engine_version: 'string', merchants: ['string'],
  releases: 'object', stores: { '*': storeShape }, cases: { '*': caseShape }, flows: 'object', bills: 'object',
};
const caseTypes = ['short', 'loss', 'refund', 'books', 'transit', 'unknown'];

const isRecord = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const matches = (value, type) => {
  if (type === 'object') return isRecord(value);
  if (type === 'array') return Array.isArray(value);
  if (type === 'integer') return Number.isSafeInteger(value);
  if (type === 'integer or null') return value === null || Number.isSafeInteger(value);
  return typeof value === type;
};

function validateContract(data = source()) {
  const issues = [];
  function check(value, spec, path) {
    if (Array.isArray(spec)) {
      if (!Array.isArray(value)) issues.push(`${path}: expected array`);
      else value.forEach((entry, index) => check(entry, spec[0], `${path}[${index}]`));
    } else if (typeof spec === 'object' && spec['*']) {
      if (!isRecord(value)) issues.push(`${path}: expected object`);
      else for (const [key, entry] of Object.entries(value)) check(entry, spec['*'], `${path}.${key}`);
    } else if (typeof spec === 'object') {
      if (!isRecord(value)) issues.push(`${path}: expected object`);
      else for (const [field, fieldSpec] of Object.entries(spec)) {
        const fieldPath = `${path}.${field}`;
        if (!Object.hasOwn(value, field)) issues.push(`${fieldPath}: missing required field`);
        else check(value[field], fieldSpec, fieldPath);
      }
    } else if (!matches(value, spec)) {
      issues.push(`${path}: expected ${spec}`);
    }
  }
  check(data, shape, 'FINORA_DATA');
  if (!issues.length) {
    for (const [id, c] of Object.entries(data.cases)) {
      if (!caseTypes.includes(c.type)) issues.push(`FINORA_DATA.cases.${id}.type: unknown type ${c.type}`);
      if (!data.stores[c.shop]) issues.push(`FINORA_DATA.cases.${id}.shop: unknown merchant ${c.shop}`);
    }
    // API chỉ gửi cửa hàng đang xem; mọi store phải nằm trong danh sách cửa hàng.
    for (const id of Object.keys(data.stores)) if (!data.merchants.includes(id)) issues.push(`FINORA_DATA.stores.${id}: not listed in merchants`);
  }
  return issues;
}

// Tóm tắt theo cửa hàng để kiểm tra và gỡ lỗi: số ca theo nhóm và tổng tiền.
function merchantView(merchantId) {
  const data = source();
  const store = data?.stores[merchantId];
  if (!store) return null;
  const cases = Object.entries(data.cases).filter(([, c]) => c.shop === merchantId);
  const counts = Object.fromEntries(caseTypes.map(type => [type, cases.filter(([, c]) => c.type === type).length]));
  return { id: merchantId, store, releaseId: data.releases[merchantId], caseIds: cases.map(([id]) => id), counts };
}

Finora.data.generated = { merchantView, validateContract };
})(window.Finora);
