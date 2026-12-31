const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const count = n => Number(n).toLocaleString('en-IN');
const plain = url => url.replace(/^https?:\/\//, '');
const many = (n, word) => `${count(n)} ${word}${n === 1 ? '' : 's'}`;

let email = null, links = [], timer = null, days = 30;

async function api(path, method = 'GET', body) {
  let reply;
  try {
    reply = await fetch(path, {method, headers: body ? {'Content-Type': 'application/json'} : {}, body: body && JSON.stringify(body)});
  } catch { throw Error('The server cannot be reached. Check your connection, then try again.'); }
  const data = await reply.json().catch(() => null);
  if (reply.ok && data) return data;
  const detail = data?.detail;
  throw Error(typeof detail === 'string' ? detail : reply.status === 422 ? 'This does not look like a valid link. Example: https://example.com/page' : 'Something went wrong on the server. Try again in a minute.');
}

async function copy(button, text) {
  try { await navigator.clipboard.writeText(text); button.textContent = 'Copied'; }
  catch { prompt('Copy this link:', text); }
  setTimeout(() => button.textContent = 'Copy', 1800);
}

// Account
function showAccount() {
  $('account').innerHTML = email
    ? `<span>${esc(email)}</span><button class="link" data-do="logout">Log out</button>`
    : '<button class="link" data-do="login">Log in</button><button class="plain" data-do="signup">Create account</button>';
  $('saved').textContent = email ? 'Saved in your account.'
    : links.length ? 'Saved in this browser. Create an account to open them anywhere.' : '';
}

let signingUp = false;
function openLogin(signup) {
  signingUp = signup;
  $('loginTitle').textContent = signup ? 'Create account' : 'Log in';
  $('loginNote').textContent = signup ? 'Links you already made here move into it. There is no password reset yet, so keep your password safe.' : 'Links made in this browser are added to your account.';
  $('loginGo').textContent = signup ? 'Create account' : 'Log in';
  $('loginSwap').textContent = signup ? 'I already have an account' : 'I need an account';
  $('loginForm').password.autocomplete = signup ? 'new-password' : 'current-password';
  $('loginError').textContent = '';
  if (!$('login').open) $('login').showModal();
}
$('loginSwap').onclick = () => openLogin(!signingUp);
$('loginClose').onclick = () => $('login').close();
$('loginForm').onsubmit = async e => {
  e.preventDefault();
  $('loginGo').disabled = true;
  $('loginError').textContent = '';
  try {
    email = (await api(signingUp ? '/api/signup' : '/api/login', 'POST', {email: e.target.email.value, password: e.target.password.value})).email;
    e.target.reset();
    $('login').close();
    await loadLinks();
    route();
  } catch (error) { $('loginError').textContent = error.message; }
  $('loginGo').disabled = false;
};
$('account').onclick = async e => {
  const action = e.target.dataset.do;
  if (action === 'login' || action === 'signup') return openLogin(action === 'signup');
  if (action !== 'logout') return;
  await api('/api/logout', 'POST');
  email = null;
  $('made').hidden = true;
  location.hash = '';
  loadLinks();
};

// Links
$('make').onsubmit = async e => {
  e.preventDefault();
  let url = $('long').value.trim();
  const button = e.target.querySelector('button');
  $('makeError').textContent = url ? '' : 'Paste a link first.';
  if (!url) return $('long').focus();
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(url)) url = 'https://' + url;
  button.disabled = true;
  button.textContent = 'Shortening';
  try {
    const made = await api('/shorten', 'POST', {target_url: url});
    $('made').innerHTML = `<div class="big">${esc(plain(made.short_url))}</div><div class="row"><button class="plain" data-copy="${esc(made.short_url)}">Copy</button><a href="#/${esc(made.code)}">See visits</a></div>`;
    $('made').hidden = false;
    $('missing').hidden = true;
    $('long').value = '';
    await loadLinks();
  } catch (error) { $('makeError').textContent = error.message; }
  button.disabled = false;
  button.textContent = 'Shorten link';
};

async function loadLinks() {
  try { links = await api('/api/links'); } catch { return; }
  $('links').innerHTML = links.map(l => `<li>
    <div><a href="#/${esc(l.code)}">${esc(plain(l.short_url))}</a><span class="target" title="${esc(l.target)}">${esc(plain(l.target))}</span></div>
    <div class="num"><b>${count(l.clicks)}</b>${l.clicks === 1 ? 'click' : 'clicks'}</div>
    <div class="num"><b>${count(l.visitors)}</b>${l.visitors === 1 ? 'visitor' : 'visitors'}</div>
    <button class="plain" data-copy="${esc(l.short_url)}" aria-label="Copy ${esc(plain(l.short_url))}">Copy</button></li>`).join('')
    || '<li class="none">No links yet. Paste one above and it will be saved here, even after you close this page.</li>';
  showAccount();
}

