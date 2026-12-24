(function (Finora) {
'use strict';

const stages = {
  detected: ['Mới phát hiện', 'warn'], needs: ['Cần xác minh', 'warn'], unresolved: ['Chưa xác định', 'neutral'],
  proposed: ['Có phương án', 'info'], awaiting: ['Chờ duyệt', 'warn'], rejected: ['Cần chỉnh sửa', 'danger'],
  approved: ['Đủ duyệt', 'good'], handed: ['Đã bàn giao', 'info'], monitoring: ['Đang theo dõi', 'info'],
  watch: ['Còn trong hạn', 'good'], reopened: ['Mở lại', 'warn'], resolved: ['Kết quả đã kiểm chứng', 'good'],
};
const evidenceNames = { record: ['Có chứng từ đối chiếu', 'good'], human: ['Theo xác nhận của bạn', 'info'], none: ['Thiếu chứng từ', 'warn'] };
const types = { received: ['Đã nhận', 'good'], transit: ['Đang về', 'info'], short: ['Đang thiếu', 'warn'], refund: ['Phải hoàn khách', 'danger'], loss: ['Đã mất', 'danger'], books: ['Lệch sổ', 'neutral'], unknown: ['Chưa xác định', 'neutral'] };
// Keep secondary tools available in code, outside the filmed workflow.
const extendedTools = false;
const nav = { overview: ['Tổng quan', 'overview'], workspace: ['Đối soát', 'recovery'],
  followup: ['Theo dõi', 'calendar'], 'policy-sources': ['Nguồn dữ liệu', 'data'],
  improvements: ['Cải tiến vận hành', 'prevention'] };
// Finora Radar, opt-in through ?vnpt=1. The backend decides on its own whether the feature and the data are allowed.
const radar = /[?&]vnpt=1(?:&|$)/.test(globalThis.location?.search || '');
if (radar) nav.assurance = ['Finora Radar', 'target'];
const people = { owner: ['Lê Hà', 'Chủ cửa hàng', 'LH'], accountant: ['Nguyễn Thu Mai', 'Kế toán', 'TM'], accountant2: ['Phạm Minh Khoa', 'Kế toán duyệt thứ hai', 'MK'] };

const filters = { all: ['Tất cả', Object.keys(stages)], verify: ['Cần xác minh', ['detected', 'needs', 'unresolved']], approvals: ['Chờ duyệt', ['awaiting', 'approved']], follow: ['Theo dõi', ['handed', 'monitoring', 'watch']], done: ['Hoàn tất', ['resolved']] };

const stepIcon = { ok: 'check', bad: 'close', wait: 'clock' };

// Bookmark migration only. All views and new links use the canonical route names.
function canonicalHash(hash) {
  if (hash === '#owner-channels') return '#owner-prevention';
  if (hash === '#optimize') return '#prevention';
  return hash.replace(/^#owner-optimize(?=\/|$)/, '#owner-prevention');
}

const isOwnerRoute = hash => /^#owner(?:-(?:approvals|progress|stores|prevention(?:\/[\w-]+\/(?:plan|fees|growth))?|consent|sources))?$/.test(hash) ||
  /^#owner-prevention\/[\w-]+\/plan(?:\/[\w%-]+){3}$/.test(hash);

Finora.config = { extendedTools, radar, stages, evidenceNames, types, nav, people, filters, stepIcon, canonicalHash, isOwnerRoute };
})(window.Finora);
