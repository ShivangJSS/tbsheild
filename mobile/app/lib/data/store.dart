/// The lab app's data: one lab's vouchers and results, kept in the phone's SQLite database so the
/// main tasks work without a connection. Everything done on the phone goes into an upload queue
/// (outbox) and is replayed to the server in order when there is a connection.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:sqflite_common/sqlite_api.dart';
import 'package:uuid/uuid.dart';

import '../config.dart' show appVersion;
import 'api_client.dart';
import 'models.dart';

export 'api_client.dart' show ApiException;
export 'models.dart';

typedef OpenDb = Future<Database> Function();
typedef WipeDb = Future<void> Function();

/// SQL of the phone database, statement by statement (comments and PRAGMA lines removed).
List<String> schemaStatements(String sql) => sql
    .split('\n')
    .map((l) => l.contains('--') ? l.substring(0, l.indexOf('--')) : l)
    .join('\n')
    .split(';')
    .map((s) => s.trim())
    .where((s) => s.isNotEmpty && !s.toUpperCase().startsWith('PRAGMA'))
    .toList();

/// Version of the phone database. Each change adds a step below; work waiting on the phone is always kept.
const phoneDbVersion = 5;
List<String> upgradeStatements(int from) => [
      if (from < 2) ...[       // 1.0 -> 1.1
        'ALTER TABLE voucher ADD COLUMN ben_type TEXT',
        'ALTER TABLE lab_result ADD COLUMN server_files INTEGER NOT NULL DEFAULT 0',
      ],
      if (from < 3) ...[       // 1.1 -> 1.2: home visits
        "ALTER TABLE voucher ADD COLUMN visit_mode TEXT NOT NULL DEFAULT 'Lab' CHECK (visit_mode IN ('Lab', 'Home'))",
        'ALTER TABLE voucher ADD COLUMN visit_on TEXT',
        'ALTER TABLE voucher ADD COLUMN visit_address TEXT',
        'ALTER TABLE voucher ADD COLUMN contact_mobile TEXT',
        'ALTER TABLE sync_state ADD COLUMN refresh_needed INTEGER NOT NULL DEFAULT 0',
        'UPDATE sync_state SET refresh_needed = 1',
      ],
      if (from < 4) ...[       // 1.3.1 -> 1.3.2: remarks on a waiting test. The upload queue is rebuilt to accept them; what waits in it is kept, in order.
        """CREATE TABLE outbox_new (
  seq          INTEGER PRIMARY KEY AUTOINCREMENT,
  client_uuid  TEXT NOT NULL UNIQUE,
  action       TEXT NOT NULL CHECK (action IN ('test_done', 'submit_result', 'correct_result', 'set_test', 'remark')),
  ref_id       TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at   TEXT NOT NULL,
  attempts     INTEGER NOT NULL DEFAULT 0,
  state        TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'sent', 'failed')),
  error        TEXT
)""",
        'INSERT INTO outbox_new (seq, client_uuid, action, ref_id, payload_json, created_at, attempts, state, error) SELECT seq, client_uuid, action, ref_id, payload_json, created_at, attempts, state, error FROM outbox',
        'DROP TABLE outbox',
        'ALTER TABLE outbox_new RENAME TO outbox',
        'CREATE INDEX ix_outbox_state ON outbox (state, seq)',
        """CREATE TABLE lab_remark (
  client_uuid  TEXT PRIMARY KEY,
  voucher_id   TEXT NOT NULL REFERENCES voucher (voucher_id) ON DELETE CASCADE,
  reason       TEXT NOT NULL CHECK (length(trim(reason)) > 0),
  note         TEXT,
  by_name      TEXT,
  remarked_at  TEXT NOT NULL,
  sync_status  TEXT NOT NULL DEFAULT 'pending' CHECK (sync_status IN ('synced', 'pending', 'failed'))
)""",
        'CREATE INDEX ix_lab_remark_voucher ON lab_remark (voucher_id, remarked_at)',
        'UPDATE sync_state SET refresh_needed = 1',      // remarks made on other phones are downloaded
      ],
      if (from < 5)            // 1.3.2 -> 1.4.0: the lab's own switch for home visits, one per test. Off until the lab switches it on or the server says it is on.
        'ALTER TABLE lab_test ADD COLUMN home_visit INTEGER NOT NULL DEFAULT 0 CHECK (home_visit IN (0, 1))',
    ];

enum SignIn { ok, mustChangePassword }

class LabStore extends ChangeNotifier {
  LabStore({required this.api, required this.openDb, required this.wipeDb});
  ApiClient api;
  OpenDb openDb;
  WipeDb wipeDb;
  Database? _db;
  final _uuid = const Uuid();

  Lab? lab;
  final Map<String, Voucher> _vouchers = {};
  final Set<String> _off = {};
  final Set<String> _home = {};      // tests this lab does at the person's home (the lab's own switch)
  final List<String> activity = [];

  /// Things the server refused, in plain words, newest first. Shown on Home until read.
  final List<String> problems = [];
  bool online = true;

  /// The last unexpected fault during a sync (for support; shown on the Profile screen).
  String? lastSyncError;

  /// The server no longer accepts this phone's session (expired, ended by an administrator, or the phone's clock is wrong).
  /// Work stays queued on the phone; signing in again with the password uploads it.
  bool needsSignIn = false;
  bool syncing = false;
  int waiting = 0;
  DateTime? lastSynced;
  Timer? _timer;
  int _ticks = 0;

  void _problem(String text) {
    if (!problems.contains(text)) problems.insert(0, text);
  }

