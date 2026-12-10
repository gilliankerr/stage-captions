// Printable QR sign: the play's own QR code, address and title.
(function () {
// A play's name with its author or speaker in brackets after the title itself, before any
// " – " detail: "Le Médecin malgré lui (Molière) – Dario Fo (6 min)" (19 November).
function withAuthor(name, author) {
  if (!author) return name;
  const i = name.indexOf(' – ');
  return i < 0 ? `${name} (${author})` : `${name.slice(0, i)} (${author})${name.slice(i)}`;
}

document.getElementById('printSign').addEventListener('click', () => window.print());
const PID = new URLSearchParams(location.search).get('p') || '';
if (PID) document.querySelector('img[src="/qr.svg"]').src = '/qr.svg?p=' + encodeURIComponent(PID);
fetch('/api/overview').then((r) => r.json()).then((o) => { document.getElementById('addr').textContent = o.public_url.replace(/^https?:\/\//, '') + (PID ? '/p/' + PID : '');
  // Both names or none: the sign is read before anyone chooses a language (19 November).
  const p = o.productions.find((x) => x.id === PID); const box = document.getElementById('play');
  const one = p && p.languages && p.languages.length === 1 ? p.languages[0].code : null;
  if (one === 'en' && p.title) { box.textContent = withAuthor(p.title, p.author || p.author_fr); }
  else if (one === 'fr' && p.title_fr) { box.textContent = withAuthor(p.title_fr, p.author_fr || p.author); }
  else if (p && p.title && p.title_fr) {
    const frName = withAuthor(p.title_fr, p.author_fr || p.author), enName = withAuthor(p.title, p.author || p.author_fr);
    const fr = document.createElement('span'); fr.lang = 'fr'; fr.textContent = frName; box.appendChild(fr);
    if (frName.trim().toLowerCase() !== enName.trim().toLowerCase()) {
      const en = document.createElement('span'); en.lang = 'en'; en.style.color = '#4A5361'; en.textContent = enName;
      box.appendChild(document.createElement('br')); box.appendChild(en);
    }
  } });
})();
