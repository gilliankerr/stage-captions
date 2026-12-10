// Setup page: choose production, play video, send sound to the server, watch status.
const $ = (id) => document.getElementById(id);
let overview = null, live = null, audio = null, previewLang = 'en';
// The production this computer runs. Several productions can run at once, each from its own computer.
let PID = new URLSearchParams(location.search).get('p') || '';
const Q = () => '?p=' + encodeURIComponent(PID);

function toast(text) {
  const t = $('toast'); t.textContent = text; t.style.display = 'block';
  clearTimeout(toast.timer); toast.timer = setTimeout(() => (t.style.display = 'none'), 4000);
}

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (r.status === 401) { location.href = '/login?next=/setup'; throw new Error('signed out'); }
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

function youtubeId(url) {
  try {
    const u = new URL(url);
    if (u.hostname.includes('youtu.be')) return u.pathname.slice(1);
    return u.searchParams.get('v') || (u.pathname.match(/\/(embed|shorts|live)\/([\w-]+)/) || [])[2] || '';
  } catch { return ''; }
}

function langName(code) {
  const p = live && live.production;
  const l = p && p.languages.find((x) => x.code === code);
  return l ? l.name : code;
}

// Staff see each play under its own name, in the language the actors speak (19 November:
// the English names of the Molière plays made the list "unrecognizable").
function staffName(p) {
  return (p.spoken === 'fr' && p.title_fr) ? withAuthor(p.title_fr, p.author_fr || p.author) : withAuthor(p.title, p.author || p.author_fr);
}
// A play's name with its author or speaker in brackets after the title itself, before any
// " – " detail: "Le Médecin malgré lui (Molière) – Dario Fo (6 min)" (19 November).
function withAuthor(name, author) {
  if (!author) return name;
  const i = name.indexOf(' – ');
  return i < 0 ? `${name} (${author})` : `${name.slice(0, i)} (${author})${name.slice(i)}`;
}


