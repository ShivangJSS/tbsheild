// Video teleconsultation. Every step is saved on the server; the timeline shown is the server's record.
// Google Meet is not connected: the coordinator creates the meeting in Google Meet and pastes its link here.
// Until a link is pasted, the room code is a placeholder and is never shown or sent as a link.
// Agreed flow (19 Nov 2026):
//   1. Coordinator (or doctor) raises a request in the MIS.
//   2. The doctor shares up to 3 free times, and the coordinator enters them here.
//   3. The beneficiary picks one, and the coordinator enters it here.
//   4. Planned, not built: picking times on WhatsApp, and real Google Meet links. Until Meet is connected, the server
//      holds every message that has a link, reminders included.
//   5. The doctor marks the consultation completed (or no-show) with a short summary.
// TB care coordinators can step in at any point (enter times, confirm for the beneficiary, reschedule, cancel).
// Every step is time-stamped in the consultation's timeline, and the Meet link is stored on the record.

Object.assign(STATUS_STYLES, {
  'Awaiting doctor': 'bg-amber-50 text-amber-800 ring-amber-200',
  'Awaiting patient': 'bg-violet-50 text-violet-700 ring-violet-200',
  'No-show': 'bg-rose-50 text-rose-700 ring-rose-200',
  'Cancelled': 'bg-slate-100 text-slate-600 ring-slate-200',
});
Object.assign(ICONS, {
  video: 'M15.75 10.5l4.72-4.72a.75.75 0 011.28.53v11.38a.75.75 0 01-1.28.53l-4.72-4.72M4.5 18.75h9a2.25 2.25 0 002.25-2.25v-9a2.25 2.25 0 00-2.25-2.25h-9A2.25 2.25 0 002.25 7.5v9a2.25 2.25 0 002.25 2.25z',
  link: 'M13.19 8.688a4.5 4.5 0 011.242 7.244l-4.5 4.5a4.5 4.5 0 01-6.364-6.364l1.757-1.757m13.35-.622l1.757-1.757a4.5 4.5 0 00-6.364-6.364l-4.5 4.5a4.5 4.5 0 001.242 7.244',
  copy: 'M15.75 17.25v3.375c0 .621-.504 1.125-1.125 1.125h-9.75a1.125 1.125 0 01-1.125-1.125V7.875c0-.621.504-1.125 1.125-1.125H6.75a9.06 9.06 0 011.5.124m7.5 10.376h3.375c.621 0 1.125-.504 1.125-1.125V11.25c0-4.46-3.243-8.161-7.5-8.876a9.06 9.06 0 00-1.5-.124H9.375c-.621 0-1.125.504-1.125 1.125v3.5m7.5 10.375H9.375a1.125 1.125 0 01-1.125-1.125v-9.25m12 6.625v-1.875a3.375 3.375 0 00-3.375-3.375h-1.5a1.125 1.125 0 01-1.125-1.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25',
});

// ---------- e-prescription (13 Nov: doctor picks standard medicines and advice, can type, then signs) ----------
// Doses from the REACH TPT brochure (PMTPT guideline 2021). Recalculated when the weight is entered.
const RX_MEDS = {
  '3HP': [['Isoniazid + Rifapentine FDC 300/300 mg', '3 tablets (900/900 mg)', 'Once a week', '12 weeks']],
  '6H': [['Isoniazid 100 mg', '5 mg/kg/day', 'Once a day', '6 months (~180 doses)']],
};
// 3HP: over 15 years = 3 tablets of 300/300 mg (900/900); 15 and under by weight band (150/150 mg tablets).
// 6H: 5 mg/kg/day for 10 years and older, 10 mg/kg/day (7–15) under 10, 100 mg tablets.
function rxDose(reg, kg, age) {
  if (!kg) return null;
  if (reg === '3HP') {
    if (age > 15 || kg >= 35) return ['Isoniazid + Rifapentine FDC 300/300 mg', '3 tablets (900/900 mg)', 'Once a week', '12 weeks'];
    const tabs = kg >= 31 ? 5 : kg >= 24 ? 4 : kg >= 16 ? 3 : kg >= 10 ? 2 : 0;
    return tabs ? ['Isoniazid + Rifapentine FDC 150/150 mg', `${tabs} tablets (weight band ${kg} kg)`, 'Once a week', '12 weeks'] : ['Isoniazid + Rifapentine', 'Below 10 kg – doctor to decide', 'Once a week', '12 weeks'];
  }
  if (reg === '6H') {
    const mg = Math.min(300, Math.round(kg * (age < 10 ? 10 : 5) / 50) * 50) || 50;
    return ['Isoniazid 100 mg', `${mg} mg (${mg / 100} tablet${mg === 100 ? '' : 's'})`, 'Once a day', '6 months (~180 doses)'];
  }
  return null;
}
const RX_ADVICE = [
  'Take the tablets after food, on the same day/time each dose',
  'Reply on WhatsApp after every dose',
  'Avoid alcohol during treatment',
  'Stop the medicine and call at once if yellow eyes/skin, dark urine, repeated vomiting, rash or fainting',
  'Orange-red urine, sweat or tears is harmless',
  'Use condoms or copper-T during treatment (pills may not work)',
  'Tingling or numbness in hands/feet: tell the doctor (pyridoxine may be given)',
  'Tell any doctor you see that you are on TPT',
  'Review after 4 weeks, or earlier if unwell',
];

const CONSULT_REASONS = ['Pre-TPT counselling', 'Result explanation', 'Unable to visit – test guidance', 'Adverse effect', 'Missed doses', 'Other'];
const CONSULT_STEPS = ['Requested', 'Doctor shared times', 'Beneficiary chose time', 'Scheduled', 'Completed'];
const STAGE = { 'Awaiting doctor': 1, 'Awaiting patient': 2, 'Scheduled': 4, 'Completed': 5, 'No-show': 4, 'Cancelled': 0 };
let CONSULT_DONE = null; // page hook, re-renders the page after any change

