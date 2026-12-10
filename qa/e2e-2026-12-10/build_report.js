// Builds TB-Shield-End-to-End-Test-Report-10-Dec-2026.docx from the results in this folder.
// Usage: node build_report.js <folder with jpg/web and jpg/app copies of the screenshots> <node_modules folder that has docx>
const fs = require('fs'), path = require('path');
const JPG = process.argv[2];
const D = require(path.join(process.argv[3], 'docx'));
const { Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell, WidthType, ShadingType, HeadingLevel, ImageRun, AlignmentType, PageBreak, LevelFormat, Footer, PageNumber, BorderStyle, TableOfContents } = D;
const HERE = __dirname;
const walk = JSON.parse(fs.readFileSync(path.join(HERE, 'walk.json'), 'utf8'));
const vnu = n => JSON.parse(fs.readFileSync(path.join(HERE, 'evidence', n), 'utf8')).messages;

const FONT = 'Arial', TEAL = '2C5457', BLUE = '1A47A0', W = 9638;      // A4 with 2 cm margins
const run = (t, o = {}) => new TextRun({ text: String(t), font: FONT, size: 20, ...o });
const P = (t, o = {}) => new Paragraph({ spacing: { after: 120 }, ...o.p, children: Array.isArray(t) ? t : [run(t, o)] });
const H1 = t => new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun({ text: t, font: FONT })] });
const H2 = t => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun({ text: t, font: FONT })] });
const B = t => new Paragraph({ numbering: { reference: 'bul', level: 0 }, spacing: { after: 60 }, children: Array.isArray(t) ? t : [run(t)] });
const border = { style: BorderStyle.SINGLE, size: 4, color: 'CBD5E1' };
const cell = (t, w, o = {}) => new TableCell({ width: { size: w, type: WidthType.DXA }, margins: { top: 60, bottom: 60, left: 90, right: 90 },
  shading: o.fill ? { type: ShadingType.CLEAR, fill: o.fill, color: 'auto' } : undefined, borders: { top: border, bottom: border, left: border, right: border },
  children: String(t).split('\n').map(line => new Paragraph({ children: [run(line, { size: 18, bold: !!o.bold, color: o.color })] })) });
function table(head, rows, widths) {
  const sum = widths.reduce((a, b) => a + b, 0), w = widths.map(x => Math.round(x * W / sum)); w[w.length - 1] += W - w.reduce((a, b) => a + b, 0);
  const tone = v => v === 'Pass' ? { color: '047857', bold: true } : v === 'Fail' ? { color: 'B91C1C', bold: true } : {};
  return new Table({ width: { size: W, type: WidthType.DXA }, columnWidths: w, rows: [
    new TableRow({ tableHeader: true, children: head.map((h, i) => cell(h, w[i], { fill: TEAL, bold: true, color: 'FFFFFF' })) }),
    ...rows.map(r => new TableRow({ cantSplit: true, children: r.map((v, i) => cell(v, w[i], tone(v))) }))] });
}
const jpgSize = f => { const b = fs.readFileSync(f); let i = 2; while (i < b.length) { const m = b[i + 1], len = b.readUInt16BE(i + 2); if (m >= 0xC0 && m <= 0xCF && ![0xC4, 0xC8, 0xCC].includes(m)) return [b.readUInt16BE(i + 7), b.readUInt16BE(i + 5)]; i += 2 + len; } return [1000, 1000]; };
function picture(file, caption, maxW, maxH) {
  const [w, h] = jpgSize(file); const k = Math.min(maxW / w, maxH / h);
  return [new Paragraph({ keepNext: true, spacing: { before: 200, after: 60 }, children: [run(caption, { bold: true, size: 18, color: TEAL })] }),
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 120 }, children: [new ImageRun({ type: 'jpg', data: fs.readFileSync(file), transformation: { width: Math.round(w * k), height: Math.round(h * k) }, altText: { title: caption, description: caption, name: path.basename(file) } })] })];
}

