// Upload rows for reports a person already has: a file and a short title in each row.
// Used on the registration form (after the person is saved) and on the Documents tab of the profile.
const DOC_MAX_MB = 10, DOC_MAX = 10;
function docRows(host) {
  const rows = [];
  const limit = () => { addBtn.hidden = rows.length >= DOC_MAX; };
  host.innerHTML = '<div data-rows class="space-y-2"></div><button type="button" data-add class="mt-2 text-sm font-semibold text-brand hover:underline">+ Add another report</button><p class="mt-1 text-[11px] text-slate-500">JPG, PNG or PDF, up to 10 MB each.</p>';
  const list = host.querySelector('[data-rows]'), addBtn = host.querySelector('[data-add]');
  addBtn.onclick = () => add().file.focus();
  function add() {
    const el = document.createElement('div'), n = Math.random().toString(36).slice(2);
    el.className = 'rounded-xl border border-slate-200 p-3';
    el.innerHTML = `<div class="grid gap-2 sm:grid-cols-2">
      <div><label class="mb-1 block text-xs font-semibold text-slate-600" for="df${n}">Report file *</label><input id="df${n}" type="file" accept=".jpg,.jpeg,.png,.pdf,image/jpeg,image/png,application/pdf" class="block w-full text-sm text-slate-700"></div>
      <div><label class="mb-1 block text-xs font-semibold text-slate-600" for="dt${n}">Title *</label><input id="dt${n}" maxlength="80" class="block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" placeholder="e.g. Chest X-ray, Oct 2026"></div>
      </div><div class="mt-1 flex items-center justify-between gap-2"><span data-note role="status" class="text-xs font-semibold text-slate-500"></span><button type="button" data-remove class="text-xs font-semibold text-rose-700 hover:underline">Remove</button></div>`;
    const row = { el, file: el.querySelector('input[type=file]'), title: el.querySelector(`#dt${n}`), remove: el.querySelector('[data-remove]'), uuid: crypto.randomUUID(), done: false };
    row.note = (text, bad) => { const s = el.querySelector('[data-note]'); s.textContent = text; s.className = `text-xs font-semibold ${bad ? 'text-rose-700' : 'text-slate-500'}`; };
    row.lock = on => [row.file, row.title, row.remove].forEach(x => { x.disabled = on; x.classList.toggle('opacity-50', on); });
    row.remove.onclick = () => { rows.splice(rows.indexOf(row), 1); el.remove(); if (!rows.length) add(); limit(); };
    rows.push(row); list.append(el); limit();
    return row;
  }
  add();
  return {
    pending: () => rows.filter(r => !r.done).length,
    // Says what is missing (and moves to it), or returns true.
    check() {
      for (const r of rows.filter(x => !x.done)) {
        const f = r.file.files[0], t = r.title.value.trim();
        const why = !f ? [r.file, 'Choose the report file'] : !/\.(jpe?g|png|pdf)$/i.test(f.name) ? [r.file, 'Choose a JPG, PNG or PDF file'] : f.size > DOC_MAX_MB * 1048576 ? [r.file, `The file is larger than ${DOC_MAX_MB} MB`]
          : t.length < 3 ? [r.title, 'Give the report a title (3 to 80 characters)'] : null;
        if (why) { r.note(why[1], true); toast(why[1], 'warn'); why[0].focus(); return false; }
        r.note('');
      }
      return true;
    },
    // Uploads what is left, one after another. Returns how many are still not uploaded.
    async upload(benId) {
      addBtn.disabled = true;
      for (const r of rows.filter(x => !x.done)) {
        r.lock(true); r.note('Uploading…');
        const form = new FormData();
        form.append('title', r.title.value.trim()); form.append('client_uuid', r.uuid); form.append('file', r.file.files[0]);
        try { await api('POST', `/beneficiaries/${benId}/documents`, form); r.done = true; r.note('Uploaded'); }
        catch (e) {
          const refused = e.status >= 400 && e.status < 500 && e.status !== 408 && e.status !== 429;
          // Refused by the server: nothing was stored, so the row can be corrected and sent as a new upload.
          // No clear answer (connection lost, server error): it may have been stored, so it is sent again unchanged, with the same id.
          if (refused) { r.uuid = crypto.randomUUID(); r.lock(false); }
          r.note(`Not uploaded: ${e.message}`, true);
        }
      }
      addBtn.disabled = false;
      return rows.filter(r => !r.done).length;
    },
  };
}
