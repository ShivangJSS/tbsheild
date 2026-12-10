// Branding, as per "Branding guideline DI" from the TIFA team (branding/ folder).
// Rules applied here:
//  - U.S. flag far left, JSI far right, REACH (sub-awardee) in the middle, all in one straight line.
//  - Flag and JSI are never smaller than any other logo. Aspect ratio is never changed (height only, width auto).
//  - Government logo (NTEP) may sit on top.
//  - Clear space: the flag and JSI files already carry their own margin; do not crop them.
//  - The acknowledgement and disclaimer below must appear on the product.
// Change logos or wording here and every page follows.
(function () {
  const LOGOS = document.currentScript.src.replace(/brand\.js.*$/, 'logos/');
  const DISCLAIMER = 'This product is made possible by the generous support of the United States Government. The contents are the responsibility of REACH and do not necessarily reflect the views of the United States Government. The Tuberculosis Implementation Agreement Framework project is a global cooperative agreement (No:7200AA19CA00013) led by JSI.';
  const img = (file, alt, h) => `<img src="${LOGOS}${file}" alt="${alt}" style="height:${Math.round(h)}px;width:auto;max-width:none;flex:none">`;

  // h = height of the flag and JSI logos in px. card = white rounded panel (needed on coloured backgrounds).
  function lockup({ h = 56, ntep = false, card = true, gap = 12 } = {}) {
    const top = ntep ? `<div style="display:flex;justify-content:center;padding-bottom:8px;margin-bottom:8px;border-bottom:1px solid #e2e8f0">${img('ntep.png', 'National Tuberculosis Elimination Programme', h * 0.72)}</div>` : '';
    const row = `<div style="display:flex;align-items:center;justify-content:space-between;gap:${gap}px">${img('us-flag.png', 'United States flag', h)}${img('reach.png', 'REACH – Equitable Health for All', h * 0.62)}${img('jsi.png', 'JSI', h)}</div>`;
    return `<div class="brand-lockup" style="${card ? 'background:#fff;border-radius:12px;padding:10px 12px;' : ''}">${top}${row}</div>`;
  }

  function footer() {
    return `<div style="border-top:1px solid #e2e8f0;background:#fff;padding:12px 16px;font-size:11px;line-height:1.5;color:#64748b">
      <div style="max-width:72rem;margin:0 auto;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px 24px">
        <p style="flex:1 1 420px;margin:0">${DISCLAIMER}</p>
        <span style="display:flex;align-items:center;gap:8px;white-space:nowrap">© 2026 REACH · Technology partner <img src="${LOGOS}indev-logo.png" alt="InDev Consultancy" style="height:20px;width:auto"></span>
      </div></div>`;
  }

  window.BRAND = { lockup, footer, DISCLAIMER, LOGOS };

  // Static pages: <div data-brand="lockup" data-h="56" data-ntep="1" data-card="0"></div>, <footer data-brand="footer"></footer>
  function fill() {
    document.querySelectorAll('[data-brand="lockup"]').forEach(el => {
      el.innerHTML = lockup({ h: +el.dataset.h || 56, ntep: el.dataset.ntep === '1', card: el.dataset.card !== '0' });
    });
    document.querySelectorAll('[data-brand="footer"]').forEach(el => { el.innerHTML = footer(); });
    document.querySelectorAll('[data-brand="disclaimer"]').forEach(el => { el.textContent = DISCLAIMER; });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fill); else fill();
})();
