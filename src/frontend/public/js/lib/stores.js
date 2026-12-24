(function (Finora) {
'use strict';

const accessNames = { owner: 'Chủ cửa hàng', manager: 'Quản lý', accountant: 'Kế toán' };
const groupNames = { owner: 'Bạn làm chủ', manager: 'Bạn quản lý', accountant: 'Bạn phụ trách' };

const fold = text => String(text).normalize('NFD').replace(/\p{M}/gu, '').replace(/đ/gi, 'd').toLowerCase().trim();

const initials = name => String(name).trim().split(/\s+/).filter(Boolean).slice(0, 2).map(word => word[0].toUpperCase()).join('') || '?';

// Cửa hàng của tài khoản, nhóm theo vai trò; tìm theo tên, mã hoặc địa bàn, không phân biệt dấu.
function groupStores(directory, query = '') {
  const needle = fold(query);
  const match = store => !needle || fold(`${store.name} ${store.id} ${store.location}`).includes(needle);
  return Object.keys(groupNames)
    .map(access => ({ access, label: groupNames[access], stores: directory.filter(s => (s.access || 'owner') === access && match(s)) }))
    .filter(group => group.stores.length);
}

Finora.lib.stores = { fold, accessNames, groupStores, initials };
})(window.Finora);