  /// "OK" on a problem: it is not shown again (a refused action is also removed from the phone).
  Future<void> dismissProblem() async {
    if (problems.isEmpty) return;
    final text = problems.removeAt(0);
    final ref = text.contains(': ') ? text.substring(0, text.indexOf(': ')) : '';
    try {
      await _db?.delete('outbox', where: "state = 'failed' and ref_id = ?", whereArgs: [ref]);
    } catch (_) {/* database closed */}
    notifyListeners();
  }

  // ---------------------------------------------------------------- sign-in
  /// At start-up: if this phone is signed in, open its database and show the dashboard straight away.
  /// Closing the app and opening it again at once can leave the phone database busy for a moment (seen on 1.1.1 too),
  /// so opening it is tried again. A user who is signed in is never sent to the sign-in screen because of this.
  Future<void> restore({Duration wait = const Duration(milliseconds: 400)}) async {
    if (!await api.hasSession) return;
    startProblem = false;
    for (var attempt = 1; attempt <= 5; attempt++) {
      try {
        _db = await openDb();
        await _load();
        if (lab == null) return;           // the first download was never completed: sign in again
        _startTimer();
        notifyListeners();
        unawaited(sync());
        return;
      } catch (e) {
        debugPrint('opening the phone data failed (try $attempt): ${e.runtimeType} $e');
        lab = null;
        try {
          await _db?.close();              // do not keep a connection that no longer works
        } catch (_) {/* already closed */}
        _db = null;
        if (attempt < 5) await Future<void>.delayed(wait * attempt);
      }
    }
    startProblem = true;
    notifyListeners();
  }

  /// True when the user is signed in but the data on this phone could not be opened. Nothing has been deleted.
  bool startProblem = false;

  String? _typedPassword;
  Future<SignIn> signIn(String username, String password) async {
    final out = await api.login(username, password);
    if ((out['user'] as Map)['must_change_password'] == true) {
      _typedPassword = password;
      return SignIn.mustChangePassword;
    }
    await _finish();
    return SignIn.ok;
  }

  /// If registering the phone or the first download fails, the half-made session is dropped, so the next try starts clean.
  Future<void> _finish() async {
    try {
      await _afterSignIn();
    } catch (_) {
      await api.forget();
      rethrow;
    }
  }

  /// The session ended while work was queued: signing in again with the password keeps the phone's data and uploads it.
  Future<void> signInAgain(String password) async {
    final out = await api.login(lab!.username, password);
    if ((out['user'] as Map)['must_change_password'] == true) {
      throw ApiException(409, 'password_change_required', 'Your password was reset. Sign out and sign in again to choose a new one (work not yet uploaded will be lost: ask your coordinator first).');
    }
    await api.registerDevice(platform: kIsWeb ? 'web' : Platform.operatingSystem, appVersion: appVersion);
    needsSignIn = false;
    notifyListeners();
    await sync();
  }

  Future<void> changePassword(String next, {String? current}) async {
    await api.changePassword(current ?? _typedPassword ?? '', next);
    _typedPassword = next;       // the password is now the new one, whatever happens next
    await _finish();
    _typedPassword = null;
  }

  Future<void> _afterSignIn() async {
    await api.registerDevice(platform: kIsWeb ? 'web' : Platform.operatingSystem, appVersion: appVersion);
    _db = await openDb();
    await _pull(full: true);
    await _load();
    online = true;
    needsSignIn = false;
    lastSyncError = null;
    _startTimer();
    notifyListeners();
  }

  /// Signing out removes the session and wipes this phone's copy of the data.
  /// Work still waiting to upload would be lost, so the screen asks first when [waiting] is not zero.
  Future<void> logout() async {
    _timer?.cancel();
    try {
      await _running;          // let a sync that is under way finish first, so it cannot write into the next session
    } catch (_) {}
    await api.logout();
    await _db?.close();
    _db = null;
    await wipeDb();
    lab = null;
    _vouchers.clear();
    _off.clear();
    _home.clear();
    activity.clear();
    problems.clear();
    waiting = 0;
    lastSynced = null;
    needsSignIn = false;
    online = true;
    lastSyncError = null;
    notifyListeners();
  }

