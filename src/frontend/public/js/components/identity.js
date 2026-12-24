(function (Finora) {
'use strict';

const { ic } = Finora.components.ui;
const { esc } = Finora.lib.format;

// Three local portraits, shared by the rail, the account switcher and store profiles.
const portraits = {
  LH: {
    background: 'var(--portrait-1)', skin: 'var(--portrait-2)', shirt: 'var(--portrait-3)',
    back: '<path d="M13 47C21 37 9 9 31 9c22-1 17 26 22 35-13 8-27 9-40 3Z"/>',
    hair: '<path d="M16 32C15 19 19 9 32 10c11 1 17 9 15 20-4-1-8-7-9-13-4 6-13 7-18 13l-1 4Z"/>',
    detail: '<path fill="var(--portrait-4)" d="m25 44 7 6-5 5-5-10zM39 44l-7 6 5 5 5-10z"/><circle fill="var(--portrait-4)" cx="32" cy="57" r="1.2"/><circle fill="var(--portrait-5)" cx="18" cy="34" r="2"/><circle fill="var(--portrait-5)" cx="46" cy="34" r="2"/>',
  },
  TM: {
    background: 'var(--portrait-6)', skin: 'var(--portrait-7)', shirt: 'var(--portrait-8)',
    back: '<circle cx="23" cy="13" r="9"/><path d="M16 31C10 4 53 4 48 31l-4 4H20Z"/>',
    hair: '<path d="M17 30c-2-21 32-24 30 0l-3 2c-2-4-3-10-7-12-4 4-11 5-16 4l-1 7Z"/>',
    detail: '<path fill="var(--portrait-9)" d="m24 45 8 5 8-5-8 19z"/><path stroke="var(--portrait-10)" stroke-width="1.3" fill="none" d="M21 28h9m4 0h9M30 29h4M21 28q0 9 6 7 4-1 3-7m4 0q-1 6 3 7 6 2 6-7"/>',
  },
  MK: {
    background: 'var(--portrait-11)', skin: 'var(--portrait-12)', shirt: 'var(--portrait-13)',
    back: '<path d="M18 31c-5-13 0-20 7-20 2-6 18-4 21 7 3 2 3 8 0 13Z"/>',
    hair: '<path d="M18 29c-3-9 0-16 10-17 8-2 20 2 18 16l-2 2-2-10c-7 5-15 6-20 3l-2 7Z"/>',
    detail: '<path fill="var(--portrait-14)" d="M22 45q10 10 20 0l-2 11-8-3-8 3z"/><path stroke="var(--portrait-15)" stroke-width="1.8" d="M32 53v11"/>',
  },
};

function avatar(initials) {
  const p = portraits[initials];
  if (!p) return esc(initials);
  return `<svg class="identity-avatar" width="40" height="40" viewBox="0 0 64 64" aria-hidden="true" fill="var(--portrait-16)" stroke-linecap="round">
    <path fill="${p.background}" d="M0 0h64v64H0z"/>${p.back}
    <path fill="${p.shirt}" d="M6 68C7 50 17 44 32 44s25 6 26 24z"/>
    <path fill="${p.skin}" d="M26 38h12v8q-6 8-12 0z"/><path opacity=".15" d="M26 38h12v6q-7 5-12 0Z"/>
    <path fill="${p.skin}" d="M19 28c-6-4-6 6 1 6 3 14 21 14 24 0 7 0 7-10 1-6v-2q0-12-13-12T19 26Z"/>
    ${p.hair}
    <path d="M24 26q2-1 4 0m8 0q2-1 4 0M26 30v1m12-1v1m-9 6q3 3 6 0" fill="none" stroke="var(--portrait-17)" stroke-width="1.65"/>
    <path d="m32 30-1 4h2" fill="none" stroke="var(--portrait-18)" stroke-width="1.1"/>
    ${p.detail}
  </svg>`;
}

function switcher(context, isOwner) {
  const [,role,initials] = Finora.config.people[Finora.identity.roleKey];
  const current = { name: Finora.identity.name, role, initials };
  const details = `${ic('shop')}<span>Hồ sơ cửa hàng<small>${esc(context)}</small></span>${ic('chev')}`;
  return `<div class="identity-body">
    <section class="identity-current">
      ${avatar(current.initials)}<div><small>Đang dùng</small><h3>${esc(current.name)}</h3><span>${esc(current.role)}</span></div>
      <span class="identity-check">${ic('check')}</span>
    </section>
    ${context ? `<button type="button" class="identity-profile" ${isOwner ? 'data-owner-tool="profile"' : 'data-action="go:profile"'}>${details}</button>` : ''}
    ${isOwner ? '' : `<button type="button" class="identity-profile" data-action="go:improvements">${ic('prevention')} Cải tiến vận hành ${ic('chev')}</button>`}
    <div class="identity-note">${ic('shield')}<span>Finora ghi nhận tên từng người duyệt. Mọi thao tác bàn giao đều là mô phỏng.</span></div>
    <button type="button" class="identity-option" data-sign-out>Đăng xuất</button>
    <p role="status" data-sign-out-message></p>
  </div>`;
}

Finora.components.identity = { avatar, switcher };
})(window.Finora);
