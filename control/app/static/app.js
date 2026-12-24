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
    shots: {},
    shotUrls: {},
    modalKeyHandler: null,
  };

  const KG_LABEL = {
    queued: 'في الانتظار', running: 'قيد التشغيل', complete: 'مكتمل', error: 'خطأ',
    cancelAcknowledged: 'ملغى', cancelRequested: 'إلغاء قيد التنفيذ', newScript: 'جديد',
    auth_error: 'مفتاح مرفوض', not_found: 'غير موجود', unknown: 'غير معروف',
  };
  const KG_TONE = {
    queued: 'status-queued', running: 'status-running', complete: 'status-complete',
    error: 'status-error', cancelAcknowledged: 'status-cancel', cancelRequested: 'status-cancel',
    auth_error: 'status-error', not_found: 'status-warn', unknown: 'status-unknown',
  };
  const KEEPER_LABEL = {
    stopped: 'متوقف', starting: 'جاري التشغيل', loading: 'جاري فتح الصفحة',
    login_required: 'يتطلب تسجيل الدخول', editor_ready: 'جاهز — اضغط تشغيل الكل',
    queued: 'في الانتظار', running: 'قيد التشغيل', error: 'خطأ في المراقب',
  };
  const KEEPER_TONE = {
    stopped: 'st-off', starting: 'st-warn', loading: 'st-warn', login_required: 'st-err',
    editor_ready: 'st-info', queued: 'st-warn', running: 'st-ok', error: 'st-err',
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
    const el = document.createElement('div');
    el.className = `toast toast-${kind}`;
    el.textContent = msg;
    $('#toasts').appendChild(el);
    setTimeout(() => {
      el.classList.add('out');
      setTimeout(() => el.remove(), 320);
    }, 3400);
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
    S.shots = {};
    Object.values(S.shotUrls).forEach((u) => URL.revokeObjectURL(u));
    S.shotUrls = {};
    closeModal();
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
    $('#api-base').textContent = d.api_base_url || '—';
    $('#active-name').textContent = d.active ? d.active.username : 'لا يوجد وكيل جاهز';
    $('#active-model').textContent = d.active ? (d.active.model || '—') : '—';
    $('#active-reason').textContent = d.active ? (REASON_LABEL[d.active.reason] || d.active.reason) : '—';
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
    $('#policy-chips').innerHTML = chips.join('');
  }

  function renderPipeline(d) {
    const nodes = d.accounts.map((a) => {
      const ready = !!(a.agent && a.agent.ready);
      const waiting = a.keeper && (a.keeper.state === 'queued' || a.keeper.state === 'running');
      const dot = ready ? 'dot-ok' : (waiting ? 'dot-wait' : 'dot-off');
      return `<div class="pipe-node ${a.is_active ? 'is-active' : ''}">
          <span class="pipe-dot ${dot}"></span>
          <div><b>${esc(a.username)}</b><small>${ready ? 'وكيل جاهز' : (waiting ? 'جلسة على Kaggle' : 'غير متصل')}</small></div>
        </div>`;
    }).join('');
    const host = (d.public_url || '').replace(/^https?:\/\//, '');
    $('#pipeline').innerHTML = `<div class="pipe-group">${nodes}</div>`
      + '<span class="pipe-arrow">←</span>'
      + '<div class="pipe-hub"><div><b>VPS Relay</b><small>توجيه + تحويل تلقائي</small></div></div>'
      + '<span class="pipe-arrow">←</span>'
      + `<div class="pipe-link"><span class="link-dot"></span><div><b>رابط ثابت</b><small>${esc(host)}</small></div></div>`;
  }

  function renderStats(d) {
    const t = d.totals || {};
    const total = d.accounts.length || 1;
    $('#stats').innerHTML = `
      <span class="stat-pill">وكلاء جاهزون <b>${fmtNum(t.ready_agents || 0)}/${fmtNum(total)}</b></span>
      <span class="stat-pill">طلبات <b>${fmtNum(t.requests || 0)}</b></span>
      <span class="stat-pill">تحويلات تلقائية <b>${fmtNum(t.failovers || 0)}</b></span>`;
  }

  function renderAccounts(d) {
    const wrap = $('#accounts');
    $('#acc-count').textContent = fmtNum(d.accounts.length);
    if (!d.accounts.length) {
      wrap.innerHTML = '<div class="card empty">لا توجد حسابات مهيأة. أضف بيانات الحسابات في ملف <code>.env</code> على الخادم.</div>';
      return;
    }
    wrap.innerHTML = d.accounts.map((a) => accountCard(a, d)).join('');
    d.accounts.forEach((a) => {
      const img = wrap.querySelector(`img[data-shot="${a.key}"]`);
      if (img && S.shotUrls[a.key]) img.src = S.shotUrls[a.key];
      refreshShot(a);
    });
  }

  function accountCard(a, d) {
    const kg = a.kaggle || {};
    const ag = a.agent || {};
    const kp = a.keeper || {};
    const key = esc(a.key);
    const kgStatus = kg.kernel_status || 'unknown';
    const kgLabel = KG_LABEL[kgStatus] || kgStatus;
    const kgTone = KG_TONE[kgStatus] || 'status-unknown';
    const keeperTone = KEEPER_TONE[kp.state] || 'st-off';
    const keeperLabel = kp.state_label || KEEPER_LABEL[kp.state] || kp.state || '—';
    const running = !!kp.state && kp.state !== 'stopped';
    const agentTone = ag.connected ? (ag.ready ? 'st-ok' : 'st-warn') : 'st-off';
    const agentLabel = ag.connected ? (ag.ready ? 'متصل وجاهز' : 'متصل — غير جاهز') : 'غير متصل';
    const lastReq = (d.request_log || []).find((r) => r.account_key === a.key);
    const queueVisible = kp.queue_position != null || kp.state === 'queued';
    const shotUrl = S.shotUrls[a.key];

    let shotHtml;
    if (kp.has_screenshot) {
      shotHtml = shotUrl
        ? `<img data-shot="${key}" src="${shotUrl}" alt="لقطة شاشة ${esc(a.username)}">
           <button class="shot-zoom" data-act="shot" data-key="${key}">تكبير الصورة</button>`
        : '<div class="shot-placeholder"><span>جاري تحميل اللقطة…</span></div>';
    } else {
      shotHtml = '<div class="shot-placeholder"><span>لا توجد لقطة شاشة</span><small>شغّل مراقب الجلسة لعرض صفحة Kaggle هنا</small></div>';
    }

    const kgErr = kg.error ? `<div class="error-box">${esc(kg.error)}</div>` : '';
    const keeperErr = kp.last_error ? `<div class="error-box">${esc(kp.last_error)}</div>` : '';
    const queueNote = kp.state === 'queued' && kp.queue_position != null
      ? `الترتيب الحالي في طابور Kaggle`
      : esc(kp.note || 'في انتظار بدء الجلسة');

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
          ${kp.has_cookie ? '<span class="badge st-info badge-plain">كوكيز محفوظة</span>' : '<span class="badge st-warn badge-plain">بدون كوكيز</span>'}
        </div>
      </header>

      <div class="acc-status-grid">
        <div class="status-tile">
          <span class="tile-label">حالة Kaggle (API)</span>
          <div class="tile-value"><span class="badge ${kgTone}">${esc(kgLabel)}</span></div>
          <span class="tile-sub">${kg.last_run_time ? `آخر تشغيل: ${esc(fmtIso(kg.last_run_time))}` : (kg.checked_at ? `آخر فحص: ${esc(fmtTime(kg.checked_at))}` : '—')}</span>
        </div>
        <div class="status-tile">
          <span class="tile-label">وكيل الـ Notebook</span>
          <div class="tile-value"><span class="badge ${agentTone}">${agentLabel}</span></div>
          <span class="tile-sub">${ag.connected
            ? `${esc(ag.model || '—')}${ag.num_ctx ? ` • سياق ${esc(fmtNum(ag.num_ctx))}` : ''}`
            : (ag.model ? `آخر نموذج: ${esc(ag.model)}` : 'شغّل الخلايا حتى خلية وكيل VPS')}</span>
        </div>
        <div class="status-tile">
          <span class="tile-label">مراقب الجلسة (VPS)</span>
          <div class="tile-value"><span class="badge ${keeperTone}">${esc(keeperLabel)}</span></div>
          <span class="tile-sub">${kp.state === 'queued' && kp.queue_position != null ? `الترتيب: <b>${esc(fmtNum(kp.queue_position))}</b>` : esc(kp.note || '—')}</span>
        </div>
      </div>

      ${queueVisible ? `
      <div class="queue-banner">
        <div>
          <div class="qb-label">طابور Kaggle</div>
          <div class="qb-note">${queueNote}</div>
        </div>
        ${kp.queue_position != null ? `<div class="queue-num">#${esc(fmtNum(kp.queue_position))}</div>` : ''}
      </div>` : ''}

      <div class="acc-body">
        <div class="shot-box">${shotHtml}</div>
        <div>
          <div class="details">
            <div class="detail-row"><span>جلسة المراقب</span><span class="muted">${kp.updated_at ? esc(fmtTime(kp.updated_at)) : '—'}</span></div>
            <div class="detail-row"><span>آخر طلب عبر الرابط</span><span class="muted">${lastReq ? `${esc(fmtTime(lastReq.ts))} • ${esc(lastReq.status)}` : '—'}</span></div>
            <div class="detail-row"><span>طلبات الوكيل</span><span>${esc(fmtNum(ag.requests || 0))}</span></div>
            <div class="detail-row"><span>إجراء أخير</span><span class="muted">${kp.last_action ? `${esc(kp.last_action)} • ${esc(fmtTime(kp.last_action_at))}` : '—'}</span></div>
            ${kp.page_status ? `<div class="detail-row"><span>نص الصفحة</span><span class="muted small">${esc(kp.page_status.slice(0, 140))}</span></div>` : ''}
          </div>
          ${kgErr}
          ${keeperErr}
        </div>
      </div>

      <div class="acc-actions">
        ${running
          ? `<button class="btn btn-danger btn-sm" data-act="stop" data-key="${key}">إيقاف المراقب</button>`
          : `<button class="btn btn-primary btn-sm" data-act="start" data-key="${key}">تشغيل المراقب</button>`}
        <button class="btn btn-success btn-sm" data-act="run_all" data-key="${key}" ${running ? '' : 'disabled'} title="اضغط Run All داخل صفحة الـ Notebook">▶ تشغيل الكل</button>
        <button class="btn btn-sm" data-act="reload" data-key="${key}" ${running ? '' : 'disabled'}>تحديث الصفحة</button>
        <button class="btn btn-sm" data-act="cookies" data-key="${key}">كوكيز الدخول</button>
        <button class="btn btn-sm" data-act="setup" data-key="${key}">إعداد الـ Notebook</button>
        ${a.is_preferred ? '' : `<button class="btn btn-ghost btn-sm" data-act="prefer" data-key="${key}">تفضيل الحساب</button>`}
      </div>
    </article>`;
  }

  function refreshShot(a) {
    if (!a.keeper || !a.keeper.has_screenshot) return;
    const stamp = a.keeper.updated_at || 0;
    if (S.shots[a.key] === stamp) return;
    S.shots[a.key] = stamp;
    fetch(`/api/accounts/${encodeURIComponent(a.key)}/screenshot?t=${Date.now()}`, {
      headers: { Authorization: `Bearer ${S.token}` },
    })
      .then((r) => (r.ok ? r.blob() : null))
      .then((blob) => {
        if (!blob) return;
        const url = URL.createObjectURL(blob);
        const old = S.shotUrls[a.key];
        S.shotUrls[a.key] = url;
        const img = document.querySelector(`img[data-shot="${a.key}"]`);
        if (img) img.src = url;
        else if (S.data) renderAccounts(S.data);
        if (old) URL.revokeObjectURL(old);
      })
      .catch(() => { S.shots[a.key] = null; });
  }

  function renderRequests(d) {
    const log = d.request_log || [];
    const body = $('#req-body');
    $('#req-summary').textContent = log.length ? `${log.length} طلب حديث` : '';
    if (!log.length) {
      body.innerHTML = '<tr><td class="table-empty" colspan="5">لا توجد طلبات بعد — جرّب <code>/v1/models</code> عبر الرابط الثابت.</td></tr>';
      return;
    }
    body.innerHTML = log.map((r) => {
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
  }

  function renderEvents(d) {
    const list = d.events || [];
    const el = $('#events');
    if (!list.length) {
      el.innerHTML = '<li class="events-empty">لا توجد أحداث بعد</li>';
      return;
    }
    el.innerHTML = list.slice(0, 40).map((e) => `
      <li>
        <span class="ev-dot ev-${esc(e.level || 'info')}"></span>
        <span class="ev-msg">${esc(e.message)}</span>
        <span class="ev-time">${esc(fmtTime(e.ts))}</span>
      </li>`).join('');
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
    if (actName === 'cookies') { openCookieModal(findAccount(key)); return; }
    if (actName === 'setup') { await openSetupModal(findAccount(key)); return; }
    if (actName === 'shot') { openShotModal(findAccount(key)); return; }

    const hints = {
      start: 'جاري تشغيل مراقب الجلسة…',
      stop: 'جاري إيقاف المراقب…',
      run_all: 'جاري الضغط على Run All…',
      reload: 'جاري تحديث صفحة الـ notebook…',
    };
    if (hints[actName]) toast(hints[actName], 'info');
    const res = await api(`/api/accounts/${encodeURIComponent(key)}/keeper`, {
      method: 'POST',
      body: { action: actName },
    });
    toast(res.message || 'تم', res.ok ? 'ok' : 'err');
    await loadState();
  }

  // ---------------------------------------------------------------- modals
  function openModal(title, html) {
    $('#modal-title').textContent = title;
    $('#modal-body').innerHTML = html;
    $('#modal').classList.remove('hidden');
  }
  function closeModal() {
    $('#modal').classList.add('hidden');
    $('#modal-body').innerHTML = '';
  }

  function openCookieModal(acc) {
    if (!acc) return;
    const kp = acc.keeper || {};
    openModal(`كوكيز الدخول — ${acc.username}`, `
      <div class="modal-stack">
        <div class="notice ${kp.has_cookie ? 'notice-ok' : 'notice-warn'}">
          ${kp.has_cookie ? 'يوجد كوكيز محفوظة لهذا الحساب. يمكنك استبدالها بأخرى جديدة.' : 'لا توجد كوكيز محفوظة بعد — مراقب الجلسة لن يفتح الـ notebook قبل إضافتها.'}
        </div>
        <ol class="steps">
          <li>افتح <b>kaggle.com</b> في متصفحك وسجّل الدخول بنفس الحساب <b>${esc(acc.username)}</b>.</li>
          <li>اضغط <code>F12</code> ثم تبويب <code>Network</code> واختر أي طلب على <code>kaggle.com</code>.</li>
          <li>انسخ قيمة ترويسة <code>cookie</code> كاملة من <b>Request Headers</b>.</li>
          <li>الصقها هنا واضغط حفظ — سيُعاد تحميل صفحة الـ notebook تلقائياً.</li>
        </ol>
        <label class="field">
          <span>قيمة الكوكيز (تبقى على خادمك فقط)</span>
          <textarea id="cookie-input" class="field-input mono-input" rows="5" dir="ltr" placeholder="kaggle_session=...; ..." spellcheck="false"></textarea>
        </label>
        <div class="modal-actions">
          <button class="btn btn-primary" id="cookie-save">حفظ وتطبيق</button>
          <button class="btn btn-danger" id="cookie-clear">حذف الكوكيز</button>
        </div>
      </div>`);
    $('#cookie-save').onclick = async () => {
      const val = ($('#cookie-input').value || '').trim();
      if (!val) { toast('الصق قيمة الكوكيز أولاً', 'err'); return; }
      try {
        const r = await api(`/api/accounts/${encodeURIComponent(acc.key)}/cookies`, { method: 'POST', body: { cookie: val } });
        toast(r.message || 'تم الحفظ', 'ok');
        closeModal();
        await loadState();
      } catch (e) { toast(e.message, 'err'); }
    };
    $('#cookie-clear').onclick = async () => {
      try {
        const r = await api(`/api/accounts/${encodeURIComponent(acc.key)}/cookies`, { method: 'POST', body: { cookie: '' } });
        toast(r.message || 'تم الحذف', 'ok');
        closeModal();
        await loadState();
      } catch (e) { toast(e.message, 'err'); }
    };
  }

  async function openSetupModal(acc) {
    if (!acc) return;
    let cfg;
    try {
      cfg = await api(`/api/accounts/${encodeURIComponent(acc.key)}/agent-config`);
    } catch (e) { toast(e.message, 'err'); return; }
    openModal(`إعداد الـ Notebook — ${acc.username}`, `
      <div class="modal-stack">
        <p class="modal-text">كل حساب يستخدم توكن الوكيل الخاص به. أضف هذه القيم في إعدادات الـ Notebook على Kaggle:</p>
        <ol class="steps">
          <li>افتح الـ notebook: <a href="${esc(cfg.notebook_url)}" target="_blank" rel="noopener">${esc(acc.username)}/kaggle-api-server-kaggle ↗</a></li>
          <li>من قائمة الـ Notebook: <b>Add-ons → Secrets → Add secret</b>.</li>
          <li>الاسم (Label): <code>${esc(cfg.secret_name)}</code> — القيمة: التوكن أدناه، ثم فعّل <b>Attach to notebook</b>.</li>
          <li>حدّث كود الـ Notebook من المستودع ثم شغّل الخلايا بالترتيب (أو Run All).</li>
        </ol>
        <div class="copy-field">
          <span>عنوان WebSocket للوكيل</span>
          <div class="copy-row"><code dir="ltr">${esc(cfg.ws_url)}</code><button class="btn btn-sm" data-copy="${esc(cfg.ws_url)}">نسخ</button></div>
        </div>
        <div class="copy-field">
          <span>قيمة السر AGENT_TOKEN لهذا الحساب</span>
          <div class="copy-row"><code dir="ltr">${esc(cfg.token || '—')}</code><button class="btn btn-sm" ${cfg.token ? `data-copy="${esc(cfg.token)}"` : 'disabled'}>نسخ</button></div>
        </div>
        <div class="modal-actions"><button class="btn btn-primary" data-close="1">تم</button></div>
      </div>`);
  }

  function openShotModal(acc) {
    if (!acc) return;
    const url = S.shotUrls[acc.key];
    if (!url) { toast('لا توجد لقطة شاشة بعد', 'info'); return; }
    openModal(`لقطة شاشة — ${acc.username}`, `<img class="shot-full" src="${url}" alt="لقطة شاشة ${esc(acc.username)}">`);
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

    $('#modal').addEventListener('click', (e) => {
      if (e.target.closest('[data-close]')) closeModal();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeModal();
    });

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
    if (S.token && await verifyToken(S.token)) startApp();
    else { if (S.token) localStorage.removeItem(TOKEN_KEY); S.token = ''; showGate(); }
  }

  init();
})();