  void _startTimer() {
    _timer?.cancel();
    // Every 30 seconds while something is waiting or the phone was offline; otherwise every 2 minutes.
    _timer = Timer.periodic(const Duration(seconds: 30), (_) {
      if (waiting > 0 || !online || ++_ticks % 4 == 0) sync();
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  // ---------------------------------------------------------------- reading the phone database
  Future<void> _load() async {
    final db = _db!;
    final profile = await db.query('lab_profile', limit: 1);
    if (profile.isEmpty) {
      lab = null;
      return;
    }
    tests.clear();
    final options = await db.query('result_option', orderBy: 'sort_order');
    for (final t in await db.query('test_type')) {
      final mine = options.where((o) => o['test_id'] == t['test_id']).toList();
      tests['${t['test_id']}'] = TestType('${t['test_id']}', '${t['short_name']}', '${t['name']}', [for (final o in mine) '${o['label']}'], {for (final o in mine) '${o['label']}': o['option_id'] as int},
          skinTest: t['is_skin_test'] == 1, imaging: t['test_kind'] == 'Imaging', tatDays: t['report_tat_days'] as int?, cutoffMm: (t['positive_cutoff_mm'] as num?)?.toDouble());
    }
    await _removeOldContacts(db);
    final labTests = await db.query('lab_test', orderBy: 'test_id');
    _off
      ..clear()
      ..addAll([for (final t in labTests) if (t['doing_now'] == 0) '${t['test_id']}']);
    _home
      ..clear()
      ..addAll([for (final t in labTests) if (t['home_visit'] == 1) '${t['test_id']}']);
    final p = profile.first;
    lab = Lab('${p['lab_id']}', '${p['name']}', '${p['district'] ?? ''}', [for (final t in labTests) '${t['test_id']}'], '${p['phone'] ?? ''}', '${p['user_name']}', '${p['username']}');

    final results = {for (final r in await db.query('lab_result')) '${r['voucher_id']}': r};
    final fixes = <String, List<Map<String, Object?>>>{};
    for (final c in await db.query('result_correction', orderBy: 'corrected_at')) {
      fixes.putIfAbsent('${c['result_uuid']}', () => []).add(c);
    }
    final files = <String, int>{};
    for (final a in await db.query('attachment_queue', where: "sync_status = 'pending'")) {       // still to upload; files already on the server are counted there
      files['${a['result_uuid']}'] = (files['${a['result_uuid']}'] ?? 0) + 1;
    }
    final notes = <String, List<LabRemark>>{};
    for (final n in await db.query('lab_remark', orderBy: 'remarked_at')) {
      notes.putIfAbsent('${n['voucher_id']}', () => []).add(LabRemark('${n['reason']}', n['note'] as String?, n['by_name'] as String?, parseUtc(n['remarked_at']) ?? DateTime.now()));
    }
    final pendingRefs = {for (final o in await db.query('outbox', where: "state = 'pending'")) '${o['ref_id']}'};
    _vouchers.clear();
    for (final v in await db.query('voucher')) {
      final t = tests['${v['test_id']}'];
      final r = results['${v['voucher_id']}'];
      final uuid = r == null ? null : '${r['client_uuid']}';
      _vouchers['${v['voucher_id']}'] = Voucher(
        '${v['voucher_id']}',
        Beneficiary('${v['beneficiary_id']}', '${v['beneficiary_name']}', v['age'] as int, '${v['gender']}', '${v['mobile_masked'] ?? ''}', '${v['facility_name'] ?? ''}', '${v['doctor_name'] ?? ''}',
            indexName: v['index_name'] as String?, relation: v['relation_to_index'] as String?, condition: v['condition_text'] as String?, type: v['ben_type'] as String?),
        '${v['test_id']}',
        parseDate(v['issued_on'])!,
        parseDate(v['valid_till'])!,
        voucherStatusText['${v['status']}'] ?? VStatus.issued,
        qrToken: '${v['qr_token']}',
        labId: lab!.id,
        used: parseDate(r?['test_done_on'] ?? v['used_at']),
        result: t?.labelOf(r?['option_id'] as int?),
        resultDate: parseDate(r?['reported_on']),
        remarks: r?['remarks'] as String?,
        readingMm: (r?['reading_mm'] as num?)?.toDouble(),
        resultUuid: uuid,
        resultId: r?['result_id'] as int?,
        touchedAt: '${r?['touched_at'] ?? ''}',
        waiting: pendingRefs.contains('${v['voucher_id']}'),
        isHome: v['visit_mode'] == 'Home',
        visitOn: parseDate(v['visit_on']),
        visitAddress: v['visit_address'] as String?,
        contactMobile: v['contact_mobile'] as String?,
        attachments: (files[uuid] ?? 0) + ((r?['server_files'] as int?) ?? 0),
        labRemarks: notes['${v['voucher_id']}'],
        corrections: [
          for (final c in fixes[uuid] ?? const <Map<String, Object?>>[])
            '${t?.labelOf(c['old_option_id'] as int?) ?? '?'}${_mm(c['old_reading_mm'])} → ${t?.labelOf(c['new_option_id'] as int?) ?? '?'}${_mm(c['new_reading_mm'])} · ${c['reason']} · ${fmtShort(parseUtc(c['corrected_at'])!)}'
        ],
      );
    }
    final att = await db.rawQuery("select count(*) n from attachment_queue where sync_status = 'pending'");
    final out = await db.rawQuery("select count(*) n from outbox where state = 'pending'");
    waiting = (att.first['n'] as int) + (out.first['n'] as int);
    final state = await db.query('sync_state', limit: 1);
    lastSynced = parseDate(state.first['last_synced_at']);
    // actions the server refused stay listed until the user has seen them, also after the app is restarted
    for (final o in await db.query('outbox', where: "state = 'failed'", orderBy: 'seq')) {
      _problem('${o['ref_id']}: ${o['error'] ?? 'not accepted by the server'}');
    }
  }

  /// Addresses and full numbers are removed as soon as no visit is left to make (test done, voucher ended or cancelled).
  /// It runs on the phone, so it also works without a connection. The same rule is applied by the server.
  static Future<void> _removeOldContacts(Database db) => db.rawUpdate("""
    update voucher set visit_address = null, contact_mobile = null
     where (visit_address is not null or contact_mobile is not null)
       and not (visit_mode = 'Home' and ((status = 'Issued' and valid_till >= ?)
            or (status = 'Report pending' and test_id in (select test_id from test_type where is_skin_test = 1))))""", [isoDate(today)]);

  // ---------------------------------------------------------------- what the screens ask for
  /// Home visits still to be made, the earliest first; visits without a date come last.
  List<Voucher> get homeVisits => _vouchers.values.where((v) => v.homeVisitDue).toList()
    ..sort((a, b) {
      final x = a.nextVisit, y = b.nextVisit;
      if (x == null || y == null) return x == y ? a.validTill.compareTo(b.validTill) : (x == null ? 1 : -1);
      return x.compareTo(y);
    });
  bool doesNow(String test) => lab != null && lab!.tests.contains(test) && !_off.contains(test);
  List<String> get testsNow => lab!.tests.where(doesNow).toList();
  /// The lab's switch: this test can be done at the person's home, so the coordinator may choose a home visit for this lab.
  bool doesHome(String test) => lab != null && lab!.tests.contains(test) && _home.contains(test);
  int unusedHomeFor(String test) => _vouchers.values.where((v) => v.test == test && v.isHome && v.status == VStatus.issued && !v.validTill.isBefore(today)).length;
  int unusedFor(String test) => _vouchers.values.where((v) => v.test == test && v.status == VStatus.issued && !v.validTill.isBefore(today)).length;

  /// Oldest first, so overdue reports are at the top.
  /// Assigned tests (not yet remarked) and tests done waiting for a report to be submitted.
  List<Voucher> get pending => _vouchers.values
      .where((v) => v.status == VStatus.reportPending || (v.status == VStatus.issued && v.labRemarks.isEmpty))
      .toList()
    ..sort((a, b) => (a.used ?? a.issued).compareTo(b.used ?? b.issued));
  int get overdueCount => pending.where((v) => v.status == VStatus.reportPending && v.pendingState == PendingState.overdue).length;

  /// Completed reports and assigned tests marked with a no-show remark. Latest first.
  List<Voucher> get history => _vouchers.values
      .where((v) => v.status == VStatus.used || (v.status == VStatus.issued && v.labRemarks.isNotEmpty))
      .toList()
    ..sort((a, b) {
      final t = b.touchedAt.compareTo(a.touchedAt);
      return t != 0 ? t : b.lastDate.compareTo(a.lastDate);
    });
  int get doneToday => history.where((v) => v.used != null && isoDate(v.used!) == isoDate(today)).length;
  int get doneThisMonth => history.where((v) => v.used!.month == today.month && v.used!.year == today.year).length;
  int get unusedCount => _vouchers.values.where((v) => v.status == VStatus.issued && !v.validTill.isBefore(today)).length;
  Voucher? voucher(String id) => _vouchers[id];

  static const _errorTitle = {
    'invalid_voucher': 'Invalid voucher', 'other_lab': 'Voucher is for another lab', 'already_used': 'Voucher already used', 'expired': 'Voucher expired', 'cancelled': 'Voucher cancelled',
    'test_switched_off': 'Test is switched off', 'offline': 'Cannot check this voucher now',
  };

  /// Checks a scanned or typed code. Vouchers issued for this lab are on the phone, so this works offline;
  /// a code the phone does not know is checked with the server when there is a connection.
  Future<VoucherCheck> lookup(String raw) async {
    var code = asciiDigits(raw).trim();
    if (code.isEmpty || code.toUpperCase() == 'TBS:') return VoucherCheck(code, error: 'Enter the voucher number', detail: 'Type the number printed below the QR code, for example VCH-26-0105.');
    Voucher? v;
    if (code.toUpperCase().startsWith('TBS:')) {
      final token = code.substring(4);
      v = _vouchers.values.where((x) => x.qrToken == token).firstOrNull;
    } else {
      code = code.toUpperCase();
      if (RegExp(r'^\d{1,4}$').hasMatch(code)) code = 'VCH-${(today.year % 100).toString().padLeft(2, '0')}-${code.padLeft(4, '0')}';
      v = _vouchers[code];
    }
    if (v == null) {
      try {
        final out = await api.lab('POST', '/lab/vouchers/verify', body: {'code': code}) as Map<String, dynamic>;
        await _applyVoucher(out);
        await _load();
        notifyListeners();
        v = _vouchers['${out['voucher_id']}'];
      } on ApiException catch (e) {
        if (e.offline) {
          return VoucherCheck(code, error: _errorTitle['offline'], detail: 'This voucher is not in this phone\'s list and there is no connection to check it. Connect to the internet and scan again.');
        }
        if (e.status == 401) needsSignIn = true;
        return VoucherCheck(code, error: e.status == 401 ? 'Sign in again' : (_errorTitle[e.code] ?? 'Voucher not accepted'), detail: e.status == 401 ? 'This phone\'s session has ended. Sign in again from the banner at the top, then scan again.' : e.message);
      } catch (_) {
        return VoucherCheck(code, error: 'Cannot check this voucher now', detail: 'Something went wrong while checking. Sync from the Profile tab and try again.');
      }
      if (v == null) return VoucherCheck(code, error: 'Invalid voucher', detail: 'This is not a TB Shield e-voucher.');
    }
    final t = tests[v.test]!;
    if (v.status == VStatus.used || v.status == VStatus.reportPending) {
      return VoucherCheck(code, voucher: v, error: 'Voucher already used', detail: 'This ${t.short} voucher was used at your lab on ${fmtDate(v.used ?? today)}. Each voucher can be used only once.');
    }
    if (v.status == VStatus.cancelled) return VoucherCheck(code, voucher: v, error: 'Voucher cancelled', detail: 'This voucher was cancelled by the facility.');
    if (v.status == VStatus.expired || v.validTill.isBefore(today)) {
      return VoucherCheck(code, voucher: v, error: 'Voucher expired', detail: 'Valid till ${fmtDate(v.validTill)}. The facility can issue a new voucher from the MIS.');
    }
    if (!doesNow(v.test)) {
      return VoucherCheck(code, voucher: v, error: '${t.short} is switched off', detail: 'Your lab has switched ${t.name} off. If you can do it now, switch it on in Profile → Tests we do now, then scan again.');
    }
    return VoucherCheck(code, voucher: v);
  }

  // ---------------------------------------------------------------- actions (saved on the phone first, then uploaded)
  String get _now => DateTime.now().toUtc().toIso8601String();

  Future<void> _queue(Transaction tx, String action, String ref, Map<String, Object?> payload, {String? uuid}) async {
    await tx.insert('outbox', {'client_uuid': uuid ?? _uuid.v4(), 'action': action, 'ref_id': ref, 'payload_json': jsonEncode(payload), 'created_at': _now});
  }

  Future<void> _changed(String note) async {
    activity.insert(0, note);
    await _load();
    notifyListeners();
    unawaited(sync());
  }

  Future<void> markTestDone(Voucher v) async {
    final uuid = _uuid.v4(), day = isoDate(today);
    await _db!.transaction((tx) async {
      await tx.update('voucher', {'status': 'Report pending', 'used_at': _now, 'sync_status': 'pending'}, where: 'voucher_id = ?', whereArgs: [v.id]);
      await tx.insert('lab_result', {'client_uuid': uuid, 'voucher_id': v.id, 'test_done_on': day, 'touched_at': _now});
      await _queue(tx, 'test_done', v.id, {'test_done_on': day}, uuid: uuid);
    });
    await _changed('${tests[v.test]!.short} test done · ${v.ben.name}');
  }

  /// The beneficiary did not come (or was not at home). Only a note: the test stays as it is, pending.
  Future<void> addRemark(Voucher v, String reason, {String? note}) async {
    final uuid = _uuid.v4(), text = (note ?? '').trim();
    await _db!.transaction((tx) async {
      await tx.insert('lab_remark', {'client_uuid': uuid, 'voucher_id': v.id, 'reason': reason, 'note': text.isEmpty ? null : text, 'by_name': lab?.user, 'remarked_at': _now, 'sync_status': 'pending'});
      await _queue(tx, 'remark', v.id, {'reason': reason, if (text.isNotEmpty) 'note': text}, uuid: uuid);
    });
    await _changed('Remark · ${v.ben.name}: $reason');
  }

  Future<void> submitResult(Voucher v, String result, {String? remarks, double? readingMm, DateTime? reportDate, List<String> images = const [], String? pdf}) async {
    final t = tests[v.test]!;
    final option = t.optionIds[result]!;
    final reported = isoDate(reportDate ?? today);
    await _db!.transaction((tx) async {
      var rows = await tx.query('lab_result', where: 'voucher_id = ?', whereArgs: [v.id]);
      if (rows.isEmpty) {
        // report submitted without marking the test done first: both happen together
        await tx.update('voucher', {'used_at': _now}, where: 'voucher_id = ?', whereArgs: [v.id]);
        await tx.insert('lab_result', {'client_uuid': _uuid.v4(), 'voucher_id': v.id, 'test_done_on': isoDate(today), 'touched_at': _now});
        rows = await tx.query('lab_result', where: 'voucher_id = ?', whereArgs: [v.id]);
      }
      final uuid = '${rows.first['client_uuid']}';
      final clean = (remarks ?? '').trim();
      await tx.update('lab_result', {'option_id': option, 'reported_on': reported, 'reading_mm': readingMm, 'remarks': clean.isEmpty ? null : clean, 'status': 'Complete', 'touched_at': _now, 'sync_status': 'pending'},
          where: 'client_uuid = ?', whereArgs: [uuid]);
      await tx.update('voucher', {'status': 'Used', 'sync_status': 'pending'}, where: 'voucher_id = ?', whereArgs: [v.id]);
      await _queue(tx, 'submit_result', v.id, {'option_id': option, 'reported_on': reported, 'reading_mm': readingMm, 'remarks': clean.isEmpty ? null : clean, 'test_done_on': rows.first['test_done_on'],
          // a result the server made (test marked done elsewhere) has only a placeholder id on the phone: send no id then
          'result_uuid': uuid.startsWith('srv-') ? null : uuid});
      for (final path in images) {
        await _attach(tx, uuid, 'X-ray image', path);
      }
      if (pdf != null) await _attach(tx, uuid, 'Report PDF', pdf);
    });
    await _changed('${t.short} result submitted · ${v.ben.name}');
  }

  Future<void> _attach(Transaction tx, String resultUuid, String kind, String path) async {
    final lower = path.toLowerCase();
    final mime = lower.endsWith('.pdf') ? 'application/pdf' : (lower.endsWith('.png') ? 'image/png' : 'image/jpeg');
    var size = 1;
    try {
      size = await File(path).length();
    } catch (_) {/* size is informational */}
    await tx.insert('attachment_queue', {'client_uuid': _uuid.v4(), 'result_uuid': resultUuid, 'kind': kind, 'file_path': path, 'mime_type': mime, 'size_bytes': size < 1 ? 1 : size, 'created_at': _now});
  }

  /// The lab that entered a result can replace it or keep the previous one as final; the other stays discarded for audit.
  Future<void> correctResult(Voucher v, String result, String reason, {String? remarks, double? readingMm, List<String> images = const [], String? pdf, bool keepPrevious = false}) async {
    final t = tests[v.test]!;
    final option = t.optionIds[result]!;
    await _db!.transaction((tx) async {
      final row = (await tx.query('lab_result', where: 'voucher_id = ?', whereArgs: [v.id])).first;
      final uuid = _uuid.v4();
      await tx.insert('result_correction', {'client_uuid': uuid, 'result_uuid': row['client_uuid'], 'old_option_id': row['option_id'], 'new_option_id': option, 'old_reading_mm': row['reading_mm'], 'new_reading_mm': readingMm,
          'reason': reason.trim(), 'corrected_at': _now});
      final clean = remarks?.trim();
      if (!keepPrevious) {
        await tx.update('lab_result', {'option_id': option, 'reading_mm': readingMm, if (clean != null) 'remarks': clean.isEmpty ? null : clean, 'status': 'Edited', 'touched_at': _now, 'sync_status': 'pending'},
            where: 'client_uuid = ?', whereArgs: [row['client_uuid']]);
      } else {
        await tx.update('lab_result', {'status': 'Edited', 'touched_at': _now, 'sync_status': 'pending'}, where: 'client_uuid = ?', whereArgs: [row['client_uuid']]);
      }
      await _queue(tx, 'correct_result', v.id, {'option_id': option, 'reason': reason.trim(), 'reading_mm': readingMm, 'remarks': clean, 'keep_previous': keepPrevious}, uuid: uuid);
      for (final path in images) {
        await _attach(tx, '${row['client_uuid']}', 'X-ray image', path);
      }
      if (pdf != null) await _attach(tx, '${row['client_uuid']}', 'Report PDF', pdf);
    });
    await _changed('${t.short} result corrected · ${v.ben.name}');
  }

  Future<void> setTest(String test, bool on) async {
    await _db!.transaction((tx) async {
      await tx.update('lab_test', {'doing_now': on ? 1 : 0, 'updated_at': _now, 'sync_status': 'pending'}, where: 'test_id = ?', whereArgs: [test]);
      await _queue(tx, 'set_test', test, {'doing_now': on});
    });
    await _changed('${tests[test]!.short} switched ${on ? 'on' : 'off'}');
  }

  /// Home visits for one test, switched by the lab. Uploaded like the test switch; the test's own switch is not touched.
  Future<void> setHomeVisit(String test, bool on) async {
    await _db!.transaction((tx) async {
      await tx.update('lab_test', {'home_visit': on ? 1 : 0, 'updated_at': _now, 'sync_status': 'pending'}, where: 'test_id = ?', whereArgs: [test]);
      await _queue(tx, 'set_test', test, {'home_visit': on});
    });
    await _changed('${tests[test]!.short} home visits switched ${on ? 'on' : 'off'}');
  }

  // ---------------------------------------------------------------- sync
  Future<void>? _running;

  /// Uploads what is waiting, then downloads what changed. Safe to call any time; calls made while one is running share it.
  Future<void> sync() {
    if (_db == null || lab == null) return Future.value();
    return _running ??= _sync().whenComplete(() => _running = null);
  }

  Future<void> _sync() async {
    syncing = true;
    notifyListeners();
    try {
      await _push();
      await _pushFiles();
      await _pull();
      // After an app update, vouchers already on the phone do not have the new details, so everything is downloaded once more.
      // The normal download above comes first: only that one lists vouchers that were cancelled or moved to another lab.
      if ((await _db!.query('sync_state', limit: 1)).first['refresh_needed'] == 1) {
        await _pull(full: true);
        await _db!.update('sync_state', {'refresh_needed': 0}, where: 'id = 1');
      }
      online = true;
      needsSignIn = false;
      lastSyncError = null;
    } on ApiException catch (e) {
      online = !e.offline;
      if (e.status == 401) {
        needsSignIn = true;        // queued work is kept; the banner offers to sign in again
      } else if (!e.offline) {
        lastSyncError = e.message;   // the server answered but could not take the upload now (busy, limit, fault): tried again at the next sync
      }
    } catch (e) {
      // keep working from the phone's own data, but do not hide the fault
      lastSyncError = '$e';
      debugPrint('sync failed: $e');
    }
    syncing = false;
    try {
      await _load();
    } catch (_) {/* database closed by a sign-out */}
    notifyListeners();
  }

  Future<void> _push() async {
    final db = _db!;
    while (true) {
      final rows = await db.query('outbox', where: "state = 'pending'", orderBy: 'seq', limit: 100);
      if (rows.isEmpty) return;
      final out = await api.lab('POST', '/lab/sync', body: {
        'actions': [
          for (final r in rows) {'client_uuid': r['client_uuid'], 'action': r['action'], 'ref_id': r['ref_id'], 'payload': jsonDecode('${r['payload_json']}'), 'client_time': r['created_at']}
        ]
      }) as Map<String, dynamic>;
      var handled = 0;
      for (final res in (out['results'] as List).cast<Map<String, dynamic>>()) {
        final row = rows.where((r) => r['client_uuid'] == res['client_uuid']).firstOrNull;
        if (row == null) continue;
        handled++;
        // "Duplicate" means the server had this action already; what counts is what it answered the first time
        // (the first answer may never have reached this phone).
        final refused = res['outcome'] == 'Rejected' || (res['outcome'] == 'Duplicate' && res['first_outcome'] == 'Rejected');
        if (refused) {
          await db.update('outbox', {'state': 'failed', 'error': res['message']}, where: 'client_uuid = ?', whereArgs: [res['client_uuid']]);
          _problem('${row['ref_id']}: ${res['message'] ?? 'not accepted by the server'}');
          if (row['action'] == 'set_test') await db.update('lab_test', {'sync_status': 'failed'}, where: 'test_id = ?', whereArgs: [row['ref_id']]);
          if (row['action'] == 'remark') await db.delete('lab_remark', where: 'client_uuid = ?', whereArgs: [row['client_uuid']]);      // not recorded: it must not look as if it were
        } else {
          await db.delete('outbox', where: 'client_uuid = ?', whereArgs: [res['client_uuid']]);
          if (row['action'] == 'set_test') await db.update('lab_test', {'sync_status': 'synced'}, where: 'test_id = ?', whereArgs: [row['ref_id']]);          if (row['action'] == 'remark') await db.update('lab_remark', {'sync_status': 'synced'}, where: 'client_uuid = ?', whereArgs: [row['client_uuid']]);
        }
      }
      // After the batch, take the server's version of each voucher touched (last one wins), unless more is still queued for it.
      final latest = <String, Map<String, dynamic>>{};
      for (final res in (out['results'] as List).cast<Map<String, dynamic>>()) {
        if (res['voucher'] is Map) latest['${(res['voucher'] as Map)['voucher_id']}'] = (res['voucher'] as Map).cast<String, dynamic>();
      }
      for (final v in latest.values) {
        await _applyVoucher(v);
      }
      if (handled == 0) return;     // the server answered none of them: stop here and try again at the next sync, instead of asking for ever
    }
  }

  Future<void> _pushFiles() async {
    final db = _db!;
    final rows = await db.rawQuery("select a.*, r.result_id, r.voucher_id from attachment_queue a join lab_result r on r.client_uuid = a.result_uuid where a.sync_status = 'pending' and r.result_id is not null order by a.created_at");
    for (final a in rows) {
      final what = '${a['voucher_id']}: the ${'${a['kind']}'.toLowerCase()}';
      try {
        final file = File('${a['file_path']}');
        if (!await file.exists()) {
          await db.update('attachment_queue', {'sync_status': 'failed'}, where: 'client_uuid = ?', whereArgs: [a['client_uuid']]);
          _problem('$what could not be found on the phone and was not uploaded. Attach it again with "Correct this result".');
          continue;
        }
        await api.uploadAttachment(a['result_id'] as int, kind: '${a['kind']}', fileName: file.uri.pathSegments.last, bytes: await file.readAsBytes(), clientUuid: '${a['client_uuid']}');
        await db.update('attachment_queue', {'sync_status': 'synced'}, where: 'client_uuid = ?', whereArgs: [a['client_uuid']]);
        await db.rawUpdate('update lab_result set server_files = server_files + 1 where client_uuid = ?', [a['result_uuid']]);
      } on ApiException catch (e) {
        if (e.offline || e.status == 401) rethrow;
        final tries = (a['attempts'] as int) + 1;
        // a busy or briefly failing server (429, 5xx) is tried again at the next sync, up to five times
        final again = (e.status == 429 || e.status >= 500) && tries < 5;
        await db.update('attachment_queue', {'sync_status': again ? 'pending' : 'failed', 'attempts': tries}, where: 'client_uuid = ?', whereArgs: [a['client_uuid']]);
        if (!again) _problem('$what was not accepted: ${e.message}');
      }
    }
  }

  Future<void> _pull({bool full = false}) async {
    final db = _db!;
    final state = (await db.query('sync_state', limit: 1)).first;
    final cursor = full ? null : state['server_cursor'] as String?;
    final out = await api.lab('GET', '/lab/sync', query: cursor == null ? null : {'since': cursor}) as Map<String, dynamic>;
    final l = (out['lab'] as Map).cast<String, dynamic>();
    final queued = await db.query('outbox', where: "state = 'pending'");
    final queuedTests = {for (final o in queued) if (o['action'] == 'set_test') '${o['ref_id']}'};
    await db.transaction((tx) async {
      await tx.delete('lab_profile');
      await tx.insert('lab_profile', {'lab_id': l['lab_id'], 'name': l['name'], 'district': l['district'], 'phone': l['phone'], 'user_id': l['user_id'], 'user_name': l['user_name'], 'username': l['username']});
      for (final t in (out['tests'] as List).cast<Map<String, dynamic>>()) {
        await _upsert(tx, 'test_type', 'test_id', {'test_id': t['test_id'], 'name': t['name'], 'short_name': t['short_name'], 'test_kind': t['test_kind'], 'is_skin_test': t['is_skin_test'] == true ? 1 : 0,
            'report_tat_days': t['report_tat_days'], 'read_from_hours': t['read_from_hours'], 'read_by_hours': t['read_by_hours'], 'positive_cutoff_mm': _num(t['positive_cutoff_mm'])});
        for (final o in (t['results'] as List).cast<Map<String, dynamic>>()) {
          await _upsert(tx, 'result_option', 'option_id', {'option_id': o['option_id'], 'test_id': t['test_id'], 'label': o['label'], 'is_positive': o['is_positive'] == true ? 1 : 0, 'sort_order': o['sort_order'] ?? 0});
        }
      }
      for (final t in (out['lab_tests'] as List).cast<Map<String, dynamic>>()) {
        if (queuedTests.contains(t['test_id'])) continue;   // a switch changed on this phone and not uploaded yet stays as the user left it
        await _upsert(tx, 'lab_test', 'test_id', {'test_id': t['test_id'], 'doing_now': t['doing_now'] == true ? 1 : 0, 'home_visit': t['home_visit'] == true ? 1 : 0, 'updated_at': '${t['updated_at']}', 'sync_status': 'synced'});
      }
      for (final id in (out['removed_voucher_ids'] as List? ?? const [])) {
        await tx.delete('voucher', where: 'voucher_id = ?', whereArgs: [id]);
      }
    });
    for (final v in (out['vouchers'] as List).cast<Map<String, dynamic>>()) {
      await _applyVoucher(v);
    }
    await db.update('sync_state', {'server_cursor': '${out['cursor']}', 'last_synced_at': _now}, where: 'id = 1');
  }

  /// Update the row if it is there, else add it. (REPLACE would delete the row first, which the foreign keys rightly refuse.)
  static Future<void> _upsert(Transaction tx, String table, String key, Map<String, Object?> row) async {
    if (await tx.update(table, row, where: '$key = ?', whereArgs: [row[key]]) == 0) await tx.insert(table, row);
  }

  static String _mm(Object? v) => v == null ? '' : ' (${(v as num).toStringAsFixed(v == v.roundToDouble() ? 0 : 1)} mm)';

  static double? _num(Object? v) => v == null ? null : (v is num ? v.toDouble() : double.tryParse('$v'));

  /// Writes the server's version of a voucher (and its result) into the phone database.
  /// A voucher with work still queued on this phone is left alone until that work has been uploaded.
  Future<void> _applyVoucher(Map<String, dynamic> v) async {
    final db = _db!;
    final id = '${v['voucher_id']}';
    final queued = await db.rawQuery("select count(*) n from outbox where ref_id = ? and state = 'pending'", [id]);
    if ((queued.first['n'] as int) > 0) return;
    await db.transaction((tx) async {
      final row = {'voucher_id': id, 'qr_token': v['qr_token'], 'test_id': v['test_id'], 'status': v['status'], 'issued_on': v['issued_on'], 'valid_till': v['valid_till'], 'used_at': v['used_at'],
          'beneficiary_id': v['beneficiary_id'], 'beneficiary_name': v['beneficiary_name'], 'age': v['age'], 'gender': v['gender'], 'mobile_masked': v['mobile_masked'], 'facility_name': v['facility_name'],
          'doctor_name': v['doctor_name'], 'index_name': v['index_name'], 'relation_to_index': v['relation_to_index'], 'condition_text': v['condition_text'], 'ben_type': v['ben_type'],
          'visit_mode': v['visit_mode'] ?? 'Lab', 'visit_on': v['visit_on'], 'visit_address': v['visit_address'], 'contact_mobile': v['contact_mobile'],      // an older server sends none of these
          'updated_at': '${v['updated_at']}', 'sync_status': 'synced'};
      final had = await tx.update('voucher', row, where: 'voucher_id = ?', whereArgs: [id]);
      if (had == 0) await tx.insert('voucher', row);
      if (v['remarks'] is List) {                                          // an older server sends none: what the phone has is kept
        await tx.delete('lab_remark', where: 'voucher_id = ?', whereArgs: [id]);
        for (final n in (v['remarks'] as List).cast<Map>()) {
          await tx.insert('lab_remark', {'client_uuid': '${n['client_uuid'] ?? 'srv-${n['remark_id']}'}', 'voucher_id': id, 'reason': '${n['reason']}', 'note': n['note'], 'by_name': n['by'], 'remarked_at': '${n['at']}', 'sync_status': 'synced'});
        }
      }
      final r = v['result'] as Map?;
      final local = await tx.query('lab_result', where: 'voucher_id = ?', whereArgs: [id]);
      if (r == null) {
        if (local.isNotEmpty) await tx.delete('lab_result', where: 'voucher_id = ?', whereArgs: [id]);   // the server does not have it (refused): drop the phone's copy
        return;
      }
      // Keep the phone's own id for the row when it has one, so attachments queued against it still match.
      final uuid = local.isNotEmpty ? '${local.first['client_uuid']}' : '${r['client_uuid'] ?? 'srv-${r['result_id']}'}';
      final fresh = {'client_uuid': uuid, 'result_id': r['result_id'], 'voucher_id': id, 'option_id': r['option_id'], 'test_done_on': r['test_done_on'], 'reported_on': r['reported_on'], 'reading_mm': _num(r['reading_mm']),
          'remarks': r['remarks'], 'status': r['status'], 'server_files': r['files'] ?? 0, 'touched_at': local.isNotEmpty ? local.first['touched_at'] : '${r['updated_at']}', 'sync_status': 'synced'};
      if (local.isEmpty) {
        await tx.insert('lab_result', fresh);
      } else {
        await tx.update('lab_result', fresh, where: 'client_uuid = ?', whereArgs: [uuid]);
      }
      await tx.delete('result_correction', where: 'result_uuid = ?', whereArgs: [uuid]);
      var n = 0;
      for (final c in (r['corrections'] as List? ?? const []).cast<Map>()) {
        await tx.insert('result_correction', {'client_uuid': '${c['client_uuid'] ?? 'srv-${r['result_id']}-${n++}'}', 'result_uuid': uuid, 'old_option_id': c['old_option_id'], 'new_option_id': c['new_option_id'], 'old_reading_mm': _num(c['old_reading_mm']), 'new_reading_mm': _num(c['new_reading_mm']),
            'reason': c['reason'], 'corrected_at': '${c['corrected_at']}', 'sync_status': 'synced'});
      }
    });
  }
}

/// Text the lab shares with the beneficiary on WhatsApp. The result itself is not written in the message.
String reportShareText(Voucher v) {
  final t = tests[v.test]!;
  return 'Dear ${v.ben.name}, your ${t.name} report is ready.\n'
      'Test done on: ${fmtDate(v.used ?? today)}\n'
      'Lab: ${store.lab?.name ?? ''}\n'
      'Voucher: ${v.id}\n'
      '${v.corrections.isEmpty ? '' : 'This is a corrected report. Please ignore the earlier one.\n'}'
      'The report (PDF) is attached.\n'
      'Please show this report to your doctor at ${v.ben.facility}. – TB Shield';
}

String labNameOf(String? id) => store.lab?.name ?? 'your lab';

/// The one store the screens use. Set up in main.dart (and replaced in tests).
late LabStore store;
