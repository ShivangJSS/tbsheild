// Shared shell + helpers for the TB Shield web MIS. Data comes from the API (assets/api.js fills DATA, TODAY and ROLE).

// Small per-browser preferences only (never data).
function store(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value);
  } catch (e) { return null; }
}
// The server keeps the data and writes the activity log; these remain so older page code can call them harmlessly.
function saveState() {}
function logActivity() {}
function logAlert() {}

const isAdmin = () => ROLE && ROLE.key === 'superadmin';
const isState = () => ROLE && ROLE.key === 'state';
const isDistrict = () => ROLE && ROLE.key === 'district';
const isProgram = () => ROLE && ROLE.key === 'program';
const isLab = () => ROLE && ROLE.key === 'lab';
const canManageUsers = () => isAdmin() || isState() || isDistrict();
const canManageMasters = () => isAdmin() || isState() || isDistrict();
const canReopenTpt = () => isAdmin() || isState() || isDistrict();
const canTptCare = () => isState() || isDistrict() || isProgram();
const canManageVouchers = () => isDistrict() || isProgram();
const L = href => href;
const param = name => new URLSearchParams(location.search).get(name);

// ---------- lookups ----------
const byId = (arr, id) => arr.find(x => x.id === id);
const district = id => byId(DATA.districts, id);
const facility = id => byId(DATA.facilities, id);
const lab = id => byId(DATA.labs, id) || { id: '', name: 'Outside lab', district: '', tests: [] };
const labName = v => v.extLab ? `${v.extLab} (outside report)` : lab(v.lab).name;
const facilityOfVoucher = v => v.facility || ben(v.ben).facility;
const test = id => byId(DATA.tests, id);
const regimen = id => byId(DATA.regimens, id) || byId(DATA.regimens, '3HP'); // older saved data may hold 1HP/3HR
const ben = id => byId(DATA.beneficiaries, id);
const stateOfFacility = fid => district(facility(fid).district).state;
const vouchersOf = bid => DATA.vouchers.filter(v => v.ben === bid);
// The course to show for a person: the one running now, else the latest one.
const tptOf = bid => DATA.tpt.find(t => t.ben === bid && t.status === 'On treatment') || DATA.tpt.filter(t => t.ben === bid).pop();
const runningTpt = bid => DATA.tpt.find(t => t.ben === bid && t.status === 'On treatment');
const consultsOf = bid => DATA.consults.filter(c => c.ben === bid);
const inScope = fid => {
  if (!ROLE || isAdmin()) return true;
  if (isProgram()) {
    if (ROLE.facility) return fid === ROLE.facility;
    if (ROLE.scopeDistrict) return facility(fid)?.district === ROLE.scopeDistrict;
    if (ROLE.scope) return stateOfFacility(fid) === ROLE.scope;
    return false;
  }
  if (isDistrict()) return ROLE.scopeDistrict ? facility(fid)?.district === ROLE.scopeDistrict : false;
  if (isState()) return ROLE.scope ? stateOfFacility(fid) === ROLE.scope : false;
  return false;
};
const scopedBens = () => DATA.beneficiaries.filter(b => inScope(b.facility));
const scopedVouchers = () => DATA.vouchers.filter(v => ben(v.ben) && inScope(ben(v.ben).facility));
const scopedTpt = () => DATA.tpt.filter(t => ben(t.ben) && inScope(ben(t.ben).facility));
const scopedFacilities = () => DATA.facilities.filter(f => inScope(f.id) && f.active !== false);      // switched-off facilities are not offered
const scopedDistricts = () => DATA.districts.filter(d => {
  if (!ROLE || isAdmin()) return true;
  if ((isDistrict() || isProgram()) && ROLE.scopeDistrict) return d.id === ROLE.scopeDistrict;
  return ROLE.scope ? d.state === ROLE.scope : false;
});
const scopedLabs = () => DATA.labs.filter(l => !ROLE || isAdmin() || (ROLE.scope && district(l.district)?.state === ROLE.scope));

// ---------- labs: each voucher is for one named lab (24 Nov 2026) ----------
// A lab is registered for some tests (lab.tests) and can switch any of them off for now in the Lab app (DATA.labOff).
const labOffers = (l, t) => l.tests.includes(t) && !((DATA.labOff || {})[l.id] || []).includes(t);
// A lab does home visits only for the tests switched on for it in Master Tables (DATA.labHome).
const labHomeFor = (l, t) => ((DATA.labHome || {})[l.id] || []).includes(t);
// Labs that can take this test now for a voucher of this facility. The facility's service area is its district:
// only labs in that district are offered. If the district has no lab for the test (or none doing it at home), the labs
// of the same state are offered instead. The facility's own in-house lab comes first. wide: the whole state, whatever the district has.
function labsFor(testId, facId, mode = 'Lab', { wide = false } = {}) {
  const f = facility(facId), st = stateOfFacility(facId);
  const all = DATA.labs.filter(l => l.active !== false && labOffers(l, testId) && (mode !== 'Home' || labHomeFor(l, testId)) && district(l.district).state === st);
  const near = all.filter(l => l.district === f.district);
  return (near.length && !wide ? near : all).sort((a, b) => (b.facility === facId) - (a.facility === facId) || (b.district === f.district) - (a.district === f.district));
}
// True when the labs offered come from outside the facility's district, because the district has none for this test.
const labsFromOutside = (testId, facId, mode = 'Lab') => { const f = facility(facId), l = labsFor(testId, facId, mode); return l.length > 0 && !l.some(x => x.district === f.district); };
const labLine = l => `${l.name} · ${district(l.district).name}`;
// True when an unused voucher points at a lab that has since switched the test off.
const labStopped = v => v.status === 'Issued' && v.lab && byId(DATA.labs, v.lab) && (!labOffers(lab(v.lab), v.test) || lab(v.lab).active === false || (v.visitMode === 'Home' && !labHomeFor(lab(v.lab), v.test)));
// Why: the lab has stopped the test, or it no longer does it at home.
const labStoppedText = v => v.visitMode === 'Home' && labOffers(lab(v.lab), v.test) && lab(v.lab).active !== false
  ? `This lab no longer does home visits for ${esc(test(v.test).short)}. Change the lab or the visit.` : `This lab has stopped ${esc(test(v.test).short)} for now. Change the lab.`;

