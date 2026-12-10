// Productions and caption upload.
const $ = (id) => document.getElementById(id);
let productions = [], selected = null, pendingToken = null;

function toast(text) {
  const t = $('toast'); t.textContent = text; t.style.display = 'block';
  clearTimeout(toast.timer); toast.timer = setTimeout(() => (t.style.display = 'none'), 4000);
}
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (r.status === 401) { location.href = '/login?next=/setup/captions'; throw new Error('signed out'); }
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}
function el(tag, text, cls) { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; }

// Staff see each play under its own name, in the language the actors speak (19 November).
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


async function load(selectId) {
  const ov = await api('/api/overview');
  productions = ov.productions;
  $('navSettings').hidden = ov.role !== 'admin';
  const list = $('list'); list.innerHTML = '';
  if (!productions.length) list.appendChild(el('p', 'No productions yet.', 'muted'));
  for (const p of productions) {
    const a = el('a'); a.href = '#' + p.id;
    a.setAttribute('aria-current', String(p.id === (selectId || (selected && selected.id))));
    a.appendChild(el('b', staffName(p)));
    a.appendChild(el('span', `Spoken in ${p.spoken === 'fr' ? 'French' : 'English'} · ${p.count} lines`, 'muted'));
    const chips = el('span', null, 'chips');
    const codes = p.languages.map((l) => l.code);
    for (const [code, name] of [['fr', 'Français'], ['en', 'English']]) {
      chips.appendChild(el('span', codes.includes(code) ? name + ' ✓' : name + ' missing', 'chip ' + (codes.includes(code) ? 'good' : 'bad')));
    }
    if (!p.title_fr) chips.appendChild(el('span', 'French name missing', 'chip bad'));
    for (const l of p.languages.filter((l) => !['fr', 'en'].includes(l.code))) { const c = el('span', null, 'chip good'); const b = el('bdi', l.name); b.lang = l.code; c.appendChild(b); c.appendChild(document.createTextNode(' ✓')); chips.appendChild(c); }
    a.appendChild(chips);
    a.addEventListener('click', (e) => { e.preventDefault(); open(p.id); });
    list.appendChild(a);
  }
  const want = selectId || (selected && selected.id) || location.hash.slice(1) || (productions[0] && productions[0].id);
  if (want && productions.find((p) => p.id === want)) open(want); else $('editor').hidden = true;
}

async function open(id) {
  selected = await api('/api/productions/' + encodeURIComponent(id));
  history.replaceState(null, '', '#' + id);
  document.querySelectorAll('#list a').forEach((a) => a.setAttribute('aria-current', String(a.hash === '#' + id)));
  $('editor').hidden = false;
  $('edit-h').textContent = staffName(selected);
  $('title').value = selected.title; $('titleFr').value = selected.title_fr || ''; $('author').value = selected.author || ''; $('authorFr').value = selected.author_fr || ''; $('youtube').value = selected.youtube || ''; $('spoken').value = selected.spoken;
  $('current').textContent = selected.lines.length
    ? `Saved now: ${selected.lines.length} lines in ${selected.languages.map((l) => l.name).join(', ')}.`
    : 'No captions saved yet.';
  $('checkCard').hidden = true; pendingToken = null; $('file').value = '';
  drawNames();
}

const RTL = ['ar', 'he', 'fa', 'ur', 'ps', 'yi'];
// Each character once, with the name used most in each language. Names come only from the
// caption table (21 November: no typing boxes). Older names typed here are still shown.
function characters(lines, langs, typed) {
  const found = new Map();
  for (const l of lines) {
    const s = (l.speaker || '').trim(); if (!s) continue;
    if (!found.has(s)) found.set(s, {});
    const per = found.get(s);
    for (const [code, name] of Object.entries(l.names || {})) { per[code] = per[code] || {}; per[code][name] = (per[code][name] || 0) + 1; }
  }
  return [...found].map(([speaker, per]) => {
    const names = {};
    for (const lang of langs) {
      const counts = per[lang.code];
      names[lang.code] = counts ? Object.keys(counts).sort((x, y) => counts[y] - counts[x])[0] : (((typed || {})[speaker] || {})[lang.code] || '');
    }
    return { speaker, names };
  });
}
function drawCharacters(table, list, langs) {
  table.innerHTML = '';
  const head = el('tr');
  for (const l of langs) { const th = el('th', l.name); th.scope = 'col'; th.lang = l.code; head.appendChild(th); }
  const thead = el('thead'); thead.appendChild(head); table.appendChild(thead);
  const body = el('tbody');
  for (const c of list) {
    const tr = el('tr');
    for (const l of langs) {
      const own = c.names[l.code];
      const td = el('td', own || c.speaker, own ? '' : 'muted');
      if (own) { td.lang = l.code; td.dir = RTL.includes(l.code) ? 'rtl' : 'ltr'; }
      tr.appendChild(td);
    }
    body.appendChild(tr);
  }
  table.appendChild(body);
}
function drawNames() {
  const list = characters(selected.lines, selected.languages, selected.names);
  $('namesCard').hidden = !list.length;
  if (list.length) drawCharacters($('namesTable'), list, selected.languages);
}

