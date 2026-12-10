// Patron phone: choose language, then Script or AI guesses, then read.
// Read-only: the phone only receives captions. Choices are kept on the phone if it allows.
(function () {
  const app = document.getElementById('app');
  const T = {
    fr: { script: 'Sous-titres', changeLang: 'Changer de langue',
      size: 'Taille du texte', sizeHint: 'Touchez une taille. L’exemple change.',
      sample: 'Bonjour\u202f!', smaller: 'Petit', medium: 'Moyen', larger: 'Grand',
      tips: 'Baissez la luminosité et coupez les notifications. Pour changer la taille du texte, touchez l’écran, puis l’icône en haut à droite.',
      finding: 'Nous cherchons où en est la pièce…', start: 'Afficher les sous-titres', soon: 'Les sous-titres commenceront bientôt.', live: 'En direct · l’écran reste allumé',
      reconnect: 'Connexion perdue. Reconnexion…', paused: 'Sous-titres en pause', stopped: 'Sous-titres arrêtés',
      badge: 'Version IA · peut différer du texte', heard: 'Entendu', written: 'Tel qu’écrit', guessNote: 'texte violet : supposition de l’IA',
      mt: 'Traduction automatique', untranslated: 'Non traduit', notAccess: 'En direct · pas un service d’accessibilité',
      aiOff: 'Les suppositions de l’IA sont désactivées pour le moment.', settings: 'Réglages',
      fs: 'Plein écran', fsExit: 'Quitter le plein écran', other: 'Changer de pièce' },
    en: { script: 'Captions', changeLang: 'Change language',
      size: 'Text size', sizeHint: 'Tap a size. The example changes.',
      sample: 'Hello!', smaller: 'Small', medium: 'Medium', larger: 'Large',
      tips: 'Please turn your brightness down and silence notifications. To change the text size, tap the screen, then the icon at the top right.',
      finding: 'Finding our place in the play…', start: 'Start captions', soon: 'Captions will start soon.', live: 'Live · screen stays on',
      reconnect: 'Connection lost. Reconnecting…', paused: 'Captions paused', stopped: 'Captions stopped',
      badge: 'AI version · may differ from the script', heard: 'Heard', written: 'As written', guessNote: 'purple text is the AI’s guess',
      mt: 'Machine translated', untranslated: 'Not translated', notAccess: 'Live · not an access service',
      aiOff: 'AI guesses are turned off for now.', settings: 'Settings',
      fs: 'Full screen', fsExit: 'Exit full screen', other: 'Change play' },
  };
  const RTL = ['ar', 'he', 'fa', 'ur', 'ps', 'yi'];
  const LATIN = ['fr', 'en', 'es', 'de', 'it', 'pt', 'nl', 'pl', 'tl', 'vi', 'tr', 'so', 'ht'];
  const who = (item) => (item.names && item.names[lang]) || item.speaker || '';
  const SPOKEN = { fr: { fr: 'du français', en: 'from French' }, en: { fr: 'de l’anglais', en: 'from English' } };

  const store = {
    get(k, d) { try { const v = localStorage.getItem('odc_' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem('odc_' + k, JSON.stringify(v)); } catch { /* storage off: fine */ } },
  };
  // Captions only: AI guesses are not offered (10 December). Larger text by default: many
  // guests are older and hard of hearing.
  let state = null, screen = 'lang', lang = store.get('lang', null), style = 'script';
  let size = store.get('size', 40), connected = false, lastScriptAt = 0, lastGuessId = null;
  const t = (k) => (T[lang === 'fr' ? 'fr' : 'en'])[k];
  // Which play: /p/<id> (from the QR code) or ?p=<id>. Without one, the phone shows a list.
  const PID = decodeURIComponent((location.pathname.match(/^\/p\/([^/]+)/) || [])[1] || new URLSearchParams(location.search).get('p') || '');
  const Q = PID ? '?p=' + encodeURIComponent(PID) : '';

  // ---------- keep the screen on ----------
  let lock = null, noSleep = null;
  async function wake() {
    if ('wakeLock' in navigator) {
      try { if (document.visibilityState === 'visible' && !lock) { lock = await navigator.wakeLock.request('screen'); lock.addEventListener('release', () => { lock = null; }); } return; } catch { /* fall through */ }
    }
    if (window.NoSleep) { try { noSleep = noSleep || new NoSleep(); if (!noSleep.isEnabled) { const p = noSleep.enable(); if (p && p.catch) p.catch(() => {}); } } catch { /* optional */ } }
  }
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible' && screen === 'read') { wake(); fetchState(); } });

  // ---------- screens ----------
  function use(id) { app.innerHTML = ''; app.appendChild(document.getElementById(id).content.cloneNode(true)); }
  function languages() { return (state && state.production && state.production.languages.length) ? state.production.languages : [{ code: 'fr', name: 'Français' }, { code: 'en', name: 'English' }]; }

  // The play's name, French then English. Before a language is chosen every word must be in both
  // languages (19 November), so a play with only one name shows none.
  function names(p) {
    const fr = ((p && p.title_fr) || '').trim(), en = ((p && p.title) || '').trim();
    // A play in one language shows its name in that language (10 December).
    const one = p && p.languages && p.languages.length === 1 ? p.languages[0].code : null;
    if (one === 'en' && en) return [[withAuthor(en, ((p.author || p.author_fr) || '').trim()), 'en']];
    if (one === 'fr' && fr) return [[withAuthor(fr, ((p.author_fr || p.author) || '').trim()), 'fr']];
    if (!fr || !en) return null;
    // the author in each language; an empty one uses the other (21 November)
    const byEn = ((p && p.author) || '').trim(), byFr = ((p && p.author_fr) || '').trim() || byEn;
    const a = withAuthor(fr, byFr), b = withAuthor(en, byEn || byFr);
    return a.toLowerCase() === b.toLowerCase() ? [[a, 'fr']] : [[a, 'fr'], [b, 'en']];
  }
  // A play's name with its author or speaker in brackets after the title itself, before any
  // " – " detail: "Le Médecin malgré lui (Molière) – Dario Fo (6 min)" (19 November).
  function withAuthor(name, author) {
    if (!author) return name;
    const i = name.indexOf(' – ');
    return i < 0 ? `${name} (${author})` : `${name.slice(0, i)} (${author})${name.slice(i)}`;
  }
  function showName(box, p) {
    box.textContent = '';
    (names(p) || []).forEach(([text, code], i) => {
      const s = el('span', null, text); s.lang = code; s.style.display = 'block';
      if (i) s.style.fontWeight = '400';
      box.appendChild(s);
    });
  }

  function showLang() {
    // One big button per language: one tap moves on, no list to open and no Continue to find
    // (10 December demo: older guests were confused when they had to scroll for a button).
    // A play captioned in one language: nothing to choose, go straight to text size (10 December).
    const only = languages();
    if (state && state.production && only.length === 1) { lang = only[0].code; store.set('lang', lang); showSize(); return; }
    screen = 'lang'; document.documentElement.lang = 'fr'; use('t-lang');
    showName(app.querySelector('[data-title]'), state && state.production);
    const box = app.querySelector('[data-langs]');
    for (const l of languages()) {
      const b = el('button', 'langbtn'); b.type = 'button'; b.dataset.code = l.code;
      const n = el('span', null, l.name); n.lang = l.code; b.appendChild(n);
      b.insertAdjacentHTML('beforeend', '<svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#FFB547" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M9 6l6 6-6 6"></path></svg>');
      b.onclick = () => { lang = l.code; store.set('lang', lang); showSize(); };
      box.appendChild(b);
    }
    paintOther();
  }

  // Text size, with a sample line at that size, and Start captions right under it (no scrolling).
  function showSize() {
    screen = 'size'; document.documentElement.lang = lang === 'fr' ? 'fr' : 'en'; use('t-size');
    app.querySelectorAll('[data-t]').forEach((e) => { e.textContent = t(e.dataset.t); });
    app.querySelector('[data-sample]').lang = lang === 'fr' ? 'fr' : 'en';
    paintOther();
    const back = app.querySelector('[data-back]');
    if (languages().length === 1) back.hidden = true; else back.onclick = showLang;
    const sizes = () => {
      app.querySelectorAll('[data-size]').forEach((b) => b.setAttribute('aria-pressed', String(+b.dataset.size === size)));
      app.querySelector('[data-sample]').style.setProperty('--size', size + 'px');
    };
    app.querySelectorAll('[data-size]').forEach((b) => { b.onclick = () => { size = +b.dataset.size; sizes(); }; });
    sizes();
    app.querySelector('[data-start]').onclick = startReading;
  }

  function startReading() { store.set('size', size); wake(); goFull(); showRead(); }

  // ---------- full screen (Android and most computers; iPhones don't allow it for web pages) ----------
  const canFull = !!(document.fullscreenEnabled && document.documentElement.requestFullscreen);
  function goFull() {
    if (canFull && !document.fullscreenElement) document.documentElement.requestFullscreen({ navigationUI: 'hide' }).catch(() => {});
  }
  function paintFull() {
    const b = app.querySelector('[data-full]'); if (!b) return;
    b.hidden = !canFull;
    b.setAttribute('aria-label', document.fullscreenElement ? t('fsExit') : t('fs'));
    b.querySelector('[data-in]').style.display = document.fullscreenElement ? 'none' : '';
    b.querySelector('[data-out]').style.display = document.fullscreenElement ? '' : 'none';
  }
  document.addEventListener('fullscreenchange', paintFull);
  // Turning the phone or changing full screen changes the room for captions: fit them again.
  let fitTimer = null;
  window.addEventListener('resize', () => { clearTimeout(fitTimer); fitTimer = setTimeout(draw, 150); });

  let fadeTimer = null;
  function showRead() {
    screen = 'read'; document.documentElement.lang = lang === 'fr' ? 'fr' : 'en'; use('t-read');
    document.documentElement.style.setProperty('--size', size + 'px');
    app.querySelector('[data-settings]').onclick = (e) => { e.stopPropagation(); showSize(); };
    app.querySelector('[data-settings]').setAttribute('aria-label', t('settings'));
    app.querySelector('[data-full]').onclick = (e) => {
      e.stopPropagation();
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {}); else goFull();
      unfade();
    };
    paintFull();
    app.querySelector('.reading').onclick = () => { wake(); unfade(); };
    unfade(); draw();
  }
  function unfade() {
    // In a dark theatre, the top bar and the status line fade almost away; a tap brings them back.
    const parts = app.querySelectorAll('[data-bar], .foot'); if (!parts.length) return;
    parts.forEach((x) => x.classList.remove('faded')); clearTimeout(fadeTimer);
    fadeTimer = setTimeout(() => parts.forEach((x) => x.classList.add('faded')), 4000);
  }

  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }

  function draw() {
    if (screen !== 'read') return;
    const what = app.querySelector('[data-what]'); what.innerHTML = '';
    const stage = app.querySelector('[data-stage]'); stage.innerHTML = '';
    // Each caption is marked with its language and direction, for fonts, screen readers and right-to-left scripts.
    stage.lang = lang; stage.dir = RTL.includes(lang) ? 'rtl' : 'ltr';
    app.querySelector('.reading').classList.toggle('latin', LATIN.includes(lang));
    const ln = languages().find((l) => l.code === lang);
    const aiMode = style === 'ai';
    if (aiMode) what.appendChild(el('span', 'badge', t('badge')));
    else { const w = el('span', 'what'); const n = el('span', null, ln ? ln.name : lang); n.lang = lang; w.appendChild(n); w.appendChild(document.createTextNode(' · ' + t('script'))); what.appendChild(w); }
    const status = app.querySelector('[data-status]'); const led = app.querySelector('[data-led]');
    const live = connected && state && state.status === 'listening';
    led.className = 'led' + (live ? '' : ' off');
    status.textContent = !connected ? t('reconnect') : state && state.paused ? t('paused')
      : live ? (aiMode ? t('notAccess') : t('live')) : (state && state.script ? t('stopped') : t('soon'));
    if (!state) return;
    if (aiMode) return drawGuess(stage);
    const s = state.script;
    if (!s) {
      stage.appendChild(el('p', 'waiting', state.paused ? t('paused') : live ? t('finding') : t('soon')));
      stage.appendChild(el('p', 'tipline', t('tips')));   // tips here, not on the start screens
      return;
    }
    for (const b of s.before || []) {
      const p = el('div', 'prev'); if (who(b)) p.appendChild(el('span', 'w', who(b))); p.appendChild(el('span', 'x', b.text[lang] || '')); stage.appendChild(p);
    }
    const stale = !live || Date.now() - lastScriptAt > 12000;
    const now = el('div', 'now' + (stale ? ' stale' : ''));
    if (who(s)) now.appendChild(el('span', 'w', who(s)));
    now.appendChild(el('span', 'x', s.text[lang] || ''));
    stage.appendChild(now);
    if (stale) stage.appendChild(el('span', 'dots', '.......'));
    fit(stage, now);
  }

  // The newest line must always show in full, whatever the text size and phone (10 December:
  // "how do we ensure that even large captions can fit on a phone?"). Earlier lines are dropped from
  // the top first; if the newest line alone is still too tall, only that line's text gets smaller,
  // never below 20 px. The guest's chosen size is used again for the next line.
  function fit(stage, now) {
    // Lines sit at the bottom, so too much text spills off the top: compare the first line's top
    // with the top of the caption area.
    const over = () => { const f = stage.firstElementChild; return !!f && f.getBoundingClientRect().top < stage.getBoundingClientRect().top - 1; };
    let prev;
    while (over() && (prev = stage.querySelector('.prev'))) prev.remove();
    const x = now.querySelector('.x'); let px = size;
    while (over() && px > 20) { px -= 2; x.style.fontSize = px + 'px'; }
  }

  function drawGuess(stage) {
    // One plain line of text, one colour (18 November: no quotation marks,
    // no colours, no repetition). The badge at the top already says it is the AI version.
    if (!state.ai_offered) { stage.appendChild(el('p', 'waiting', t('aiOff'))); return; }
    const g = state.guess;
    if (!g) { stage.appendChild(el('p', 'waiting', t('soon'))); return; }
    const box = el('div', 'now');
    box.appendChild(el('span', 'x', g.heard[lang] || g.heard[g.spoken] || ''));
    stage.appendChild(box);
  }

  // ---------- connection ----------
  function apply(s) {
    const firstLoad = !state;
    const changedLine = !state || JSON.stringify(state.script) !== JSON.stringify(s.script);
    if (changedLine && s.script) lastScriptAt = Date.now();
    state = s;
    if (firstLoad && moved && lang && languages().find((l) => l.code === lang)) { startReading(); return; }
    if (firstLoad) { showLang(); return; }
    draw();
  }
  async function fetchState() {
    try { const r = await fetch('/state' + Q, { cache: 'no-store' }); if (r.ok) apply(await r.json()); } catch { /* offline */ }
  }
  let tries = 0;
  function connect() {
    const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws' + Q);
    ws.onopen = () => { connected = true; tries = 0; draw(); };
    ws.onmessage = (e) => {
      const s = JSON.parse(e.data);
      apply(s);
      // Tell the server when this update is on screen (used only to measure delay).
      if (typeof s.seq === 'number') requestAnimationFrame(() => {
        try { if (ws.readyState === 1) ws.send(JSON.stringify({ shown: s.seq })); } catch (err) { /* ignore */ }
      });
    };
    ws.onclose = () => {
      connected = false; draw(); tries++;
      setTimeout(connect, Math.min(1000 * tries, 5000));
      if (tries > 2) fetchState();
    };
  }
  let wasStale = false;      // grey a line that has been showing a long time
  setInterval(() => { const st = Date.now() - lastScriptAt > 12000; if (st !== wasStale) { wasStale = st; draw(); } }, 1000);
  // ---------- no play chosen: list the plays ----------
  async function choosePlay() {
    screen = 'plays'; document.documentElement.lang = 'fr'; use('t-plays');
    let plays = [];
    try { plays = await (await fetch('/plays', { cache: 'no-store' })).json(); } catch { /* offline */ }
    const live = plays.filter((p) => p.live);
    if (live.length === 1) { location.replace('/p/' + encodeURIComponent(live[0].id)); return; }
    const list = app.querySelector('[data-plays]');
    const shown = live.length ? live : plays;
    app.querySelector('[data-none]').hidden = live.length > 0;
    shown.forEach((p, i) => {
      const a = el('a', 'go'); a.style.flexDirection = 'column'; a.style.textAlign = 'center'; a.style.padding = '12px 18px';
      if (names(p)) showName(a, p); else a.textContent = `Pièce ${i + 1} · Play ${i + 1}`;
      a.href = '/p/' + encodeURIComponent(p.id); a.style.textDecoration = 'none';
      a.style.marginBottom = '12px'; list.appendChild(a);
    });
    if (!shown.length) list.appendChild(el('p', 'waiting', 'Aucune pièce pour le moment · No plays right now'));
  }

  // Follow the play that is on now. If this phone's play is not running and exactly one other play
  // is (staff started a different video or production), move there, keeping the language and
  // caption style, and go straight to the captions (19 November: "my phone still showed
  // the old captions from a previous moliere production and didn't seem to refresh").
  let moved = false;
  try { moved = sessionStorage.getItem('odc_moved') === '1'; sessionStorage.removeItem('odc_moved'); } catch { /* fine */ }
  // "Change play" link: only when another play is running too, e.g. two demos at once
  // (4 December: "There may be two demos going on at the same time."). It opens the list
  // of running plays only, so plays that are not on never appear.
  let otherLive = false;
  function paintOther() { const a = app.querySelector('[data-other]'); if (a) a.hidden = !otherLive; }
  async function followLive() {
    try {
      const live = (await (await fetch('/plays', { cache: 'no-store' })).json()).filter((p) => p.live);
      otherLive = live.length >= 2 && live.some((p) => p.id === PID);
      paintOther();
      if (live.length !== 1 || live[0].id === PID) return;
      try { sessionStorage.setItem('odc_moved', '1'); } catch { /* fine */ }
      location.replace('/p/' + encodeURIComponent(live[0].id));
    } catch { /* offline: try again later */ }
  }

  if (!PID) { choosePlay(); return; }
  setInterval(followLive, 8000);
  followLive();
  showLang();
  fetchState().then(connect);
})();