// ---------- dates ----------
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const toDate = s => { const [y, m, d] = s.slice(0, 10).split('-').map(Number); return new Date(y, m - 1, d); };
const iso = dt => `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
const addDays = (s, n) => { const d = toDate(s); d.setDate(d.getDate() + n); return iso(d); };
const fmt = s => { if (!s) return '—'; const d = toDate(s); return `${String(d.getDate()).padStart(2, '0')} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`; };
const fmtShort = s => { if (!s) return '—'; const d = toDate(s); return `${String(d.getDate()).padStart(2, '0')} ${MONTHS[d.getMonth()]}`; };
const expiryOf = v => v.validTill || addDays(v.issued, DATA.settings.voucherValidityDays);

// ---------- TPT adherence ----------
function doseSchedule(t) {
  // the server's dose calendar; once a course has ended nothing is "due" any more
  if (t.doses) return t.status === 'On treatment' ? t.doses : t.doses.map(d => d.state === 'due' ? { ...d, state: 'upcoming' } : d);
  const r = regimen(t.regimen);
  const doses = [];
  for (let i = 0; i < r.doses; i++) {
    const date = addDays(t.start, i * r.step);
    let state = 'upcoming';
    if (date < TODAY || (t.status === 'Completed')) state = t.missed.includes(i) ? 'missed' : 'taken';
    else if (date === TODAY) state = t.pendingToday ? 'due' : (t.missed.includes(i) ? 'missed' : 'taken');
    doses.push({ i, date, state });
  }
  return doses;
}
function adherence(t) {
  const d = doseSchedule(t), weekly = regimen(t.regimen).step === 7;
  const isCatchup = idx => weekly && idx > 0 && d[idx - 1].state === 'missed' && Math.round((toDate(d[idx].date) - toDate(d[idx - 1].date)) / 86400000) === 1;
  const isRecoveredWithin2d = idx => weekly && idx + 1 < d.length && isCatchup(idx + 1) && d[idx + 1].state === 'taken' && d[idx + 1].takenOn && Math.round((toDate(d[idx + 1].takenOn) - toDate(d[idx].date)) / 86400000) <= 2;
  const due = d.filter((x, idx) => x.state !== 'upcoming' && x.state !== 'due' && !(isCatchup(idx) && x.state === 'missed')).length;
  const taken = d.filter(x => x.state === 'taken').length;
  const missed = d.filter((x, idx) => x.state === 'missed' && !isCatchup(idx) && !isRecoveredWithin2d(idx)).length;
  const pct = due ? Math.round((taken / due) * 100) : null;         // nothing confirmed yet: not 100%, but not known
  const open = d.filter(x => x.state === 'due' && x.date < TODAY).length;      // past doses with no answer: call and record
  // consecutive missed at the end
  let streak = 0;
  for (let k = d.length - 1; k >= 0; k--) {
    if (d[k].state === 'upcoming' || d[k].state === 'due') continue;
    if (isCatchup(k) && d[k].state === 'missed') continue;
    if (d[k].state === 'missed') streak++; else break;
  }
  const last = [...d].reverse().find(x => x.state === 'taken' || x.state === 'missed');
  const next = d.find(x => (x.state === 'upcoming' || x.state === 'due') && x.date >= TODAY);
  return { total: d.length, due, taken, missed, pct, open, streak, last, next, doses: d };
}

const pctText = a => a.pct === null ? '—' : a.pct + '%';
// Said on screens where a message is made. The WhatsApp log shows what really happened to each one.
const waNote = () => !DATA.whatsapp || DATA.whatsapp.mode === 'off' ? 'WhatsApp sending is off: messages are saved, not sent.' : DATA.whatsapp.mode === 'test' ? (DATA.whatsapp.open ? 'WhatsApp messages go to everyone registered since sending was opened, and to the listed test numbers.' : 'WhatsApp is in test mode: only agreed test numbers get messages.') : 'Messages go out only if they pass every check. See the WhatsApp log for the status.';
const meetOn = () => !!(DATA.whatsapp && DATA.whatsapp.meet);

// ---------- UI atoms ----------
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const STATUS_STYLES = {
  'Issued': 'bg-brand-50 text-brand-700 ring-brand-200',
  'Used': 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  'Test done – report pending': 'bg-amber-50 text-amber-800 ring-amber-200',
  'Report pending': 'bg-amber-50 text-amber-800 ring-amber-200',
  'Pending': 'bg-amber-50 text-amber-800 ring-amber-200',
  'Complete': 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  'Edited': 'bg-sky-50 text-sky-800 ring-sky-200',
  'Expired': 'bg-rose-50 text-rose-700 ring-rose-200',
  'Cancelled': 'bg-slate-100 text-slate-600 ring-slate-200',
  'Enrolled': 'bg-slate-100 text-slate-700 ring-slate-200',
  'Testing': 'bg-brand-50 text-brand-700 ring-brand-200',
  'TBI positive': 'bg-accent-50 text-accent-700 ring-accent-100',
  'On TPT': 'bg-tifa-50 text-tifa-700 ring-tifa-200',
  'On treatment': 'bg-tifa-50 text-tifa-700 ring-tifa-200',
  'Completed': 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  'Not eligible': 'bg-slate-100 text-slate-600 ring-slate-200',
  'Referred – NAAT': 'bg-rose-50 text-rose-700 ring-rose-200',
  'Referred for NAAT': 'bg-rose-50 text-rose-700 ring-rose-200',
  'TPT stopped': 'bg-slate-100 text-slate-700 ring-slate-200',
  'Lost to follow-up': 'bg-rose-50 text-rose-700 ring-rose-200',
  'Awaiting doctor': 'bg-amber-50 text-amber-800 ring-amber-200',
  'Awaiting patient': 'bg-amber-50 text-amber-800 ring-amber-200',
  'No-show': 'bg-rose-50 text-rose-700 ring-rose-200',
  'LTFU': 'bg-rose-50 text-rose-700 ring-rose-200',
  'Stopped': 'bg-slate-100 text-slate-600 ring-slate-200',
  'Scheduled': 'bg-brand-50 text-brand-700 ring-brand-200',
  'Requested': 'bg-amber-50 text-amber-800 ring-amber-200',
  'Approved': 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  'Pending approval': 'bg-amber-50 text-amber-800 ring-amber-200',
  'Active': 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  'Invited': 'bg-amber-50 text-amber-800 ring-amber-200',
  'Inactive': 'bg-slate-100 text-slate-600 ring-slate-200',
};
const badge = (s, extra = '') => `<span class="inline-flex items-center whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-semibold ring-1 ring-inset ${STATUS_STYLES[s] || 'bg-slate-100 text-slate-700 ring-slate-200'} ${extra}">${esc(s)}</span>`;
// Same three statuses as History in the TB Shield lab app: Pending (test done, report awaited) -> Complete -> Edited (lab corrected the result).
const labStatus = v => !v.result ? 'Pending' : v.corrected ? 'Edited' : 'Complete';
const reportShareText = v => `Dear ${ben(v.ben).name}, your ${test(v.test).name} report is ready.\nTest done on: ${fmt(v.used)}\nLab: ${labName(v)}\nVoucher: ${v.id}\n${v.corrected ? 'This is a corrected report. Please ignore the earlier one.\n' : ''}Please show this report to your doctor at ${facility(ben(v.ben).facility).name}. – TB Shield`;
// The complete report is shared: the same PDF as "Report PDF" (details plus the image the lab uploaded), together with the text.
// A link to WhatsApp (wa.me) can carry text only, never a file. So:
//  - where the browser can hand a file to another app (phones, and some computers), the PDF and the text go to the share sheet, and the user picks WhatsApp;
//  - elsewhere the PDF is downloaded and WhatsApp opens with the text; the user attaches the downloaded file.
// The staff member chooses the chat and sends it personally. The system itself still sends no report.
const REPORT_FILES = {};        // voucher id -> the report PDF, fetched when the report is opened, so that sharing starts at once on the click
const reportFileName = v => `Lab-report-${v.id}.pdf`;
function fetchReportFile(v) {
  return REPORT_FILES[v.id] ||= fetch(`${API}/results/${v.resultId}/report.pdf`, { credentials: 'same-origin' })
    .then(r => { if (!r.ok) throw new Error('report ' + r.status); return r.blob(); })
    .then(blob => { const f = new File([blob], reportFileName(v), { type: 'application/pdf' }); f.ready = true; REPORT_FILES[v.id].file = f; return f; })
    .catch(e => { delete REPORT_FILES[v.id]; throw e; });
}
const canShareFiles = () => { try { return !!navigator.canShare && navigator.canShare({ files: [new File(['%PDF'], 'a.pdf', { type: 'application/pdf' })] }); } catch (e) { return false; } };
function saveFile(file) {
  const url = URL.createObjectURL(file), a = document.createElement('a');
  a.href = url; a.download = file.name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}
async function shareReport(id) {
  const v = byId(DATA.vouchers, id), text = reportShareText(v);
  if (canShareFiles()) {
    try {
      const file = (REPORT_FILES[v.id] && REPORT_FILES[v.id].file) || await fetchReportFile(v);
      await navigator.share({ files: [file], text });
      return;
    } catch (e) {
      if (e && e.name === 'AbortError') return;                  // the user closed the share sheet
    }
  }
  // No file sharing in this browser (or it failed): WhatsApp opens with the text now, while the click still counts, and the PDF is downloaded to attach.
  window.open('https://wa.me/?text=' + encodeURIComponent(text), '_blank', 'noopener');
  try {
    saveFile(await fetchReportFile(v));
    toast(`The complete report (${reportFileName(v)}) has been downloaded. In WhatsApp, attach it to the message: paperclip → Document.`, 'ok');
  } catch (e) {
    toast('The report PDF could not be prepared. Use "Report PDF" to download it, then attach it in WhatsApp.', 'warn');
  }
}
function resultBadge(r) {
  if (!r) return '<span class="text-slate-400">—</span>';
  const pos = /Positive|Abnormal/.test(r);
  const neg = /Negative|Normal/.test(r) && !pos;
  const cls = pos ? 'bg-accent-50 text-accent-700 ring-accent-100' : neg ? 'bg-emerald-50 text-emerald-700 ring-emerald-200' : 'bg-slate-100 text-slate-700 ring-slate-200';
  return `<span class="inline-flex items-center whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-semibold ring-1 ring-inset ${cls}">${esc(r)}</span>`;
}
const testChip = id => {
  const t = test(id);
  const c = { brand: 'bg-brand-600', tifa: 'bg-tifa-600', accent: 'bg-accent', info: 'bg-info' }[t.color];
  return `<span class="inline-flex items-center rounded-md ${c} px-2 py-0.5 text-xs font-bold text-white">${esc(t.short)}</span>`;
};
const typeLabel = b => b.type === 'HHC' ? 'Household contact' : 'High-risk individual';
const sexLabel = s => ({ F: 'Female', M: 'Male', T: 'Transgender', O: 'Transgender' }[s] || s);

const ICONS = {
  video: 'M15.75 10.5l4.72-4.72a.75.75 0 011.28.53v11.38a.75.75 0 01-1.28.53l-4.72-4.72M4.5 18.75h9a2.25 2.25 0 002.25-2.25v-9a2.25 2.25 0 00-2.25-2.25h-9A2.25 2.25 0 002.25 7.5v9a2.25 2.25 0 002.25 2.25z',
  home: 'M2.25 12l8.954-8.955a1.125 1.125 0 011.591 0L21.75 12M4.5 9.75v10.125c0 .621.504 1.125 1.125 1.125H9.75v-4.875c0-.621.504-1.125 1.125-1.125h2.25c.621 0 1.125.504 1.125 1.125V21h4.125c.621 0 1.125-.504 1.125-1.125V9.75M8.25 21h8.25',
  users: 'M15 19.128a9.38 9.38 0 002.625.372 9.337 9.337 0 004.121-.952 4.125 4.125 0 00-7.533-2.493M15 19.128v-.003c0-1.113-.285-2.16-.786-3.07M15 19.128v.106A12.318 12.318 0 018.624 21c-2.331 0-4.512-.645-6.374-1.766l-.001-.109a6.375 6.375 0 0111.964-3.07M12 6.375a3.375 3.375 0 11-6.75 0 3.375 3.375 0 016.75 0zm8.25 2.25a2.625 2.625 0 11-5.25 0 2.625 2.625 0 015.25 0z',
  userplus: 'M19 7.5v3m0 0v3m0-3h3m-3 0h-3m-2.25-4.125a3.375 3.375 0 11-6.75 0 3.375 3.375 0 016.75 0zM4 19.235v-.11a6.375 6.375 0 0112.75 0v.109A12.318 12.318 0 0110.374 21c-2.331 0-4.512-.645-6.374-1.766z',
  upload: 'M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5m-13.5-9L12 3m0 0l4.5 4.5M12 3v13.5',
  download: 'M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5M16.5 12L12 16.5m0 0L7.5 12m4.5 4.5V3',
  qr: 'M3.75 4.875c0-.621.504-1.125 1.125-1.125h4.5c.621 0 1.125.504 1.125 1.125v4.5c0 .621-.504 1.125-1.125 1.125h-4.5A1.125 1.125 0 013.75 9.375v-4.5zM3.75 14.625c0-.621.504-1.125 1.125-1.125h4.5c.621 0 1.125.504 1.125 1.125v4.5c0 .621-.504 1.125-1.125 1.125h-4.5a1.125 1.125 0 01-1.125-1.125v-4.5zM13.5 4.875c0-.621.504-1.125 1.125-1.125h4.5c.621 0 1.125.504 1.125 1.125v4.5c0 .621-.504 1.125-1.125 1.125h-4.5A1.125 1.125 0 0113.5 9.375v-4.5zM6.75 6.75h.75v.75h-.75v-.75zM6.75 16.5h.75v.75h-.75v-.75zM16.5 6.75h.75v.75h-.75v-.75zM13.5 13.5h.75v.75h-.75v-.75zM13.5 19.5h.75v.75h-.75v-.75zM19.5 13.5h.75v.75h-.75v-.75zM19.5 19.5h.75v.75h-.75v-.75zM16.5 16.5h.75v.75h-.75v-.75z',
  beaker: 'M9.75 3.104v5.714a2.25 2.25 0 01-.659 1.591L5 14.5M9.75 3.104c-.251.023-.501.05-.75.082m.75-.082a24.301 24.301 0 014.5 0m0 0v5.714c0 .597.237 1.17.659 1.591L19.8 15.3M14.25 3.104c.251.023.501.05.75.082M19.8 15.3l-1.57.393A9.065 9.065 0 0112 15a9.065 9.065 0 00-6.23-.693L5 14.5m14.8.8l1.402 1.402c1.232 1.232.65 3.318-1.067 3.611A48.309 48.309 0 0112 21c-2.773 0-5.491-.235-8.135-.687-1.718-.293-2.3-2.379-1.067-3.61L5 14.5',
  calendar: 'M6.75 3v2.25M17.25 3v2.25M3 18.75V7.5a2.25 2.25 0 012.25-2.25h13.5A2.25 2.25 0 0121 7.5v11.25m-18 0A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75m-18 0v-7.5A2.25 2.25 0 015.25 9h13.5A2.25 2.25 0 0121 11.25v7.5',
  phone: 'M2.25 6.75c0 8.284 6.716 15 15 15h2.25a2.25 2.25 0 002.25-2.25v-1.372c0-.516-.351-.966-.852-1.091l-4.423-1.106c-.44-.11-.902.055-1.173.417l-.97 1.293c-.282.376-.769.542-1.21.38a12.035 12.035 0 01-7.143-7.143c-.162-.441.004-.928.38-1.21l1.293-.97c.363-.271.527-.734.417-1.173L6.963 3.102a1.125 1.125 0 00-1.091-.852H4.5A2.25 2.25 0 002.25 4.5v2.25z',
  table: 'M3.75 6A2.25 2.25 0 016 3.75h12A2.25 2.25 0 0120.25 6v12A2.25 2.25 0 0118 20.25H6A2.25 2.25 0 013.75 18V6zM3.75 9.75h16.5M3.75 14.25h16.5M9.75 9.75v10.5',
  key: 'M15.75 5.25a3 3 0 013 3m3 0a6 6 0 01-7.029 5.912c-.563-.097-1.159.026-1.563.43L10.5 17.25H8.25v2.25H6v2.25H2.25v-2.818c0-.597.237-1.17.659-1.591l6.499-6.499c.404-.404.527-1 .43-1.563A6 6 0 1121.75 8.25z',
  chat: 'M8.625 12a.375.375 0 11-.75 0 .375.375 0 01.75 0zm0 0H8.25m4.125 0a.375.375 0 11-.75 0 .375.375 0 01.75 0zm0 0H12m4.125 0a.375.375 0 11-.75 0 .375.375 0 01.75 0zm0 0h-.375M21 12c0 4.556-4.03 8.25-9 8.25a9.764 9.764 0 01-2.555-.337A5.972 5.972 0 015.41 20.97a5.969 5.969 0 01-.474-.065 4.48 4.48 0 00.978-2.025c.09-.457-.133-.901-.467-1.226C3.93 16.178 3 14.189 3 12c0-4.556 4.03-8.25 9-8.25s9 3.694 9 8.25z',
  cog: 'M9.594 3.94c.09-.542.56-.94 1.11-.94h2.593c.55 0 1.02.398 1.11.94l.213 1.281c.063.374.313.686.645.87.074.04.147.083.22.127.324.196.72.257 1.075.124l1.217-.456a1.125 1.125 0 011.37.49l1.296 2.247a1.125 1.125 0 01-.26 1.431l-1.003.827c-.293.24-.438.613-.431.992a6.759 6.759 0 010 .255c-.007.378.138.75.43.99l1.005.828c.424.35.534.954.26 1.43l-1.298 2.247a1.125 1.125 0 01-1.369.491l-1.217-.456c-.355-.133-.75-.072-1.076.124a6.57 6.57 0 01-.22.128c-.331.183-.581.495-.644.869l-.213 1.28c-.09.543-.56.941-1.11.941h-2.594c-.55 0-1.02-.398-1.11-.94l-.213-1.281c-.062-.374-.312-.686-.644-.87a6.52 6.52 0 01-.22-.127c-.325-.196-.72-.257-1.076-.124l-1.217.456a1.125 1.125 0 01-1.369-.49l-1.297-2.247a1.125 1.125 0 01.26-1.431l1.004-.827c.292-.24.437-.613.43-.992a6.932 6.932 0 010-.255c.007-.378-.138-.75-.43-.99l-1.004-.828a1.125 1.125 0 01-.26-1.43l1.297-2.247a1.125 1.125 0 011.37-.491l1.216.456c.356.133.751.072 1.076-.124.072-.044.146-.087.22-.128.332-.183.582-.495.644-.869l.214-1.281zM15 12a3 3 0 11-6 0 3 3 0 016 0z',
  logout: 'M15.75 9V5.25A2.25 2.25 0 0013.5 3h-6a2.25 2.25 0 00-2.25 2.25v13.5A2.25 2.25 0 007.5 21h6a2.25 2.25 0 002.25-2.25V15m3 0l3-3m0 0l-3-3m3 3H9',
  menu: 'M3.75 6.75h16.5M3.75 12h16.5m-16.5 5.25h16.5',
  bell: 'M14.857 17.082a23.848 23.848 0 005.454-1.31A8.967 8.967 0 0118 9.75v-.7V9A6 6 0 006 9v.75a8.967 8.967 0 01-2.312 6.022c1.733.64 3.56 1.085 5.455 1.31m5.714 0a24.255 24.255 0 01-5.714 0m5.714 0a3 3 0 11-5.714 0',
  x: 'M6 18L18 6M6 6l12 12',
  search: 'M21 21l-5.197-5.197m0 0A7.5 7.5 0 105.196 5.196a7.5 7.5 0 0010.607 10.607z',
  check: 'M4.5 12.75l6 6 9-13.5',
  eye: 'M2.036 12.322a1.012 1.012 0 010-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178zM15 12a3 3 0 11-6 0 3 3 0 016 0z',
  plus: 'M12 4.5v15m7.5-7.5h-15',
  alert: 'M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z',
  send: 'M6 12L3.269 3.126A59.768 59.768 0 0121.485 12 59.77 59.77 0 013.27 20.876L5.999 12zm0 0h7.5',
  refresh: 'M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182m0-4.991v4.99',
  doc: 'M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m2.25 0H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z',
  pill: 'M9.75 3.104v5.714a2.25 2.25 0 01-.659 1.591L5 14.5M9.75 3.104c-.251.023-.501.05-.75.082m.75-.082a24.301 24.301 0 014.5 0',
};
const icon = (name, cls = 'h-5 w-5') => `<svg class="${cls}" fill="none" viewBox="0 0 24 24" stroke-width="1.6" stroke="currentColor" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="${ICONS[name]}"/></svg>`;
const WA_ICON = cls => `<svg class="${cls}" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M17.47 14.38c-.3-.15-1.76-.87-2.03-.97-.27-.1-.47-.15-.67.15-.2.3-.77.97-.94 1.17-.17.2-.35.22-.65.07-.3-.15-1.26-.46-2.4-1.48-.89-.79-1.49-1.77-1.66-2.07-.17-.3-.02-.46.13-.61.13-.13.3-.35.45-.52.15-.17.2-.3.3-.5.1-.2.05-.37-.02-.52-.08-.15-.67-1.62-.92-2.22-.24-.58-.49-.5-.67-.51h-.57c-.2 0-.52.07-.79.37-.27.3-1.04 1.02-1.04 2.48s1.07 2.88 1.21 3.08c.15.2 2.1 3.2 5.08 4.49.71.31 1.26.49 1.69.63.71.23 1.36.2 1.87.12.57-.08 1.76-.72 2.01-1.42.25-.7.25-1.29.17-1.42-.07-.13-.27-.2-.57-.35zM12.04 21.5h-.01a9.45 9.45 0 01-4.82-1.32l-.35-.21-3.58.94.96-3.49-.23-.36a9.43 9.43 0 01-1.45-5.03c0-5.22 4.25-9.47 9.48-9.47 2.53 0 4.91.99 6.7 2.78a9.41 9.41 0 012.77 6.7c0 5.22-4.25 9.46-9.47 9.46z"/></svg>`;