// ---------------------------------------------------------------- numbers
for (const s of walk.steps) if (s.id === 'B12') s.note = 'The page shows "Super Admin access only"; the server refuses the page (403)';
const steps = walk.steps, passed = steps.filter(s => s.result === 'Pass').length;
const checked = walk.screens.filter(s => s.axe), clean = checked.filter(s => s.axe.violations === 0).length;
const rules = {};
for (const a of walk.axe) { const r = rules[a.id] || (rules[a.id] = { impact: a.impact, help: a.help, tags: a.tags, nodes: 0, screens: new Set(), sample: a.sample }); r.nodes += a.nodes; r.screens.add(a.screen); }
const src = vnu('vnu-source.json'), ren = vnu('vnu-rendered.json'), css = vnu('vnu-css.json');
const count = (list, type) => list.filter(m => (m.subType || m.type) === type).length;
const group = list => { const g = {}; for (const m of list.filter(x => x.type === 'error')) { const k = m.message.replace(/[“”]/g, '"').slice(0, 140); (g[k] = g[k] || new Set()).add(path.basename(m.url).replace(/^\d+-/, '').replace('.html', '')); } return Object.entries(g).map(([k, v]) => [k, list.filter(m => m.type === 'error' && m.message.replace(/[“”]/g, '"').slice(0, 140) === k).length, [...v]]).sort((a, b) => b[1] - a[1]); };

const WCAG = { 'color-contrast': ['1.4.3 Contrast (Minimum), AA', 'Small grey text (light grey on white), day names in the calendar, and white text on the light-blue "Cy-TB" label do not reach 4.5:1.', 'Use a darker grey for small text (for example slate-500 or darker) and a darker blue behind white label text.'],
  'select-name': ['4.1.2 Name, Role, Value, A', 'Drop-down lists (filters on the list pages, some dialog fields) have a visible caption that is not linked to the list, so a screen reader announces only "combo box".', 'Link each caption to its list (label for=…) or add aria-label.'],
  'label-content-name-mismatch': ['2.5.3 Label in Name, A', 'The account button shows the user\'s name and role, but its spoken name is "Account menu for <name>"; a few other buttons are similar. Voice-control users cannot activate them by the text they see.', 'Start the spoken name with the visible text, or remove the separate aria-label.'],
  'label': ['4.1.2 Name, Role, Value, A (also 1.3.1, 3.3.2)', 'Some text boxes have a caption that is not linked to the box: index patient name and Ni-kshay ID on the registration form, reminder time in Start TPT, the date boxes on the Activity Log.', 'Link each caption to its box (label for=…).'],
  'target-size': ['2.5.8 Target Size (Minimum), AA (WCAG 2.2)', 'Tick boxes in the Start TPT dialog are smaller than 24 × 24 px.', 'Make the tick box, or its clickable label area, at least 24 px.'],
  'definition-list': ['1.3.1 Info and Relationships, A', 'The voucher card lists its details in a list whose inner structure is not valid.', 'Group each caption and value pair correctly inside the list.'],
  'scrollable-region-focusable': ['2.1.1 Keyboard, A', 'A table area that scrolls (import check, wide tables on a phone) cannot be scrolled with the keyboard.', 'Add tabindex="0" and a name to the scrolling area.'] };
const SEV = { critical: 'High', serious: 'Medium', moderate: 'Low', minor: 'Low' };

