(function (Finora) {
'use strict';

const { validateContract } = Finora.data.generated;
const { bindActions } = Finora.events;
const { bindStorePicker } = Finora.components.storePicker;
const { bindChartHighlights } = Finora.components.cashFlow;
const { bindCash, bindPeek } = Finora.components.overlays;
const { bindRecoveryFocus } = Finora.views.recovery;
const { bindDrawer } = Finora.components.drawer;
const { state } = Finora.state.store;
const { route } = Finora.state.router;

if (Finora.debug.enabled) {
  const issues = validateContract();
  if (issues.length) Finora.debug.error('data', 'Invalid generated data', issues);
  else Finora.debug.log('data', 'Generated data contract OK');
}

bindActions();
bindStorePicker();
bindChartHighlights();
bindPeek();
bindRecoveryFocus();
bindCash();
bindDrawer();

const plan = state.goals[state.store];
if (plan) state.scenario = { goal: plan.goal, share: plan.share, from: plan.from ?? 0, target: plan.target ?? null };
window.addEventListener('hashchange', route);
window.addEventListener('popstate', route);
route();
})(window.Finora);