// ---------- navigation ----------
const NAV = [
  { id: 'lab', label: 'Lab Portal', icon: 'beaker', href: 'lab.html', labOnly: true },
  { id: 'dashboard', label: 'Dashboard', icon: 'home', href: 'dashboard.html' },
  { id: 'tasks', label: 'My Tasks', icon: 'check', href: 'tasks.html' },
  { id: 'beneficiaries', label: 'Beneficiaries', icon: 'users', href: 'beneficiaries.html' },
  { id: 'register', label: 'Register Beneficiary', icon: 'userplus', href: 'register.html' },
  { id: 'import', label: 'Bulk Import', icon: 'upload', href: 'import.html' },
  { id: 'vouchers', label: 'E-Vouchers', icon: 'qr', href: 'vouchers.html' },
  { id: 'results', label: 'Lab Results', icon: 'beaker', href: 'results.html' },
  { id: 'tpt', label: 'TPT & Adherence', icon: 'calendar', href: 'tpt.html' },
  { id: 'teleconsult', label: 'Teleconsultation & Calls', icon: 'phone', href: 'teleconsult.html', also: ['calls'] },
  { id: 'whatsapp', label: 'WhatsApp Logs', icon: 'chat', href: 'whatsapp.html' },
  { section: 'Administration', adminSection: true },
  { id: 'masters', label: 'Master Tables', icon: 'table', href: 'masters.html', masters: true },
  { id: 'users', label: 'Users & Roles', icon: 'key', href: 'users.html', users: true },
  { id: 'templates', label: 'Message Templates', icon: 'chat', href: 'templates.html', admin: true },
  { id: 'settings', label: 'Settings', icon: 'cog', href: 'settings.html', admin: true },
  { id: 'activity', label: 'Activity Log', icon: 'doc', href: 'activity.html', admin: true },
];