const APP_STEPS = [
  ['L1', 'Sign-in screen opens; build label shows version 1.4.0', 'Pass', ''],
  ['L2', 'A wrong password is refused with a clear message', 'Pass', '"The username or password is not correct."'],
  ['L3', 'Lab user signs in and sees the home screen of their own lab', 'Pass', 'Anna Nagar Imaging Centre; counts for today, pending and this month'],
  ['L4', 'A phone without a screen lock gets a notice to set one', 'Pass', 'Shown on the emulator, which has no screen lock'],
  ['L5', 'Pending tab lists reports still to upload, overdue ones marked', 'Pass', ''],
  ['L6', 'History tab lists tests done, with search and counts', 'Pass', ''],
  ['L7', 'Profile shows lab details, "Tests we do now" and "Home visits" switches', 'Pass', 'New in 1.4.0'],
  ['L8', 'Home visits: switching off asks for confirmation, then shows Off', 'Pass', 'Server record checked: off, then on again'],
  ['L9', 'Scan screen opens the camera with "Enter code manually"', 'Pass', 'Camera reading of a QR code not tested (emulator has no real camera)'],
  ['L10', 'A code that is not a TB Shield voucher is refused', 'Pass', '"Invalid voucher"'],
  ['L11', 'The voucher generated in the web MIS is found by its code', 'Pass', 'VCH-26-0161 and VCH-26-0162, generated minutes earlier on the web'],
  ['L12', '"Confirm X-ray done" stays off until both identity checks are ticked', 'Pass', ''],
  ['L13', 'Test confirmed; choice of "Submit report later" or "submit now"', 'Pass', 'Voucher becomes Report pending on the server'],
  ['L14', 'A voucher already used cannot be used again', 'Pass', '"Voucher already used … Each voucher can be used only once"'],
  ['L15', 'Chest X-ray report: the form cannot be submitted empty', 'Pass', ''],
  ['L16', 'Chest X-ray report: a PDF is attached from the phone', 'Pass', 'Sample PDF, test data only'],
  ['L17', 'Report submitted; confirmation screen with "Share report + PDF on WhatsApp"', 'Pass', 'The share button itself was not pressed'],
  ['L18', 'The report reaches the web MIS: voucher Used, result Normal, "View report"', 'Pass', 'Checked on the profile, Lab Results and in the database'],
  ['L19', 'Sign out asks for confirmation and removes the phone\'s copy of the data', 'Pass', ''],
  ['L20', 'Screenshots and screen recording are blocked in the app', 'Pass', 'A capture of the normal build is black. The app pictures in this report come from a test-only copy with the block lifted'],
];
const TESTER = [
  ['T1', 'Sign in to the web MIS as a Program User', 'Dashboard opens; menu has no Administration section'],
  ['T2', 'Register a household contact with consent (use a test mobile number)', 'Profile opens with the Generate e-vouchers dialog'],
  ['T3', 'Generate an e-voucher: choose a test, the lab and "Advised by"', '"Vouchers created" with a QR code; only doctors of that facility are listed'],
  ['T4', 'Check the WhatsApp message with the QR code on the test phone', 'Message arrives on an allowed test number'],
  ['T5', 'Generate a voucher with "Home visit" (lab that has home visits on)', 'Message arrives; test line reads "at your home by <lab>"'],
  ['T6', 'Lab app 1.4.0 on a real phone: sign in, scan the QR code with the camera', '"Valid voucher for your lab"'],
  ['T7', 'Tick both identity checks and confirm the test', '"Test done" message on the phone; voucher shows Report pending on the web'],
  ['T8', 'Upload the report (PDF for chest X-ray) and submit', 'Web profile shows the result and "View report"; report message arrives'],
  ['T9', 'Lab app Profile: switch "Home visits" off for a test', 'On the web, "Home visit" is no longer offered for that lab and test'],
  ['T10', 'Web: Start TPT for a person with results', 'Only doctors of the person\'s facility are listed; a past start date is refused'],
  ['T11', 'Dose reminder on WhatsApp: tap "Taken"', 'Dose shows Taken on the profile; thank-you message arrives'],
  ['T12', 'Scroll back and tap "Not taken" on the same reminder', 'Dose stays Taken; task for the coordinator; WhatsApp Logs shows "Not accepted"'],
  ['T13', 'Book a teleconsultation, paste a Google Meet link, confirm a time', 'Consultation shows Scheduled with the link'],
  ['T14', 'Bulk Import: download the template, fill two rows, upload', 'Rows are checked; only valid rows are imported'],
  ['T15', 'Sign in as Super Admin: add a doctor to a facility in Master Tables', 'The doctor appears in "Advised by" for that facility only'],
  ['T16', 'Keyboard only: Tab through the registration form and save', 'Every field can be reached; focus is always visible'],
  ['T17', 'Screen reader (NVDA or TalkBack): read the list filters and the registration form', 'Every field is announced with its caption (see findings W-2 and W-4)'],
  ['T18', 'Open the web MIS on a phone', 'No sideways scrolling of the page; the menu opens from the menu button'],
];

// ---------------------------------------------------------------- document
const kids = [];
kids.push(new Paragraph({ spacing: { before: 2400, after: 200 }, children: [run('TB Shield', { size: 56, bold: true, color: TEAL })] }),
  new Paragraph({ spacing: { after: 200 }, children: [run('End-to-End Test Report', { size: 40, bold: true, color: BLUE })] }),
  P('Web MIS and Lab app · REACH TB Preventive Treatment e-voucher and adherence system', { size: 24 }),
  P('Test date: 10 December 2026 · Code version tested: 28b714c (the version on the staging server) · Lab app 1.4.0', { size: 22 }),
  P('Prepared by InDev Consultancy for the testing team', { size: 22 }),
  new Paragraph({ children: [new PageBreak()] }),
  new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun({ text: 'Contents', font: FONT })] }),
  new TableOfContents('Contents', { hyperlink: true, headingStyleRange: '1-2' }), new Paragraph({ children: [new PageBreak()] }));

