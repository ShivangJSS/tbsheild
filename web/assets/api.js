// Connection between the web MIS pages and the TB Shield API.
// The pages keep working with one object, DATA, in the same shape as the approved prototype;
// here it is filled from the server instead of a sample file, and every change goes to the server.

let DATA = { states: [], districts: [], facilities: [], doctors: [], labs: [], labOff: {}, labHome: {}, whatsapp: { mode: 'off', meet: false }, tests: [], regimens: [], conditions: [], settings: {},
  beneficiaries: [], vouchers: [], tpt: [], consults: [], calls: [], templates: [], users: [], activity: [], tasks: [] };
let TODAY = new Date().toISOString().slice(0, 10);
let ROLE = null;                      // the signed-in user: { name, label, key, org, scope, scopeLabel, username }
const API = 'api/v1';            // relative: the pages work from the site root or from a sub-folder such as /tbshield/

class ApiError extends Error {
  constructor(status, problem) { super((problem && problem.detail) || 'The server could not be reached. Check your connection and try again.'); this.status = status; this.code = problem && problem.code; this.errors = (problem && problem.errors) || []; }
}
const cookie = name => (document.cookie.split('; ').find(c => c.startsWith(name + '=')) || '').split('=').slice(1).join('=');

// api('POST', '/beneficiaries', {...}) -> parsed reply. Signs out to the login page when the session has ended.
async function api(method, path, body, retried) {
  const headers = { 'Accept': 'application/json' };
  const init = { method, headers, credentials: 'same-origin' };
  if (method !== 'GET') headers['X-CSRF-Token'] = decodeURIComponent(cookie('tbs_csrf'));
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) { headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body); }
  else if (method !== 'GET') { headers['Content-Type'] = 'application/json'; init.body = '{}'; }
  let res;
  try { res = await fetch(API + path, init); } catch (e) { throw new ApiError(0, null); }
  if (res.status === 401 && !retried && !path.startsWith('/auth/')) {
    // the 15-minute access token has run out: get a new one quietly and try once more
    const again = await fetch(API + '/auth/refresh', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => null);
    if (again && again.ok) return api(method, path, body, true);
  }
  if (res.status === 204) return null;
  const type = res.headers.get('content-type') || '';
  const data = type.includes('json') ? await res.json().catch(() => null) : await res.text();
  if (res.ok) return data;
  // "Your session has ended" is said only to someone who had signed in on this browser before.
  if (res.status === 401 && !document.body.dataset.public) { location.replace('login.html?next=' + encodeURIComponent(location.pathname.split('/').pop() + location.search) + (cookie('tbs_csrf') ? '&ended=1' : '')); }
  if (res.status === 403 && data && data.code === 'password_change_required' && !document.body.dataset.public) { location.replace('login.html?change=1'); }
  throw new ApiError(res.status, data);
}
// Shows why a save did not work, in the server's own words (field messages included).
function apiFailed(e) {
  const fields = (e.errors || []).map(x => (x.field ? x.field.replace(/_/g, ' ') + ': ' : '') + x.message).join('; ');
  if (typeof toast === 'function') toast(esc(e.message + (fields ? ' ' + fields : '')), 'err'); else alert(e.message);
}

async function loadData(parts) {
  const d = await api('GET', '/web/data?parts=' + encodeURIComponent((parts || []).join(',')));
  Object.assign(DATA, d);
  TODAY = d.today; ROLE = d.me;
}
// After a change: fetch fresh data and redraw the page.
async function refresh() {
  await loadData(PAGE_NEEDS);
  if (typeof render === 'function') render();
}
let PAGE_NEEDS = [];

// Start-up for every signed-in page: load data, draw the menu, then run the page's own script.
async function boot() {
  PAGE_NEEDS = (document.body.dataset.needs || '').split(',').map(s => s.trim()).filter(Boolean);
  if (typeof preShell === 'function') preShell();
  try { await loadData(PAGE_NEEDS); } catch (e) {
    if (e.status !== 401 && e.status !== 403) document.getElementById('content').innerHTML = `<div class="mx-auto mt-10 max-w-lg rounded-2xl border border-rose-200 bg-rose-50 p-6 text-center text-sm text-rose-800" role="alert"><b>The page could not load.</b><br>${e.message}<br><button onclick="location.reload()" class="mt-3 rounded-lg bg-rose-700 px-4 py-2 font-semibold text-white">Try again</button></div>`;
    return;
  }
  renderShell();
  const code = document.getElementById('page-code');
  if (code) { const s = document.createElement('script'); s.textContent = code.textContent; document.body.appendChild(s); }
}
if (!document.body.dataset.public) document.addEventListener('DOMContentLoaded', boot);

async function signOut() {
  try { await api('POST', '/auth/logout'); } catch (e) { /* already signed out */ }
  location.replace('login.html');
}
// A signed-in page shown again from the browser's memory (Back / Forward) is loaded afresh, so the server checks the session again.
if (!document.body.dataset.public) window.addEventListener('pageshow', e => { if (e.persisted) location.reload(); });