const SIDEBAR_CLS = 'fixed inset-y-0 left-0 z-40 w-72 shrink-0 -translate-x-full bg-tifa transition-transform lg:sticky lg:top-0 lg:h-screen lg:translate-x-0';
// Drawn before the data arrives, so the page does not shift sideways when the menu appears (25 Nov 2026 "glitch").
function preShell() {
  const sb = document.getElementById('sidebar'), tb = document.getElementById('topbar');
  if (sb && !sb.className) sb.className = SIDEBAR_CLS;
  if (tb && !tb.innerHTML.trim()) tb.innerHTML = `<div class="sticky top-0 z-30 flex h-16 items-center border-b border-slate-200 bg-white/95 px-4 lg:px-6"><h1 class="truncate text-lg font-bold text-tifa-800">${esc(document.body.dataset.title || '')}</h1></div>`;
}
// Accessibility (10 Dec 2026 test report). The pages are drawn from templates, so two rules are applied in one place, every time the page changes:
// a caption (label) standing next to its field is linked to it (WCAG 4.1.2), and an area that scrolls can be reached and scrolled with the keyboard (WCAG 2.1.1).
let A11Y_ID = 0;
function linkLabels(root) {
  (root || document).querySelectorAll('label:not([for])').forEach(l => {
    if (l.querySelector('input, select, textarea')) return;                  // the label wraps its own field
    const box = l.parentElement;
    const fields = box ? [...box.querySelectorAll('input:not([type=hidden]), select, textarea')] : [];
    if (fields.length !== 1 || box.querySelectorAll('label').length !== 1) return;      // only when there is no doubt which field it names
    const f = fields[0];
    if (f.labels && f.labels.length) return;
    if (!f.id) f.id = 'fld' + (++A11Y_ID);
    l.htmlFor = f.id;
  });
  (root || document).querySelectorAll('.overflow-x-auto, .overflow-auto, .overflow-y-auto').forEach(el => {
    if (el.hasAttribute('tabindex') || !el.querySelector('table')) return;
    const cap = el.querySelector('caption');
    el.tabIndex = 0; el.setAttribute('role', 'region'); el.setAttribute('aria-label', (cap ? cap.textContent.trim() : 'Table') + ' (scrolls)');
  });
}
function watchA11y() {
  let t = null;
  linkLabels();
  new MutationObserver(() => { clearTimeout(t); t = setTimeout(() => linkLabels(), 60); }).observe(document.body, { childList: true, subtree: true });
}
function renderShell() {
  watchA11y();
  // Phones (13 Nov: coordinators register on small screens): grid items may shrink so wide tables scroll inside their card instead of the page.
  document.head.insertAdjacentHTML('beforeend', '<style>.grid>*{min-width:0} @media (max-width:640px){main#content{padding:12px} table th,table td{white-space:nowrap}}</style>');
  const page = document.body.dataset.page;
  const title = document.body.dataset.title || '';
  const navItem = n => {
    if (isLab()) {
      if (!n.labOnly) return '';
    } else if (n.labOnly) return '';
    if (n.adminSection && !canManageUsers() && !canManageMasters()) return '';
    if (n.masters && !canManageMasters()) return '';
    if (n.users && !canManageUsers()) return '';
    if (n.admin && !isAdmin()) return '';
    if (n.section) return `<div class="px-3 pt-5 pb-1 text-[11px] font-semibold uppercase tracking-wider text-tifa-200">${n.section}</div>`;
    const active = n.id === page || (n.also || []).includes(page);
    return `<a href="${L(n.href)}" ${active ? 'aria-current="page"' : ''} class="group flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium ${active ? 'bg-white text-tifa-800 shadow-sm' : 'text-tifa-50 hover:bg-tifa-500/60'}">${icon(n.icon, 'h-5 w-5 shrink-0 ' + (active ? 'text-brand' : 'text-tifa-200 group-hover:text-white'))}<span class="truncate">${n.label}</span></a>`;
  };
  const sidebar = `
    <div class="flex h-full flex-col">
      <div class="m-3">${BRAND.lockup({ h: 58, ntep: true, gap: 6 })}</div>
      <div class="px-4 pb-2 text-xs font-semibold text-tifa-100">TPT E-Voucher &amp; Adherence MIS</div>
      <nav class="flex-1 space-y-0.5 overflow-y-auto px-3 pb-4">${NAV.map(navItem).join('')}</nav>
      <div class="border-t border-tifa-500/60 p-3">
        <div class="rounded-lg bg-tifa-700/60 p-3 text-xs text-tifa-50">
          <div class="font-semibold text-white">${esc(ROLE.label)}</div>
          <div>Scope: ${esc(ROLE.scopeLabel)}</div>
        </div>
      </div>
    </div>`;
  const sb = document.getElementById('sidebar');
  sb.className = SIDEBAR_CLS;
  sb.innerHTML = sidebar;

  const initials = ROLE.name.replace('Dr. ', '').split(' ').map(s => s[0]).join('').slice(0, 2);
  document.getElementById('topbar').innerHTML = `
    <div class="sticky top-0 z-30 flex h-16 items-center gap-3 border-b border-slate-200 bg-white/95 px-4 backdrop-blur lg:px-6">
      <button id="menuBtn" class="rounded-lg p-2 text-slate-600 hover:bg-slate-100 lg:hidden" aria-label="Open menu">${icon('menu', 'h-6 w-6')}</button>
      <div class="min-w-0 flex-1">
        <h1 class="truncate text-lg font-bold text-tifa-800">${esc(title)}</h1>
        <p class="hidden truncate text-xs text-slate-500 sm:block">${fmt(TODAY)} · ${esc(ROLE.org)}</p>
      </div>
      ${isLab() ? '' : `<button class="relative rounded-lg p-2 text-slate-600 hover:bg-slate-100" onclick="showAlerts()" aria-label="Alerts">${icon('bell', 'h-6 w-6')}<span class="absolute right-1.5 top-1.5 h-2.5 w-2.5 rounded-full bg-accent ring-2 ring-white"></span></button>`}
      <div class="relative">
        <button id="userBtn" aria-haspopup="true" aria-expanded="false" class="flex items-center gap-2 rounded-lg p-1.5 hover:bg-slate-100">
          <span class="sr-only">Account menu:</span><span aria-hidden="true" class="flex h-9 w-9 items-center justify-center rounded-full bg-brand text-sm font-bold text-white">${initials}</span>
          <span class="hidden text-left sm:block"><span class="block text-sm font-semibold text-slate-800">${esc(ROLE.name)}</span><span class="block text-xs text-slate-500">${esc(ROLE.label)}</span></span>
        </button>
        <div id="userMenu" class="absolute right-0 mt-2 hidden w-60 rounded-xl border border-slate-200 bg-white p-1.5 shadow-lg">
          <div class="border-b border-slate-100 px-3 py-2 text-xs text-slate-500">Signed in as <b class="text-slate-700">${esc(ROLE.username)}</b></div>
          <a href="login.html?change=1" class="flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-50">${icon('key', 'h-4 w-4')} Change password</a>
          <a href="${API}/downloads/lab-app" class="flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-50">${icon('upload', 'h-4 w-4')} Lab app for Android (APK)</a>
          <button onclick="signOut()" class="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-rose-700 hover:bg-rose-50">${icon('logout', 'h-4 w-4')} Sign out</button>
        </div>
      </div>
    </div>`;

  document.getElementById('footer').innerHTML = footerHtml();

  const overlay = document.createElement('div');
  overlay.className = 'fixed inset-0 z-30 hidden bg-slate-900/40 lg:hidden';
  document.body.appendChild(overlay);
  const toggle = open => { sb.classList.toggle('-translate-x-full', !open); overlay.classList.toggle('hidden', !open); };
  document.getElementById('menuBtn').onclick = () => toggle(true);
  overlay.onclick = () => toggle(false);
  const ub = document.getElementById('userBtn'), um = document.getElementById('userMenu');
  ub.onclick = e => { e.stopPropagation(); um.classList.toggle('hidden'); ub.setAttribute('aria-expanded', String(!um.classList.contains('hidden'))); };
  document.addEventListener('click', () => { um.classList.add('hidden'); ub.setAttribute('aria-expanded', 'false'); });
}