kids.push(H1('1. Summary'),
  P(`Every functional check passed: ${passed} of ${steps.length} browser steps, 20 of 20 lab app steps, and all 423 automated checks. One complete journey ran from the web to the phone and back: a person was registered on the web, an e-voucher was generated, the lab app found the voucher, confirmed the test and uploaded a report, and the result appeared on the web profile.`),
  P(`The system does not yet fully meet W3C standards. The accessibility check (WCAG 2.2, levels A and AA) found ${Object.keys(rules).length} kinds of problem on ${checked.length - clean} of ${checked.length} screens, and the W3C HTML checker found ${count(src, 'error')} errors in the page files and two repeated structural errors in the pages as drawn. None of them stops a task; they affect people who use a screen reader, voice control or the keyboard, and people with low vision. Section 6 lists them with a suggested correction for each.`),
  P('Three things were not tested here and need the testing team: WhatsApp messages on a real phone, the lab app on a real phone with its camera, and a screen reader. Section 8 has the full list and section 9 is a checklist for testers.'),
  H2('Results at a glance'),
  table(['Area', 'What ran', 'Result'], [
    ['Server rules (automated)', '287 tests of the server: registration, vouchers, lab steps, TPT, doses, WhatsApp rules, security', '287 of 287 passed'],
    ['Lab app logic (automated)', '15 unit tests, and 68 tests of the app\'s data layer against a real local server', '83 of 83 passed'],
    ['Staging server (automated)', '53 checks on https://istage.indevconsultancy.com/tbshield/ after the release of 10 Dec', '53 of 53 passed'],
    ['Web MIS in a browser', `${steps.length} steps as Program User and Super Admin, on desktop and phone sizes`, `${passed} of ${steps.length} passed`],
    ['Lab app on an Android emulator', '20 steps, sign-in to report upload', '20 of 20 passed'],
    ['W3C HTML checker', `${fs.readdirSync(path.join(HERE, 'rendered')).length} screens as drawn, and the 20 page files`, `${count(src, 'error')} errors in page files; ${ren.length} in drawn pages (2 repeated patterns)`],
    ['W3C CSS checker', 'The style sheet', 'No errors'],
    ['Accessibility (WCAG 2.2 A and AA)', `${checked.length} screens checked automatically`, `${clean} screens clean; ${Object.keys(rules).length} kinds of problem`],
    ['Reflow at 320 px (WCAG 1.4.10)', '11 signed-in pages', 'All fit without sideways scrolling'],
  ], [26, 46, 28]));

kids.push(H1('2. What was tested, and where'),
  B([run('Web MIS: ', { bold: true }), run('all 20 pages, on a local copy of the system with sample data ("review site"), in Google Chrome. Desktop size 1440 × 900 and phone size 390 × 844.')]),
  B([run('Lab app 1.4.0: ', { bold: true }), run('on an Android 15 emulator (Pixel 6), connected to the same local copy, so the web and the app shared one set of data.')]),
  B([run('Staging server: ', { bold: true }), run('the automated check script, run right after the release of 10 Dec 2026, 13:33.')]),
  B([run('Data: ', { bold: true }), run('sample data only. Names such as "Meera Testcase" and "Kiran Testcase" were created for this test. No real person\'s data was used and no WhatsApp message was sent.')]),
  B([run('Tools: ', { bold: true }), run('Playwright with Chrome (browser steps and screenshots), axe-core 4 (accessibility rules), the W3C Nu HTML Checker run on this computer (HTML and CSS), pytest and Flutter test (automated suites). All checks ran locally; no page was sent to an outside service.')]),
  P('The screenshots are real captures taken during this run. Web pictures show the full page; app pictures were taken from a test-only copy of the app, because the normal app blocks screenshots.'));

