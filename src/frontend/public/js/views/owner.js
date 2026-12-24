import { createOwnerApi } from './owner-api.js';
import { mountOwnerToolbar } from './owner-toolbar.js';
import { compareQuote, quoteResult } from './owner-comparison.js';
import { mountTracking } from './strategy-tracking.js';
import { mountPlanner } from './owner-planner.js';
import { dashboard, bindDashboard, periods } from './owner-dashboard.js';
import { bindStores, rankedStores, storeAnalytics } from './owner-stores.js';
import { workPanel, bindWork } from './owner-work.js';
import { approvals, approvalReason, amountBasis, amendmentDecisions, decisionsFor, held, refundSummary } from './owner-approvals.js';
import { prevention, preferredChannel, trialPlan } from './owner-channels.js';
import { readReview } from './owner-review.js';
import { consent } from './owner-consent.js';
import { mountPolicySources } from './policy-sources.js';
import { esc, icon, head, card, empty, button, money, purposeNames, purposeCopy } from './owner-ui.js';
const routes = {
  owner: ['Dòng tiền', 'overview'],
  'owner-approvals': ['Hộp duyệt', 'inbox'],
  'owner-progress': ['Tiến độ xử lý', 'clock'],
  'owner-stores': ['Phân tích cửa hàng', 'channels'],
  'owner-prevention': ['Cải tiến vận hành', 'prevention'],
  'owner-sources': ['Nguồn dữ liệu', 'data'],
  'owner-consent': ['Quyền dữ liệu', 'shield'],
};
export const errorCopy = (error) =>
  error.message === 'preview_changed'
    ? 'Chức năng này chưa kết nối. Chưa ghi thay đổi; tải lại để xem bản minh họa.'
    : {
        400: 'Dữ liệu chưa hợp lệ. Kiểm tra lựa chọn và thử lại.',
        403: 'Danh tính này không có quyền thực hiện thao tác trong phạm vi đã chọn.',
        404: 'Không tìm thấy hồ sơ trong phạm vi cửa hàng.',
        409: 'Hồ sơ hoặc đề xuất đã thay đổi. Tải lại để xem phiên bản mới trước khi quyết định.',
      }[error.status] || 'Không kết nối được dữ liệu. Kiểm tra dịch vụ rồi thử tải lại.';