// Teleconsultation and phone calls are one menu item (13 Nov feedback); this switch sits on top of both pages.
function teleSubnav(active) {
  const el = document.getElementById('subnav');
  if (!el) return;
  const t = (id, href, label, ic) => `<a href="${L(href)}" class="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold ${active === id ? 'bg-tifa text-white shadow-sm' : 'text-slate-600 hover:bg-slate-100'}">${icon(ic, 'h-4 w-4')} ${label}</a>`;
  el.innerHTML = `<div class="flex flex-wrap gap-1 rounded-xl border border-slate-200 bg-white p-1 shadow-sm">${t('video', 'teleconsult.html', 'Video consultations (Google Meet)', 'video')}${t('calls', 'calls.html', 'Phone calls', 'phone')}</div>`;
}

function footerHtml() {
  return BRAND.footer();
}

function adminOnly() {
  if (isAdmin()) return true;
  document.getElementById('content').innerHTML = `
    <div class="mx-auto mt-10 max-w-lg rounded-2xl border border-slate-200 bg-white p-8 text-center shadow-sm">
      <div class="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-amber-50 text-amber-700">${icon('key', 'h-6 w-6')}</div>
      <h2 class="text-lg font-bold text-slate-800">Super Admin access only</h2>
      <p class="mt-2 text-sm text-slate-600">Master tables, users, templates and settings are managed by the Super Admin. Program Users can add data and view dashboards for their assigned states.</p>
      <a href="${L('dashboard.html')}" class="mt-5 inline-flex rounded-lg bg-brand px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700">Back to dashboard</a>
    </div>`;
  return false;
}

// ---------- modal / toast ----------
function openModal(title, bodyHtml, { wide = false, footer = '' } = {}) {
  closeModal(false);
  const opener = document.activeElement;
  const m = document.createElement('div');
  m.id = 'modal';
  m.setAttribute('role', 'dialog'); m.setAttribute('aria-modal', 'true'); m.setAttribute('aria-labelledby', 'modalTitle');
  m.__opener = MODAL_OPENER || opener;
  m.className = 'fixed inset-0 z-50 flex items-end justify-center bg-slate-900/50 p-0 sm:items-center sm:p-4';
  m.innerHTML = `
    <div class="max-h-[92vh] w-full ${wide ? 'sm:max-w-3xl' : 'sm:max-w-lg'} flex flex-col rounded-t-2xl bg-white shadow-xl sm:rounded-2xl">
      <div class="flex items-center justify-between border-b border-slate-200 px-5 py-4">
        <h3 id="modalTitle" tabindex="-1" class="text-base font-bold text-tifa-800 outline-none">${title}</h3>
        <button onclick="closeModal()" class="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100" aria-label="Close">${icon('x')}</button>
      </div>
      <div class="overflow-y-auto px-5 py-4">${bodyHtml}</div>
      ${footer ? `<div class="flex flex-wrap justify-end gap-2 border-t border-slate-200 px-5 py-3">${footer}</div>` : ''}
    </div>`;
  m.addEventListener('click', e => { if (e.target === m) closeModal(); });
  document.body.appendChild(m);
  const firstField = m.querySelector('input:not([type=hidden]):not([disabled]), select:not([disabled]), textarea:not([disabled])');
  (firstField || document.getElementById('modalTitle')).focus();
  return m;
}
function closeModal(restore = true) {
  const m = document.getElementById('modal');
  if (!m) return;
  const back = m.__opener;
  m.remove();
  if (restore) { MODAL_OPENER = null; if (back && document.contains(back)) back.focus(); } else MODAL_OPENER = back;
}
let MODAL_OPENER = null;
// Keyboard: Escape closes the dialog; Tab stays inside it.
document.addEventListener('keydown', e => {
  const m = document.getElementById('modal');
  if (!m) return;
  if (e.key === 'Escape') { closeModal(); return; }
  if (e.key !== 'Tab') return;
  const items = [...m.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])')].filter(el => el.offsetParent !== null);
  if (!items.length) return;
  const first = items[0], last = items[items.length - 1];
  if (e.shiftKey && (document.activeElement === first || !m.contains(document.activeElement))) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && (document.activeElement === last || !m.contains(document.activeElement))) { e.preventDefault(); first.focus(); }
});
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeModal(); });

// Download rows (array of arrays) as a CSV file that opens in Excel. The BOM keeps Tamil and Hindi text readable.
// CSV made in the browser from what is on screen. A cell that starts with = + - @ would run as a formula in Excel,
// so it gets a leading apostrophe (the same rule as the server's exports). what/rows: written to the activity log.
function downloadCsv(filename, rows, what) {
  const cell = v => { const t = String(v ?? ''); return `"${(/^[=+\-@]/.test(t) ? "'" + t : t).replace(/"/g, '""')}"`; };
  const csv = rows.map(r => r.map(cell).join(',')).join('\r\n');
  if (what) api('POST', '/web/exported', { what, rows: Math.max(0, rows.length - 1) }).catch(() => {});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' }));
  a.download = filename; document.body.appendChild(a); a.click(); a.remove();
}

function toast(msg, kind = 'ok') {
  const t = document.createElement('div');
  t.setAttribute('role', kind === 'ok' ? 'status' : 'alert');      // read out by screen readers
  const c = kind === 'ok' ? 'bg-tifa-800' : kind === 'warn' ? 'bg-amber-600' : 'bg-rose-700';
  t.className = `fixed bottom-5 left-1/2 z-[60] -translate-x-1/2 rounded-xl ${c} px-4 py-3 text-sm font-medium text-white shadow-lg`;
  t.innerHTML = msg;
  document.body.appendChild(t);
  setTimeout(() => t.remove(), kind === 'ok' ? 4500 : 9000);
}

