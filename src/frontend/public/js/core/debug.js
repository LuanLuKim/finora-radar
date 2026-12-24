(function (Finora) {
'use strict';

const enabled = new URLSearchParams(window.location.search).get('debug') === '1' || storedDebug();

function storedDebug() {
  try { return window.localStorage.getItem('finoraDebug') === '1'; }
  catch { return false; }
}

const log = (area, ...details) => { if (enabled) console.debug(`[Finora:${area}]`, ...details); };
const error = (area, ...details) => { if (enabled) console.error(`[Finora:${area}]`, ...details); };

Finora.debug = { enabled, log, error };
})(window.Finora);