const DAY_NAMES = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const doctorByName = n => DATA.doctors.find(d => d.name === n);
const firstName = b => b.name.split(' ')[0];
const meetUrl = v => /^https:\/\//.test(v || '') ? v : `https://meet.google.com/${v}`;
const meetReal = c => /^https:\/\//.test(c.meet || '');          // a link the coordinator pasted, not the placeholder code
const hasMeet = c => meetOn() || meetReal(c);
const MEET_LINK = /^(?:https?:\/\/)?meet\.google\.com\/[a-z]{3}-[a-z]{4}-[a-z]{3}(?:[?#\/]\S*)?$/i;
const MEET_HELP = 'Open meet.google.com, choose New meeting, then Create a meeting for later, and paste the link here.';
const linkBox = (id, v = '') => `<input id="${id}" type="url" inputmode="url" autocomplete="off" class="${inputCls}" placeholder="https://meet.google.com/abc-defg-hij" value="${esc(v)}">`;
// The pasted link, '' if left empty, or null (with a warning) if it is not a Google Meet link.
function readLink(id) {
  const v = (document.getElementById(id) || { value: '' }).value.trim();
  if (v && !MEET_LINK.test(v)) { toast('This is not a Google Meet link. Paste the whole link, like https://meet.google.com/abc-defg-hij', 'warn'); return null; }
  return v;
}
const scopedConsults = () => DATA.consults.filter(c => ben(c.ben) && inScope(ben(c.ben).facility)).sort((a, b) => b.id.localeCompare(a.id));
const consultsOfBen = bid => DATA.consults.filter(c => c.ben === bid).sort((a, b) => b.id.localeCompare(a.id));

function fmtClock(hhmm) {
  let [h, m] = hhmm.split(':').map(Number);
  const ap = h >= 12 ? 'PM' : 'AM';
  h = h % 12 || 12;
  return `${h}:${String(m).padStart(2, '0')} ${ap}`;
}
function addMins(stamp, mins) {
  const d = new Date(stamp.replace(' ', 'T'));
  d.setMinutes(d.getMinutes() + mins);
  return `${iso(d)} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}
function slotLabel(s, mins = DATA.settings.consultSlotMins, abs = false) {
  if (!s) return '—';
  const d = toDate(s), end = addMins(s, mins).slice(11);
  const day = abs ? DAY_NAMES[d.getDay()] : s.slice(0, 10) === TODAY ? 'Today' : s.slice(0, 10) === addDays(TODAY, 1) ? 'Tomorrow' : DAY_NAMES[d.getDay()];
  return `${day} ${fmtShort(s)}, ${fmtClock(s.slice(11))}–${fmtClock(end)}`;
}
const stampLabel = s => `${fmtShort(s)} ${fmtClock(s.slice(11))}`;

// Prototype clock: the demo "today" with the real time of day, never earlier than the last logged step.
function nowStamp() {
  const n = new Date();
  let s = `${TODAY} ${String(n.getHours()).padStart(2, '0')}:${String(n.getMinutes()).padStart(2, '0')}`;
  const last = DATA.consults.flatMap(c => c.timeline || []).map(t => t.at).filter(a => a.startsWith(TODAY)).sort().pop();
  if (last && last > s) s = addMins(last, 1);
  return s;
}
const atOf = (c, re) => ((c.timeline || []).find(t => re.test(t.text)) || {}).at || '';
function hoursSince(stamp) { return (new Date(nowStamp().replace(' ', 'T')) - new Date(stamp.replace(' ', 'T'))) / 36e5; }

// Needs a person to step in?
function attention(c) {
  if (c.flag) return c.flag;
  if (c.status === 'Awaiting doctor') {
    const asked = [...c.timeline].reverse().find(t => /asking for available times|Reminder sent to|other times/.test(t.text));
    if (asked && hoursSince(asked.at) >= DATA.settings.consultEscalateHours) return `No reply from doctor for ${Math.floor(hoursSince(asked.at))} h`;
  }
  if (c.status === 'Awaiting patient') {
    const sent = ([...c.timeline].reverse().find(t => /time options|to choose a time|asked to choose/i.test(t.text)) || {}).at;
    if (sent && hoursSince(sent) >= 24) return 'Beneficiary has not chosen a time for 24 h';
  }
  if (c.status === 'No-show') return 'Beneficiary did not join – reschedule';
  return '';
}

function nextStep(c) {
  const b = ben(c.ben);
  switch (c.status) {
    case 'Awaiting doctor': return `Get free times from ${c.doctor} and enter them`;
    case 'Awaiting patient': return `Ask ${firstName(b)} to pick one of ${c.slots.length} time${c.slots.length > 1 ? 's' : ''} and enter it`;
    case 'Scheduled': return `${slotLabel(c.when, c.slotMins)}${hasMeet(c) ? '' : ' · add the meeting link'}`;
    case 'Completed': return `Held ${stampLabel(c.when)}${c.duration ? ' · ' + c.duration : ''}`;
    case 'No-show': return `${firstName(b)} did not join on ${stampLabel(c.when)}`;
    case 'Cancelled': return 'Cancelled';
  }
  return '';
}

function progressDots(c) {
  const st = STAGE[c.status] ?? 0;
  return `<div class="flex items-center gap-1" title="${CONSULT_STEPS.slice(0, Math.max(st, 1)).join(' → ')}">${CONSULT_STEPS.map((s, i) =>
    `<span class="h-1.5 w-5 rounded-full ${c.status === 'Cancelled' ? 'bg-slate-200' : i < st ? (c.status === 'No-show' && i === 4 ? 'bg-rose-400' : 'bg-tifa') : 'bg-slate-200'}"></span>`).join('')}</div>`;
}

function meetChip(c, { small = false } = {}) {
  if (!hasMeet(c)) return c.status === 'Scheduled' ? `<span class="text-xs font-semibold text-amber-700">No meeting link yet</span>` : '';
  if (!c.meet || !['Scheduled', 'Completed', 'No-show'].includes(c.status)) return `<span class="text-xs text-slate-400">Created after the time is confirmed</span>`;
  return `<span class="inline-flex max-w-full items-center gap-1.5 rounded-lg bg-emerald-50 px-2 py-1 text-xs font-medium text-emerald-800 ring-1 ring-emerald-200">
    ${icon('video', 'h-3.5 w-3.5 shrink-0')}<span class="truncate font-mono">${esc(meetUrl(c.meet).replace('https://', ''))}</span>
    <button onclick="event.stopPropagation();copyMeet('${c.id}')" class="rounded p-0.5 hover:bg-emerald-100" title="Copy link">${icon('copy', 'h-3.5 w-3.5')}</button>
    ${!small && c.status === 'Scheduled' ? `<button onclick="event.stopPropagation();joinMeet('${c.id}')" class="rounded bg-emerald-600 px-1.5 py-0.5 text-[11px] font-semibold text-white hover:bg-emerald-700">Join</button>` : ''}</span>`;
}
function copyMeet(id) {
  const c = byId(DATA.consults, id);
  try { navigator.clipboard.writeText(meetUrl(c.meet)); } catch (e) { /* clipboard blocked */ }
  toast('Meet link copied');
}
function joinMeet(id) { const c = byId(DATA.consults, id); if (hasMeet(c)) window.open(meetUrl(c.meet), '_blank', 'noopener'); else toast('Add the meeting link first', 'warn'); }
// ---------- WhatsApp message texts ----------
function msgToDoctor(c) {
  const b = ben(c.ben);
  return { to: c.doctor, text: `Dear ${c.doctor}, a video consultation is requested for *${b.name}* (${b.age} ${b.sex}, ${b.id}).\n\nReason: ${c.reason}\nRequested by: ${c.coordinator}\n\nPlease share up to ${DATA.settings.consultTimesAsked} times when you are free for a ${c.slotMins}-minute Google Meet call.`, buttons: ['Share my times', 'Not available this week'] };
}
function msgToPatientTimes(c) {
  const b = ben(c.ben);
  return { to: b.name, text: `Dear ${firstName(b)}, ${c.doctor} would like to speak with you on a video call (${c.reason.toLowerCase()}). Please choose a time that suits you:`, buttons: c.slots.map(s => slotLabel(s, c.slotMins)).concat('None of these suit me') };
}
function msgLink(c) {
  const b = ben(c.ben);
  return { to: `${b.name} and ${c.doctor}`, text: `✅ Confirmed: video consultation with ${c.doctor} on *${slotLabel(c.when, c.slotMins)}*.\n\nAt that time, tap this link to join:\n${hasMeet(c) ? meetUrl(c.meet) : '[meeting link not added yet]'}\n\nPlease be at home or in a quiet place where you can talk freely.`, buttons: ['Join video call', 'Reschedule'] };
}
function waPreview(m) {
  const fmtWa = s => esc(s).replace(/\*(.+?)\*/g, '<b>$1</b>').replace(/\n/g, '<br>');
  return `<div class="rounded-xl bg-[#ECE5DD] p-3">
    <div class="mb-1 flex items-center gap-1 text-[11px] font-semibold text-slate-600">${WA_ICON('h-3.5 w-3.5 text-[#25D366]')} To ${esc(m.to)}</div>
    <div class="max-w-[95%] rounded-lg rounded-tl-none bg-white p-2.5 text-[13px] leading-snug text-slate-800 shadow-sm">${fmtWa(m.text)}</div>
    ${m.buttons.length ? `<div class="mt-1 grid max-w-[95%] gap-1">${m.buttons.map(x => `<div class="rounded-lg bg-white py-1.5 text-center text-[12px] font-medium text-sky-600 shadow-sm">${esc(x)}</div>`).join('')}</div>` : ''}
  </div>`;
}

function demoSlots() {
  const d1 = addDays(TODAY, 1), d2 = addDays(TODAY, 2);
  return [`${d1} 11:00`, `${d1} 16:00`, `${d2} 11:30`];
}
async function done(msg) {
  if (msg) toast(msg);
  await refresh();
  if (document.getElementById('modal') && CONSULT_UI.id && C(CONSULT_UI.id)) openConsult(CONSULT_UI.id, CONSULT_UI.form);
  if (CONSULT_DONE) CONSULT_DONE();
}
// One step of a consultation: tell the server, then redraw from what it saved.
const stamp = w => w.replace(' ', 'T').slice(0, 16) + ':00';
async function act(id, body, msg, form = null) {
  try { await api('PATCH', `/consults/${id}`, body); CONSULT_UI.form = form; await done(msg); return true; }
  catch (e) { apiFailed(e); return false; }
}
// ---------- new request ----------
function openNewConsult(benId) {
  const bens = scopedBens();
  const b0 = benId ? ben(benId) : bens[0];
  const docs = DATA.doctors.filter(d => inScope(d.facility));
  const docSel = b0 ? facility(b0.facility).doctor : '';
  openModal('New video consultation', `<div class="grid gap-3">
    ${benId ? `<div class="rounded-lg bg-slate-50 p-3 text-sm"><b>${esc(b0.name)}</b> · ${b0.id} · ${b0.age} ${b0.sex} · ${esc(facility(b0.facility).name)}</div><input type="hidden" id="ncBen" value="${b0.id}">`
      : `<div><label class="${labelCls}">Beneficiary</label><select id="ncBen" class="${inputCls}" onchange="ncBenChanged()">${bens.map(b => `<option value="${b.id}">${esc(b.name)} · ${b.id} · ${esc(facility(b.facility).name)}</option>`).join('')}</select></div>`}
    <div class="grid gap-3 sm:grid-cols-2">
      <div><label class="${labelCls}">Reason</label><select id="ncReason" class="${inputCls}">${CONSULT_REASONS.map(r => `<option>${r}</option>`).join('')}</select></div>
      <div><label class="${labelCls}">Doctor (pulmonologist)</label><select id="ncDoc" class="${inputCls}">${docs.map(d => `<option ${d.name === docSel ? 'selected' : ''}>${esc(d.name)}</option>`).join('')}</select></div>
    </div>
    <div><div class="${labelCls}">How should the time be fixed?</div>
      <label class="mt-1 flex cursor-not-allowed gap-3 rounded-xl border-2 border-slate-200 bg-slate-50 p-3 opacity-50" id="ncAutoL"><input type="radio" name="ncMode" value="auto" disabled class="mt-1 accent-[#2C5457]" onchange="ncMode()"><span><span class="block text-sm font-semibold text-slate-800">Collect times from the doctor and beneficiary <span class="font-normal text-slate-500">(disabled)</span></span><span class="text-xs text-slate-500">You enter the doctor's free times, then the one the beneficiary picks.</span></span></label>
      <label class="mt-2 flex cursor-pointer gap-3 rounded-xl border-2 border-tifa bg-tifa-50/40 p-3" id="ncManL"><input type="radio" name="ncMode" value="manual" checked class="mt-1 accent-[#2C5457]" onchange="ncMode()"><span><span class="block text-sm font-semibold text-slate-800">I have already agreed a time with both</span><span class="text-xs text-slate-500">Enter the time they agreed. Messages for both are saved.</span></span></label>
      <div id="ncWhenBox" class="mt-2"><label class="${labelCls}">Agreed time</label><input id="ncWhen" type="datetime-local" class="${inputCls}" value="${addDays(TODAY, 1)}T11:00">
        ${meetOn() ? '' : `<label class="${labelCls} mt-2">Google Meet link <span class="font-normal text-slate-400">(can be added later)</span></label>${linkBox('ncLink')}<p class="mt-1 text-[11px] text-slate-500">${MEET_HELP}</p>`}</div>
    </div>
    <p class="text-xs text-slate-500">Video calls are ${DATA.settings.consultSlotMins} minutes. ${meetOn() ? '' : 'The video link is not created automatically: create the meeting in Google Meet and paste its link once the time is set. '}${waNote()}</p>
  </div>`, { footer: `<button onclick="closeModal()" class="${btnGhost}">Back</button><button onclick="saveNewConsult()" class="${btnPrimary}">${icon('send', 'h-4 w-4')} Create request</button>` });
}
function ncBenChanged() { const b = ben(document.getElementById('ncBen').value); document.getElementById('ncDoc').value = facility(b.facility).doctor; }
function ncMode() {
  const man = document.querySelector('input[name=ncMode]:checked').value === 'manual';
  document.getElementById('ncWhenBox').classList.toggle('hidden', !man);
  [['ncAutoL', !man], ['ncManL', man]].forEach(([id, on]) => { const l = document.getElementById(id); l.classList.toggle('border-tifa', on); l.classList.toggle('bg-tifa-50/40', on); l.classList.toggle('border-slate-200', !on); });
}
async function saveNewConsult() {
  const b = ben(document.getElementById('ncBen').value), typed = document.getElementById('ncDoc').value.trim();
  const doc = DATA.doctors.find(d => d.name === typed) || DATA.doctors.find(d => d.facility === b.facility);
  if (!doc) { toast('Choose a doctor', 'warn'); return; }
  const manual = document.querySelector('input[name=ncMode]:checked').value === 'manual';
  const w = manual ? document.getElementById('ncWhen').value.replace('T', ' ') : '';
  if (manual && !w) { toast('Enter the agreed time', 'warn'); return; }
  const link = manual ? readLink('ncLink') : '';
  if (link === null) return;
  try {
    const c = await api('POST', '/consults', { beneficiary_id: b.id, doctor_id: doc.id, reason: document.getElementById('ncReason').value, agreed_at: manual ? stamp(w) : null, meet_link: link || null });
    CONSULT_UI.id = c.consult_id; CONSULT_UI.form = null; closeModal();
    toast(manual ? `${c.consult_id} scheduled · messages saved for both` : `${c.consult_id} created · message saved for ${doc.name}`);
    await refresh(); if (CONSULT_DONE) CONSULT_DONE();
    openConsult(c.consult_id);
  } catch (e) { apiFailed(e); }
}
// ---------- detail ----------
const CONSULT_UI = { id: null, form: null };
function openConsult(id, form = null) {
  CONSULT_UI.id = id; CONSULT_UI.form = form;
  const c = byId(DATA.consults, id), b = ben(c.ben), st = STAGE[c.status] ?? 0, flag = attention(c);
  const stepper = `<ol class="grid grid-cols-5 gap-1">${CONSULT_STEPS.map((s, i) => {
    const on = c.status !== 'Cancelled' && i < st, cur = c.status !== 'Cancelled' && i === st && st < 5;
    return `<li class="text-center"><div class="mx-auto flex h-7 w-7 items-center justify-center rounded-full text-xs font-bold ${on ? (c.status === 'No-show' && i === 4 ? 'bg-rose-500 text-white' : 'bg-tifa text-white') : cur ? 'bg-amber-100 text-amber-800 ring-2 ring-amber-300' : 'bg-slate-100 text-slate-400'}">${on ? (c.status === 'No-show' && i === 4 ? '✕' : '✓') : i + 1}</div><div class="mt-1 text-[11px] leading-tight ${on || cur ? 'font-semibold text-slate-700' : 'text-slate-400'}">${i === 4 && c.status === 'No-show' ? 'No-show' : s}</div></li>`;
  }).join('')}</ol>`;
  const act = (fn, label, primary) => `<button onclick="${fn}" class="${primary ? btnPrimary : btnGhost} !px-3 !py-1.5 !text-xs">${label}</button>`;
  const callBtn = typeof openCallDialog === 'function' ? act(`closeModal();openCallDialog('${b.id}',{reason:'Follow-up'})`, `${icon('phone', 'h-3.5 w-3.5')} Call beneficiary`) : '';

  let now = '', preview = null, actions = '';
  if (c.status === 'Awaiting doctor') {
    now = `Ask ${c.doctor} for free times and enter them here. A message for the doctor is saved. ${waNote()}`;
    preview = msgToDoctor(c);
    actions = act(`resendDoctor('${id}')`, 'Save message again') + act(`openConsult('${id}','slots')`, 'Enter doctor\'s times myself', true) + act(`openConsult('${id}','doctor')`, 'Change doctor') + act(`openConsult('${id}','confirm')`, 'Set agreed time') + callBtn;
  } else if (c.status === 'Awaiting patient') {
    now = `Call ${firstName(b)} to choose one of the doctor's times and enter it here. Choosing on WhatsApp is not available yet. ${waNote()}`;
    preview = msgToPatientTimes(c);
    actions = act(`resendPatient('${id}')`, 'Save message again') + act(`openConsult('${id}','confirm')`, 'Confirm a time for the beneficiary', true) + act(`askAgain('${id}')`, 'Ask doctor for other times') + callBtn;
  } else if (c.status === 'Scheduled') {
    now = meetOn() ? `The time is set. ${waNote()}`
      : meetReal(c) ? `The time is set and the meeting link is saved. Share the link with ${c.doctor} and ${firstName(b)} yourself unless the WhatsApp log shows the link message as sent.`
      : `The time is set, but there is no meeting link yet. Create a meeting in Google Meet and add its link here.`;
    preview = msgLink(c);
    actions = (hasMeet(c) ? act(`joinMeet('${id}')`, `${icon('video', 'h-3.5 w-3.5')} Join as doctor`, true) + act(`resendLink('${id}')`, 'Save link message again') : '')
      + (meetOn() ? '' : act(`openConsult('${id}','link')`, `${icon('link', 'h-3.5 w-3.5')} ${meetReal(c) ? 'Change meeting link' : 'Add meeting link'}`, !meetReal(c))) + act(`openConsult('${id}','reschedule')`, 'Reschedule') + act(`openConsult('${id}','complete')`, 'Mark completed') + act(`markNoShow('${id}')`, 'Mark no-show') + act(`openConsult('${id}','cancel')`, 'Cancel') + callBtn;
  } else if (c.status === 'No-show') {
    now = `${firstName(b)} did not join. Call to find out why, then reschedule.`;
    actions = act(`openConsult('${id}','reschedule')`, 'Reschedule', true) + act(`openConsult('${id}','cancel')`, 'Close request') + callBtn;
  } else if (c.status === 'Completed') {
    now = c.rx ? `Consultation held. e-Prescription signed by ${c.rx.signedBy}. The prescription is not attached to a WhatsApp message: please share the PDF with ${firstName(b)}.` : 'Consultation held. Write the e-prescription, then share its PDF with the beneficiary.';
    actions = c.rx ? act(`viewRx('${id}')`, `${icon('doc', 'h-3.5 w-3.5')} View e-prescription`, true) + (runningTpt(b.id) ? '' : `<a href="${L('beneficiary.html?id=' + b.id + '&new=tpt#tpt')}" class="${btnGhost} !px-3 !py-1.5 !text-xs">Start TPT from this prescription</a>`)
      : act(`openConsult('${id}','rx')`, `${icon('doc', 'h-3.5 w-3.5')} Write e-prescription`, true);
  } else now = 'This request was cancelled.';

  const formHtml = consultForm(c, form);
  const tl = [...c.timeline].reverse().map(t => {
    const dot = { wa: 'bg-[#25D366]', meet: 'bg-emerald-600', manual: 'bg-amber-500', sys: 'bg-brand' }[t.kind] || 'bg-slate-400';
    return `<li class="relative pb-3 pl-5"><span class="absolute left-0 top-1.5 h-2.5 w-2.5 rounded-full ${dot}"></span><div class="text-[13px] text-slate-700">${esc(t.text)}</div><div class="text-[11px] text-slate-400">${stampLabel(t.at)} · ${esc(t.by)}${t.kind === 'manual' ? ' · <span class="font-semibold text-amber-700">manual</span>' : ''}</div></li>`;
  }).join('');

  openModal(`Video consultation ${c.id}`, `
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div><a href="${L('beneficiary.html?id=' + b.id + '#consult')}" class="text-base font-bold text-slate-800 hover:text-brand">${esc(b.name)}</a>
        <div class="text-xs text-slate-500">${b.id} · ${b.age} ${b.sex} · ${esc(b.lang)} · ${esc(facility(b.facility).name)}</div>
        <div class="mt-1 text-xs text-slate-600"><b>${esc(c.reason)}</b> · Doctor: ${esc(c.doctor)} · Coordinator: ${esc(c.coordinator)}</div></div>
      <div class="flex flex-col items-end gap-1">${badge(c.status)}${c.manual ? '<span class="text-[11px] font-semibold text-amber-700">Coordinator stepped in</span>' : ''}</div>
    </div>
    ${flag ? `<div class="mt-3 flex items-center gap-2 rounded-lg bg-rose-50 p-2.5 text-xs font-semibold text-rose-700">${icon('alert', 'h-4 w-4')} ${esc(flag)}</div>` : ''}
    <div class="mt-4">${stepper}</div>
    <div class="mt-4 grid gap-4 md:grid-cols-5">
      <div class="space-y-3 md:col-span-3">
        <div class="rounded-xl border border-slate-200 p-3"><div class="text-xs font-semibold uppercase tracking-wide text-slate-500">Now</div><p class="mt-1 text-sm text-slate-700">${esc(now)}</p>
          ${c.when && c.status !== 'Awaiting doctor' && c.status !== 'Awaiting patient' ? `<div class="mt-2 text-sm font-semibold text-tifa-800">${icon('calendar', 'inline h-4 w-4')} ${slotLabel(c.when, c.slotMins)}</div>` : ''}
          ${c.meet && ['Scheduled', 'Completed', 'No-show'].includes(c.status) && meetChip(c) ? `<div class="mt-2">${meetChip(c)}</div>` : ''}
          ${c.status === 'Awaiting patient' ? `<div class="mt-2 text-xs text-slate-500">Doctor's times: ${c.slots.map(s => `<span class="mr-1 inline-block rounded bg-slate-100 px-1.5 py-0.5 font-medium text-slate-700">${slotLabel(s, c.slotMins)}</span>`).join('')}</div>` : ''}
          ${c.summary ? `<p class="mt-2 rounded-lg bg-slate-50 p-2.5 text-sm text-slate-700">${esc(c.summary)}</p>` : ''}
          ${actions ? `<div class="mt-3 flex flex-wrap gap-2">${actions}</div>` : ''}
        </div>
        ${formHtml}
        ${preview && !formHtml ? `<div><div class="mb-1 text-xs font-semibold text-slate-500">Message text (example). Its status is in the WhatsApp log</div>${waPreview(preview)}</div>` : ''}
      </div>
      <div class="md:col-span-2"><div class="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">Timeline</div><ol class="border-l border-slate-200 pl-0">${tl}</ol></div>
    </div>`, { wide: true });
}

function consultForm(c, form) {
  if (!form) return '';
  const box = (title, body, save) => `<div class="rounded-xl border-2 border-amber-200 bg-amber-50/40 p-3"><div class="mb-2 text-sm font-bold text-slate-800">${title}</div>${body}<div class="mt-3 flex justify-end gap-2"><button onclick="openConsult('${c.id}')" class="${btnGhost} !px-3 !py-1.5 !text-xs">Back</button><button onclick="${save}" class="${btnPrimary} !px-3 !py-1.5 !text-xs">Save</button></div></div>`;
  const how = (id, opts) => `<div class="mt-2"><label class="${labelCls}">How was this agreed?</label><select id="${id}" class="${inputCls}">${opts.map(o => `<option>${o}</option>`).join('')}</select></div>`;
  const dt = (id, v) => `<input id="${id}" type="datetime-local" class="${inputCls}" value="${v ? v.replace(' ', 'T') : ''}">`;
  const s = demoSlots();
  if (form === 'slots') return box('Enter the doctor\'s free times', `<p class="mb-2 text-xs text-slate-500">Use this when the doctor tells you the times by phone or in person. Then call ${esc(firstName(ben(c.ben)))} to choose one.</p>
    <div class="grid gap-2 sm:grid-cols-3">${dt('ms1', s[0])}${dt('ms2', s[1])}${dt('ms3', '')}</div>${how('msHow', ['Doctor told me by phone', 'Doctor told me in person', 'Other'])}`, `saveManualSlots('${c.id}')`);
  if (form === 'confirm') return box('Confirm a time for the beneficiary', `<p class="mb-2 text-xs text-slate-500">Use this when the beneficiary agreed a time by phone. Messages for both are saved.</p>
    ${c.slots.length ? `<div class="text-xs font-semibold text-slate-600">Times given by ${esc(c.doctor)}</div>` + c.slots.map((x, i) => `<label class="flex items-center gap-2 py-1 text-sm"><input type="radio" name="mcPick" value="${x}" ${i === 0 ? 'checked' : ''} class="accent-[#2C5457]"> ${slotLabel(x, c.slotMins)}</label>`).join('')
        + `<p class="mt-1 text-[11px] text-slate-500">Only the doctor's times can be confirmed. If none suits, close this and use "Ask doctor for other times".</p>`
      : `<label class="${labelCls}">Time agreed with the doctor and the beneficiary</label>${dt('mcOther', s[0])}`}
    ${how('mcHow', ['Beneficiary agreed by phone', 'Family member agreed by phone', 'At the clinic', 'Other'])}
    ${meetOn() ? '' : `<div class="mt-2"><label class="${labelCls}">Google Meet link <span class="font-normal text-slate-400">(can be added later)</span></label>${linkBox('mcLink', meetReal(c) ? c.meet : '')}<p class="mt-1 text-[11px] text-slate-500">${MEET_HELP}</p></div>`}`, `saveManualConfirm('${c.id}')`);
  if (form === 'link') return box(meetReal(c) ? 'Change the meeting link' : 'Add the meeting link', `<p class="mb-2 text-xs text-slate-500">${MEET_HELP} The link is saved on this consultation, and messages with it are saved for both.</p>
    <label class="${labelCls}">Google Meet link</label>${linkBox('mlLink', meetReal(c) ? c.meet : '')}`, `saveLink('${c.id}')`);
  if (form === 'doctor') return box('Change doctor', `<select id="mdDoc" class="${inputCls}">${DATA.doctors.filter(d => inScope(d.facility)).map(d => `<option ${d.name === c.doctor ? 'selected' : ''}>${esc(d.name)} · ${esc(facility(d.facility).name)}</option>`).join('')}</select><p class="mt-2 text-xs text-slate-500">A message for the new doctor is saved. Please also call for free times.</p>`, `saveDoctor('${c.id}')`);
  if (form === 'reschedule') return box('Reschedule', `<label class="flex items-center gap-2 py-1 text-sm"><input type="radio" name="rsMode" value="ask" checked class="accent-[#2C5457]"> Ask the doctor for new times</label>
    <label class="flex items-center gap-2 py-1 text-sm"><input type="radio" name="rsMode" value="set" class="accent-[#2C5457]"> Set a new agreed time now:</label>${dt('rsWhen', s[1])}
    <div class="mt-2"><label class="${labelCls}">Reason</label><input id="rsWhy" class="${inputCls}" placeholder="e.g. Beneficiary travelling"></div>`, `saveReschedule('${c.id}')`);
  if (form === 'cancel') return box('Cancel this consultation', `<label class="${labelCls}">Reason</label><select id="cxWhy" class="${inputCls}"><option>No longer needed</option><option>Beneficiary declined</option><option>Visited clinic in person</option><option>Duplicate request</option><option>Other</option></select><p class="mt-2 text-xs text-slate-500">No message is sent about this. Please tell both yourself.</p>`, `saveCancel('${c.id}')`);
  if (form === 'rx') {
    const b = ben(c.ben), rx = c.rx || {}, reg = rx.regimen || (tptOf(b.id) || {}).regimen || '3HP';
    const meds = rx.meds || RX_MEDS[reg] || [];
    const medRow = (m, i) => `<div class="grid grid-cols-2 gap-1.5 sm:grid-cols-4" data-med="${i}">${['Medicine', 'Dose', 'How often', 'For how long'].map((ph, j) => `<input value="${esc(m[j] || '')}" placeholder="${ph}" class="${inputCls} !py-1.5 !text-xs">`).join('')}</div>`;
    return box('e-Prescription', `
      <div class="grid gap-2 sm:grid-cols-3">
        <div><label class="${labelCls}">Weight (kg)</label><input id="rxWt" type="number" value="${rx.weight || ''}" class="${inputCls}" placeholder="e.g. 58" oninput="rxRegChanged()"></div>
        <div class="sm:col-span-2"><label class="${labelCls}">Standard regimen</label><select id="rxReg" class="${inputCls}" onchange="rxRegChanged()">${DATA.regimens.map(r => `<option value="${r.id}" ${r.id === reg ? 'selected' : ''}>${esc(r.name)}</option>`).join('')}<option value="none" ${reg === 'none' ? 'selected' : ''}>No TPT – advice only</option></select></div>
      </div>
      <div class="mt-2"><div class="${labelCls}">Medicines <span class="font-normal text-slate-400">(filled from the regimen – change if needed)</span></div><div id="rxMeds" class="space-y-1.5">${meds.map(medRow).join('')}</div>
        <button type="button" onclick="rxAddMed()" class="mt-1.5 text-xs font-semibold text-brand hover:underline">+ Add medicine</button></div>
      <p class="mt-1 text-[11px] text-amber-700">Doses follow the REACH TPT brochure (PMTPT 2021) and update when the weight is entered. The doctor must confirm before signing.</p>
      <div class="mt-2"><div class="${labelCls}">Advice</div>${RX_ADVICE.map((a, i) => `<label class="flex items-start gap-2 py-0.5 text-xs text-slate-700"><input type="checkbox" name="rxAdv" value="${i}" ${!rx.advice || rx.advice.includes(a) ? (i < 5 || (i === 5 && b.sex === 'F') ? 'checked' : '') : ''} class="mt-0.5 accent-[#2C5457]"> ${esc(a)}</label>`).join('')}</div>
      <div class="mt-2"><label class="${labelCls}">Other advice / notes</label><textarea id="rxNote" rows="2" class="${inputCls}">${esc(rx.note || '')}</textarea></div>
      <label class="mt-2 flex items-center gap-2 rounded-lg bg-white p-2 text-sm ring-1 ring-slate-200"><input id="rxSign" type="checkbox" class="h-4 w-4 accent-[#2C5457]"> I, <b>${esc(c.doctor)}</b>, sign this prescription (e-signature with date and time)</label>`, `saveRx('${c.id}')`);
  }
  if (form === 'complete') return box('Mark consultation completed', `<div class="grid gap-2 sm:grid-cols-3"><div><label class="${labelCls}">Duration (minutes)</label><input id="mcDur" type="number" min="1" value="11" class="${inputCls}"></div><div class="sm:col-span-2"><label class="${labelCls}">Outcome</label><select id="mcOut" class="${inputCls}"><option>Counselled – agreed to start TPT</option><option>Counselled – will decide later</option><option>Advice given on side effects</option><option>Referred to clinic visit</option><option>Other</option></select></div></div>
    <div class="mt-2"><label class="${labelCls}">Summary</label><textarea id="mcSum" rows="3" class="${inputCls}" placeholder="Key points discussed, advice given…"></textarea></div>`, `saveComplete('${c.id}')`);
  return '';
}

function rxAddMed() { document.getElementById('rxMeds').insertAdjacentHTML('beforeend', `<div class="grid grid-cols-2 gap-1.5 sm:grid-cols-4" data-med="x">${['Medicine', 'Dose', 'How often', 'For how long'].map(ph => `<input placeholder="${ph}" class="${inputCls} !py-1.5 !text-xs">`).join('')}</div>`); }
function rxRegChanged() {
  const reg = document.getElementById('rxReg').value, kg = Number(document.getElementById('rxWt').value) || 0, b = ben(C(CONSULT_UI.id).ben);
  const d = rxDose(reg, kg, b.age);
  const meds = d ? [d] : (RX_MEDS[reg] || []);
  document.getElementById('rxMeds').innerHTML = meds.map((m, i) => `<div class="grid grid-cols-2 gap-1.5 sm:grid-cols-4" data-med="${i}">${m.map(v => `<input value="${esc(v)}" class="${inputCls} !py-1.5 !text-xs">`).join('')}</div>`).join('');
}
async function saveRx(id) {
  const c = C(id);
  if (!document.getElementById('rxSign').checked) { toast('Tick the signature box to sign the prescription', 'warn'); return; }
  const meds = [...document.querySelectorAll('#rxMeds [data-med]')].map(r => [...r.querySelectorAll('input')].map(i => i.value.trim())).filter(m => m[0]).map(m => [m[0], m[1] || '', m[2] || '', m[3] || '']);
  const adviceOnly = !byId(DATA.regimens, document.getElementById('rxReg').value);
  if (!meds.length && !adviceOnly) { toast('Enter at least one medicine, or choose advice only', 'warn'); return; }
  try {
    await api('POST', `/consults/${id}/prescription`, { regimen_id: byId(DATA.regimens, document.getElementById('rxReg').value) ? document.getElementById('rxReg').value : null, weight_kg: Number(document.getElementById('rxWt').value) || null, medicines: meds,
      advice: [...document.querySelectorAll('input[name=rxAdv]:checked')].map(i => RX_ADVICE[Number(i.value)]), note: document.getElementById('rxNote').value.trim() || null });
    CONSULT_UI.form = null; await done('e-Prescription signed. Please share the PDF'); viewRx(id);
  } catch (e) { apiFailed(e); }
}
function viewRx(id) {
  const c = C(id), b = ben(c.ben), rx = c.rx, f = facility(b.facility);
  openModal(`e-Prescription ${rx.no}`, `<div class="rounded-xl border border-slate-200 p-4 text-sm">
    <div class="flex items-center justify-between border-b border-slate-200 pb-3"><img src="assets/logos/reach.png" class="h-9" alt="REACH"><div class="text-right text-xs text-slate-500"><div class="font-semibold text-slate-700">${esc(c.doctor)}</div>Pulmonologist · ${esc(f.name)}<div>Teleconsultation ${c.id} · ${fmt(c.when)}</div></div></div>
    <div class="mt-3 grid grid-cols-2 gap-1 text-xs"><div><span class="text-slate-500">Patient:</span> <b>${esc(b.name)}</b></div><div><span class="text-slate-500">ID:</span> ${b.id}</div><div><span class="text-slate-500">Age/Sex:</span> ${b.age} ${b.sex}</div><div><span class="text-slate-500">Weight:</span> ${rx.weight ? rx.weight + ' kg' : '—'}</div></div>
    <div class="mt-3 text-lg font-bold text-tifa-800">℞</div>
    ${rx.meds.length ? `<table class="w-full text-xs"><thead class="text-left text-slate-500"><tr><th class="py-1">Medicine</th><th>Dose</th><th>How often</th><th>For</th></tr></thead><tbody>${rx.meds.map(m => `<tr class="border-t border-slate-100"><td class="py-1.5 font-semibold">${esc(m[0])}</td><td>${esc(m[1])}</td><td>${esc(m[2])}</td><td>${esc(m[3])}</td></tr>`).join('')}</tbody></table>` : '<p class="text-xs text-slate-500">No medicines – advice only.</p>'}
    ${rx.advice.length || rx.note ? `<div class="mt-3"><div class="text-xs font-semibold text-slate-700">Advice</div><ul class="mt-1 list-disc space-y-0.5 pl-4 text-xs text-slate-700">${rx.advice.map(a => `<li>${esc(a)}</li>`).join('')}${rx.note ? `<li>${esc(rx.note)}</li>` : ''}</ul></div>` : ''}
    <div class="mt-4 flex items-end justify-between border-t border-slate-200 pt-3 text-xs"><span class="text-slate-500">Share the PDF with the beneficiary</span><span class="text-right"><span class="block font-serif text-base italic text-tifa-800">${esc(rx.signedBy)}</span><span class="text-slate-500">e-signed ${stampLabel(rx.signedAt)}</span></span></div>
  </div>`, { footer: `<button onclick="openConsult('${id}')" class="${btnGhost}">Back</button><a href="${API}/prescriptions/${c.rx.id}/pdf" target="_blank" rel="noopener" class="${btnPrimary}">${icon('download', 'h-4 w-4')} Prescription PDF</a>` });
}

// ---------- actions ----------
const C = id => byId(DATA.consults, id);
function resendDoctor(id) { act(id, { action: 'remind' }, 'Message for the doctor saved again'); }
function resendPatient(id) { act(id, { action: 'remind' }, 'Message for the beneficiary saved again'); }
function resendLink(id) { act(id, { action: 'remind' }, 'Messages for both saved again'); }
function askAgain(id) { act(id, { action: 'ask_again' }, `Message queued for ${C(id).doctor}`); }
function saveManualSlots(id) {
  const v = ['ms1', 'ms2', 'ms3'].map(x => document.getElementById(x).value).filter(Boolean).map(x => x.replace('T', ' ')).sort();
  if (!v.length) { toast('Enter at least one time', 'warn'); return; }
  act(id, { action: 'doctor_times', slots: [...new Set(v)].map(stamp), manual: true, note: document.getElementById('msHow').value }, 'Times queued for the beneficiary');
}
function saveManualConfirm(id) {
  const pick = (document.querySelector('input[name=mcPick]:checked') || {}).value;
  const other = document.getElementById('mcOther');          // shown only when the doctor has given no times
  const w = pick || (other ? other.value.replace('T', ' ') : '');
  if (!w) { toast('Choose a time', 'warn'); return; }
  const link = readLink('mcLink');
  if (link === null) return;
  act(id, { action: 'confirm', slot: stamp(w), manual: true, note: document.getElementById('mcHow').value, meet_link: link || null }, 'Confirmed · messages saved for both');
}
function saveLink(id) {
  const link = readLink('mlLink');
  if (link === null) return;
  if (!link) { toast('Paste the Google Meet link', 'warn'); return; }
  act(id, { action: 'set_link', meet_link: link }, 'Meeting link saved');
}
function saveDoctor(id) {
  const name = document.getElementById('mdDoc').value.split(' · ')[0], doc = DATA.doctors.find(d => d.name === name);
  if (!doc) { toast('Choose a doctor', 'warn'); return; }
  act(id, { action: 'change_doctor', doctor_id: doc.id }, `Message saved for ${name}`);
}
function saveReschedule(id) {
  const why = document.getElementById('rsWhy').value.trim(), set = document.querySelector('input[name=rsMode]:checked').value === 'set';
  const w = set ? document.getElementById('rsWhen').value.replace('T', ' ') : '';
  if (set && !w) { toast('Enter the new time', 'warn'); return; }
  act(id, { action: 'reschedule', slot: set ? stamp(w) : null, note: why || null }, set ? 'New time saved · messages saved for both' : `Message saved for ${C(id).doctor}`);
}
function saveCancel(id) { act(id, { action: 'cancel', note: document.getElementById('cxWhy').value }, 'Consultation cancelled'); }
function markNoShow(id) { act(id, { action: 'no_show' }, 'Marked no-show'); }
function saveComplete(id) {
  const mins = Number(document.getElementById('mcDur').value) || 10;
  const summary = `${document.getElementById('mcOut').value}. ${document.getElementById('mcSum').value.trim()}`.trim();
  act(id, { action: 'complete', duration_min: mins, summary }, 'Consultation completed – now write the e-prescription', 'rx');
}
function exportConsults(list) {
  const rows = [['Consult ID', 'Beneficiary ID', 'Beneficiary', 'Doctor', 'Coordinator', 'Reason', 'Status', 'Requested at', 'Doctor shared times at', 'Time confirmed at', 'Consultation time', 'Google Meet link', 'Duration', 'Coordinator stepped in', 'Summary']]
    .concat(list.map(c => [c.id, c.ben, ben(c.ben).name, c.doctor, c.coordinator, c.reason, c.status, atOf(c, /requested/i), atOf(c, /shared|entered by coordinator/),
      atOf(c, /chose|confirmed by coordinator|agreed|entered by coordinator: /), c.when, c.meet && hasMeet(c) ? meetUrl(c.meet) : '', c.duration, c.manual ? 'Yes' : 'No', c.summary]));
  downloadCsv(`teleconsultations-${TODAY}.csv`, rows, 'teleconsultations');
  toast(`${list.length} consultations exported`);
}

// Compact card for the beneficiary profile
function consultCard(c) {
  const flag = attention(c);
  return card(`<div role="button" tabindex="0" onclick="openConsult('${c.id}')" class="block w-full cursor-pointer rounded-2xl p-4 text-left hover:bg-slate-50">
    <div class="flex flex-wrap items-start justify-between gap-2"><div><div class="text-sm font-bold text-slate-800">${esc(c.reason)}</div><div class="text-xs text-slate-500">${c.id} · ${esc(c.doctor)}</div></div>${badge(c.status)}</div>
    <div class="mt-2 flex flex-wrap items-center gap-3">${progressDots(c)}<span class="text-xs text-slate-600">${esc(nextStep(c))}</span></div>
    ${flag ? `<div class="mt-2 text-xs font-semibold text-rose-700">⚠ ${esc(flag)}</div>` : ''}
    ${c.meet && ['Scheduled', 'Completed', 'No-show'].includes(c.status) && meetChip(c) ? `<div class="mt-2">${meetChip(c)}</div>` : ''}
    ${c.summary && c.status === 'Completed' ? `<p class="mt-2 rounded-lg bg-slate-50 p-2.5 text-sm text-slate-700">${esc(c.summary)}</p>` : ''}
    ${c.rx ? `<div class="mt-2"><span onclick="event.stopPropagation();viewRx('${c.id}')" class="inline-flex items-center gap-1 rounded-lg bg-brand-50 px-2 py-1 text-xs font-semibold text-brand ring-1 ring-brand-100 hover:ring-brand">${icon('doc', 'h-3.5 w-3.5')} e-Prescription ${c.rx.no}</span></div>` : c.status === 'Completed' ? '<div class="mt-2 text-xs font-semibold text-amber-700">e-Prescription not written yet</div>' : ''}
  </div>`);
}