// ---------- QR ----------
// The QR image is drawn by the server. It holds only an opaque token; the lab app gets the details after scanning.
const qrPayload = v => v.id;
function drawQr(el, voucherId, size = 140) {
  el.innerHTML = `<img src="${API}/vouchers/${encodeURIComponent(voucherId)}/qr" width="${size}" height="${size}" alt="QR code of voucher ${esc(voucherId)}">`;
}
function voucherCard(v, { compact = false } = {}) {
  const b = ben(v.ben), t = test(v.test);
  const labs = DATA.labs.filter(l => l.tests.includes(v.test) && district(l.district).state === stateOfFacility(b.facility));
  return `
    <div class="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div class="flex items-start justify-between gap-3">
        <div>
          <div class="flex items-center gap-2">${testChip(v.test)}<span class="font-mono text-sm font-semibold text-slate-700">${v.id}</span></div>
          <div class="mt-1 text-sm font-semibold text-slate-800">${esc(t.name)}</div>
        </div>
        ${badge(v.status)}
      </div>
      <div class="mt-3 flex gap-4">
        ${v.extLab ? `<div class="flex h-[110px] w-[110px] shrink-0 flex-col items-center justify-center rounded-lg border border-dashed border-slate-300 text-center text-[11px] text-slate-500">${icon('doc', 'h-6 w-6')}<span class="mt-1">Outside report<br>no voucher</span></div>` : `<div class="qr shrink-0 rounded-lg border border-slate-200 p-1.5" data-qr="${qrPayload(v)}"></div>`}
        <div class="grid flex-1 grid-cols-1 gap-1 text-xs text-slate-600">
          <div><span class="text-slate-400">Beneficiary:</span> <span class="font-medium text-slate-700">${esc(b.name)}, ${b.age}${b.sex}</span></div>
          <div><span class="text-slate-400">${v.extLab ? 'Recorded' : 'Issued'}:</span> <span>${fmt(v.issued)}${v.extLab ? '' : ' via ' + v.channel}</span></div>
          ${v.extLab ? '' : `<div><span class="text-slate-400">Valid till:</span> <span>${fmt(expiryOf(v))}</span></div>`}
          ${v.facility && v.facility !== b.facility ? `<div><span class="text-slate-400">Issued at:</span> <span class="font-semibold text-brand">${esc(facility(v.facility).name)}</span></div>` : ''}
          ${v.repeatReason ? `<div><span class="text-slate-400">Repeat test:</span> <span class="text-amber-700">${esc(v.repeatReason)}</span></div>` : ''}
          ${v.used ? `<div><span class="text-slate-400">${v.extLab ? 'Done at' : 'Test done at'}:</span> <span>${esc(labName(v))} · ${fmt(v.used)}</span></div>`
            : v.lab ? `<div><span class="text-slate-400">For lab:</span> <span class="font-semibold text-slate-800">${esc(labLine(lab(v.lab)))}</span><div class="text-[11px] text-slate-400">Works only ${v.visitMode === 'Home' ? 'with' : 'at'} this lab · phone ${lab(v.lab).phone}</div></div>` : `<div class="text-amber-700">No lab chosen yet</div>`}
          ${v.visitMode === 'Home' ? `<div class="mt-1 rounded-md bg-brand-50 px-2 py-1 text-brand-800"><b>Home visit</b>${v.visitOn ? ` · preferred date ${fmt(v.visitOn)}` : ''}<div>${esc(v.visitAddress)}</div></div>` : ''}
          ${labStopped(v) ? `<div class="rounded-md bg-rose-50 px-2 py-1 font-semibold text-rose-700">${labStoppedText(v)}</div>` : ''}
          ${(v.labRemarks || []).length ? `<div class="mt-1 rounded-md bg-amber-50 px-2 py-1 text-amber-800"><b>Lab remark${v.labRemarks.length > 1 ? 's' : ''}</b>${v.labRemarks.map(r => `<div>${esc(r.reason)}${r.note ? ': ' + esc(r.note) : ''} <span class="text-[11px] text-amber-700">· ${fmt(r.at.slice(0, 10))} ${r.at.slice(11)}${r.by ? ' · ' + esc(r.by) : ''}</span></div>`).join('')}</div>` : ''}
          ${v.result ? `<div class="mt-1">${resultBadge(v.result)}</div>` : ''}
        </div>
      </div>
      ${compact ? '' : `<div class="mt-3 flex flex-wrap gap-2 border-t border-slate-100 pt-3">
        ${v.status === 'Issued' && canManageVouchers() ? `<button onclick="changeLab('${v.id}')" class="inline-flex items-center gap-1.5 rounded-lg border ${labStopped(v) ? 'border-rose-300 bg-rose-50 text-rose-700' : 'border-slate-200 text-slate-700'} px-3 py-1.5 text-xs font-semibold hover:bg-slate-50">Change lab or visit</button><button onclick="resendVoucher('${v.id}')" class="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50">${WA_ICON('h-4 w-4 text-emerald-600')} Resend</button>
        <button onclick="cancelVoucher('${v.id}')" class="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50">Cancel voucher</button>` : ''}
        ${v.result ? `<button onclick="viewReport('${v.id}')" class="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50">${icon('doc', 'h-4 w-4')} View report</button>` : ''}
      </div>`}
    </div>`;
}
function hydrateQrs(root = document) { root.querySelectorAll('[data-qr]').forEach(el => drawQr(el, el.dataset.qr, Number(el.dataset.size) || 110)); }