async function load() {
  overview = await api('/api/overview' + (PID ? Q() : ''));
  // Each role sees only what it can use (operator, manager, admin; 10 December).
  const rank = { operator: 0, manager: 1, admin: 2 }[overview.role] || 0;
  $('navCaptions').hidden = $('navPasswords').hidden = rank < 1;
  $('settings').hidden = rank < 2;
  if (!PID || !overview.productions.find((x) => x.id === PID)) PID = overview.settings.active || (overview.productions[0] || {}).id || '';
  history.replaceState(null, '', PID ? '/setup' + Q() : '/setup');
  $('nokey').hidden = overview.speech_ready;
  $('practice').hidden = !overview.practice;
  const sel = $('production');
  sel.innerHTML = '';
  if (!overview.productions.length) {
    sel.innerHTML = '<option value="">No productions yet. Add one under Productions and captions.</option>';
  }
  for (const p of overview.productions) {
    const o = document.createElement('option');
    o.value = p.id;
    o.textContent = staffName(p) + (p.count ? '' : ' (no captions yet)') + ((overview.running || []).includes(p.id) ? ' · captions running' : '');
    sel.appendChild(o);
  }
  sel.value = PID;
  const base = overview.public_url.replace(/^https?:\/\//, '');
  $('address').textContent = PID ? base + '/p/' + PID : base;
  $('fullAddress').textContent = $('address').textContent;
  $('nextAddress').textContent = base + '/next' + (PID ? Q() : '');
  document.querySelectorAll('img[src^="/qr.svg"]').forEach((img) => { img.src = '/qr.svg' + (PID ? Q() : ''); });
  document.querySelector('a[href^="/setup/sign"]').href = '/setup/sign' + (PID ? Q() : '');
  document.querySelector('a[href^="/next"]').href = '/next' + (PID ? Q() : '');
  $('aiOffered').checked = overview.settings.ai_offered;
  $('humanEnabled').checked = overview.settings.human_enabled;
  $('noiseFilter').checked = !!overview.settings.noise_filter;
  $('theatreName').value = overview.theatre || '';
  $('humanBox').hidden = !overview.settings.human_enabled;
  showTranslation();
  showProduction();
}

function showProduction() {
  const p = overview.productions.find((x) => x.id === PID);
  const facts = $('facts'); facts.innerHTML = '';
  const box = $('videoBox'); box.innerHTML = '';
  if (!p) return;
  const spoken = p.spoken === 'fr' ? 'French' : 'English';
  const chips = ['Actors speak: ' + spoken,
    'Phones can show: ' + (p.languages.map((l) => '\u2068' + l.name + '\u2069').join(', ') || 'no captions yet'), p.count + ' lines'];
  for (const c of chips) { const s = document.createElement('span'); s.className = 'chip'; s.textContent = c; facts.appendChild(s); }
  const id = youtubeId(p.youtube || '');
  if (id) {
    const f = document.createElement('iframe');
    f.className = 'video'; f.title = 'Video: ' + p.title;
    // cc_load_policy=0 asks for no YouTube captions; captionsOff() also turns them off once it plays,
    // because YouTube can still show them if the viewer's own YouTube setting says so.
    f.id = 'ytVideo';
    f.src = 'https://www.youtube-nocookie.com/embed/' + encodeURIComponent(id) + '?rel=0&cc_load_policy=0&enablejsapi=1&origin=' + encodeURIComponent(location.origin);
    f.allow = 'autoplay; encrypted-media; picture-in-picture; fullscreen';
    f.referrerPolicy = 'strict-origin-when-cross-origin';
    box.appendChild(f);
    captionsOff();
  } else {
    box.innerHTML = '<div class="video" style="display:flex;align-items:center;justify-content:center;color:#C9CFD8">No video link for this production yet.</div>';
  }
  const langs = p.languages.length ? p.languages : [{ code: 'en', name: 'English' }];
  const pl = $('previewLang'); pl.innerHTML = '';
  for (const l of langs) { const o = document.createElement('option'); o.value = l.code; o.lang = l.code; o.textContent = l.name; pl.appendChild(o); }
  if (!langs.find((l) => l.code === previewLang)) previewLang = langs[0].code;
  pl.value = previewLang;
}

// Keeps YouTube's own captions off: they would distract from ours.
function captionsOff() {
  const attach = () => {
    const f = $('ytVideo'); if (!f || f.dataset.yt) return;
    f.dataset.yt = '1';
    const off = (p) => { try { p.unloadModule('captions'); p.unloadModule('cc'); } catch { /* not ready */ } };
    const player = new YT.Player(f, { events: {
      onReady: (e) => off(e.target),
      onStateChange: (e) => { if (e.data === 1) off(e.target); },   // 1: playing
      onApiChange: (e) => off(e.target) } });
  };
  if (window.YT && window.YT.Player) return attach();
  const before = window.onYouTubeIframeAPIReady;
  window.onYouTubeIframeAPIReady = () => { if (before) before(); attach(); };
  if (!document.querySelector('script[src*="youtube.com/iframe_api"]')) {
    const sc = document.createElement('script'); sc.src = 'https://www.youtube.com/iframe_api'; document.head.appendChild(sc);
  }
}

$('production').addEventListener('change', async (e) => {
  if (audio) { toast('Stop captions on this computer before choosing another production.'); e.target.value = PID; return; }
  PID = e.target.value;
  try { await api('/api/active', { id: PID }); await load(); connectControl(); }
  catch (err) { toast(err.message); }
});
$('previewLang').addEventListener('change', (e) => { previewLang = e.target.value; render(); });
try { const saved = localStorage.getItem('odc_source'); if (saved === 'tab' || saved === 'mic') $('source').value = saved; } catch { /* optional */ }
// Phones and tablets can't share a page's sound (Chrome on Android refuses at once, with a
// misleading "cancelled" error), so the video choice is turned off there and the microphone is
// used (9 December: on a Pixel 9 the video played but "What phones see" never changed).
const CAN_SHARE_TAB = !!(navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia)
  && !(navigator.userAgentData ? navigator.userAgentData.mobile : /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent))
  && !(/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);   // iPad asking for the desktop site
if (!CAN_SHARE_TAB) {
  const tab = $('source').querySelector('option[value="tab"]');
  tab.disabled = true; tab.textContent = 'The video on this page (computers only)';
  $('source').value = 'mic';
  $('phoneNote').hidden = false;
}
// A live show uses a microphone and has no video: hide the video step and say so.
// On a phone the video stays, so the microphone can hear it played out loud.
function showSource() {
  const mic = $('source').value === 'mic';
  $('videoCard').hidden = mic && CAN_SHARE_TAB;
  $('phones-h').textContent = (mic ? '2' : '3') + '. Guests scan the code';
  STATUS.ready[1] = mic ? 'Press Start captions when the play begins.' : 'Press Start captions, then play the video.';
  if (!audio && (!live || live.status === 'ready')) $('statusDetail').textContent = STATUS.ready[1];
}
$('source').addEventListener('change', (e) => {
  showSource();
  try { localStorage.setItem('odc_source', e.target.value); } catch { /* optional */ }
  if (audio) toast('Stop captions, then start again to use the new sound source.');
});