document.addEventListener('click', e => { if (e.target.dataset?.copy) copy(e.target, e.target.dataset.copy); });

// One link
const names = (type, options) => { try { return new Intl.DisplayNames(['en'], {type, ...options}); } catch { return null; } };
const regions = names('region'), languages = names('language');
const say = (names, code) => { try { return names?.of(code) || code; } catch { return code; } };
const GROUPS = [
  ['country', 'Countries', g => say(regions, g.name)], ['city', 'Cities', g => g.country ? `${g.name}, ${say(regions, g.country)}` : g.name],
  ['region', 'Regions'], ['timezone', 'Timezones', g => g.name.replace(/_/g, ' ')],
  ['source', 'Where they came from', null, 'Direct or unknown'], ['campaign', 'Campaigns', null, 'No campaign tag'],
  ['network', 'Internet provider or company'], ['network_type', 'Type of network'],
  ['browser', 'Browsers'], ['os', 'Systems'], ['device', 'Devices'], ['language', 'Languages', g => say(languages, g.name)],
];

function group([key, title, label, empty = 'Unknown'], data) {
  const rows = data.groups[key], top = Math.max(1, ...rows.map(r => r.clicks));
  return `<div><h3>${title}</h3><dl>${rows.map(r => `<div><i style="width:${r.clicks / top * 100}%"></i><dt>${esc(r.name ? (label ? label(r) : r.name) : empty)}</dt><dd>${count(r.clicks)}</dd></div>`).join('')}</dl></div>`;
}

function chart(box, title, items) {
  const W = box.clientWidth, H = 210, left = 34, base = 180, top = Math.max(4, ...items.map(i => i.clicks));
  if (W <= left) return;  // Not on screen yet
  const step = (W - left) / items.length, wide = Math.max(1, Math.min(34, step - 2)), y = n => base - n / top * (base - 12);
  const marks = items.length < 2 ? [0] : [0, Math.floor((items.length - 1) / 2), items.length - 1];
  box.innerHTML = `<h3>${title}</h3><svg role="group" aria-label="${title}">
    ${[0, top].map(n => `<path d="M${left} ${y(n)}H${W}" stroke="#2a2d2c"/><text x="${left - 8}" y="${y(n) + 4}" text-anchor="end">${count(n)}</text>`).join('')}
    ${items.map((i, k) => { const x = left + step * k, h = base - y(i.clicks);
      return `<g tabindex="0" role="img" aria-label="${esc(i.label)}: ${many(i.clicks, 'click')}" data-k="${k}"><rect class="hit" x="${x}" y="0" width="${step}" height="${base}"/>${h ? `<rect class="bar" x="${x + (step - wide) / 2}" y="${base - h}" width="${wide}" height="${h}" rx="${Math.min(3, wide / 3)}"/>` : ''}</g>`; }).join('')}
    ${marks.map((k, m) => `<text x="${m === 0 ? left : m === 2 ? W : left + step * (k + .5)}" y="${H - 6}" text-anchor="${['start', 'middle', 'end'][m]}">${esc(items[k].label)}</text>`).join('')}
  </svg><div class="tip" hidden></div>`;
  const tip = box.querySelector('.tip');
  const show = e => {
    const g = e.target.closest?.('g[data-k]');
    tip.hidden = !g;
    if (!g) return;
    const k = +g.dataset.k;
    tip.textContent = `${items[k].label}: ${many(items[k].clicks, 'click')}`;
    tip.style.left = Math.min(W - tip.offsetWidth / 2, Math.max(tip.offsetWidth / 2, left + step * (k + .5))) + 'px';
  };
  box.onmouseover = box.onfocusin = box.onclick = show;
  box.onmouseleave = box.onfocusout = () => tip.hidden = true;
}

const dayName = d => new Date(d + 'T12:00').toLocaleDateString('en-IN', {day: 'numeric', month: 'short'});
const hourName = h => new Date(2026, 0, 1, h).toLocaleTimeString('en-IN', {hour: 'numeric'});

