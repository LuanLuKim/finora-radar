(function (Finora) {
  'use strict';

  const ids = { owner: 'ACC-LEHA', accountant: 'ACC-MAI', accountant2: 'ACC-KHOA' };
  const keyFor = id => Object.keys(ids).find(key => ids[key] === id);
  let principal;
  function identify(person) {
    if (!keyFor(person?.account_id)) throw new Error('Không xác định được tài khoản demo.');
    principal = person;
  }

  function request(path, payload) {
    return Finora.api.request(path, payload === undefined ? {} : { method: 'POST', payload });
  }
  Finora.identity = {
    ids, keyFor, identify,
    get id() { return principal?.account_id; },
    get name() { return principal?.name; },
    get roleKey() { return keyFor(principal?.account_id); },
  };
  Finora.accountantApi = { request, explicit: false, isMock: () => false };
})(window.Finora);