// Explains the browser's own share box before it opens.
function shareNoteOk() {
  return new Promise((resolve) => {
    const d = $('shareNote');
    const done = (ok) => { d.close(); $('shareGo').onclick = $('shareCancel').onclick = d.oncancel = null; resolve(ok); };
    $('shareGo').onclick = () => done(true);
    $('shareCancel').onclick = () => done(false);
    d.oncancel = () => done(false);
    d.showModal(); $('shareGo').focus();
  });
}
$('aiOffered').addEventListener('change', async (e) => { await api('/api/settings', { ai_offered: e.target.checked }); });
$('saveTheatre').addEventListener('click', async () => {
  await api('/api/settings', { theatre_name: $('theatreName').value });
  location.reload();     // every heading shows the new name
});

$('noiseFilter').addEventListener('change', async (e) => {
  await api('/api/settings', { noise_filter: e.target.checked }); });
$('humanEnabled').addEventListener('change', async (e) => {
  await api('/api/settings', { human_enabled: e.target.checked }); $('humanBox').hidden = !e.target.checked; });
// Translation model for AI guesses: choose, try, then use.
function showTranslation() {
  const t = overview.translation || {}, chosen = overview.settings.translate_model || '';
  const sel = $('translateModel');
  const known = [...sel.options].some((o) => o.value === chosen);
  sel.value = known ? chosen : 'other';
  $('otherModel').value = known ? '' : chosen;
  $('otherModelBox').hidden = sel.value !== 'other';
  sel.options[0].textContent = 'Standard (from the server settings: ' + (t.default || 'none') + ')';
  const off = t.service !== 'openrouter';
  ['translateModel', 'otherModel', 'tryModel', 'useModel'].forEach((id) => { $(id).disabled = off; });
  $('translateNote').textContent = off
    ? 'Translation needs OPENROUTER_API_KEY in the server settings.'
    : 'Now using: ' + t.model + '. A change takes effect right away, for every production.';
}
function chosenModel() {
  const v = $('translateModel').value;
  return v === 'other' ? $('otherModel').value.trim() : v;
}
$('translateModel').addEventListener('change', (e) => {
  $('otherModelBox').hidden = e.target.value !== 'other'; $('tryResult').textContent = '';
  if (e.target.value === 'other') $('otherModel').focus();
});
$('tryModel').addEventListener('click', async () => {
  const box = $('tryResult');
  if ($('translateModel').value === 'other' && !chosenModel()) { box.textContent = 'Type a model name first.'; return; }
  box.textContent = 'Trying…'; $('tryModel').disabled = true;
  try {
    const r = await api('/api/try-translation', { model: chosenModel() || (overview.translation || {}).default });
    box.innerHTML = '';
    if (!r.ok) { box.textContent = 'That model didn\'t work: ' + r.problem; return; }
    const head = document.createElement('b'); head.textContent = r.model + ' worked:'; box.appendChild(head);
    for (const x of r.results) {
      const d = document.createElement('div');
      d.textContent = x.from + ' → ' + x.to;
      box.appendChild(d);
    }
  } catch (err) { box.textContent = err.message; }
  finally { $('tryModel').disabled = false; }
});
$('useModel').addEventListener('click', async () => {
  if ($('translateModel').value === 'other' && !chosenModel()) { $('tryResult').textContent = 'Type a model name first.'; return; }
  try {
    const s = await api('/api/settings', { translate_model: chosenModel() });
    overview.settings = s; overview = await api('/api/overview' + (PID ? Q() : '')); showTranslation();
    toast('Translation model saved.');
  } catch (err) { toast(err.message); }
});
$('muteBtn').addEventListener('click', () => api('/api/mute', { p: PID, muted: !(live && live.ai_muted) }));
$('fullBtn').addEventListener('click', () => { $('full').hidden = false; });
$('closeFull').addEventListener('click', () => { $('full').hidden = true; });

const STATUS = {
  ready: ['Ready', 'Press Start captions, then play the video.', ''],
  starting: ['Starting…', 'Connecting to the listening service.', 'warn'],
  listening: ['Live', '', 'live'],
  reconnecting: ['Reconnecting…', 'The listening service connection dropped. Trying again.', 'warn'],
  failed: ['Stopped: listening failed', 'Check the internet connection, then press Start captions again.', 'warn'],
  stopped: ['Stopped', 'Press Start captions to begin again.', ''],
};