kids.push(H1('3. The end-to-end journey'),
  P('One journey was followed across both applications to confirm they work together.'),
  table(['No.', 'Step', 'Where', 'Result', 'Evidence'], [
    ['1', 'Program User signs in', 'Web', 'Pass', 'Picture A-01 to A-04'],
    ['2', 'Registers a household contact with consent', 'Web', 'Pass', 'Pictures of the registration form'],
    ['3', 'Generates a chest X-ray e-voucher, advised by a doctor of the facility', 'Web', 'Pass', '"Vouchers created" picture'],
    ['4', 'A message with the voucher is saved for the person (sending is off on the local copy)', 'Web', 'Pass', 'WhatsApp Log on the profile'],
    ['5', 'Lab user signs in to the app', 'Lab app', 'Pass', 'Pictures B-01 to B-04'],
    ['6', 'Finds the voucher by its code; identity check; confirms the X-ray', 'Lab app', 'Pass', 'Valid voucher and identity pictures'],
    ['7', 'Uploads the report (PDF) with the impression "Normal"', 'Lab app', 'Pass', 'Result form and "Report submitted" pictures'],
    ['8', 'The voucher shows Used, with the result and "View report"', 'Web', 'Pass', 'Profile after the lab report'],
    ['9', 'The result is in Lab Results; "test done" message saved for the person', 'Web', 'Pass', 'Lab Results after the report'],
  ], [6, 46, 12, 10, 26]),
  P('Not part of this journey: the teleconsultation, starting TPT and dose replies were covered by the automated server tests and by opening their screens, not by a full journey in the browser.', { p: { spacing: { before: 120, after: 120 } } }));

kids.push(H1('4. Web MIS: step results'),
  table(['ID', 'Check', 'Signed in as', 'Result', 'Note'], steps.map(s => [s.id, s.title, s.role, s.result, s.note || '']), [6, 42, 16, 9, 27]),
  P(`Browser errors during the run: none from the pages' own code. The only failed requests were the expected refusals (not signed in: 401; a Program User opening an administration page: 403).`, { p: { spacing: { before: 120, after: 120 } } }));

kids.push(H1('5. Lab app: step results'), table(['ID', 'Check', 'Result', 'Note'], APP_STEPS, [6, 48, 9, 37]));

kids.push(H1('6. W3C compliance'),
  H2('6.1 What already meets the standard'),
  B('Every page states its language (English) and has a clear, different title.'),
  B('Every signed-in page has one main heading, landmarks (menu, header, main, footer) and a "Skip to content" link as the first keyboard stop.'),
  B('Dialogs are announced as dialogs with a title, and messages use status and alert roles.'),
  B('All 11 signed-in pages fit a 320 px wide screen without sideways scrolling (WCAG 1.4.10).'),
  B('Images have text alternatives; no problems were found with page structure, keyboard traps or missing button names.'),
  B('The style sheet has no CSS errors.'),
  H2('6.2 Accessibility findings (WCAG 2.2, levels A and AA)'),
  P(`${checked.length} screens were checked with axe-core. An automatic check finds only part of all accessibility problems, so a manual check with a screen reader is still needed.`),
  table(['No.', 'WCAG criterion', 'Severity', 'What is wrong', 'Where', 'Suggested correction'],
    Object.entries(rules).sort((a, b) => b[1].screens.size - a[1].screens.size).map(([id, r], i) => [`W-${i + 1}`, (WCAG[id] || [r.tags])[0], SEV[r.impact] || 'Low', (WCAG[id] || ['', r.help])[1], `${r.screens.size} of ${checked.length} screens, ${r.nodes} places`, (WCAG[id] || ['', '', ''])[2]]), [6, 16, 11, 30, 13, 24]),
  H2('6.3 HTML findings (W3C Nu HTML Checker)'),
  P(`Page files (20 files): ${count(src, 'error')} errors and ${count(src, 'warning')} warnings. The warnings about a missing main heading and empty headings are because the heading is filled in when the page loads; the drawn pages do have one main heading.`),
  table(['No.', 'Error', 'Count', 'Pages'], group(src).map(([m, n, f], i) => [`H-${i + 1}`, m, String(n), f.join(', ')]), [6, 60, 8, 26]),
  P(`Pages as drawn (${fs.readdirSync(path.join(HERE, 'rendered')).length} screens): ${ren.length} errors. Two patterns make up most of them: block elements inside buttons, and an attribute added by the chart library.`, { p: { spacing: { before: 160, after: 120 } } }),
  table(['No.', 'Error', 'Count', 'Screens'], group(ren).map(([m, n, f], i) => [`H-${i + 5}`, m, String(n), f.slice(0, 6).join(', ') + (f.length > 6 ? ` and ${f.length - 6} more` : '')]), [6, 54, 8, 32]),
  P('Suggested corrections: inside buttons use inline elements (span) instead of div and p; give required drop-down lists an empty first option; use autocomplete="tel-national" only on a type="tel" field, or remove it; move the status role out of the heading. The chart attribute is added by the charting library at run time and has no effect on users.', { p: { spacing: { before: 120, after: 120 } } }));

