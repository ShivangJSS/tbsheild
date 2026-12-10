// Phone calls: the coordinator calls from their own phone and records the call here.
// When the calling service is connected (its API is to be provided), it plugs in at POST /calls/dial.
// Production: click-to-call through an Indian cloud telephony API (e.g. Exotel / Ozonetel).
// The gateway rings the caller's phone first, then the beneficiary, from a masked virtual number.
// Both sides hear a recording notice; the recording URL arrives by webhook and is stored on the call.

Object.assign(STATUS_STYLES, {
  'Connected': 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  'No answer': 'bg-amber-50 text-amber-800 ring-amber-200',
  'Busy': 'bg-amber-50 text-amber-800 ring-amber-200',
  'Switched off': 'bg-slate-100 text-slate-600 ring-slate-200',
  'Wrong number': 'bg-rose-50 text-rose-700 ring-rose-200',
  'Call back requested': 'bg-brand-50 text-brand-700 ring-brand-200',
});

const CALL_REASONS = ['Follow-up', 'Dose reminder', 'Missed doses', 'Voucher reminder', 'Result explanation', 'Pre-TPT counselling', 'Adverse effect', 'Other'];
const CALL_OUTCOMES = ['Connected', 'Call back requested', 'No answer', 'Busy'];
const byNewest = (a, b) => b.id.localeCompare(a.id); // ids are sequential
const callsOf = bid => DATA.calls.filter(c => c.ben === bid).sort(byNewest);
const scopedCalls = () => DATA.calls.filter(c => ben(c.ben) && inScope(ben(c.ben).facility)).sort(byNewest);
const fmtSecs = s => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
const myMobile = () => { const u = DATA.users.find(x => ROLE && x.name === ROLE.name); return u ? u.mobile : ''; };
const maskNo = m => `+91 ${m.slice(0, 2)}XXX X${m.slice(-4)}`;

let CALL = null; // the call in progress
let CALL_DONE = null; // page hook run after a call is saved (set by each page)

// Every call is kept as its own record, so a beneficiary can be called any number of times.
const attemptNo = c => DATA.calls.filter(x => x.ben === c.ben && x.id <= c.id).length;
function callAgain(id) { const c = byId(DATA.calls, id); openCallDialog(c.ben, { reason: c.reason, onDone: CALL_DONE }); }
function callSummary(bid) {
  const cs = callsOf(bid), conn = cs.filter(c => c.outcome === 'Connected');
  const k = (l, v, sm) => `<div class="rounded-xl bg-white p-3 ring-1 ring-slate-200"><div class="text-[11px] font-semibold text-slate-500">${l}</div><div class="mt-0.5 ${sm ? 'text-sm' : 'text-lg'} font-bold text-tifa-800">${v}</div></div>`;
  return `<div class="grid grid-cols-2 gap-2 sm:grid-cols-5">${k('Total calls', cs.length)}${k('Connected', conn.length)}${k('Not reached', cs.length - conn.length)}${k('Talk time', Math.round(cs.reduce((s, c) => s + c.secs, 0) / 60) + ' min')}${k('Last call', cs.length ? fmtShort(cs[0].when) + ' · ' + cs[0].outcome : '—', true)}</div>`;
}
function exportCalls(list) {
  const rows = [['Call ID', 'Date & time', 'Beneficiary ID', 'Beneficiary', 'Attempt', 'Caller', 'Type', 'Reason', 'Outcome', 'Duration', 'Recorded', 'Follow-up', 'Notes']]
    .concat(list.map(c => [c.id, c.when, c.ben, ben(c.ben).name, attemptNo(c), c.by, c.kind, c.reason, c.outcome, fmtSecs(c.secs), c.recorded ? 'Yes' : 'No', c.followUp, c.notes]));
  downloadCsv(`call-log-${TODAY}.csv`, rows, 'call log');
  toast(`${list.length} calls exported`);
}

// Step 1 – choose how to call
function openCallDialog(benId, { reason = 'Follow-up', onDone } = {}) {
  const b = ben(benId), f = facility(b.facility);
  CALL = { benId, onDone };
  openModal(`Call details – ${esc(b.name)}`, `
    <div class="flex items-center gap-3 rounded-xl bg-slate-50 p-3">
      <div class="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-tifa text-sm font-bold text-white" aria-hidden="true">${b.name.split(' ').map(s => s[0]).join('').slice(0, 2)}</div>
      <div class="min-w-0 flex-1 text-sm"><div class="font-semibold text-slate-800">${esc(b.name)} <span class="font-normal text-slate-500">· ${b.id}</span></div><div class="text-xs text-slate-500"><a href="tel:+91${esc(b.mobile)}" class="font-semibold text-brand hover:underline">+91 ${esc(b.mobile)}</a> · ${esc(b.lang)} · ${esc(f.name)}</div></div>
      ${badge(b.status)}
    </div>
    <div class="mt-4 grid gap-3 sm:grid-cols-2">
      <div><label class="${labelCls}" for="callReason">Reason</label><select id="callReason" class="${inputCls}">${CALL_REASONS.map(r => `<option ${r === reason ? 'selected' : ''}>${r}</option>`).join('')}</select></div>
      <div><label class="${labelCls}" for="coOutcome">Outcome</label><select id="coOutcome" class="${inputCls}" onchange="document.getElementById('coMins').disabled = this.value !== 'Connected'">${CALL_OUTCOMES.map(o => `<option>${o}</option>`).join('')}</select></div>
      <div><label class="${labelCls}" for="coMins">Length of the call (minutes)</label><input id="coMins" type="number" min="0" max="240" class="${inputCls}" value="3"></div>
      <div><label class="${labelCls}" for="coFollow">Follow-up call on (optional)</label><input id="coFollow" type="date" min="${TODAY}" class="${inputCls}"></div>
    </div>
    <div class="mt-3"><label class="${labelCls}" for="coNotes">Call notes</label><textarea id="coNotes" rows="3" maxlength="2000" class="${inputCls}"></textarea></div>
    <p class="mt-2 text-xs text-slate-500">A follow-up date adds a task to My Tasks. <a href="teleconsult.html" class="font-semibold text-brand hover:underline">Need video? Use Teleconsultation →</a></p>`,
    { footer: `<button onclick="closeModal()" class="${btnGhost}">Back</button><button onclick="saveCall()" class="${btnPrimary}">Save call</button>` });
}
async function saveCall() {
  const outcome = document.getElementById('coOutcome').value, mins = Number(document.getElementById('coMins').value) || 0;
  try {
    const c = await api('POST', '/calls', { beneficiary_id: CALL.benId, reason: document.getElementById('callReason').value, outcome, duration_secs: outcome === 'Connected' ? Math.round(mins * 60) : 0,
      notes: document.getElementById('coNotes').value.trim() || null, follow_up_on: document.getElementById('coFollow').value || null });
    closeModal(); toast(`Call ${c.call_id} saved${c.follow_up_on ? ' · follow-up task added' : ''}`);
    const done = CALL.onDone; CALL = null;
    await refresh();
    if (done) done(c);
  } catch (e) { apiFailed(e); }
}