function render() {
  if (!live) return;
  const running = !!audio;
  const [text, detail, cls] = STATUS[live.status] || [live.status, '', ''];
  $('dot').className = 'dot ' + cls;
  let statusText = text, statusDetail = detail;
  if (live.status === 'listening') {
    statusText = 'Live: hearing ' + (live.production && live.production.spoken === 'fr' ? 'French' : 'English');
    statusDetail = live.manual ? 'A person is cueing (backup Next). Automatic captions are paused.'
      : live.script ? `Following the script at line ${live.script.line + 1} of ${live.script.of}.`
      : 'Listening. Captions begin once the app recognises a line.';
    if (live.resting) {   // a long quiet, such as an interval: nothing is charged, nothing to press
      statusText = 'Live: resting during a quiet spell';
      statusDetail = 'No words for a few minutes. Listening starts again by itself when there is sound. Nothing to press.';
    }
  }
  if (live.detail && live.status !== 'listening') statusDetail = live.detail;
  $('hearingBox').hidden = !running;
  const sp = live.production && live.production.spoken, g0 = live.guess;
  const heard = (g0 && g0.heard && (g0.heard[sp] || Object.values(g0.heard)[0])) || live.heard_recent;
  $('hearing').textContent = heard || 'nothing yet';
  $('statusText').textContent = statusText;
  $('statusDetail').textContent = statusDetail;
  const btn = $('startBtn');
  btn.className = running ? 'big stop' : 'primary big';
  btn.querySelector('span').textContent = running ? 'Stop captions' : 'Start captions';
  $('phoneCount').textContent = live.phones + ' connected';
  $('previewLangName').textContent = langName(previewLang); $('previewLangName').lang = previewLang;
  const RTL = ['ar', 'he', 'fa', 'ur', 'ps', 'yi'];
  const LATIN = ['fr', 'en', 'es', 'de', 'it', 'pt', 'nl', 'pl', 'tl', 'vi', 'tr', 'so', 'ht'];
  for (const id of ['pvWho', 'pvLine', 'pvHeard', 'pvGuess']) { $(id).lang = previewLang; $(id).dir = RTL.includes(previewLang) ? 'rtl' : 'ltr'; }
  $('pvWho').parentElement.classList.toggle('latin', LATIN.includes(previewLang));
  const s = live.script;
  $('pvWho').textContent = s ? ((s.names && s.names[previewLang]) || s.speaker) : '';
  $('pvLine').textContent = s ? (s.text[previewLang] || '') : (live.paused ? 'Captions paused' : 'Waiting for the first line.');
  const g = live.guess;
  // Same as the phones: one plain line, no quotation marks or purple guess (18 November).
  $('pvHeard').textContent = live.ai_muted ? 'Muted' : g ? (g.heard[previewLang] || '') : '';
  $('pvGuess').textContent = '';
  $('muteBtn').textContent = live.ai_muted ? 'Unmute AI guesses' : 'Mute AI guesses';
}

let control = null;
function connectControl() {
  if (control) { control.onclose = null; control.close(); }
  if (!PID) return;
  const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws/control' + Q());
  control = ws;
  ws.onmessage = (e) => { if (control === ws) { live = JSON.parse(e.data); render(); } };
  ws.onclose = () => { if (control === ws) setTimeout(connectControl, 2000); };
}

// ---------- sound ----------
const WORKLET = `
class Pcm16 extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Int16Array(1600); this.n = 0; this.sum = 0; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      const v = Math.max(-1, Math.min(1, ch[i]));
      this.buf[this.n++] = v < 0 ? v * 0x8000 : v * 0x7fff;
      this.sum += v * v;
      if (this.n === this.buf.length) {
        this.port.postMessage({ pcm: this.buf.buffer, level: Math.sqrt(this.sum / this.n) }, [this.buf.buffer]);
        this.buf = new Int16Array(1600); this.n = 0; this.sum = 0;
      }
    }
    return true;
  }
}
registerProcessor('pcm16', Pcm16);`;

// Practice mode: no microphone or video sound is needed; send silence to keep the link open.
function silentStream() {
  const c = new AudioContext();
  const dest = c.createMediaStreamDestination(), osc = c.createOscillator(), g = c.createGain();
  g.gain.value = 0; osc.connect(g).connect(dest); osc.start();
  dest.stream.practiceCtx = c;
  return dest.stream;
}

async function getSound(source) {
  if (source === 'tab') {
    const s = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true, preferCurrentTab: true, selfBrowserSurface: 'include' });
    s.getVideoTracks().forEach((t) => t.stop());
    if (!s.getAudioTracks().length) { s.getTracks().forEach((t) => t.stop()); throw new Error('No sound was shared. Press Start captions again and turn on "Also share tab audio".'); }
    return new MediaStream(s.getAudioTracks());
  }
  return navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: true, channelCount: 1 } });
}