kids.push(H1('7. Other observations'),
  table(['No.', 'Observation', 'Severity', 'Status'], [
    ['O-1', 'The Bulk Import template does not match the registration form (no WhatsApp choice, no enrollment Ni-kshay ID, extra columns). The example rows of the template itself are reported as needing attention when uploaded unchanged.', 'Medium', 'Known; analysis shared, decisions awaited'],
    ['O-2', 'The reply "you have already answered" (point 24) is created but held: no approved template for it exists at the WhatsApp gateway.', 'Medium', 'Needs a template approved at the gateway'],
    ['O-3', 'The approved e-voucher wording says "at the laboratory" also for a home visit (point 23).', 'Low', 'Needs a home-visit template at the gateway'],
    ['O-4', 'The lab app\'s Help message disappears after a few seconds and offers no phone number.', 'Low', 'For REACH to decide'],
    ['O-5', 'The lab app on the staging server is signed with a development key; a release key is needed before production.', 'Medium', 'Waiting for the release key'],
  ], [6, 54, 12, 28]));

kids.push(H1('8. What was not tested'),
  B('WhatsApp on a real phone: delivery of messages, button taps and the report PDF. Sending is off on the local copy; on staging it works in test mode for the allowed numbers only.'),
  B('The lab app on a real phone: reading a QR code with the camera, fingerprint or PIN lock, working without a connection, and the staging build 1.4.0 itself.'),
  B('IGRA, TST and Cy-TB result forms in the app by hand (covered by the automated app tests only); the "Share report + PDF on WhatsApp" button.'),
  B('A full browser journey for teleconsultation, Start TPT and dose marking (their rules are covered by the automated server tests; their screens were opened and captured).'),
  B('Screen readers (NVDA, JAWS, TalkBack), 200% text zoom, and browsers other than Chrome.'),
  B('Tamil and Hindi messages, load and speed under many users, and a security penetration test.'),
  B('The web pages on the staging server by hand: staging was checked by the automated script, and it runs the same code version as the local copy.'));

kids.push(H1('9. Checklist for testers'),
  P('To be done on the staging server (https://istage.indevconsultancy.com/tbshield/) with the lab app 1.4.0 on an Android phone and a test mobile number that is allowed to receive messages. Mark each row Pass or Fail and add remarks.'),
  table(['ID', 'Step', 'Expected result', 'Pass / Fail', 'Remarks'], TESTER.map(r => [...r, '', '']), [6, 34, 34, 11, 15]));

kids.push(new Paragraph({ children: [new PageBreak()] }), H1('Appendix A. Web MIS screenshots'),
  P(`${walk.screens.length + 4} pictures, in the order of the run. Each shows the full page.`));
const extra = [['58-profile-after-lab-report', 'New beneficiary: voucher Used with the result, after the lab app uploaded the report', 'Program User'], ['59-lab-results-after-report', 'Lab Results after the report', 'Program User'], ['60-profile-messages-after-report', 'WhatsApp Log on the profile: messages saved for the person', 'Program User'], ['61-my-tasks-after-report', 'My Tasks after the report', 'Program User']];
const web = [...walk.screens.map(s => [s.file.replace('.png', ''), s.title, s.role]), ...extra];
web.forEach(([f, title, role], i) => { const phone = f.includes('phone'); kids.push(...picture(path.join(JPG, 'web', f + '.jpg'), `A-${String(i + 1).padStart(2, '0')}  ${title}  (${role})`, phone ? 250 : 480, 660)); });

kids.push(new Paragraph({ children: [new PageBreak()] }), H1('Appendix B. Lab app screenshots'),
  P('Android emulator, Pixel 6, lab app 1.4.0 (test-only copy with the screenshot block lifted), signed in as a lab technician of Anna Nagar Imaging Centre.'));
