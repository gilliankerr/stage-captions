// Backup Next page: Next, Back, Pause and Take over (only when turned on in Settings).
(function () {
const $ = (id) => document.getElementById(id);
let live = null;
const PID = new URLSearchParams(location.search).get('p') || '';
const Q = PID ? '?p=' + encodeURIComponent(PID) : '';
async function cue(action) {
  const r = await fetch('/api/cue', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action, p: PID || undefined }) });
  if (r.status === 401) location.href = '/login?next=' + encodeURIComponent('/next' + Q);
}
['next', 'back', 'pause'].forEach((a) => $(a).addEventListener('click', () => cue(a)));
$('take').addEventListener('click', () => cue(live && live.manual ? 'handback' : 'take'));
function line(l, lang) {
  if (!l) return '—';
  const name = (l.names && l.names[lang]) || l.speaker;
  return (name ? name + ': ' : '') + (l.text[lang] || '');
}
const RTL = ['ar', 'he', 'fa', 'ur', 'ps', 'yi'];
function render() {
  if (!live) return;
  const spoken = live.production ? live.production.spoken : 'fr';
  $('off').hidden = live.human_enabled;
  ['next', 'back', 'pause', 'take'].forEach((id) => { $(id).disabled = !live.human_enabled; });
  $('badge').textContent = live.manual ? 'You are cueing' : 'Automatic';
  $('badge').style.background = live.manual ? '#FFB547' : '#7FD6A0';
  $('explain').textContent = live.manual ? 'Automatic captions are paused. Phones show the line you send.'
    : 'The AI is cueing. Press Take over, or Next, if it goes wrong.';
  $('take').textContent = live.manual ? 'Hand back to automatic' : 'Take over';
  for (const id of ['nowText', 'nextText']) { $(id).lang = spoken; $(id).dir = RTL.includes(spoken) ? 'rtl' : 'ltr'; }
  const s = live.script;
  $('nowLab').textContent = 'Showing now' + (s ? ` · ${s.line + 1} of ${s.of}` : '');
  $('nowText').textContent = s ? line(s, spoken) : (live.paused ? 'Paused' : 'Nothing yet');
  const n = live.next_line;
  $('nextLab').textContent = 'Next' + (n ? ` · ${n.line + 1}` : '');
  $('nextText').textContent = n ? line(n, spoken) : 'End of script';
}
function connect() {
  const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws/control' + Q);
  ws.onmessage = (e) => { live = JSON.parse(e.data); render(); };
  ws.onclose = () => setTimeout(connect, 2000);
}
connect();
})();
