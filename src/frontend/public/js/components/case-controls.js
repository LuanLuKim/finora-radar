(function (Finora) {
'use strict';

const { people, stepIcon } = Finora.config;
const { btn, ic, pill } = Finora.components.ui;
const { flows } = Finora.data.fixtures;
const { state } = Finora.state.store;

function caseApprovers(c) {
  const required = c.approval === 2 ? ['accountant', 'owner'] : ['owner'];
  return required.map((role, index) => {
    const [name, title] = people[role];
    const approved = c.actors.includes(role);
    return `<div class="metric-line"><span>${index + 1}. ${name} · ${title}</span>${pill(approved ? 'Đã duyệt' : 'Chưa duyệt', approved ? 'good' : 'neutral')}</div>`;
  }).join('');
}

function approvalRole(c) {
  return c.approval === 2 && !c.actors.length ? 'accountant' : 'owner';
}

function caseControls(c) {
  const id = c.id;
  const action = (label, key, icon = '', style = '') => btn(label, `${key}:${id}`, icon, style);
  switch (c.stage) {
    case 'detected': return action('Xác minh ca', 'verify', 'spark', 'primary');
    case 'needs': return action('Thêm chứng từ demo', 'record', 'orders', 'primary') + action('Xác nhận theo thông tin của tôi', 'attest') + action('Không biết', 'unknown');
    case 'unresolved': return action('Thử xác minh lại', 'verify', 'search', 'primary') + action('Thêm chứng từ demo', 'record', 'orders');
    case 'rejected': case 'reopened': return action('Soạn lại phương án', 'redraft', 'reset', 'primary');
    case 'proposed': return action('Gửi phương án đi duyệt', 'submit', 'shield', 'primary');
    case 'awaiting': {
      const role = approvalRole(c);
      if (role !== state.role) return btn(`Mở vai ${people[role][1].toLowerCase()}`, 'panel:role', 'person');
      return action('Duyệt phương án', 'approve', 'shield', 'primary') + action('Yêu cầu chỉnh sửa', 'reject');
    }
    case 'approved': return state.role === 'owner' ? action('Bàn giao hồ sơ demo', 'handoff', 'arrow', 'primary') : '';
    case 'handed': return action('Ghi nhận đã xử lý bên ngoài', 'monitor', 'audit', 'primary');
    case 'monitoring': return action('Nạp chứng từ kết quả demo', 'outcome', 'check', 'primary') + action('Chứng từ chưa khớp', 'reopen', 'reset');
    default: return '';
  }
}

function flowBlock(c) {
  const flow = flows[c.id];
  if (!flow) return '';
  const calm = c.stage === 'watch';
  return `<p class="peek-order">${flow[0]}</p><ol class="peek-trail">${flow[1].map(([label, status, note]) => `<li class="${status}"><span class="step-dot">${ic(stepIcon[status])}</span><span><b>${label}</b><small>${note}</small></span></li>`).join('')}</ol>
    <p class="peek-stuck ${calm ? 'calm' : ''}">${ic(calm ? 'check' : 'warning')}<span>${flow[2]}</span></p>`;
}

Finora.components.caseControls = { caseApprovers, approvalRole, caseControls, flowBlock };
})(window.Finora);