// Recording player (simulated playback)
function recordingPlayer(c) {
  if (!c.recorded) return `<span class="text-xs text-slate-400">No recording</span>`;
  const bars = Array.from({ length: 60 }, (_, i) => 20 + Math.round(70 * Math.abs(Math.sin((i + c.secs) * 1.7) * Math.cos(i * 0.6))));
  return `<div class="flex items-center gap-2" data-rec="${c.id}">
    <button onclick="playRecording('${c.id}')" class="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-tifa text-white hover:bg-tifa-700" title="Play recording"><span data-ico>▶</span></button>
    <div class="flex h-8 flex-1 items-center justify-between" data-wave>${bars.map(h => `<span class="w-[3px] rounded-full bg-slate-300" style="height:${h}%"></span>`).join('')}</div>
    <span class="whitespace-nowrap text-right font-mono text-[11px] text-slate-500" data-pos>00:00 / ${fmtSecs(c.secs)}</span>
  </div>`;
}
const PLAYING = {};
function playRecording(id) {
  const c = byId(DATA.calls, id), el = document.querySelector(`[data-rec="${id}"]`);
  if (!el) return;
  if (PLAYING[id]) { clearInterval(PLAYING[id]); delete PLAYING[id]; el.querySelector('[data-ico]').textContent = '▶'; return; }
  Object.keys(PLAYING).forEach(k => playRecording(k));
  let pos = Number(el.dataset.pos || 0);
  if (pos >= c.secs) pos = 0;
  el.querySelector('[data-ico]').textContent = '❚❚';
  const bars = el.querySelectorAll('[data-wave] span');
  PLAYING[id] = setInterval(() => {
    pos = Math.min(c.secs, pos + 4); el.dataset.pos = pos; // 4x speed for the demo
    const done = Math.round(pos / c.secs * bars.length);
    bars.forEach((b, i) => b.className = `w-[3px] rounded-full ${i < done ? 'bg-tifa' : 'bg-slate-300'}`);
    el.querySelector('[data-pos]').textContent = `${fmtSecs(pos)} / ${fmtSecs(c.secs)}`;
    if (pos >= c.secs) playRecording(id);
  }, 250);
}

// Shared call card used on the profile and the Call Centre
function callCard(c, { showBen = false } = {}) {
  const b = ben(c.ben);
  return `<div class="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
    <div class="flex flex-wrap items-start justify-between gap-2">
      <div class="flex items-start gap-3">
        <span class="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full ${c.outcome === 'Connected' ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'}">${icon(c.kind === 'video' ? 'eye' : 'phone', 'h-4 w-4')}</span>
        <div>
          <div class="text-sm font-semibold text-slate-800">${showBen ? `<a href="${L('beneficiary.html?id=' + b.id + '#calls')}" class="hover:text-brand">${esc(b.name)}</a> · ` : ''}${esc(c.reason)}</div>
          <div class="text-xs text-slate-500">${c.id} · Attempt ${attemptNo(c)} · ${fmt(c.when)} ${c.when.slice(11)} · by ${esc(c.by)} · ${c.kind === 'video' ? 'Video' : 'Voice'}${c.secs ? ' · ' + fmtSecs(c.secs) : ''}</div>
        </div>
      </div>
      <div class="flex items-center gap-2">${c.followUp ? `<span class="text-[11px] text-slate-500">Follow-up ${fmtShort(c.followUp)}</span>` : ''}${badge(c.outcome)}
        <button onclick="callAgain('${c.id}')" class="inline-flex items-center gap-1 rounded-lg border border-emerald-600 px-2 py-1 text-[11px] font-semibold text-emerald-700 hover:bg-emerald-50">${icon('phone', 'h-3 w-3')} Call again</button></div>
    </div>
    ${c.notes ? `<p class="mt-3 rounded-lg bg-slate-50 p-2.5 text-xs text-slate-700">${esc(c.notes)}</p>` : ''}
    ${c.recorded ? `<div class="mt-3">${recordingPlayer(c)}</div>` : ''}
  </div>`;
}