// "At the lab" / "Home visit" as two buttons. onPick is the code that runs after a choice.
// noHome: no lab offers a home visit for this test here, so the choice is not shown at all and the test is at the lab (point 3, 9 Dec).
function visitChoice(name, mode, onPick, { noHome = false } = {}) {
  if (noHome) return `<input type="radio" name="${name}" value="Lab" checked class="hidden">`;
  return `<div class="flex gap-2" role="radiogroup" aria-label="Where will the test be done?">${[['Lab', 'At the lab'], ['Home', 'Home visit']].map(([v, t]) => `<label class="flex flex-1 items-center justify-center gap-1.5 rounded-lg border px-2 py-2 text-sm ${v === 'Home' && noHome ? 'cursor-not-allowed border-slate-200 bg-slate-50 text-slate-400' : 'cursor-pointer border-slate-300 has-[:checked]:border-brand has-[:checked]:bg-brand-50'}"><input type="radio" name="${name}" value="${v}" ${mode === v ? 'checked' : ''} ${v === 'Home' && noHome ? 'disabled' : ''} onchange="${onPick}" class="accent-[#1A47A0]"> ${t}</label>`).join('')}</div>`;
}
// Change an unused voucher: another lab, or a lab visit instead of a home visit (or the other way round). A new message goes out.
function changeLab(id) {
  const v = byId(DATA.vouchers, id), t = test(v.test), b = ben(v.ben);
  const noHome = !labsFor(v.test, facilityOfVoucher(v), 'Home').length;
  openModal(`Change lab or visit – ${v.id}`, `
    <p class="text-sm text-slate-600">${esc(t.name)} voucher for <b>${esc(b.name)}</b>. Now: <b>${v.visitMode === 'Home' ? 'home visit by ' : ''}${v.lab ? esc(labLine(lab(v.lab))) : 'no lab'}</b>.</p>
    ${labStopped(v) ? `<p class="mt-2 text-sm font-semibold text-rose-700">${labStoppedText(v)}</p>` : ''}
    <div class="mt-3"><div class="${labelCls}">Where will the test be done?</div>${visitChoice('clMode', v.visitMode === 'Home' && !noHome ? 'Home' : 'Lab', `drawVisitChange('${id}')`, { noHome })}
      ${noHome ? `<p class="mt-1 text-xs text-slate-500">No lab in this state does home visits for ${esc(t.short)} right now.</p>` : ''}</div>
    <div id="clBody" class="mt-3"></div>
    <p class="mt-2 text-xs text-slate-500">${esc(b.name)} gets a new message with the same QR code. The address is not written in the message.</p>`,
    { footer: `<button onclick="closeModal()" class="${btnGhost}">Back</button><button id="clSave" onclick="saveLabChange('${v.id}')" class="${btnPrimary}">Save change</button>` });
  drawVisitChange(id);
}
function drawVisitChange(id) {
  const v = byId(DATA.vouchers, id), t = test(v.test), mode = document.querySelector('input[name=clMode]:checked').value;
  const facDist = facility(facilityOfVoucher(v)).district;
  const opts = labsFor(v.test, facilityOfVoucher(v), mode).filter(l => l.district === facDist);
  const old = document.getElementById('clAddr');
  const cur = lab(v.lab);
  if (v.lab && cur.id && cur.district === facDist && !opts.some(l => l.id === cur.id)) opts.push(cur);
  document.getElementById('clBody').innerHTML = !opts.length ? `<p class="rounded-lg bg-amber-50 p-3 text-sm text-amber-800">No lab in ${esc(district(facDist).name)} does ${esc(t.short)}${mode === 'Home' ? ' at home' : ''} right now.</p>`
    : `<label class="${labelCls}" for="clLab">Lab (${esc(district(facDist).name)} only)</label><select id="clLab" class="${inputCls}">${opts.some(l => l.id === v.lab) ? '' : '<option value="">Choose the lab…</option>'}${opts.map(l => `<option value="${l.id}" ${l.id === v.lab ? 'selected' : ''}>${esc(labLine(l))}</option>`).join('')}</select>
    ${mode === 'Home' ? `<div class="mt-3"><label class="${labelCls}" for="clAddr">Home address *</label><textarea id="clAddr" rows="2" maxlength="200" class="${inputCls}">${esc(old ? old.value : v.visitAddress || ben(v.ben).address || '')}</textarea></div>
    <div class="mt-3"><label class="${labelCls}" for="clOn">Preferred date (optional)</label><input id="clOn" type="date" min="${TODAY}" max="${expiryOf(v)}" value="${v.visitOn || ''}" class="${inputCls}"></div>` : ''}`;
  document.getElementById('clSave').disabled = !opts.length;
}
async function saveLabChange(id) {
  const mode = document.querySelector('input[name=clMode]:checked').value, to = document.getElementById('clLab').value;
  if (!to) { toast('Choose the lab', 'warn'); document.getElementById('clLab').focus(); return; }
  const body = { visit_mode: mode, lab_id: to };
  if (mode === 'Home') {
    body.visit_address = document.getElementById('clAddr').value.trim(); body.visit_on = document.getElementById('clOn').value || null;
    if (body.visit_address.length < 10) { toast('Enter the full home address', 'warn'); document.getElementById('clAddr').focus(); return; }
  }
  try {
    await api('POST', `/vouchers/${id}/change-visit`, body);
    closeModal(); toast(`${mode === 'Home' ? 'Home visit by' : 'Visit to'} ${esc(lab(to).name)} saved · message saved`);
    await refresh();
  } catch (e) { apiFailed(e); }
}
async function resendVoucher(id) {
  try { await api('POST', `/vouchers/${id}/resend`); toast(`${WA_ICON('inline h-4 w-4')} Message for voucher ${id} saved again`); } catch (e) { apiFailed(e); }
}
// Ask before any action that cannot be undone (13 Nov feedback: "Cancel" on a pop-up must not cancel a voucher).
function confirmAction(title, message, yesLabel, onYes) {
  window.__confirmYes = () => { closeModal(); onYes(); };
  openModal(title, `<div class="flex gap-3"><span class="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-rose-50 text-rose-600">${icon('alert', 'h-5 w-5')}</span><p class="text-sm text-slate-700">${message}</p></div>`,
    { footer: `<button onclick="closeModal()" class="${btnGhost}">No, go back</button><button onclick="__confirmYes()" class="inline-flex items-center justify-center gap-1.5 rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-rose-700">${yesLabel}</button>` });
}
function cancelVoucher(id) {
  const v = byId(DATA.vouchers, id);
  confirmAction('Cancel this voucher?', `Voucher <b>${v.id}</b> (${esc(test(v.test).name)}) for <b>${esc(ben(v.ben).name)}</b> will stop working at every lab. This cannot be undone. A new voucher can be issued later if needed.`, 'Yes, cancel voucher', () => doCancelVoucher(id));
}
async function doCancelVoucher(id) {
  try {
    await api('POST', `/vouchers/${id}/cancel`, { reason: 'Cancelled from the MIS' });
    toast(`Voucher ${id} cancelled`, 'warn');
    await refresh();
  } catch (e) { apiFailed(e); }
}
function viewReport(id) {
  const v = byId(DATA.vouchers, id), b = ben(v.ben), t = test(v.test);
  if (v.resultId) fetchReportFile(v).catch(() => {});      // made ready for "Share on WhatsApp"
  const images = (v.files || []).filter(f => f.mime.startsWith('image/')), pdfs = (v.files || []).filter(f => f.mime === 'application/pdf');
  openModal(`${t.short} report – ${esc(b.name)}`, `
    <div class="grid gap-4 ${images.length ? 'sm:grid-cols-2' : ''}">
      ${images.length ? `<div>${images.map(f => `<a href="${API}/attachments/${f.id}" target="_blank" rel="noopener"><img src="${API}/attachments/${f.id}" alt="${esc(f.kind)} uploaded by the lab for ${esc(b.name)}" class="mb-2 max-h-72 w-full rounded-lg bg-slate-900 object-contain"></a>`).join('')}<p class="mt-1 text-center text-xs text-slate-500">Uploaded by the lab. Select the image to open it full size.</p></div>` : ''}
      <div class="space-y-2 text-sm">
        <div class="rounded-lg bg-slate-50 p-3">
          <div class="text-xs text-slate-500">Result</div>
          <div class="mt-1 flex flex-wrap items-center gap-2">${resultBadge(v.result)} ${badge(labStatus(v))}</div>
          ${v.readingMm != null ? `<div class="mt-1 text-xs text-slate-600">Reading: ${v.readingMm} mm</div>` : ''}
          ${isAdmin() && (v.discardedReports || []).length ? `<div class="mt-2 rounded-md border border-amber-200 bg-amber-50 p-2 text-xs text-amber-900"><b>Discarded report(s) (Super Admin only):</b>${v.discardedReports.map(d => `<div class="mt-1">• ${esc(d.result)}${d.readingMm != null ? ` (${d.readingMm} mm)` : ''} · ${esc(d.choice)} · ${fmt(d.on)} — Reason: ${esc(d.reason)}</div>`).join('')}${(v.discardedFiles || []).length ? `<div class="mt-2 flex flex-wrap gap-2">${v.discardedFiles.map(f => f.mime.startsWith('image/') ? `<a href="${API}/attachments/${f.id}" target="_blank" rel="noopener" class="block"><img src="${API}/attachments/${f.id}" alt="Discarded ${esc(f.kind)}" class="h-16 w-16 rounded border border-amber-300 bg-slate-900 object-cover"></a>` : `<a href="${API}/attachments/${f.id}" target="_blank" rel="noopener" class="inline-flex items-center rounded border border-amber-300 bg-white px-2 py-1 text-[11px] font-medium text-amber-900 hover:bg-amber-100">Discarded ${esc(f.kind)}</a>`).join('')}</div>` : ''}</div>` : ''}
        </div>
        <dl class="grid grid-cols-3 gap-y-1.5 text-xs">
          <dt class="text-slate-500">Voucher</dt><dd class="col-span-2 font-mono">${v.id}</dd>
          <dt class="text-slate-500">Lab</dt><dd class="col-span-2">${esc(labName(v))}</dd>
          <dt class="text-slate-500">Test done</dt><dd class="col-span-2">${fmt(v.used)}</dd>
          <dt class="text-slate-500">Reported</dt><dd class="col-span-2">${fmt(v.resultDate)}</dd>
          <dt class="text-slate-500">Uploaded by</dt><dd class="col-span-2">Lab user via the TB Shield app</dd>
        </dl>
        <div class="rounded-lg border border-slate-200 p-3 text-xs text-slate-600">
          <div class="mb-1 font-semibold text-slate-700">Lab remarks</div>
          ${v.remarks ? esc(v.remarks) : '<span class="text-slate-400">None</span>'}
        </div>
        ${pdfs.map(f => `<a href="${API}/attachments/${f.id}" target="_blank" rel="noopener" class="inline-flex items-center gap-1.5 text-xs font-semibold text-brand hover:underline">${icon('doc', 'h-4 w-4')} ${esc(f.kind)} from the lab (PDF)</a>`).join('')}
        <p class="text-xs text-slate-500">A message for the beneficiary is saved when the report is ready, and the care coordinator at ${esc(facility(b.facility).name)} gets a task. The report itself is not attached to that message. "Share on WhatsApp" below shares the complete report PDF, with the uploaded image, from your own WhatsApp. ${waNote()}</p>
      </div>
    </div>`, { wide: images.length > 0, footer: `<button onclick="shareReport('${v.id}')" class="mr-2 inline-flex items-center gap-1.5 rounded-lg border border-emerald-300 bg-white px-4 py-2 text-sm font-semibold text-emerald-700 hover:bg-emerald-50">${WA_ICON('h-4 w-4')} Share on WhatsApp</button><a href="${API}/results/${v.resultId}/report.pdf" target="_blank" rel="noopener" class="inline-flex items-center gap-1.5 rounded-lg bg-brand px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700">${icon('download', 'h-4 w-4')} Report PDF</a>` });
}

