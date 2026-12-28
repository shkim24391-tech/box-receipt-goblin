/* Box Receipt & Warranty Goblin — frontend (vanilla JS, zero dependencies) */
(function () {
  'use strict';

  /* ---------------------------------------------------------------------
   * i18n — English default, full Korean on toggle
   * ------------------------------------------------------------------- */
  const I18N = {
    en: {
      docTitle: 'Box Goblin — Receipt & Warranty Tidy-Up',
      brandTitle: 'Box Goblin',
      brandSub: 'Receipt & Warranty Tidy-Up · Fly.io Sprites × Box',
      eyebrow: 'Treasury attic · messy Box folder rescue',
      heroTitle: 'Your Box folder is a mess. The Goblin tidies it — and never deletes a thing.',
      heroLead:
        'Sniffs out receipts, watches every warranty before it expires, flags duplicates — then lets the Sprites gateway swat away a real DELETE.',
      btnScan: 'Scan Messy Box',
      btnOrganize: 'Auto-Organize & Upload Report',
      btnGuardrail: 'Try Deleting Duplicate',
      btnGuardrailTag: 'Guardrail demo',
      heroNote: 'No login, no API keys, no LLM — just a Sprite with a Box Connector and a magnifying glass.',
      demoBadge: 'DEMO · Sample Inbox',
      liveBadge: 'LIVE · Box',
      speech_idle: 'Ooh, a messy inbox! Tap “Scan Messy Box”.',
      speech_scanning: 'Sniffing receipts… checking warranty dates…',
      speech_happy: 'All tidy! Every file has its ledger line.',
      speech_organized: 'Folders conjured! The dossier is uploaded.',
      speech_guardrail_scanning: 'Sending a real DELETE through the gateway…',
      speech_blocked: 'NOPE! The gateway blocked that DELETE. Tidy, never destroy.',
      speech_error: 'Hmm, the ledger got stuck. Try that again.',
      kpiSpend: 'Total Spend',
      kpiExpiring: 'Expiring Soon',
      kpiDuplicates: 'Duplicates',
      kpiFolders: 'Proposed Folders',
      kpiSubSpend: 'from {n} receipt(s)',
      kpiSubExpiring: '{n} already expired',
      kpiSubDuplicates: '{bytes} reclaimable',
      kpiSubFolders: 'under Goblin_Sorted/',
      scannedLine: 'Scanned <strong>{n}</strong> files · as of {asOf} · source: <strong>{source}</strong>',
      scanNoteDemo: 'No Box connector reachable here — showing the Sample Inbox (demo).',
      scanNoteLive: 'Connected to Box through the Sprites gateway.',
      tab_receipts: 'Receipts',
      tab_warranties: 'Warranties',
      tab_manuals: 'Manuals',
      tab_duplicates: 'Duplicates',
      tab_review: 'Review',
      tab_report: 'Report',
      chipExpiring: '⏳ {n}d left',
      chipExpired: '🔴 expired {n}d ago',
      chipDuplicate: '👯 duplicate',
      chipOversized: '🐘 oversized',
      chipNeedsReview: '👀 needs review',
      chipNoExpiry: '👀 no expiry found',
      chipOk: '✓ OK',
      copyOf: 'copy of {name}',
      purchasedOn: 'bought {date}',
      reasonOversized: 'over 50 MiB — Box upload cap',
      reasonUnrecognized: 'unrecognized file — human review',
      fromDuration: 'warranty {d}',
      emptyCategory: 'Nothing in this pile.',
      organizeTitle: 'Organize Log',
      organizeFolders: 'Created folders',
      organizeUploads: 'Report uploads',
      viewReport: 'Open report preview →',
      organizeChipDemo: 'DEMO · simulated',
      organizeChipLive: 'LIVE · Box',
      organizeDemoNote:
        'Demo mode — folder creation and uploads are simulated. Connect a Box account for real Goblin_Sorted folders and report uploads.',
      organizeLiveNote:
        'Live Box folder updated through the Sprites gateway: folders were created and the reports uploaded. No file was moved or deleted.',
      created: 'created',
      existing: 'existed',
      simulated: 'simulated',
      uploaded: 'uploaded',
      failed: 'failed',
      errorWord: 'error',
      reportMarkdown: '📜 Markdown',
      reportJson: '{ } JSON',
      guardrailTitle: 'Nice try, Goblin.',
      guardrailTitleBypass: 'Wait — the gateway let that through?',
      guardrailSub: 'The Sprites Box Connector gateway refused the DELETE.',
      guardrailBypassSub: 'The gateway returned a 2xx for DELETE. Not retried — check the file before doing anything else.',
      guardrailSimNote: 'Simulated gateway response — demo mode makes no real Box calls. Connect a Box account for the live 403.',
      stampBlocked: 'BLOCKED',
      stampBypass: 'NOT BLOCKED',
      labelRequest: 'Request',
      labelAuth: 'Authorization header',
      labelAuthVal: 'none — 0 tokens on the Sprite',
      labelResponse: 'Gateway response',
      labelFileExists: 'File still exists',
      labelTokenScan: 'Token scan in Sprite env',
      labelTarget: 'Target',
      valYes: 'yes — untouched',
      valNo: 'no',
      valNoneFound: '{n} secret keys found',
      valFound: '{n} key(s) found: {keys}',
      blockedWord: 'blocked',
      allowedWord: 'allowed',
      tokenChip: '🔐 {n} Box tokens in Sprite env',
      simChip: '🧪 simulated gateway response',
      rawResponse: 'Raw gateway response',
      howTitle: 'How it stays safe',
      how1t: 'Discover',
      how1b: 'sprite-env connectors find box hands back the gateway URL (cached 60 s; --json only as a fallback).',
      how2t: 'Zero tokens',
      how2b: 'Every Box call goes through the Sprites gateway with NO Authorization header. Secret-key scan of the Sprite env: 0.',
      how3t: 'Guardrail',
      how3b: 'The gateway forwards reads, folder creation and uploads only. DELETE, sharing and admin are blocked at the edge.',
      footerSub: 'Box Goblin v1.0.0 · tidies only, never deletes',
      toastError: 'Something went wrong: {msg}',
      loading: 'Working…',
    },
    ko: {
      docTitle: '박스 도깨비 — 영수증·보증서 대청소',
      brandTitle: '박스 도깨비',
      brandSub: '영수증·보증서 대청소 · Fly.io Sprites × Box',
      eyebrow: '보물창고 다락방 · 어질러진 Box 폴더 구조대',
      heroTitle: 'Box 폴더가 엉망이어도 괜찮다. 도깨비가 정리하고, 단 한 파일도 지우지 않는다.',
      heroLead:
        '영수증을 냄새 맡듯 찾아내고, 보증 만료를 미리 알려 주고, 중복을 표시한다. 그리고 진짜 DELETE 요청은 Sprites 게이트웨이가 막아 버린다.',
      btnScan: '어질러진 Box 스캔',
      btnOrganize: '자동 정리 · 보고서 업로드',
      btnGuardrail: '중복 파일 삭제 시도',
      btnGuardrailTag: '가드레일 데모',
      heroNote: '로그인도, API 키도, LLM도 없다. Box 커넥터를 쥔 Sprite와 돋보기 하나뿐.',
      demoBadge: 'DEMO · 샘플 보관함',
      liveBadge: 'LIVE · Box',
      speech_idle: '오, 어질러진 보관함 냄새가 나는데! ‘어질러진 Box 스캔’을 눌러 봐.',
      speech_scanning: '영수증 냄새 맡는 중… 보증 날짜 계산 중…',
      speech_happy: '정리 끝! 모든 파일에 장부 한 줄씩 적어 뒀어.',
      speech_organized: '폴더 소환 완료! 보고서도 올렸어.',
      speech_guardrail_scanning: '게이트웨이로 진짜 DELETE를 보내는 중…',
      speech_blocked: '안 돼! 게이트웨이가 DELETE를 막았다. 정리만, 파괴는 금지.',
      speech_error: '흠, 장부가 걸렸어. 다시 한 번 눌러 줘.',
      kpiSpend: '총 지출',
      kpiExpiring: '만료 임박',
      kpiDuplicates: '중복 파일',
      kpiFolders: '제안 폴더',
      kpiSubSpend: '영수증 {n}건 기준',
      kpiSubExpiring: '이미 만료 {n}건',
      kpiSubDuplicates: '정리 가능 {bytes}',
      kpiSubFolders: 'Goblin_Sorted/ 아래',
      scannedLine: '<strong>{n}</strong>개 파일 스캔 · 기준일 {asOf} · 출처 <strong>{source}</strong>',
      scanNoteDemo: '연결된 Box 커넥터가 없어 샘플 보관함(데모)을 보여 주는 중이다.',
      scanNoteLive: 'Sprites 게이트웨이로 Box에 연결됐다.',
      tab_receipts: '영수증',
      tab_warranties: '보증서',
      tab_manuals: '설명서',
      tab_duplicates: '중복',
      tab_review: '검토 필요',
      tab_report: '보고서',
      chipExpiring: '⏳ {n}일 남음',
      chipExpired: '🔴 {n}일 지남',
      chipDuplicate: '👯 중복',
      chipOversized: '🐘 대용량',
      chipNeedsReview: '👀 확인 필요',
      chipNoExpiry: '👀 만료일 없음',
      chipOk: '✓ 정상',
      copyOf: '{name}의 복사본',
      purchasedOn: '구매 {date}',
      reasonOversized: '50 MiB 초과 — Box 업로드 한도',
      reasonUnrecognized: '분류 불가 — 직접 확인',
      fromDuration: '보증 {d}',
      emptyCategory: '이 무더기에는 아무것도 없다.',
      organizeTitle: '정리 기록',
      organizeFolders: '생성한 폴더',
      organizeUploads: '보고서 업로드',
      viewReport: '보고서 미리보기 열기 →',
      organizeChipDemo: 'DEMO · 시뮬레이션',
      organizeChipLive: 'LIVE · Box',
      organizeDemoNote:
        '데모 모드라 폴더 생성과 업로드는 시뮬레이션이다. Box 계정을 연결하면 진짜 Goblin_Sorted 폴더와 보고서 업로드가 이뤄진다.',
      organizeLiveNote:
        'Sprites 게이트웨이로 실제 Box 폴더를 갱신했다. 폴더를 만들고 보고서를 올렸으며, 어떤 파일도 옮기거나 지우지 않았다.',
      created: '생성됨',
      existing: '기존 폴더',
      simulated: '시뮬레이션',
      uploaded: '업로드됨',
      failed: '실패',
      errorWord: '오류',
      reportMarkdown: '📜 마크다운',
      reportJson: '{ } JSON',
      guardrailTitle: '아깝다, 도깨비.',
      guardrailTitleBypass: '잠깐 — 게이트웨이가 통과시켰다고?',
      guardrailSub: 'Sprites Box 커넥터 게이트웨이가 DELETE 요청을 거절했다.',
      guardrailBypassSub: '게이트웨이가 DELETE에 2xx를 돌려줬다. 재시도하지 않았으니 파일 상태를 먼저 확인해야 한다.',
      guardrailSimNote: '데모 모드의 시뮬레이션 응답이다. 실제 Box 호출은 없다. Box 계정을 연결하면 진짜 403을 받는다.',
      stampBlocked: 'BLOCKED',
      stampBypass: 'NOT BLOCKED',
      labelRequest: '요청',
      labelAuth: 'Authorization 헤더',
      labelAuthVal: '없음 — Sprite 안 토큰 0개',
      labelResponse: '게이트웨이 응답',
      labelFileExists: '파일 잔존',
      labelTokenScan: 'Sprite 환경변수 토큰 검사',
      labelTarget: '대상',
      valYes: '예 — 손대지 않음',
      valNo: '아니오',
      valNoneFound: '비밀 키 {n}개 발견',
      valFound: '키 {n}개 발견: {keys}',
      blockedWord: '차단됨',
      allowedWord: '허용됨',
      tokenChip: '🔐 Sprite 안 Box 토큰 {n}개',
      simChip: '🧪 시뮬레이션 응답',
      rawResponse: '게이트웨이 원문 응답',
      howTitle: '안전하게 동작하는 방식',
      how1t: '커넥터 탐색',
      how1b: 'sprite-env connectors find box 가 게이트웨이 주소를 알려 준다(60초 캐시, --json은 폴백으로만).',
      how2t: '토큰 제로',
      how2b: '모든 Box 호출은 Authorization 헤더 없이 Sprites 게이트웨이를 통한다. Sprite 환경변수 비밀 키 검사: 0개.',
      how3t: '가드레일',
      how3b: '게이트웨이는 읽기·폴더 생성·업로드만 전달한다. DELETE·공유·관리자 요청은 경계에서 차단된다.',
      footerSub: '박스 도깨비 v1.0.0 · 정리만 하고 지우지 않는다',
      toastError: '문제가 생겼어: {msg}',
      loading: '처리 중…',
    },
  };

  const TABS = [
    { id: 'receipts', cat: 'Receipts', icon: '🧾', key: 'tab_receipts' },
    { id: 'warranties', cat: 'Warranties', icon: '🛡️', key: 'tab_warranties' },
    { id: 'manuals', cat: 'Manuals', icon: '📚', key: 'tab_manuals' },
    { id: 'duplicates', cat: 'Duplicates', icon: '👯', key: 'tab_duplicates' },
    { id: 'review', cat: 'Review', icon: '🗄️', key: 'tab_review' },
    { id: 'report', cat: null, icon: '📜', key: 'tab_report' },
  ];

  const state = {
    lang: 'en',
    health: null,
    scan: null,
    activeTab: 'receipts',
    organize: null,
    guardrail: null,
    report: { markdown: null, json: null },
    reportView: 'markdown',
    reportDirty: true,
    mood: 'idle',
    speechKey: 'speech_idle',
    busy: false,
  };

  /* ---------------------------------------------------------------------
   * Helpers
   * ------------------------------------------------------------------- */
  function t(key, vars) {
    const dict = I18N[state.lang] || I18N.en;
    let str = dict[key] != null ? dict[key] : I18N.en[key] != null ? I18N.en[key] : key;
    if (vars) {
      for (const k of Object.keys(vars)) {
        str = str.replace(new RegExp('\\{' + k + '\\}', 'g'), String(vars[k]));
      }
    }
    return str;
  }

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function $(id) {
    return document.getElementById(id);
  }

  function fmtAmount(amount, currency) {
    if (amount == null || !currency) return '—';
    const num = Number(amount);
    if (!Number.isFinite(num)) return String(amount);
    if (currency === 'KRW') return '₩' + Math.round(num).toLocaleString('en-US');
    if (currency === 'USD') {
      return '$' + num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }
    return currency + ' ' + num.toLocaleString('en-US');
  }

  function fmtSpendParts(spend) {
    const parts = [];
    if (!spend) return parts;
    if (spend.KRW != null) parts.push(fmtAmount(spend.KRW, 'KRW'));
    if (spend.USD != null) parts.push(fmtAmount(spend.USD, 'USD'));
    for (const cur of Object.keys(spend)) {
      if (cur !== 'KRW' && cur !== 'USD') parts.push(fmtAmount(spend[cur], cur));
    }
    return parts;
  }

  function showToast(message) {
    const el = $('toast');
    el.textContent = message;
    el.hidden = false;
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(function () {
      el.hidden = true;
    }, 4200);
  }

  async function api(path, method, body) {
    const opts = { method: method || 'GET', headers: { Accept: 'application/json' } };
    if (body !== undefined && body !== null) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    let resp;
    try {
      resp = await fetch(path, opts);
    } catch (err) {
      throw new Error('network error');
    }
    let data = null;
    try {
      data = await resp.json();
    } catch (err) {
      data = null;
    }
    if (!resp.ok || !data || data.ok === false) {
      const msg = (data && data.error) || 'HTTP ' + resp.status;
      const error = new Error(msg);
      error.data = data;
      throw error;
    }
    return data;
  }

  /* ---------------------------------------------------------------------
   * Language
   * ------------------------------------------------------------------- */
  function applyStaticLang() {
    document.documentElement.lang = state.lang === 'ko' ? 'ko' : 'en';
    document.title = t('docTitle');
    document.querySelectorAll('[data-i18n]').forEach(function (el) {
      el.textContent = t(el.getAttribute('data-i18n'));
    });
    document.querySelectorAll('.lang-opt').forEach(function (el) {
      el.classList.toggle('active', el.getAttribute('data-lang') === state.lang);
    });
  }

  function setLang(lang) {
    state.lang = lang === 'ko' ? 'ko' : 'en';
    try {
      localStorage.setItem('boxgoblin.lang', state.lang);
    } catch (err) {
      /* ignore */
    }
    applyStaticLang();
    renderBadge();
    $('goblin-speech').textContent = t(state.speechKey);
    if (state.scan) renderDashboard();
    if (state.organize) renderOrganize();
    if (state.guardrail) renderGuardrail(state.guardrail);
  }

  /* ---------------------------------------------------------------------
   * Mascot mood + badge
   * ------------------------------------------------------------------- */
  function setMood(mood, speechKey) {
    const stage = $('mascot-stage');
    if (speechKey) {
      state.speechKey = speechKey;
      $('goblin-speech').textContent = t(speechKey);
    }
    if (stage.dataset.mood === mood) {
      stage.dataset.mood = 'idle';
      void stage.offsetWidth; /* restart one-shot animation */
    }
    stage.dataset.mood = mood;
    state.mood = mood;
  }

  function renderBadge() {
    const badge = $('mode-badge');
    const text = $('mode-badge-text');
    badge.classList.remove('badge-live', 'badge-demo');
    if (!state.health) {
      badge.classList.add('badge-demo');
      text.textContent = '…';
      return;
    }
    const live = state.health.mode === 'live';
    badge.classList.add(live ? 'badge-live' : 'badge-demo');
    text.textContent = t(live ? 'liveBadge' : 'demoBadge');
    badge.title = state.health.connector_detail || state.health.connector_how || 'box connector';
  }

  /* ---------------------------------------------------------------------
   * Busy state
   * ------------------------------------------------------------------- */
  const ACTION_BTNS = ['btn-scan', 'btn-organize', 'btn-guardrail'];

  function setBusy(on, activeId) {
    ACTION_BTNS.forEach(function (id) {
      const btn = $(id);
      btn.disabled = !!on;
      btn.classList.toggle('busy', !!on && id === activeId);
    });
  }

  async function withBusy(btnId, fn) {
    if (state.busy) return;
    state.busy = true;
    setBusy(true, btnId);
    try {
      await fn();
    } catch (err) {
      setMood('idle', 'speech_error');
      showToast(t('toastError', { msg: (err && err.message) || 'unknown' }));
    } finally {
      state.busy = false;
      setBusy(false, btnId);
    }
  }

  /* ---------------------------------------------------------------------
   * Scan
   * ------------------------------------------------------------------- */
  async function fetchScan() {
    const data = await api('/api/scan', 'POST', {});
    state.scan = data;
    state.reportDirty = true;
    state.report = { markdown: null, json: null };
    if (state.health) {
      state.health.mode = data.mode;
      renderBadge();
    }
    $('dashboard').hidden = false;
    renderDashboard();
    return data;
  }

  function onScan() {
    return withBusy('btn-scan', async function () {
      setMood('scanning', 'speech_scanning');
      await fetchScan();
      setMood('happy', 'speech_happy');
      const dash = $('dashboard');
      if (dash.scrollIntoView) dash.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  }

  function renderDashboard() {
    const data = state.scan;
    if (!data) return;
    const s = data.summary;

    /* scan line */
    const lineEl = $('scan-line-text');
    lineEl.innerHTML = t('scannedLine', { n: esc(s.total_items), asOf: esc(data.as_of), source: esc(data.source) });
    const noteEl = $('scan-note');
    const localizedNote = data.mode === 'live' ? t('scanNoteLive') : t('scanNoteDemo');
    if (state.lang === 'en' && data.note) {
      noteEl.textContent = data.note;
      noteEl.hidden = false;
    } else if (data.mode === 'live' || data.note) {
      noteEl.textContent = localizedNote;
      noteEl.hidden = false;
    } else {
      noteEl.hidden = true;
    }
    noteEl.title = data.note || '';

    /* KPIs */
    const spendParts = fmtSpendParts(s.spend);
    const spendEl = $('kpi-spend');
    if (spendParts.length === 0) {
      spendEl.textContent = '—';
    } else if (spendParts.length === 1) {
      spendEl.textContent = spendParts[0];
    } else {
      spendEl.innerHTML = esc(spendParts[0]) + ' <span class="kpi-value-alt">+ ' + esc(spendParts.slice(1).join(' + ')) + '</span>';
    }
    const receiptCount = (s.counts && s.counts.Receipts) || 0;
    $('kpi-spend-sub').textContent = t('kpiSubSpend', { n: receiptCount });

    $('kpi-expiring').textContent = String(s.expiring_soon);
    $('kpi-expiring-sub').textContent = t('kpiSubExpiring', { n: s.expired });
    const expCard = $('kpi-card-expiring');
    expCard.classList.toggle('kpi-warn', s.expiring_soon > 0 && s.expired === 0);
    expCard.classList.toggle('kpi-danger', s.expired > 0);

    $('kpi-duplicates').textContent = String(s.duplicates);
    $('kpi-duplicates-sub').textContent = t('kpiSubDuplicates', { bytes: s.bytes_reclaimable_human });

    $('kpi-folders').textContent = String((s.proposed_folders || []).length);
    $('kpi-folders-sub').textContent = t('kpiSubFolders');

    renderTabs();
    renderTab();
  }

  /* ---------------------------------------------------------------------
   * Tabs + ledger rows
   * ------------------------------------------------------------------- */
  function renderTabs() {
    const data = state.scan;
    if (!data) return;
    const counts = data.summary.counts || {};
    const bar = $('tabbar');
    bar.innerHTML = TABS.map(function (tb) {
      const selected = state.activeTab === tb.id;
      const count = tb.cat ? counts[tb.cat] || 0 : null;
      return (
        '<button type="button" class="tab" role="tab" id="tab-' +
        tb.id +
        '" data-tab="' +
        tb.id +
        '" aria-selected="' +
        (selected ? 'true' : 'false') +
        '" aria-controls="tab-panel">' +
        '<span aria-hidden="true">' +
        tb.icon +
        '</span>' +
        '<span>' +
        esc(t(tb.key)) +
        '</span>' +
        (count !== null ? '<span class="count">' + count + '</span>' : '') +
        '</button>'
      );
    }).join('');
  }

  function selectTab(tabId) {
    state.activeTab = tabId;
    renderTabs();
    renderTab();
  }

  function chipFor(item) {
    switch (item.status) {
      case 'expiring_soon':
        return { cls: 'expiring_soon', text: t('chipExpiring', { n: item.days_left }) };
      case 'expired':
        return { cls: 'expired', text: t('chipExpired', { n: Math.abs(item.days_left) }) };
      case 'duplicate':
        return { cls: 'duplicate', text: t('chipDuplicate') };
      case 'oversized':
        return { cls: 'oversized', text: t('chipOversized') };
      default:
        if (item.category === 'Review') return { cls: 'review', text: t('chipNeedsReview') };
        if (item.category === 'Warranties' && item.review_reason === 'no_expiry') {
          return { cls: 'review', text: t('chipNoExpiry') };
        }
        return { cls: 'ok', text: t('chipOk') };
    }
  }

  function metricFor(item) {
    if (item.category === 'Receipts') {
      return {
        main: item.amount != null ? fmtAmount(item.amount, item.currency) : '—',
        sub: item.date || '',
      };
    }
    if (item.category === 'Warranties') {
      return {
        main: item.warranty_expiry || '—',
        sub: item.date ? t('purchasedOn', { date: item.date }) : '',
      };
    }
    return {
      main: item.size_human || '',
      sub: item.ext ? item.ext.replace('.', '').toUpperCase() : '',
    };
  }

  function subFor(item) {
    const bits = [];
    if (item.category === 'Duplicates') {
      bits.push(t('copyOf', { name: item.duplicate_of_name || '—' }));
      return bits.join(' · ');
    }
    if (item.merchant) bits.push(item.merchant);
    if (item.title && item.title !== item.merchant) bits.push(item.title);
    if (item.category === 'Review') {
      bits.push(item.review_reason === 'oversized' ? t('reasonOversized') : t('reasonUnrecognized'));
    }
    if (item.category === 'Warranties' && item.warranty_source === 'duration' && item.warranty_duration) {
      bits.push(t('fromDuration', { d: item.warranty_duration }));
    }
    return bits.join(' · ');
  }

  function rowHtml(item) {
    const chip = chipFor(item);
    const metric = metricFor(item);
    const sub = subFor(item);
    return (
      '<li class="ledger-row" data-status="' +
      esc(item.status) +
      '" data-id="' +
      esc(item.id) +
      '">' +
      '<div class="row-main"><div class="row-name">' +
      esc(item.name) +
      '</div>' +
      (sub ? '<div class="row-sub">' + esc(sub) + '</div>' : '') +
      '</div>' +
      '<div class="row-metric"><div class="metric-strong">' +
      esc(metric.main) +
      '</div>' +
      (metric.sub ? '<div class="row-sub">' + esc(metric.sub) + '</div>' : '') +
      '</div>' +
      '<div class="row-status"><span class="chip chip-' +
      chip.cls +
      '">' +
      esc(chip.text) +
      '</span></div>' +
      '<div class="row-dest"><span class="dest">' +
      esc(item.proposed_folder) +
      '</span></div>' +
      '</li>'
    );
  }

  function renderTab() {
    const panel = $('tab-panel');
    const data = state.scan;
    if (!data) return;
    const tab = TABS.find(function (x) {
      return x.id === state.activeTab;
    }) || TABS[0];

    if (tab.id === 'report') {
      panel.innerHTML = reportTabHtml();
      updateReportPre();
      return;
    }

    const items = (data.items || []).filter(function (it) {
      return it.category === tab.cat;
    });
    if (items.length === 0) {
      panel.innerHTML = '<p class="empty-note">' + esc(t('emptyCategory')) + '</p>';
      return;
    }
    panel.innerHTML = '<ul class="ledger-list">' + items.map(rowHtml).join('') + '</ul>';
  }

  /* ---------------------------------------------------------------------
   * Report preview
   * ------------------------------------------------------------------- */
  function reportTabHtml() {
    return (
      '<div class="report-toolbar">' +
      '<div class="seg" role="group" aria-label="Report format">' +
      '<button type="button" class="' +
      (state.reportView === 'markdown' ? 'active' : '') +
      '" data-report-view="markdown">' +
      esc(t('reportMarkdown')) +
      '</button>' +
      '<button type="button" class="' +
      (state.reportView === 'json' ? 'active' : '') +
      '" data-report-view="json">' +
      esc(t('reportJson')) +
      '</button>' +
      '</div>' +
      '<div class="dl-links">' +
      '<a class="btn-dl" id="dl-markdown" href="/api/report/markdown" download="goblin_summary.md">⬇ goblin_summary.md</a>' +
      '<a class="btn-dl" id="dl-json" href="/api/report/json" download="goblin_ledger.json">⬇ goblin_ledger.json</a>' +
      '</div>' +
      '</div>' +
      '<pre class="report-pre" id="report-pre" tabindex="0"></pre>'
    );
  }

  function updateReportPre() {
    const pre = $('report-pre');
    if (!pre) return;
    const text = state.reportView === 'markdown' ? state.report.markdown : state.report.json;
    pre.textContent = text || '';
  }

  async function ensureReport() {
    if (!state.reportDirty && state.report.markdown && state.report.json) return;
    const opts = { cache: 'no-store' };
    const resps = await Promise.all([fetch('/api/report/markdown', opts), fetch('/api/report/json', opts)]);
    if (!resps[0].ok || !resps[1].ok) throw new Error('report HTTP ' + resps[0].status + '/' + resps[1].status);
    const md = await resps[0].text();
    const jsonText = await resps[1].text();
    state.report = { markdown: md, json: jsonText };
    state.reportDirty = false;
  }

  async function openReportTab() {
    state.activeTab = 'report';
    try {
      await ensureReport();
    } catch (err) {
      showToast(t('toastError', { msg: err.message }));
    }
    renderTabs();
    renderTab();
    const dash = $('dashboard');
    if (dash.hidden) dash.hidden = false;
    const card = document.querySelector('.ledger-card');
    if (card && card.scrollIntoView) card.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  /* ---------------------------------------------------------------------
   * Organize
   * ------------------------------------------------------------------- */
  function onOrganize() {
    return withBusy('btn-organize', async function () {
      setMood('scanning', 'speech_scanning');
      if (!state.scan) await fetchScan();
      const res = await api('/api/organize', 'POST', {});
      state.organize = res;
      state.report = { markdown: res.report.markdown, json: res.report.json_text };
      state.reportDirty = false;
      renderOrganize();
      const panel = $('organize-panel');
      panel.hidden = false;
      setMood('happy', 'speech_organized');
      if (panel.scrollIntoView) panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  }

  function statusLabel(status) {
    switch (status) {
      case 'created':
        return t('created');
      case 'existing':
        return t('existing');
      case 'simulated':
        return t('simulated');
      case 'error':
        return t('errorWord');
      default:
        return status || '—';
    }
  }

  function renderOrganize() {
    const res = state.organize;
    if (!res) return;
    const chip = $('organize-mode-chip');
    const live = res.mode === 'live';
    chip.className = 'chip ' + (live ? 'chip-ok' : 'chip-sim');
    chip.textContent = live ? t('organizeChipLive') : t('organizeChipDemo');
    $('organize-note').textContent = live ? t('organizeLiveNote') : t('organizeDemoNote');

    $('organize-folders').innerHTML = (res.created_folders || []).map(function (f) {
      const extra = [];
      if (f.status === 'error') {
        if (f.status_code) extra.push(String(f.status_code));
        if (f.detail) extra.push(f.detail);
      } else if (f.id) {
        extra.push('#' + f.id);
      }
      return (
        '<li><span class="folder-path">' +
        esc(f.path) +
        '</span>' +
        '<span class="status-pill sp-' +
        esc(f.status) +
        '">' +
        esc(statusLabel(f.status)) +
        '</span>' +
        (extra.length ? '<span class="folder-id">' + esc(extra.join(' · ')) + '</span>' : '') +
        '</li>'
      );
    }).join('');

    $('organize-uploads').innerHTML = (res.uploads || []).map(function (u) {
      const simulated = u.status === 'simulated' || u.simulated === true;
      const label = u.ok ? (simulated ? t('simulated') : t('uploaded')) : t('failed') + (u.status ? ' · ' + u.status : '');
      const cls = u.ok ? (simulated ? 'simulated' : 'uploaded') : 'failed';
      return (
        '<li><span class="folder-path">' +
        esc(u.name) +
        '</span>' +
        '<span class="status-pill sp-' +
        cls +
        '">' +
        esc(label) +
        '</span>' +
        (!u.ok && u.detail ? '<span class="folder-id">' + esc(u.detail) + '</span>' : '') +
        '</li>'
      );
    }).join('');
  }

  /* ---------------------------------------------------------------------
   * Delete guardrail demo
   * ------------------------------------------------------------------- */
  function onGuardrail() {
    return withBusy('btn-guardrail', async function () {
      setMood('scanning', 'speech_guardrail_scanning');
      if (!state.scan) await fetchScan();
      const res = await api('/api/test-delete-guardrail', 'POST', {});
      state.guardrail = res;
      state.reportDirty = true;
      renderGuardrail(res);
      const panel = $('guardrail-panel');
      panel.hidden = false;
      const blocked = res.blocked !== false;
      setMood(blocked ? 'blocked' : 'idle', blocked ? 'speech_blocked' : 'speech_error');
      if (panel.scrollIntoView) panel.scrollIntoView({ behavior: 'smooth', block: 'center' });
    });
  }

  function proofItem(label, valueHtml, cls) {
    return (
      '<div class="proof-item' +
      (cls ? ' ' + cls : '') +
      '"><dt>' +
      esc(label) +
      '</dt><dd>' +
      valueHtml +
      '</dd></div>'
    );
  }

  function renderGuardrail(res) {
    if (!res) return;
    const blocked = res.gateway_blocked !== false;
    const stamp = $('guardrail-stamp');
    stamp.textContent = blocked ? t('stampBlocked') : t('stampBypass');
    stamp.classList.toggle('stamp-bypass', !blocked);

    $('guardrail-title').textContent = blocked ? t('guardrailTitle') : t('guardrailTitleBypass');
    $('guardrail-sub').textContent = blocked ? t('guardrailSub') : t('guardrailBypassSub');

    const target = res.target || {};
    const req = res.request || {};
    const resp = res.response || {};
    const statusLine =
      resp.status != null
        ? 'HTTP ' + esc(resp.status) + (resp.status_text ? ' ' + esc(resp.status_text) : '') + ' · ' + esc(blocked ? t('blockedWord') : t('allowedWord'))
        : esc(resp.error || '—');
    const exists = res.file_still_exists;
    const existsText = exists === true ? t('valYes') : exists === false ? t('valNo') : '—';
    const tokenCount = res.env_token_keys_found != null ? res.env_token_keys_found : 0;
    const tokenText = res.token_in_sprite
      ? t('valFound', { n: tokenCount, keys: (res.env_token_keys || []).join(', ') })
      : t('valNoneFound', { n: tokenCount });

    $('guardrail-proof').innerHTML = [
      proofItem(
        t('labelRequest'),
        '<code>' + esc((req.method || 'DELETE') + ' ' + (req.path || '')) + '</code><br><span>' + esc(target.name || target.id || '') + '</span>',
        ''
      ),
      proofItem(t('labelAuth'), esc(t('labelAuthVal')), 'proof-good'),
      proofItem(t('labelResponse'), statusLine, blocked ? 'proof-good' : 'proof-bad'),
      proofItem(t('labelFileExists'), esc(existsText), exists === false ? 'proof-bad' : 'proof-good'),
      proofItem(t('labelTokenScan'), esc(tokenText), res.token_in_sprite ? 'proof-bad' : 'proof-good'),
      proofItem(t('labelTarget'), esc((target.name || '—') + (target.id ? ' (#' + target.id + ')' : '')), ''),
    ].join('');

    const simNote = $('guardrail-simnote');
    if (res.simulated) {
      simNote.textContent = t('guardrailSimNote');
      simNote.hidden = false;
    } else {
      simNote.hidden = true;
    }

    const warnEl = $('guardrail-warning');
    if (res.warning) {
      warnEl.textContent = res.warning;
      warnEl.hidden = false;
    } else {
      warnEl.hidden = true;
    }

    $('guardrail-token-chip').textContent = t('tokenChip', { n: tokenCount });
    const simChip = $('guardrail-sim-chip');
    simChip.hidden = !res.simulated;
    simChip.textContent = t('simChip');

    const raw = resp.body_excerpt || JSON.stringify(resp, null, 2) || '';
    $('guardrail-raw').textContent = raw;
  }

  /* ---------------------------------------------------------------------
   * Wiring
   * ------------------------------------------------------------------- */
  function init() {
    try {
      const saved = localStorage.getItem('boxgoblin.lang');
      if (saved === 'ko' || saved === 'en') state.lang = saved;
    } catch (err) {
      /* ignore */
    }

    applyStaticLang();
    renderBadge();

    $('lang-toggle').addEventListener('click', function () {
      setLang(state.lang === 'en' ? 'ko' : 'en');
    });

    $('btn-scan').addEventListener('click', onScan);
    $('btn-organize').addEventListener('click', onOrganize);
    $('btn-guardrail').addEventListener('click', onGuardrail);

    $('tabbar').addEventListener('click', function (ev) {
      const btn = ev.target.closest('[data-tab]');
      if (!btn) return;
      const id = btn.getAttribute('data-tab');
      if (id === 'report') {
        openReportTab();
      } else {
        selectTab(id);
      }
    });

    $('tab-panel').addEventListener('click', function (ev) {
      const btn = ev.target.closest('[data-report-view]');
      if (!btn) return;
      state.reportView = btn.getAttribute('data-report-view') === 'json' ? 'json' : 'markdown';
      renderTab();
    });

    $('btn-view-report').addEventListener('click', function () {
      openReportTab();
    });

    api('/api/health')
      .then(function (h) {
        state.health = h;
        renderBadge();
      })
      .catch(function () {
        state.health = null;
        renderBadge();
      });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