function drawCharts(data) {
  if (!$('perDay')) return;
  chart($('perDay'), 'Clicks per day', data.days.map(d => ({label: dayName(d.date), clicks: d.clicks})));
  chart($('perHour'), 'Clicks by hour, in your time', data.hours.map((n, h) => ({label: hourName(h), clicks: n})));
}

let current = null, drawn = '';
async function showLink(code, quiet) {
  const box = $('detail');
  let data;
  try { data = await api(`/stats/${encodeURIComponent(code)}?days=${days}&offset=${-new Date().getTimezoneOffset()}`); }
  catch (error) {
    if (!quiet) box.innerHTML = `<p class="back"><a href="#">All links</a></p><h1>This link is not in your list</h1><p class="note">${esc(error.message)} Log in to the account that made it.</p>`;
    return;
  }
  if (location.hash.slice(2) !== code) return;
  const fresh = JSON.stringify(data);
  if (quiet && (fresh === drawn || box.contains(document.activeElement))) return;
  drawn = fresh;
  current = data;
  const table = data.recent.map(r => `<tr><td>${esc(new Date(r.time).toLocaleString('en-IN', {day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit'}))}</td>
    <td>${esc([r.city, r.country && say(regions, r.country)].filter(Boolean).join(', ') || 'Unknown')}<small>${esc(r.ip || '')}</small></td>
    <td>${esc(r.network || 'Unknown')}<small>${esc(r.network_type || '')}</small></td>
    <td>${esc(r.source || 'Direct or unknown')}</td><td>${esc(r.browser)}<small>${esc(r.os)}, ${esc(r.device)}</small></td></tr>`).join('');
  box.innerHTML = `<p class="back"><a href="#">All links</a></p>
    <h1>${esc(plain(data.short_url))}</h1><a class="target" href="${esc(data.target)}" rel="noreferrer">${esc(data.target)}</a>
    <div class="row tools"><button class="plain" data-copy="${esc(data.short_url)}">Copy</button>
      <label class="row note">Show <select id="days">${[[7, 'last 7 days'], [30, 'last 30 days'], [90, 'last 90 days'], [365, 'last year']].map(([n, t]) => `<option value="${n}"${n === days ? ' selected' : ''}>${t}</option>`).join('')}</select></label></div>
    <div class="figs"><div><b>${count(data.clicks)}</b>clicks</div><div><b>${count(data.visitors)}</b>unique visitors</div><div><b>${count(data.repeat)}</b>came back</div><div><b>${count(data.bots)}</b>bots, not counted</div></div>
    ${data.clicks ? `<div class="chart" id="perDay"></div><div class="chart" id="perHour"></div>
      <div class="groups">${GROUPS.map(g => group(g, data)).join('')}</div>
      <div class="recent"><h3>Latest visits</h3><div class="scroll"><table><thead><tr><th>Time</th><th>Place</th><th>Network</th><th>Came from</th><th>Browser</th></tr></thead><tbody>${table}</tbody></table></div>
      <p class="note" style="margin-top:14px">Places come from the IP address, so a city can be wrong.</p></div>`
      : '<p class="note">No visits in this period. Share the link and they will show up here within seconds.</p>'}
    <div class="danger"><button class="plain" id="remove">Delete link</button></div>`;
  drawCharts(data);
  $('days').onchange = e => { days = +e.target.value; showLink(code); };
  $('remove').onclick = async e => {
    if (!confirm(`Delete ${plain(data.short_url)}? The link stops working and its visits are erased. This cannot be undone.`)) return;
    e.target.disabled = true;
    try { await api(`/api/links/${encodeURIComponent(code)}`, 'DELETE'); $('made').hidden = true; location.hash = ''; }
    catch (error) { alert(error.message); e.target.disabled = false; }
  };
}

function route() {
  const code = location.hash.startsWith('#/') ? location.hash.slice(2) : '';
  clearInterval(timer);
  $('home').hidden = !!code;
  $('detail').hidden = !code;
  current = null;
  if (code) { $('detail').innerHTML = '<p class="note back">Loading visits</p>'; showLink(code); scrollTo(0, 0); }
  else loadLinks();
  // Refresh while the page is being looked at
  timer = setInterval(() => { if (!document.hidden) code ? showLink(code, true) : links.length && loadLinks(); }, 10000);
}
addEventListener('hashchange', route);
addEventListener('resize', () => current?.clicks && drawCharts(current));

$('missing').hidden = location.pathname === '/';
api('/api/me').then(me => { email = me.email; showAccount(); }).catch(showAccount);
route();