async function showAlerts() {
  let out;
  try { out = await api('GET', '/alerts'); } catch (e) { return apiFailed(e); }
  const href = i => i.ref_type === 'consult' ? `teleconsult.html?open=${i.ref_id}` : i.beneficiary_id ? `beneficiary.html?id=${i.beneficiary_id}${i.ref_type === 'tpt' ? '#tpt' : i.ref_type === 'voucher' ? '#vouchers' : ''}` : 'dashboard.html';
  const dot = { high: 'bg-rose-500', medium: 'bg-amber-500', low: 'bg-brand' }, word = { high: 'Urgent', medium: 'Needs attention', low: 'For information' };
  openModal(`Alerts (${out.count})`, out.items.length ? `<ul class="divide-y divide-slate-100">${out.items.map(i => `<li><a href="${href(i)}" class="flex gap-3 py-3 hover:bg-slate-50"><span class="mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ${dot[i.level]}" aria-hidden="true"></span><span><span class="sr-only">${word[i.level]}: </span><span class="block text-sm font-semibold text-slate-800">${esc(i.title)}</span><span class="block text-xs text-slate-500">${esc(i.detail)}</span></span></a></li>`).join('')}</ul>` : '<p class="py-6 text-center text-sm text-slate-500">Nothing needs attention right now.</p>');
}

// Says exactly what is wrong with a mobile number (the same wording as the server and the bulk import).
function mobileProblem(v, what = 'Mobile number') {
  v = String(v ?? '').trim();
  if (!v) return `${what} is missing`;
  if (!/^\d+$/.test(v)) return `${what} has characters other than digits. Type only the 10 digits`;
  if (v.length !== 10) return `${what} has ${v.length} digit${v.length === 1 ? '' : 's'}. It must have exactly 10`;
  if (!/^[6-9]/.test(v)) return `${what} starts with ${v[0]}. Indian mobile numbers start with 6, 7, 8 or 9`;
  return null;
}

// "Reset filters" on list pages (25 Nov 2026 testing feedback): every filter back to "All" / empty, then the list is redrawn.
function addResetFilters(ids, onReset) {
  const els = ids.map(id => document.getElementById(id)).filter(Boolean);
  if (!els.length) return;
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-semibold text-slate-700 hover:bg-slate-50';
  btn.innerHTML = icon('refresh', 'h-4 w-4') + ' Reset filters';
  btn.onclick = () => {
    els.forEach(el => { if (el.tagName === 'SELECT') el.selectedIndex = 0; else el.value = ''; });
    els.forEach(el => { el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true })); });
    if (onReset) onReset();
    toast('Filters reset');
  };
  // A filter with its own label sits in a grid cell: the button gets a cell of its own, lined up with the boxes.
  const last = els[els.length - 1], cell = last.parentElement;
  if (cell.querySelector('label') && cell !== last.closest('.flex.flex-wrap')) {
    const w = document.createElement('div'); w.className = 'flex items-end';
    btn.classList.replace('py-1.5', 'py-2'); w.appendChild(btn); cell.after(w);
  } else last.after(btn);
}

// ---------- form helpers ----------
const inputCls = 'block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 shadow-sm focus:border-brand focus:outline-none focus:ring-2 focus:ring-brand-100';
const labelCls = 'mb-1 block text-xs font-semibold text-slate-600';
const btnPrimary = 'inline-flex items-center justify-center gap-1.5 rounded-lg bg-brand px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-brand-700';
const btnAccent = 'inline-flex items-center justify-center gap-1.5 rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-accent-600';
const btnGhost = 'inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50';
const options = (list, sel, all) => (all ? `<option value="">${all}</option>` : '') + list.map(o => `<option value="${esc(o.id)}" ${o.id === sel ? 'selected' : ''}>${esc(o.name)}</option>`).join('');

function openLabExportModal(opts = {}) {
  if (!ROLE) { toast('Please sign in to export lab reports.', 'warn'); return; }
  const setDays = days => {
    const f = document.getElementById('lrFrom'), t = document.getElementById('lrTo');
    if (t) t.value = TODAY;
    if (f) f.value = addDays(TODAY, -days);
  };
  let exportLabs = isLab() ? [] : scopedLabs();
  if (isDistrict() && ROLE.scopeDistrict) {
    exportLabs = exportLabs.filter(l => l.district === ROLE.scopeDistrict);
  } else if (isProgram()) {
    const facDist = ROLE.facility ? facility(ROLE.facility)?.district : null;
    const referred = new Set(scopedVouchers().map(v => v.lab));
    exportLabs = exportLabs.filter(l => (facDist && l.district === facDist) || referred.has(l.id));
  }
  const fixedLabId = isLab() ? (opts.labId || ROLE.labId || '') : '';
  const fixedLabName = isLab() ? (opts.labName || lab(fixedLabId)?.name || fixedLabId || 'My Lab') : '';
  openModal('Export Lab Report', `
    <div class="space-y-3 text-sm">
      <p class="text-xs text-slate-600">Downloads per-lab &amp; per-test metadata plus a <b>Beneficiary Details</b> sheet listing every beneficiary who visited and had a test done in the selected period. Maximum range: <b>1 year (365 days)</b>.</p>
      <div class="flex flex-wrap gap-2">
        <button type="button" onclick="window._lrPreset(7)" class="${btnGhost} !px-3 !py-1.5 !text-xs">1 Week</button>
        <button type="button" onclick="window._lrPreset(30)" class="${btnGhost} !px-3 !py-1.5 !text-xs">1 Month</button>
        <button type="button" onclick="window._lrPreset(182)" class="${btnGhost} !px-3 !py-1.5 !text-xs">6 Months</button>
        <button type="button" onclick="window._lrPreset(365)" class="${btnGhost} !px-3 !py-1.5 !text-xs">1 Year</button>
      </div>
      <div class="grid gap-3 sm:grid-cols-2">
        <div><label class="${labelCls}" for="lrFrom">From date *</label><input id="lrFrom" type="date" value="${addDays(TODAY, -30)}" max="${TODAY}" class="${inputCls}"></div>
        <div><label class="${labelCls}" for="lrTo">To date *</label><input id="lrTo" type="date" value="${TODAY}" max="${TODAY}" class="${inputCls}"></div>
      </div>
      <div class="grid gap-3 sm:grid-cols-2">
        <div><label class="${labelCls}" for="lrLab">Lab</label>${isLab()
          ? `<input id="lrLabName" type="text" value="${esc(fixedLabName)}" disabled class="${inputCls} bg-slate-100 text-slate-600"><input id="lrLab" type="hidden" value="${esc(fixedLabId)}">`
          : `<select id="lrLab" class="${inputCls}">${options(exportLabs, '', 'All labs')}</select>`}</div>
        <div><label class="${labelCls}" for="lrFormat">Format</label><select id="lrFormat" class="${inputCls}"><option value="xlsx" selected>Excel (.xlsx) — Summary + Beneficiary Details</option><option value="csv">CSV — Lab Summary only</option></select></div>
      </div>
    </div>`, {
    footer: `<button onclick="closeModal()" class="${btnGhost}">Cancel</button><button id="lrBtn" onclick="window._lrDownload()" class="${btnPrimary}">${icon('download', 'h-4 w-4')} Download Report</button>`
  });
  window._lrPreset = setDays;
  window._lrDownload = async () => {
    const f = document.getElementById('lrFrom')?.value, t = document.getElementById('lrTo')?.value, labId = document.getElementById('lrLab')?.value || '', fmt = document.getElementById('lrFormat')?.value || 'xlsx';
    if (!f || !t) { toast('Select From and To dates', 'warn'); return; }
    if (f > t) { toast('From date cannot be after To date', 'warn'); return; }
    if (Math.round((toDate(t) - toDate(f)) / 86400000) > 365) { toast('Date range cannot exceed 1 year (365 days)', 'warn'); return; }
    const btn = document.getElementById('lrBtn');
    if (btn) btn.disabled = true;
    try {
      const qs = `from=${encodeURIComponent(f)}&to=${encodeURIComponent(t)}${labId ? `&lab_id=${encodeURIComponent(labId)}` : ''}&format=${encodeURIComponent(fmt)}`;
      const r = await fetch(`${API}/labs/export?${qs}`, { credentials: 'same-origin' });
      if (!r.ok) { const d = await r.json().catch(() => ({})); throw new Error(d.detail || 'Could not export lab report'); }
      const blob = await r.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `lab-report-${labId ? labId + '-' : ''}${f}-to-${t}.${fmt}`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
      closeModal();
      toast('Lab report downloaded');
    } catch (e) { toast(e.message || 'Export failed', 'warn'); }
    finally { if (btn) btn.disabled = false; }
  };
}
const card = (inner, cls = '') => `<div class="rounded-2xl border border-slate-200 bg-white shadow-sm ${cls}">${inner}</div>`;
const emptyRow = (cols, msg = 'No records match the filters.') => `<tr><td colspan="${cols}" class="px-4 py-10 text-center text-sm text-slate-500">${msg}</td></tr>`;
