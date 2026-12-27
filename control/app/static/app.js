/* Kaggle Control dashboard — vanilla JS, polls /api/state */
(() => {
  'use strict';

  const TOKEN_KEY = 'kc_dashboard_token';
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const S = {
    token: localStorage.getItem(TOKEN_KEY) || '',
    data: null,
    timer: null,
    fetching: false,
    sig: {},
    accountsShown: false,
  };

  const KG_LABEL = {
    queued: 'في الانتظار', running: 'قيد التشغيل', complete: 'مكتمل', error: 'فشل آخر تشغيل',
    cancelAcknowledged: 'ملغى', cancelRequested: 'إلغاء قيد التنفيذ', newScript: 'جديد',
    auth_error: 'مفتاح مرفوض', not_found: 'غير موجود', unknown: 'غير معروف',
  };
  const KG_TONE = {
    queued: 'status-queued', running: 'status-running', complete: 'status-complete',
    error: 'status-error', cancelAcknowledged: 'status-cancel', cancelRequested: 'status-cancel',
    auth_error: 'status-error', not_found: 'status-warn', unknown: 'status-unknown',
  };
  const KG_HINT = {
    queued: 'آخر تشغيل للـ Notebook في طابور Kaggle',
    running: 'آخر تشغيل للـ Notebook يعمل الآن على Kaggle',
    complete: 'آخر تشغيل للـ Notebook اكتمل بنجاح على Kaggle',
    error: 'آخر تشغيل للـ Notebook على Kaggle انتهى بخطأ',
    cancelAcknowledged: 'تم إلغاء آخر تشغيل للـ Notebook',
    cancelRequested: 'إلغاء آخر تشغيل للـ Notebook قيد التنفيذ',
    auth_error: 'Kaggle رفض مفتاح الحساب (KGAT)',
    not_found: 'لم يُعثر على الـ Notebook لهذا الحساب',
    unknown: 'لم تُقرأ حالة الـ Notebook من Kaggle بعد',
  };
  const REASON_LABEL = { auto: 'تلقائي', sticky: 'مثبّت (تلقائي)', preferred: 'حساب مفضّل', failover: 'تحويل تلقائي' };

  // ------------------------------------------------------------- utilities
  function esc(v) {
    return String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  function fmtNum(n) { return Number(n || 0).toLocaleString('en-US'); }
  function fmtTime(ts) {
    if (!ts) return '—';
    return new Date(ts * 1000).toLocaleTimeString('en-GB', { hour12: false });
  }
  function fmtIso(iso) {
    if (!iso) return '—';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '—';
    return d.toLocaleString('en-GB', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
  }
  function fmtMs(ms) {
    if (ms == null) return '—';
    return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
  }
  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    if (!ok) throw new Error('copy failed');
  }
  function toast(msg, kind = 'info') {
    if (kind === 'err') console.error('[toast]', msg);
    const el = document.createElement('div');
    el.className = `toast toast-${kind}`;
    el.textContent = msg;
    $('#toasts').appendChild(el);
    setTimeout(() => {
      el.classList.add('out');
      setTimeout(() => el.remove(), 320);
    }, 3400);
  }
  // Update the DOM only when the content really changed (no flicker on each poll).
  function setHTML(el, key, html) {
    if (S.sig[key] === html) return false;
    S.sig[key] = html;
    el.innerHTML = html;
    return true;
  }
  function setText(el, key, text) {
    if (S.sig[key] === text) return;
    S.sig[key] = text;
    el.textContent = text;
  }

  // ------------------------------------------------------------------ API
  async function api(path, options = {}) {
    const opts = { method: options.method || 'GET', headers: {} };
    if (S.token) opts.headers.Authorization = `Bearer ${S.token}`;
    if (options.body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(options.body);
    }
    const res = await fetch(path, opts);
    let data = null;
    try { data = await res.json(); } catch (_) { /* ignore */ }
    if (res.status === 401 && path !== '/api/auth') {
      logout();
      throw new Error('انتهت صلاحية الدخول');
    }
    if (!res.ok) {
      const msg = (data && (data.detail || (data.error && data.error.message))) || `HTTP ${res.status}`;
      throw new Error(msg);
    }
    return data;
  }
  async function verifyToken(token) {
    try {
      const res = await fetch('/api/auth', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token }),
      });
      return res.ok;
    } catch (_) {
      return false;
    }
  }

  // ------------------------------------------------------------ auth / boot
  function showGate(errorMsg) {
    $('#app').classList.add('hidden');
    $('#auth-gate').classList.remove('hidden');
    const err = $('#auth-error');
    if (errorMsg) { err.textContent = errorMsg; err.classList.remove('hidden'); }
    else { err.classList.add('hidden'); }
    setTimeout(() => { const inp = $('#auth-token'); if (inp) inp.focus(); }, 40);
  }
  function logout() {
    if (S.timer) { clearInterval(S.timer); S.timer = null; }
    localStorage.removeItem(TOKEN_KEY);
    S.token = '';
    S.data = null;
    S.fetching = false;
    S.sig = {};
    S.accountsShown = false;
    showGate();
  }
  function startApp() {
    $('#auth-gate').classList.add('hidden');
    $('#app').classList.remove('hidden');
    loadState();
    if (S.timer) clearInterval(S.timer);
    S.timer = setInterval(() => { if (!document.hidden) loadState(); }, 2500);
  }

  // --------------------------------------------------------------- state
  async function loadState() {
    if (S.fetching) return;
    S.fetching = true;
    try {
      S.data = await api('/api/state');
      setOnline(true);
      render();
    } catch (e) {
      if (S.token) setOnline(false);
    } finally {
      S.fetching = false;
    }
  }
  function setOnline(ok) {
    const pill = $('#conn-pill');
    pill.classList.toggle('pill-live', ok);
    pill.classList.toggle('pill-off', !ok);
    $('#conn-text').textContent = ok ? 'الخادم متصل' : 'انقطع الاتصال';
  }

  // -------------------------------------------------------------- render
  function render() {
    const d = S.data;
    if (!d) return;
    setText($('#api-base'), 'api-base', d.api_base_url || '—');
    setText($('#active-name'), 'active-name', d.active ? d.active.username : 'لا يوجد وكيل جاهز');
    setText($('#active-model'), 'active-model', d.active ? (d.active.model || '—') : '—');
    setText($('#active-reason'), 'active-reason', d.active ? (REASON_LABEL[d.active.reason] || d.active.reason) : '—');
    renderPolicy(d);
    renderPipeline(d);
    renderStats(d);
    renderAccounts(d);
    renderRequests(d);
    renderEvents(d);
  }

  function renderPolicy(d) {
    const chips = [`<button class="chip ${d.policy === 'auto' ? 'is-on' : ''}" data-policy="auto">تلقائي</button>`];
    d.accounts.forEach((a) => {
      chips.push(`<button class="chip ${d.policy === a.key ? 'is-on' : ''}" data-policy="${esc(a.key)}">تفضيل ${esc(a.username)}</button>`);
    });
    setHTML($('#policy-chips'), 'policy', chips.join(''));
  }

  function renderPipeline(d) {
    const nodes = d.accounts.map((a) => {
      const ready = !!(a.agent && a.agent.ready);
      const dot = ready ? 'dot-ok' : 'dot-off';
      return `<div class="pipe-node ${a.is_active ? 'is-active' : ''}">
          <span class="pipe-dot ${dot}"></span>
          <div><b>${esc(a.username)}</b><small>${ready ? 'وكيل جاهز' : 'غير متصل'}</small></div>
        </div>`;
    }).join('');
    const host = (d.public_url || '').replace(/^https?:\/\//, '');
    setHTML($('#pipeline'), 'pipeline', `<div class="pipe-group">${nodes}</div>`
      + '<span class="pipe-arrow">←</span>'
      + '<div class="pipe-hub"><div><b>VPS Relay</b><small>توجيه + تحويل تلقائي</small></div></div>'
      + '<span class="pipe-arrow">←</span>'
      + `<div class="pipe-link"><span class="link-dot"></span><div><b>رابط ثابت</b><small>${esc(host)}</small></div></div>`);
  }

  function renderStats(d) {
    const t = d.totals || {};
    const total = d.accounts.length || 1;
    setHTML($('#stats'), 'stats', `
      <span class="stat-pill">وكلاء جاهزون <b>${fmtNum(t.ready_agents || 0)}/${fmtNum(total)}</b></span>
      <span class="stat-pill">طلبات <b>${fmtNum(t.requests || 0)}</b></span>
      <span class="stat-pill">تحويلات تلقائية <b>${fmtNum(t.failovers || 0)}</b></span>`);
  }

  function renderAccounts(d) {
    const wrap = $('#accounts');
    setText($('#acc-count'), 'acc-count', fmtNum(d.accounts.length));
    if (!d.accounts.length) {
      setHTML(wrap, 'accounts', '<div class="card empty">لا توجد حسابات مهيأة. أضف بيانات الحسابات في ملف <code dir="ltr">.env</code> على الخادم.</div>');
      return;
    }
    const html = d.accounts.map((a) => accountCard(a, d)).join('');
    if (!setHTML(wrap, 'accounts', html)) return;
    // Keep the intro animation for the first paint only, not on later updates.
    if (S.accountsShown) wrap.querySelectorAll('.account-card').forEach((el) => { el.style.animation = 'none'; });
    S.accountsShown = true;
  }

  function accountCard(a, d) {
    const kg = a.kaggle || {};
    const ag = a.agent || {};
    const key = esc(a.key);
    const kgStatus = kg.kernel_status || 'unknown';
    const kgLabel = KG_LABEL[kgStatus] || kgStatus;
    const kgTone = KG_TONE[kgStatus] || 'status-unknown';
    const kgHint = KG_HINT[kgStatus] || KG_HINT.unknown;
    const kgWhen = kg.last_run_time
      ? `آخر تشغيل: <bdi dir="ltr">${esc(fmtIso(kg.last_run_time))}</bdi>`
      : (kg.checked_at ? `آخر فحص: <bdi dir="ltr">${esc(fmtTime(kg.checked_at))}</bdi>` : '—');
    const agentTone = ag.connected ? (ag.ready ? 'st-ok' : 'st-warn') : 'st-off';
    const agentLabel = ag.connected ? (ag.ready ? 'متصل وجاهز' : 'متصل — غير جاهز') : 'غير متصل';
    const lastReq = (d.request_log || []).find((r) => r.account_key === a.key);

    const kgErrText = kg.error || kg.failure_message
      || (kgStatus === 'error' ? 'آخر تشغيل للـ Notebook على Kaggle انتهى بخطأ بدون تفاصيل إضافية. افتح الـ Notebook على Kaggle لمراجعة السجل.' : '');
    const kgErr = kgErrText ? `<div class="error-box">${esc(kgErrText)}</div>` : '';

    return `
    <article class="account-card ${a.is_active ? 'is-active' : ''}" data-key="${key}">
      <header class="acc-head">
        <div class="acc-id">
          <div class="avatar">${esc((a.username || '?').slice(0, 1).toUpperCase())}</div>
          <div>
            <h3>${esc(a.username)}</h3>
            <a href="${esc(a.notebook_url)}" target="_blank" rel="noopener" title="فتح الـ Notebook في Kaggle">فتح في Kaggle ↗</a>
          </div>
        </div>
        <div class="badges">
          ${a.is_active ? '<span class="badge badge-active">يستقبل الطلبات</span>' : ''}
          ${a.is_preferred ? '<span class="badge badge-pref">مفضّل</span>' : ''}
        </div>
      </header>

      <div class="acc-status-grid">
        <div class="status-tile${kgStatus === 'error' ? ' tile-err' : ''}" title="${esc(kgHint)}">
          <span class="tile-label">حالة Kaggle (API)</span>
          <div class="tile-value"><span class="badge ${kgTone}">${esc(kgLabel)}</span></div>
          <span class="tile-sub">${kgWhen}</span>
        </div>
        <div class="status-tile">
          <span class="tile-label">وكيل الـ Notebook</span>
          <div class="tile-value"><span class="badge ${agentTone}">${esc(agentLabel)}</span></div>
          <span class="tile-sub">${ag.connected
            ? `${esc(ag.model || '—')}${ag.num_ctx ? ` • سياق ${esc(fmtNum(ag.num_ctx))}` : ''}`
            : (ag.model ? `آخر نموذج: ${esc(ag.model)}` : 'شغّل الخلايا حتى خلية وكيل VPS')}</span>
        </div>
      </div>

      <div class="acc-body">
        <div>
          <div class="details">
            <div class="detail-row"><span>آخر طلب عبر الرابط</span><span class="muted">${lastReq ? `<bdi dir="ltr">${esc(fmtTime(lastReq.ts))} • ${esc(lastReq.status)}</bdi>` : '—'}</span></div>
            <div class="detail-row"><span>طلبات الوكيل</span><span>${esc(fmtNum(ag.requests || 0))}</span></div>
          </div>
          ${kgErr}
        </div>
      </div>

      <div class="acc-actions">
        <button class="btn btn-success btn-sm" data-act="run_all" data-key="${key}" ${a.slug ? '' : 'disabled'} title="تشغيل الكل عبر API">▶ تشغيل الكل</button>
        <button class="btn btn-danger btn-sm" data-act="stop" data-key="${key}" title="إيقاف جلسة الـ Notebook">■ إيقاف</button>
        ${a.is_preferred ? '' : `<button class="btn btn-ghost btn-sm" data-act="prefer" data-key="${key}">تفضيل الحساب</button>`}
      </div>
    </article>`;
  }

  function renderRequests(d) {
    const log = d.request_log || [];
    setText($('#req-summary'), 'req-summary', log.length ? `${log.length} طلب حديث` : '');
    if (!log.length) {
      setHTML($('#req-body'), 'req-body', '<tr><td class="table-empty" colspan="5">لا توجد طلبات بعد — جرّب <code dir="ltr">/v1/models</code> عبر الرابط الثابت.</td></tr>');
      return;
    }
    const html = log.map((r) => {
      const ok = r.status >= 200 && r.status < 300 && !r.error;
      const path = String(r.path || '').replace('/v1', '').slice(0, 42) || '/';
      return `<tr>
        <td class="mono">${esc(fmtTime(r.ts))}</td>
        <td class="mono" title="${esc(r.path)}">${esc(path)}</td>
        <td>${esc(r.username)}</td>
        <td><span class="code-chip ${ok ? 'ok' : 'bad'}">${esc(r.status)}</span>${r.failover ? '<span class="fo-tag">تحويل</span>' : ''}</td>
        <td class="mono">${esc(fmtMs(r.ms))}</td>
      </tr>`;
    }).join('');
    setHTML($('#req-body'), 'req-body', html);
  }

  function renderEvents(d) {
    const list = d.events || [];
    if (!list.length) {
      setHTML($('#events'), 'events', '<li class="events-empty">لا توجد أحداث بعد</li>');
      return;
    }
    const html = list.slice(0, 40).map((e) => `
      <li>
        <span class="ev-dot ev-${esc(e.level || 'info')}"></span>
        <span class="ev-msg">${esc(e.message)}</span>
        <span class="ev-time">${esc(fmtTime(e.ts))}</span>
      </li>`).join('');
    setHTML($('#events'), 'events', html);
  }

  // -------------------------------------------------------------- actions
  function findAccount(key) {
    return S.data && S.data.accounts.find((a) => a.key === key);
  }
  async function act(actName, key) {
    if (actName === 'prefer') {
      await api('/api/policy', { method: 'POST', body: { policy: key } });
      toast(`تم تفضيل الحساب ${key}`, 'ok');
      await loadState();
      return;
    }
    if (actName === 'run_all') {
      toast('جاري تشغيل الـ notebook كاملاً عبر Kaggle API (Save & Run All)…', 'info');
      try {
        const res = await api(`/api/accounts/${encodeURIComponent(key)}/run_all`, { method: 'POST' });
        toast(res.message || (res.ok ? 'تم' : 'فشل'), res.ok ? 'ok' : 'err');
      } catch (err) {
        toast(err.message || 'فشل التشغيل', 'err');
      }
      await loadState();
      return;
    }
    if (actName === 'stop') {
      toast('جاري إيقاف جلسة الـ notebook…', 'info');
      try {
        const res = await api(`/api/accounts/${encodeURIComponent(key)}/stop`, { method: 'POST' });
        toast(res.message || (res.ok ? 'تم الإيقاف' : 'تعذر الإيقاف'), res.ok ? 'ok' : 'err');
      } catch (err) {
        toast(err.message || 'فشل الإيقاف', 'err');
      }
      await loadState();
      return;
    }
  }

  // ---------------------------------------------------------------- events
  function bind() {
    $('#auth-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const token = ($('#auth-token').value || '').trim();
      if (!token) return;
      const btn = $('#auth-submit');
      btn.disabled = true;
      btn.textContent = 'جاري التحقق…';
      const ok = await verifyToken(token);
      btn.disabled = false;
      btn.textContent = 'دخول إلى اللوحة';
      if (!ok) { showGate('رمز الدخول غير صحيح. تحقق من DASHBOARD_TOKEN في ملف .env'); return; }
      S.token = token;
      localStorage.setItem(TOKEN_KEY, token);
      $('#auth-token').value = '';
      startApp();
    });

    $('#accounts').addEventListener('click', async (e) => {
      const btn = e.target.closest('button[data-act]');
      if (!btn || btn.disabled) return;
      try { await act(btn.dataset.act, btn.dataset.key); }
      catch (err) { toast(err.message || 'فشل الإجراء', 'err'); }
    });

    $('#policy-chips').addEventListener('click', async (e) => {
      const btn = e.target.closest('button[data-policy]');
      if (!btn) return;
      try {
        const policy = btn.dataset.policy;
        await api('/api/policy', { method: 'POST', body: { policy } });
        toast(policy === 'auto' ? 'سياسة التوجيه: تلقائي' : `تم تفضيل الحساب ${policy}`, 'ok');
        await loadState();
      } catch (err) { toast(err.message, 'err'); }
    });

    $('#btn-copy-url').addEventListener('click', async () => {
      try {
        await copyText($('#api-base').textContent.trim());
        toast('تم نسخ رابط الـ API', 'ok');
      } catch (_) { toast('تعذر النسخ', 'err'); }
    });

    $('#btn-refresh').addEventListener('click', async () => {
      const btn = $('#btn-refresh');
      btn.classList.add('spinning');
      try {
        await api('/api/refresh', { method: 'POST' });
        await loadState();
        toast('تم تحديث حالة الحسابات من Kaggle', 'ok');
      } catch (err) { toast(err.message, 'err'); }
      setTimeout(() => btn.classList.remove('spinning'), 600);
    });

    $('#btn-logout').addEventListener('click', () => logout());

    document.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-copy]');
      if (!btn) return;
      try { await copyText(btn.dataset.copy); toast('تم النسخ', 'ok'); }
      catch (_) { toast('تعذر النسخ', 'err'); }
    });

    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && S.token) loadState();
    });
  }

  async function init() {
    bind();
    let initial = (window.DASHBOARD_TOKEN || '').trim() || S.token;
    if (initial && await verifyToken(initial)) {
      S.token = initial;
      try { localStorage.setItem(TOKEN_KEY, initial); } catch (_) {}
      startApp();
    }
    else { if (S.token) localStorage.removeItem(TOKEN_KEY); S.token = ''; showGate(); }
  }

  init();
})();