export function mountOwner() {
  const query = new URLSearchParams(location.search),
    actor = window.Finora.identity.id;
  const api = createOwnerApi();
  const main = document.getElementById('content'),
    tools = document.getElementById('top-actions');
  tools.closest('.shell').classList.add('owner-shell');
  let period = periods.some(days => `${days}d` === query.get('period')) ? query.get('period') : '28d',
    scope = query.get('shop') || '',
    caseIndex = 0,
    reviewTarget = null,
    channelKey = '',
    preventionView = 'overview',
    seq = 0,
    route = '',
    directory = [],
    model = null,
    locked = false,
    notice = '';
  const merchant = () => scope || directory[0]?.id;
  const storePreferences = {};
  window.addEventListener('finora-preferences', event => {
    if (route === 'owner' && (!scope || scope === event.detail)) load(false);
  });
  const { extendedTools } = window.Finora.config;
  const toolbar = mountOwnerToolbar({
    container: tools,
    api,
    actor,
    getDirectory: () => directory,
    merchant,
    onError: errorCopy,
  });
  const preview = () => api.previewFor(route === 'owner' ? 'dashboard' : route.slice(6), merchant());
  const single = () => ['owner-consent', 'owner-prevention', 'owner-stores', 'owner-sources'].includes(route);
  const currentChannel = () =>
    model.metrics.channels.find((row) => row.channel === channelKey) || model.metrics.channels[0];
  const dialog = document.createElement('dialog');
  dialog.className = 'ow-dialog';
  dialog.setAttribute('aria-labelledby', 'ow-dialog-title');
  document.body.append(dialog);
  const announce = document.createElement('div');
  announce.className = 'sr-only';
  announce.setAttribute('role', 'status');
  document.body.append(announce);
  function renderChrome() {
    const stores = directory.length
      ? window.Finora.components.storePicker.storePicker({ directory, current: single() ? merchant() : scope, all: !single() })
      : '';
    toolbar.render(stores, route, routes, preview());
  }
  function paint(body) {
    renderChrome();
    main.innerHTML = `<div class="ow-page">${notice ? `<p class="ow-feedback" role="status">${esc(notice)}</p>` : ''}${body}</div>`;
  }
  function display() {
    const shop = directory.find((row) => row.id === merchant())?.name || '';
    let html;
    if (route === 'owner') html = dashboard(model, scope, currentSeries(), preview());
    else if (route === 'owner-sources') html = '<div data-policy-library></div>';
    else if (route === 'owner-stores') html = storeAnalytics(model);
    else if (route === 'owner-progress') html = workPanel(model, scope);
    else if (route === 'owner-approvals') html = approvals(model, caseIndex);
    else if (route === 'owner-prevention') html = prevention(model.metrics, model.recs, channelKey, shop,
      preventionView, location.hash.split('/').slice(3).join('/'));
    else html = consent(model, shop);
    paint(html);
    if (route === 'owner-sources') mountPolicySources(main.querySelector('[data-policy-library]'), {
      mid: merchant(), shop,
    });
    if ((extendedTools || preventionView === 'plan') && route === 'owner-prevention' && !preview()) {
      const host = main.querySelector('[data-strategy-tracking]');
      if (host) {
        const target = document.createElement('div');
        host.append(target);
        mountTracking(target, merchant(), model.recs.release_id, true, preventionView === 'plan' ? channelKey : '');
      }
    }
    if (route === 'owner-stores') bindStores(main, model, merchant(), id => {
      scope = id;
      caseIndex = 0;
      channelKey = '';
      syncQuery();
      renderChrome();
    }, storePreferences);
  }
  let reads;
  async function load(focus) {
    const token = ++seq;
    reads?.abort();
    reads = new AbortController();
    const {signal} = reads;
    const prior = model;
    locked = false;
    model = null;
    main.setAttribute('aria-busy', 'true');
    // Keep the shell and previous frame in place for fast route changes.
    // Superseded requests must never replace the newly selected page.
    let loadingTimer;
    if (route === 'owner-prevention' && main.dataset.route === route) {
      main.inert = true;
      if (prior?.mid !== merchant()) paint('<div class="loading-page" role="status">Đang tải dữ liệu…</div>');
    } else if (route === 'owner-sources' || main.dataset.route !== route) {
      const first = !main.dataset.route;
      main.dataset.route = route;
      renderChrome();
      if (!first) {
        main.inert = true;
        loadingTimer = setTimeout(() => {
          if (token === seq) paint('<div class="loading-page" role="status">Đang tải dữ liệu…</div>');
        }, 175);
      }
    }
    try {
      const wasPreview = preview();
      // The ranking compares all owned stores. The picker selects its detail pane.
      const overview = route === 'owner' ? await api.dashboard(period, scope)
        : ['owner-stores', 'owner-progress'].includes(route) ? await api.dashboard(period) : null;
      const shops = overview ? overview.directory : await api.directory(signal);
      if (token !== seq) return;
      directory = shops;
      if (scope && !directory.some((shop) => shop.id === scope))
        throw Object.assign(new Error('forbidden'), { status: 403 });
      if (overview) {
        model = overview;
        if (route === 'owner-stores' && !scope && model.stores.length) {
          scope = rankedStores(model)[0].id;
          syncQuery();
        }
      }
      else if (route === 'owner-approvals') {
        const data = await api.inbox(scope);
        if (token !== seq) return;
        model = data;
        caseIndex = Math.min(caseIndex, Math.max(0, data.items.length - 1));
        if (reviewTarget) {
          const index = data.items.findIndex(item => item.merchant_id === reviewTarget.shop &&
            item.proposal_id === reviewTarget.proposal && String(item.proposal_version) === reviewTarget.version);
          reviewTarget = null;
          if (index < 0) {
            paint(head('Hộp duyệt', '') + card('Hồ sơ đã thay đổi',
              empty('Phiên bản này không còn chờ bạn ký. Mở lại danh sách để kiểm tra các đề xuất khác.') +
              button('Xem hộp duyệt', 'reload')));
            main.focus();
            return;
          }
          caseIndex = index;
        }
      } else if (!directory.length) {
        paint(card('Chưa có cửa hàng', empty('Chưa có cửa hàng nào trong phạm vi của bạn.')));
        return;
      } else if (route === 'owner-sources') {
        if (!scope) {
          scope = merchant();
          syncQuery();
        }
        model = {};
      } else if (route === 'owner-prevention') {
        const mid = merchant();
        const data = await readReview(api, mid, prior, signal);
        if (token !== seq || actor !== window.Finora.identity.id) return;
        model = data;
        const {metrics, recs} = data;
        const selected = preferredChannel(metrics, recs, channelKey)?.channel;
        if (channelKey !== selected) preventionView = 'overview';
        channelKey = selected || '';
      } else {
        const data = await api.consent(merchant());
        if (token !== seq) return;
        model = data;
      }
      if (!wasPreview && preview()) return load(focus);
      display();
      main.inert = false;
      main.firstElementChild.classList.add(focus === 'ow-period' ? 'period-change' : 'route-enter');
      if (focus) (document.getElementById(focus) || main).focus({ preventScroll: true });
    } catch (error) {
      if (token === seq) {
        model = null;
        paint(
          head(routes[route][0], '') +
            `<div role="alert">${card('Chưa thể hiển thị dữ liệu', empty(errorCopy(error)) + button('Tải lại', 'reload'))}</div>`,
        );
      }
    } finally {
      clearTimeout(loadingTimer);
      if (token === seq) {
        main.inert = false;
        main.removeAttribute('aria-busy');
      }
    }
  }
  function syncQuery() {
    const url = new URL(location.href);
    if (scope) url.searchParams.set('shop', scope);
    else url.searchParams.delete('shop');
    if (period !== '28d') url.searchParams.set('period', period);
    else url.searchParams.delete('period');
    history.replaceState(history.state, '', url);
  }
  function changeStore(id) {
    scope = id;
    caseIndex = 0;
    channelKey = '';
    preventionView = 'overview';
    if (route === 'owner-prevention') history.replaceState(history.state, '', '#owner-prevention');
    notice = '';
    syncQuery();
    window.scrollTo(0, 0);
    load('content');
  }
  tools.addEventListener('click', event => {
    const option = event.target.closest('a.store-option:not([aria-current])');
    if (!option || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (!locked) changeStore(new URL(option.href).searchParams.get('shop') || '');
  });
  function navigate() {
    const [next, channel, view] = location.hash.slice(1).split('/');
    if (next === 'owner-prevention') {
      const legacy = channel && (view === 'growth' || view === 'fees');
      if (legacy) history.replaceState(history.state, '', `#owner-prevention/${channel}/plan`);
      preventionView = legacy || view === 'plan' ? 'plan' : 'overview';
      channelKey = channel || '';
    }
    if (next === 'content') return;
    if (!Object.hasOwn(routes, next)) {
      location.reload();
      return;
    }
    if (dialog.open) dialog.close();
    toolbar.close();
    route = next;
    if (route !== 'owner-approvals') reviewTarget = null;
    notice = '';
    document.title = `${routes[next][0]} · Finora`;
    window.scrollTo(0, 0);
    load('content');
  }
  async function write(operation, success) {
    if (locked) return;
    locked = true;
    const token = seq;
    main.inert = true;
    try {
      await operation();
      if (token !== seq) return;
      notice = success + (preview() ? ' Chỉ lưu trong bản minh họa.' : '');
      announce.textContent = notice;
      main.inert = false;
      await load('content');
    } catch (error) {
      if (token === seq) {
        notice = '';
        model = null;
        main.inert = false;
        if (error.message === 'handoff_unconfirmed') {
          paint(`<div role="alert">${card('Đã duyệt, chưa xác nhận được bàn giao', empty('Chữ ký bước 2 đã được ghi nhận. Kiểm tra nhật ký trước khi xử lý tiếp. Finora không tự gửi lại hồ sơ.') + button('Tải lại', 'reload'))}</div>`);
          main.focus();
          return;
        }
        const uncertain = !error.status || error.status >= 500;
        paint(
          `<div role="alert">${card(uncertain ? 'Chưa xác minh được kết quả' : 'Chưa ghi nhận thay đổi', empty(uncertain ? 'Tải lại để kiểm tra trạng thái trước khi thao tác tiếp. Finora không tự gửi lại yêu cầu.' : errorCopy(error)) + button('Tải lại', 'reload'))}</div>`,
        );
        main.focus();
      }
    } finally {
      if (token === seq) {
        main.inert = false;
        locked = false;
      }
    }
  }
  let confirmAction;
  function confirm(title, copy, action, label, reason = false) {
    confirmAction = action;
    dialog.innerHTML = `<form><h2 id="ow-dialog-title">${esc(title)}</h2><p>${esc(copy)}</p>${reason ? `<label class="ow-field">${reason === true ? 'Lý do trả lại' : esc(reason)}<textarea required maxlength="400" name="note" rows="3"></textarea></label>` : ''}<div class="ow-actions">${button('Quay lại', 'cancel')}<button class="ow-btn primary">${esc(label)}</button></div></form>`;
    dialog.showModal();
    dialog.querySelector('[data-ow="cancel"]').focus();
  }
  dialog.addEventListener('click', (event) => {
    if (event.target.closest('[data-ow="cancel"]')) dialog.close();
  });
  dialog.addEventListener('submit', (event) => {
    event.preventDefault();
    const note = new FormData(event.target).get('note')?.trim() || '';
    if (event.target.elements.note && !note) {
      event.target.elements.note.setCustomValidity('Nhập lý do để kế toán xem lại.');
      event.target.reportValidity();
      return;
    }
    dialog.close();
    confirmAction(note);
  });
  dialog.addEventListener('input', (event) => event.target.setCustomValidity?.(''));
  main.addEventListener('click', (event) => {
    const el = event.target.closest('[data-ow]');
    if (!el || locked) return;
    const action = el.dataset.ow;
    if (action === 'reload') {
      notice = '';
      load('content');
      return;
    }
    if (!model) return;
    if (action === 'seen-suggestion' && route === 'owner-prevention' && !preview()) {
      const entry = model.recs.suggestions?.find(s => s.id === el.dataset.suggestSeen);
      if (entry?.sent && !entry.sent.seen_at) {
        write(() => api.acknowledgeSuggestion(merchant(), model.recs.release_id, entry.id),
          'Đã báo cho kế toán biết bạn đã xem. Chưa áp dụng thay đổi.');
      }
      return;
    }
    if (action === 'credit-source' && route === 'owner' && !preview()) {
      const tx = model.bank_credits?.items[Number(el.dataset.index)];
      if (!tx?.editable) return;
      const shop = directory.find(row => row.id === tx.merchant_id);
      if (!shop || (scope && scope !== tx.merchant_id)) return;
      const funding = tx.source === 'unidentified_credit';
      const source = funding ? 'owner_funding' : 'unidentified_credit';
      const title = funding ? 'Xác nhận tiền chủ tự nộp?' : 'Đưa về nhóm chưa rõ nguồn?';
      confirm(title, `${shop.name} · ${tx.statement_id} · ${money(tx.amount_vnd)}. Chỉ cập nhật ghi chú trên sao kê. Doanh thu và sổ kế toán giữ nguyên.`,
        async () => {
          await write(() => api.classifyCredit(tx.merchant_id, tx.statement_id, {
            release_id: tx.release_id, expected_version: tx.version, source,
          }), 'Đã ghi nhận nguồn tiền của ' + tx.statement_id + '.');
          const report = main.querySelector('.ow-statement');
          if (report && route === 'owner' && model?.bank_credits) {
            report.open = true;
            report.querySelector('summary').focus();
          }
        }, 'Xác nhận');
      return;
    }
    if (action === 'order' && route === 'owner-prevention') {
      toolbar.relatedOrders(merchant(), null, el.dataset.order);
      return;
    }
    if (action === 'related' && route === 'owner') {
      const { shop, cause, channel, title } = el.dataset;
      if (model.stores.some(item => item.id === shop)) {
        toolbar.relatedOrders(shop, preview() ? null : { cause, channel, title });
      }
      return;
    }
    if (action === 'amendment' && route === 'owner-approvals') {
      const item = model.amendments?.[Number(el.dataset.index)], decision = el.dataset.decision;
      if (!decisionsFor(item).includes(decision) || item.proposed_by === actor) return;
      const [label, effect, message] = amendmentDecisions[decision];
      const context = `${item.store_name} · ${item.contract_id} · ${item.document} · ${item.reference} · Bản ${item.version}`;
      confirm(
        `${label}${decision === 'approve' ? '' : ' phụ lục'}?`, `${context}. ${effect}`,
        note => write(() => api.decideAmendment(item.merchant_id, item.agreement_id, {
          version: item.version, decision, note,
        }), message),
        label, decision === 'approve' ? false : `Lý do ${label.toLowerCase()} (bỏ thông tin cá nhân)`,
      );
      return;
    }
    if (action === 'store-flow' && route === 'owner-stores') {
      scope = merchant();
      syncQuery();
      location.hash = 'owner';
      return;
    }

    if (action === 'review') {
      reviewTarget = { ...el.dataset };
      location.hash = 'owner-approvals';
      return;
    }
    if (action === 'shop' || action === 'all') {
      changeStore(action === 'all' ? '' : el.dataset.key);
    }
    if (action === 'channel') {
      location.hash = 'owner-prevention/' + encodeURIComponent(model.metrics.channels[Number(el.dataset.index)].channel) + '/plan';
      return;
    }

    if (action === 'case') {
      if (el.getAttribute('aria-pressed') === 'true') return;
      notice = '';
      caseIndex = Number(el.dataset.index);
      display();
      main.querySelector('.ow-split > .ow-stack:last-child')?.classList.add('detail-enter');
      main.querySelector('.ow-entry.chosen')?.focus({ preventScroll: true });
      if (matchMedia('(max-width: 760px)').matches)
        main.querySelector('.ow-split > .ow-stack:last-child')?.scrollIntoView({ block: 'start' });
    }
    if (action === 'reject') {
      const item = model.items[caseIndex];
      confirm(
        'Từ chối phiên bản này?',
        `${item.store_name} · ${item.title} · Bản ${item.proposal_version} · ${money(item.amount_vnd)}${amountBasis(item)}. Finora ghi nhận lý do để kế toán xem lại. Đề xuất này sẽ không được bàn giao.`,
        (note) => write(() => api.approve(item.merchant_id, item.case_key, {
          proposal_id: item.proposal_id,
          proposal_version: item.proposal_version,
          decision: 'reject',
          note,
        }), 'Đã từ chối phiên bản này và ghi nhận lý do.'),
        'Xác nhận từ chối',
        true,
      );
    }
    if (action === 'approve') {
      const item = model.items[caseIndex];
      if (held(item)) return;
      confirm(
        'Duyệt và bàn giao mô phỏng?',
        `${item.store_name} · ${item.title} · Bản ${item.proposal_version}. Giá trị ${money(item.amount_vnd)}${amountBasis(item)}. ${refundSummary(item)} ${approvalReason(item)} Bạn ký bước 2 và bàn giao mô phỏng. Finora không gửi hồ sơ hay chuyển tiền thật.`,
        () =>
          write(async () => {
            await api.approve(item.merchant_id, item.case_key, {
              proposal_id: item.proposal_id,
              proposal_version: item.proposal_version,
              decision: 'approve',
              note: '',
            });
            try {
              await api.handoff(item.merchant_id, item.case_key, {
                proposal_id: item.proposal_id,
                version: item.proposal_version,
              });
            } catch (error) {
              throw Object.assign(new Error('handoff_unconfirmed'), { cause: error });
            }
          }, 'Đã ký bước 2 và bàn giao mô phỏng. Chưa ghi nhận tiền về hoặc hoàn tiền.'),
        'Duyệt và bàn giao',
      );
    }
    if (action === 'consent-preview') {
      const mid = merchant(), token = seq, item = model.purposes[Number(el.dataset.index)];
      const output = el.nextElementSibling;
      const body = { purpose: item.purpose, expected_version: item.version, release_id: model.release_id };
      const current = () => token === seq && mid === merchant() && el.isConnected && !locked;
      el.disabled = true;
      output.textContent = 'Đang kiểm tra quyền…';
      api.previewConsent(mid, body).then(data => {
        if (!current()) return;
        if (data.merchant_id !== mid || data.purpose !== item.purpose || data.version !== item.version ||
            data.release_id !== body.release_id || data.shared !== false) throw new Error('stale_version');
        output.textContent = `Mã cửa hàng, ngày chốt (${data.as_of.slice(0, 10)}) và doanh thu đã xác minh. Chỉ xem tên trường, chưa chia sẻ với ngân hàng.`;
      }).catch(error => {
        if (current()) output.textContent = error.message === 'consent_required'
          ? 'Quyền chưa được cấp hoặc đã thu hồi.' : 'Hãy tải lại để kiểm tra quyền và bản chốt.';
      }).finally(() => { el.disabled = false; });
      return;
    }
    if (action === 'permission') {
      const item = model.purposes[Number(el.dataset.index)],
        on = item.record && !item.record.revoked_at,
        mid = merchant(),
        shop = directory.find((row) => row.id === mid).name;
      confirm(
        on ? 'Thu hồi quyền sử dụng dữ liệu?' : 'Cấp quyền sử dụng dữ liệu?',
        `${shop} · ${purposeNames[item.purpose]}. ${on ? 'Finora sẽ ngừng sử dụng dữ liệu cho mục đích này. Lịch sử vẫn được giữ.' : purposeCopy[item.purpose]}`,
        () =>
          write(
            () =>
              api.setConsent(mid, {
                purpose: item.purpose,
                action: on ? 'revoke' : 'grant',
                expected_version: item.version,
              }),
            on ? 'Đã thu hồi quyền.' : 'Đã ghi nhận đồng ý.',
          ),
        on ? 'Xác nhận thu hồi' : 'Tôi đồng ý cấp quyền',
      );
    }
  });
  document.addEventListener('change', (event) => {
    const el = event.target;
    if (route === 'owner-prevention' && model && el.matches('#ow-strategy [name=decision]')) {
      const metric = currentChannel();
      const item = model.recs.items.find(row => row.channel === metric.channel);
      const shop = directory.find(row => row.id === merchant())?.name;
      const plan = main.querySelector('#oc-trial');
      if (plan) plan.innerHTML = trialPlan(item, metric.label, shop, model.metrics, el.value);
      return;
    }
    if (!['ow-period', 'ow-shop'].includes(el.id)) return;
    if (el.id === 'ow-period') period = el.value;
    else {
      scope = el.value;
      caseIndex = 0;
      channelKey = '';
    }
    notice = '';
    syncQuery();
    load(el.id);
  });
  main.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!model || locked || route !== 'owner-prevention') return;
    const form = event.target,
      values = new FormData(form),
      mid = merchant(),
      channel = currentChannel().channel,
      item = model.recs.items.find((row) => row.channel === channel),
      expected_version = model.recs.version;

    if (form.id === 'ow-context') {
      const answers = {};
      item.questions.forEach((question, idx) => {
        const value = values.get(`answer-${idx}`);
        if (value !== null && value !== '' && question.choices[value].value !== question.answer)
          answers[question.field] = question.choices[value].value;
      });
      if (!Object.keys(answers).length) {
        const select = form.querySelector('select');
        if (select) {
          select.setCustomValidity('Chọn câu trả lời mới trước khi cập nhật.');
          select.reportValidity();
          select.setCustomValidity('');
        }
        return;
      }
      write(
        () => api.context(mid, { expected_version, answers: { [channel]: answers } }),
        'Đã cập nhật câu trả lời và tải lại đề xuất.',
      );
    }
    if (form.id === 'ow-strategy')
      write(
        () => api.select(mid, { expected_version, channel, decision: values.get('decision') }),
        'Đã lưu chiến lược. Kênh thu thực tế không thay đổi.',
      );
  });
  main.addEventListener('input', event => {
    const form = event.target.closest('form[data-quote]');
    if (!form || !model || route !== 'owner-prevention') return;
    const rail = currentChannel().rails[Number(form.dataset.quote)];
    const values = Object.fromEntries(new FormData(form));
    form.querySelector('output').textContent = quoteResult(compareQuote(rail, values));
  });
  const currentSeries = bindDashboard(main, () => model);
  bindWork(main, id => {
    scope = id;
    syncQuery();
    renderChrome();
  });
  if (extendedTools) mountPlanner(main, () => model);
  window.Finora.components.storePicker.bindStorePicker();
  window.addEventListener('hashchange', navigate);
  navigate();
}