$('addBtn').addEventListener('click', async () => {
  const title = prompt('Name of the production in English');
  if (!title) return;
  const titleFr = prompt('Name of the production in French (type it again if it is the same)') || '';
  const author = prompt('Author or speaker in English, for example Molière (you can leave this empty)') || '';
  const authorFr = prompt('Author or speaker in French (leave this empty if it is the same)') || '';
  const p = await api('/api/productions', { title, title_fr: titleFr, author, author_fr: authorFr, spoken: 'fr' });
  await load(p.id);
  toast('Production added. Add the YouTube link and the caption table.');
});
$('saveDetails').addEventListener('click', async () => {
  try {
    await api('/api/productions/' + selected.id, { title: $('title').value, title_fr: $('titleFr').value, author: $('author').value, author_fr: $('authorFr').value, youtube: $('youtube').value, spoken: $('spoken').value });
    toast('Saved.'); await load(selected.id);
  } catch (e) { toast(e.message); }
});
$('deleteBtn').addEventListener('click', async () => {
  if (!confirm(`Delete "${staffName(selected)}" and its captions? This cannot be undone.`)) return;
  try { await api(`/api/productions/${selected.id}/delete`, {}); selected = null; location.hash = ''; await load(); toast('Deleted.'); }
  catch (e) { toast(e.message); }
});

async function check(file) {
  const fd = new FormData(); fd.append('file', file);
  const r = await fetch(`/api/productions/${selected.id}/check`, { method: 'POST', body: fd });
  if (!r.ok) { toast(await r.text()); return; }
  const res = await r.json();
  pendingToken = res.token;
  $('checkCard').hidden = false;
  const v = $('verdict'); v.innerHTML = '';
  v.className = 'alert ' + (res.ok ? 'good' : 'bad');
  v.appendChild(el('b', res.ok ? `Ready to save: ${res.count} lines` : 'Not saved: please fix the table'));
  if (res.ok) v.appendChild(el('span', 'Check the character names and the first lines below, then press Save captions. The phones will use the new captions next time they start.'));
  for (const p of res.problems) v.appendChild(el('span', p));
  const notes = $('checkNotes'); notes.innerHTML = ''; notes.hidden = !(res.notes && res.notes.length);
  if (!notes.hidden) { notes.appendChild(el('b', 'Please check the character names')); for (const n of res.notes) notes.appendChild(el('span', n)); notes.appendChild(el('span', 'You can still save. To fix a name, correct the table and upload it again.')); }
  $('checkNamesWrap').hidden = !(res.characters && res.characters.length);
  if (res.characters && res.characters.length) drawCharacters($('checkNames'), res.characters, res.languages);
  if (!res.ok) v.appendChild(el('span', 'The captions saved now are unchanged.'));
  const chips = $('checkChips'); chips.innerHTML = '';
  chips.appendChild(el('span', `${res.count} lines found`, 'chip good'));
  const missing = res.missing || {};
  for (const l of res.languages) chips.appendChild(el('span', missing[l.code] ? `${l.name}: ${missing[l.code].length} missing` : `${l.name} ✓`, 'chip ' + (missing[l.code] ? 'bad' : 'good')));
  for (const code of ['fr', 'en']) if (!res.languages.find((l) => l.code === code)) chips.appendChild(el('span', (code === 'fr' ? 'Français' : 'English') + ': no column', 'chip bad'));
  if (res.ignored && res.ignored.length) chips.appendChild(el('span', 'Not used: ' + res.ignored.join(', '), 'chip'));
  const t = $('preview'); t.innerHTML = '';
  const langs = [...res.languages];
  for (const code of ['fr', 'en']) if (!langs.find((l) => l.code === code)) langs.splice(code === 'fr' ? 0 : 1, 0, { code, name: code === 'fr' ? 'Français' : 'English' });
  const head = el('tr'); ['#', 'Speaker', ...langs.map((l) => l.name)].forEach((h) => { const th = el('th', h); th.scope = 'col'; head.appendChild(th); });
  const thead = el('thead'); thead.appendChild(head); t.appendChild(thead);
  const body = el('tbody');
  for (const line of res.lines) {
    const tr = el('tr'); tr.appendChild(el('td', String(line.n), 'muted')); tr.appendChild(el('td', line.speaker));
    for (const l of langs) { const text = line.text[l.code]; tr.appendChild(el('td', text || 'Missing', text ? '' : 'missing')); }
    body.appendChild(tr);
  }
  t.appendChild(body);
  $('saveCaptions').disabled = !res.ok;
  $('checkCard').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

$('file').addEventListener('change', (e) => { if (e.target.files[0]) check(e.target.files[0]); });
const drop = $('drop');
drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
drop.addEventListener('dragleave', () => drop.classList.remove('over'));
drop.addEventListener('drop', (e) => { e.preventDefault(); drop.classList.remove('over'); if (e.dataTransfer.files[0]) check(e.dataTransfer.files[0]); });
$('againBtn').addEventListener('click', () => $('file').click());
$('saveCaptions').addEventListener('click', async () => {
  try {
    const r = await api(`/api/productions/${selected.id}/save`, { token: pendingToken });
    toast(`Saved ${r.count} lines.`); await load(selected.id);
  } catch (e) { toast(e.message); }
});

load().catch((e) => toast(e.message));
