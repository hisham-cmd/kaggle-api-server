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
    clockSkew: 0,
  };

  const KG_LABEL = {
    queued: 'في الانتظار', running: 'قيد التشغيل', complete: 'مكتمل', error: 'فشل آخر تشغيل',
    cancelacknowledged: 'ملغى', cancelrequested: 'إلغاء قيد التنفيذ', newscript: 'جديد',
    queuedstale: 'عالق في الطابور',
    auth_error: 'مفتاح مرفوض', not_found: 'غير موجود', unknown: 'غير معروف',
  };
  const KG_TONE = {
    queued: 'status-queued', running: 'status-running', complete: 'status-complete',
    error: 'status-error', cancelacknowledged: 'status-cancel', cancelrequested: 'status-cancel',
    queuedstale: 'status-warn',
    auth_error: 'status-error', not_found: 'status-warn', unknown: 'status-unknown',
  };
  const KG_HINT = {
    queued: 'آخر تشغيل للـ Notebook في طابور Kaggle',
    running: 'آخر تشغيل للـ Notebook يعمل الآن على Kaggle',
    complete: 'آخر تشغيل للـ Notebook اكتمل بنجاح على Kaggle',
    error: 'آخر تشغيل للـ Notebook على Kaggle انتهى بخطأ',
    cancelacknowledged: 'تم إلغاء آخر تشغيل للـ Notebook',
    cancelrequested: 'إلغاء آخر تشغيل للـ Notebook قيد التنفيذ',
    queuedstale: 'جلسة قديمة عالقة في طابور Kaggle منذ أكثر من 24 ساعة دون بدء — غالباً مهجورة، ويمكن تشغيل نسخة جديدة الآن',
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
  function fmtDur(sec) {
    if (sec == null || isNaN(sec)) return '—';
    sec = Math.max(0, Math.round(Number(sec)));
    const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600);
    const m = Math.floor((sec % 3600) / 60), s = sec % 60;
    if (d > 0) return `${d}ي ${h}س`;
    if (h > 0) return `${h}س ${String(m).padStart(2, '0')}د`;
    if (m > 0) return `${m}د ${String(s).padStart(2, '0')}ث`;
    return `${s}ث`;
  }
  function serverNow() { return Date.now() / 1000 - S.clockSkew; }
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
      if (S.data && S.data.now) S.clockSkew = Date.now() / 1000 - Number(S.data.now);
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
  function renderStateSync(d) {
    const el = $('#state-sync-text');
    if (!el) return;
    const s = (d && d.state_sync) || null;
    if (!s || !s.enabled) {
      el.textContent = 'الحفظ الدائم: غير متاح';
      return;
    }
    const lastOk = s.last_ok ? fmtTime(s.last_ok) : '—';
    el.textContent = `الحفظ الدائم: متصل${s.last_ok ? ' · آخر: ' + lastOk : ''}`;
  }

  // -------------------------------------------------------------- render
  function render() {
    const d = S.data;
    if (!d) return;
    renderStateSync(d);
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
    const kgWhenBase = kg.last_run_time
      ? `آخر تشغيل: <bdi dir="ltr">${esc(fmtIso(kg.last_run_time))}</bdi>`
      : (kg.checked_at ? `آخر فحص: <bdi dir="ltr">${esc(fmtTime(kg.checked_at))}</bdi>` : '—');
    const kgWhen = `${kgWhenBase}${kg.active_version ? ` • نسخة <bdi dir="ltr">${esc(kg.active_version)}</bdi>` : ''}`;
    const otherVersions = Array.isArray(kg.other_active_versions) ? kg.other_active_versions : [];
    const otherSessions = otherVersions.length
      ? `<div class="error-box">⚠️ توجد جلسات أخرى نشطة/في الانتظار لهذا الحساب: <bdi dir="ltr">${esc(otherVersions.join(', '))}</bdi>${kg.active_version ? ` (الجلسة المعروضة <bdi dir="ltr">${esc(kg.active_version)}</bdi>)` : ''} — أوقفها من صفحة Kaggle لتبقى جلسة واحدة فقط.</div>`
      : '';
    const agentTone = ag.connected ? (ag.ready ? 'st-ok' : 'st-warn') : 'st-off';
    const agentLabel = ag.connected ? (ag.ready ? 'متصل وجاهز' : 'متصل — غير جاهز') : 'غير متصل';
    const lastReq = (d.request_log || []).find((r) => r.account_key === a.key);

    const kgErrText = kg.error || kg.failure_message
      || (kgStatus === 'error' ? 'آخر تشغيل للـ Notebook على Kaggle انتهى بخطأ بدون تفاصيل إضافية. افتح الـ Notebook على Kaggle لمراجعة السجل.' : '');
    const kgErr = kgErrText ? `<div class="error-box">${esc(kgErrText)}</div>` : '';

    const nowS = serverNow();
    let timingHtml = '';
    if (kgStatus === 'queuedstale') {
      const staleVersions = Array.isArray(kg.stale_active_versions) ? kg.stale_active_versions : [];
      const staleTxt = staleVersions.length ? ` (نسخ: <bdi dir="ltr">${esc(staleVersions.join(', '))}</bdi>)` : '';
      timingHtml = `<span class="tile-sub timing-line">⏸ جلسة عالقة في طابور Kaggle منذ أكثر من 24 ساعة دون بدء${staleTxt} — غالباً لن تبدأ أبداً. يمكنك الآن الضغط على «تشغيل الكل» لإنشاء تشغيل جديد حقيقي، أو إيقافها من صفحة Kaggle أولاً.</span>`;
    } else if (kgStatus === 'queued' && kg.queue_since) {
      const elapsed = Math.max(0, nowS - Number(kg.queue_since));
      const est = Number(kg.queue_est_wait_seconds || 0);
      const remain = Math.max(0, est - elapsed);
      const sampleTxt = kg.queue_samples ? `بناءً على ${fmtNum(kg.queue_samples)} جلسة سابقة` : 'تقدير أولي';
      timingHtml = `<span class="tile-sub timing-line">⏳ في الانتظار منذ <bdi dir="ltr">${esc(fmtDur(elapsed))}</bdi> — متبقٍ تقديرياً <bdi dir="ltr"><b>~${esc(fmtDur(remain))}</b></bdi>${remain <= 0 ? '<br><span class="timing-note">تجاوز متوسط الانتظار — قد يبدأ في أي لحظة</span>' : ''}<br><span class="timing-note">${esc(sampleTxt)} · المتوسط ${esc(fmtDur(est))}</span></span>`;
    } else if (kgStatus === 'running' && kg.run_since) {
      const elapsed = Math.max(0, nowS - Number(kg.run_since));
      const limit = Number(kg.session_limit_seconds || 43200);
      const remain = Math.max(0, limit - elapsed);
      timingHtml = `<span class="tile-sub timing-line">⚙️ يعمل منذ <bdi dir="ltr">${esc(fmtDur(elapsed))}</bdi> — متبقٍ من حد الجلسة (12س) <bdi dir="ltr"><b>${esc(fmtDur(remain))}</b></bdi></span>`;
    }
    if (kg.queue_position != null && timingHtml) {
      const posLine = `الرقم في الطابور: <b>#${esc(fmtNum(kg.queue_position))}</b>`;
      timingHtml = `<span class="tile-sub timing-line">${posLine}</span>${timingHtml}`;
    }

    let quotaTile = '';
    if (kg.gpu_total_seconds != null) {
      const qTotal = Number(kg.gpu_total_seconds);
      const qUsed = Number(kg.gpu_used_seconds || 0);
      const qRes = Number(kg.gpu_reserved_seconds || 0);
      const qRemain = Math.max(0, qTotal - qUsed - qRes);
      const qPct = qTotal > 0 ? Math.min(100, Math.max(0, ((qUsed + qRes) / qTotal) * 100)) : 0;
      quotaTile = `
        <div class="status-tile" title="حصة GPU المجانية الأسبوعية من Kaggle">
          <span class="tile-label">حصة Kaggle المجانية (GPU)</span>
          <div class="tile-value"><span class="quota-main">متبقٍ <b>${esc(fmtDur(qRemain))}</b></span></div>
          <div class="quota-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${qPct.toFixed(0)}"><span style="width:${qPct.toFixed(1)}%"></span></div>
          <span class="tile-sub">مستخدم <bdi dir="ltr">${esc(fmtDur(qUsed))}</bdi> من <bdi dir="ltr">${esc(fmtDur(qTotal))}</bdi>${qRes > 0 ? ` • محجوز <bdi dir="ltr">${esc(fmtDur(qRes))}</bdi>` : ''}${kg.quota_refresh_time ? `<br>تتجدد الحصة: <bdi dir="ltr">${esc(fmtIso(kg.quota_refresh_time))}</bdi>` : ''}</span>
        </div>`;
    } else {
      quotaTile = `
        <div class="status-tile" title="حصة GPU المجانية الأسبوعية من Kaggle">
          <span class="tile-label">حصة Kaggle المجانية (GPU)</span>
          <div class="tile-value"><span class="badge status-unknown">غير متاحة</span></div>
          <span class="tile-sub">${esc(kg.quota_error || 'لم تُقرأ الحصة من Kaggle بعد')}</span>
        </div>`;
    }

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
          ${timingHtml}
        </div>
        <div class="status-tile">
          <span class="tile-label">وكيل الـ Notebook</span>
          <div class="tile-value"><span class="badge ${agentTone}">${esc(agentLabel)}</span></div>
          <span class="tile-sub">${ag.connected
            ? `${esc(ag.model || '—')}${ag.num_ctx ? ` • سياق ${esc(fmtNum(ag.num_ctx))}` : ''}`
            : (ag.model ? `آخر نموذج: ${esc(ag.model)}` : 'شغّل الخلايا حتى خلية وكيل VPS')}</span>
        </div>
        ${quotaTile}
      </div>

      <div class="acc-body">
        <div>
          <div class="details">
            <div class="detail-row"><span>آخر طلب عبر الرابط</span><span class="muted">${lastReq ? `<bdi dir="ltr">${esc(fmtTime(lastReq.ts))} • ${esc(lastReq.status)}</bdi>` : '—'}</span></div>
            <div class="detail-row"><span>طلبات الوكيل</span><span>${esc(fmtNum(ag.requests || 0))}</span></div>
          </div>
          ${kgErr}
          ${otherSessions}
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
