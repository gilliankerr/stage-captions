// Passwords page: the admin sets the manager and operator passwords; the manager sets the
// operator's (10 December: "we can't use one password for all").
const $ = (id) => document.getElementById(id);

function toast(text) {
  const t = $('toast'); t.textContent = text; t.style.display = 'block';
  clearTimeout(toast.timer); toast.timer = setTimeout(() => (t.style.display = 'none'), 5000);
}

async function load() {
  const r = await fetch('/api/passwords');
  if (r.status === 401) { location.href = '/login?next=/setup/passwords'; return; }
  if (r.status === 403) { location.href = '/login?role=manager&next=/setup/passwords'; return; }
  const info = await r.json();
  for (const role of ['manager', 'operator']) {
    $('box-' + role).hidden = !info.can_set.includes(role);
    $('state-' + role).textContent = info.set[role]
      ? 'Set. Saving a new one replaces it.'
      : 'Not set yet: no one can sign in as ' + role + ' until you set it.';
  }
  $('box-admin').hidden = info.role !== 'admin';
}

for (const role of ['manager', 'operator']) {
  $('form-' + role).addEventListener('submit', async (e) => {
    e.preventDefault();
    const pw = $('new-' + role).value, again = $('again-' + role).value;
    if (pw !== again) { toast('The two passwords are different. Please type them again.'); return; }
    const r = await fetch('/api/passwords', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role, password: pw }) });
    if (!r.ok) { toast(await r.text()); return; }
    $('new-' + role).value = $('again-' + role).value = '';
    toast('The ' + role + ' password is saved. Give it only to the people who need it.');
    load();
  });
}

load();