let lastSound = 0;
setInterval(() => {
  if (!audio) { $('soundHint').textContent = ''; return; }
  if (overview && overview.practice) { $('soundHint').textContent = 'Practice mode: no sound needed.'; return; }
  if (audio.lostSince) { $('soundHint').textContent = 'Connection to the server lost. Reconnecting… Keep the video playing.'; return; }
  const quiet = Date.now() - Math.max(lastSound, audio.started) > 4000;
  $('soundHint').textContent = !quiet ? 'Sound is coming in.'
    : $('source').value === 'tab' ? 'No sound yet. Is the video playing, with its volume up?'
    : 'No sound yet. Check the microphone is plugged in and the sound is loud enough.';
}, 1000);

async function start() {
  if (!overview.speech_ready) throw new Error('The speech service key is not set on the server yet.');
  if (!PID) throw new Error('Choose a production first.');
  if (!overview.practice && $('source').value === 'tab' && !(await shareNoteOk())) return;
  const stream = overview.practice ? silentStream() : await getSound($('source').value);
  const ctx = new AudioContext({ sampleRate: 16000 });
  const url = URL.createObjectURL(new Blob([WORKLET], { type: 'text/javascript' }));
  await ctx.audioWorklet.addModule(url);
  const node = new AudioWorkletNode(ctx, 'pcm16');
  ctx.createMediaStreamSource(stream).connect(node);
  const bars = [...$('meter').children];
  node.port.onmessage = (e) => {
    const ws = audio && audio.ws;
    if (ws && ws.readyState === 1) ws.send(e.data.pcm);
    if (e.data.level > 0.01) lastSound = Date.now();
    const lit = Math.min(bars.length, Math.round(e.data.level * 40));
    bars.forEach((b, i) => b.classList.toggle('on', i < lit));
  };
  let lock = null;
  try { lock = await navigator.wakeLock.request('screen'); } catch { /* optional */ }
  audio = { stream, ctx, lock, started: Date.now(), opened: false, lostSince: null, tries: 0, retry: null };
  openSound(audio);
  render();
}

// The link that carries the sound to the server. If it drops after working, it is opened
// again by itself (for up to 2 minutes), so a short internet blink does not stop captions.
const GIVE_UP_MS = 120000;
function openSound(a) {
  const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws/audio' + Q());
  ws.binaryType = 'arraybuffer';
  a.ws = ws;
  ws.onopen = () => {
    if (audio !== a || a.ws !== ws) return;
    if (a.lostSince) toast('Connected again. Captions continue.');
    a.opened = true; a.lostSince = null; a.tries = 0;
    render();
  };
  ws.onclose = (e) => {
    if (audio !== a || a.ws !== ws) return;
    if (e.reason || !a.opened) {          // the server said why, or it never connected
      stopSound();
      toast(e.reason || 'Could not connect to the server. Check the internet, then press Start captions again.');
      return;
    }
    a.lostSince = a.lostSince || Date.now();
    if (Date.now() - a.lostSince > GIVE_UP_MS) {
      stopSound();
      toast('Captions stopped: no connection to the server for 2 minutes. Press Start captions to try again.');
      return;
    }
    a.tries++;
    a.retry = setTimeout(() => { if (audio === a) openSound(a); }, Math.min(1000 * a.tries, 5000));
    render();
  };
}

function stopSound() {
  if (!audio) return;
  const a = audio; audio = null;
  clearTimeout(a.retry);
  a.stream.getTracks().forEach((t) => t.stop());
  if (a.stream.practiceCtx) a.stream.practiceCtx.close();
  a.ctx.close();
  if (a.ws && a.ws.readyState <= 1) a.ws.close(1000, 'stop');   // 1000: Stop pressed, captions end now
  if (a.lock) a.lock.release().catch(() => {});
  [...$('meter').children].forEach((b) => b.classList.remove('on'));
  render();
}

$('startBtn').addEventListener('click', async () => {
  if (audio) { stopSound(); return; }
  try { await start(); }
  catch (err) {
    stopSound();
    toast(err.name === 'NotAllowedError'
      ? ($('source').value === 'tab' ? 'Sharing was cancelled. Press Start captions to try again.' : 'Please allow the microphone, then press Start captions again.')
      : (err.message || 'Could not start.'));
  }
});

showSource();
load().then(connectControl).catch((e) => toast(e.message));