const APP = { '01-sign-in': 'Sign in', '02-wrong-password': 'Wrong password refused', '03-home-no-screen-lock-notice': 'Home, with the notice that the phone has no screen lock', '04-home': 'Home', '05-help': 'Help message', '06-pending': 'Pending reports', '07-history': 'History', '08-profile': 'Profile: tests and home visits switches', '09-home-visits-confirm': 'Home visits: confirmation before switching off', '10-profile-app-details': 'Profile: app details, Sync now, Sign out', '11-scan': 'Scan voucher QR', '12-enter-code': 'Enter voucher code by hand', '13-invalid-voucher': 'Invalid voucher', '14-voucher-already-confirmed': 'Voucher already used', '15-valid-voucher': 'Valid voucher and beneficiary details', '16-identity-not-checked': 'Identity check not ticked: confirm stays off', '17-identity-checked': 'Identity check ticked', '18-xray-confirmed': 'X-ray confirmed', '19-result-form': 'Chest X-ray result form', '20-result-nothing-entered': 'Result form: nothing entered', '21-result-pdf-attached': 'Report PDF attached, impression chosen', '22-result-reporting-details': 'Reporting details', '23-after-submit': 'Report submitted', '24-history-after-report': 'History after the report', '25-sign-out-confirm': 'Sign out confirmation' };
const appCells = Object.entries(APP).map(([f, title], i) => { const file = path.join(JPG, 'app', f + '.jpg'), [w, h] = jpgSize(file), k = 150 / w, cap = `B-${String(i + 1).padStart(2, '0')}  ${title}`;
  return new TableCell({ width: { size: Math.floor(W / 3), type: WidthType.DXA }, margins: { top: 80, bottom: 80, left: 60, right: 60 }, borders: { top: { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' }, bottom: { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' }, left: { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' }, right: { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' } },
    children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [new ImageRun({ type: 'jpg', data: fs.readFileSync(file), transformation: { width: Math.round(w * k), height: Math.round(h * k) }, altText: { title: cap, description: cap, name: f } })] }), new Paragraph({ alignment: AlignmentType.CENTER, spacing: { before: 40 }, children: [run(cap, { bold: true, size: 16, color: TEAL })] })] }); });
while (appCells.length % 3) appCells.push(new TableCell({ width: { size: Math.floor(W / 3), type: WidthType.DXA }, borders: { top: { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' }, bottom: { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' }, left: { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' }, right: { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' } }, children: [new Paragraph({ children: [] })] }));
const appRows = []; for (let i = 0; i < appCells.length; i += 3) appRows.push(new TableRow({ cantSplit: true, children: appCells.slice(i, i + 3) }));
kids.push(new Table({ width: { size: W, type: WidthType.DXA }, columnWidths: [Math.floor(W / 3), Math.floor(W / 3), W - 2 * Math.floor(W / 3)], rows: appRows }));

const doc = new Document({
  creator: 'InDev Consultancy', title: 'TB Shield End-to-End Test Report', features: { updateFields: true },
  styles: { default: { document: { run: { font: FONT, size: 20 } },
    heading1: { run: { font: FONT, size: 30, bold: true, color: TEAL }, paragraph: { spacing: { before: 320, after: 160 }, keepNext: true } },
    heading2: { run: { font: FONT, size: 24, bold: true, color: BLUE }, paragraph: { spacing: { before: 240, after: 120 }, keepNext: true } } } },
  numbering: { config: [{ reference: 'bul', levels: [{ level: 0, format: LevelFormat.BULLET, text: '•', alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 500, hanging: 250 } } } }] }] },
  sections: [{ properties: { page: { size: { width: 11906, height: 16838 }, margin: { top: 1134, bottom: 1134, left: 1134, right: 1134 } } },
    footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [run('TB Shield End-to-End Test Report · 10 Dec 2026 · Page ', { size: 16, color: '64748B' }), new TextRun({ children: [PageNumber.CURRENT], font: FONT, size: 16, color: '64748B' })] })] }) },
    children: kids }],
});
Packer.toBuffer(doc).then(b => { const out = path.join(HERE, 'TB-Shield-End-to-End-Test-Report-10-Dec-2026.docx'); fs.writeFileSync(out, b); console.log(out, Math.round(b.length / 1e6 * 10) / 10 + ' MB', 'web', web.length, 'app', Object.keys(APP).length); });
