// Home visits (30 Nov 2026) and the update from app 1.1.1, against a real server. Run with backend/scripts/app_live_test.sh
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';
import 'package:tbshield_lab/data/api_client.dart';
import 'package:tbshield_lab/data/store.dart';

import 'app_server_test.dart' show Mis, Switchable, base, newPassword, seedPassword, settle;

const home = '14 Second Street, Anna Nagar, Chennai 600040';
var _n = 0;

Future<Database> openSchema(String file) async {
  final db = await databaseFactoryFfi.openDatabase(inMemoryDatabasePath, options: OpenDatabaseOptions(singleInstance: false, onConfigure: (d) => d.execute('PRAGMA foreign_keys = ON')));
  for (final sql in schemaStatements(File(file).readAsStringSync())) {
    await db.execute(sql);
  }
  return db;
}

/// A phone whose database can be looked at and replaced.
class TestPhone {
  final keys = MemoryStore(), net = Switchable();
  Database? db;
  late LabStore s;

  LabStore make() => LabStore(api: ApiClient(base: base, keys: keys, client: net), openDb: () async => db ??= await openSchema('assets/db/schema.sql'), wipeDb: () async => db = null);

  Future<void> signIn(String user) async {
    s = make();
    try {
      if (await s.signIn(user, seedPassword) == SignIn.mustChangePassword) await s.changePassword(newPassword);
    } on ApiException catch (e) {
      if (e.status != 401) rethrow;
      await s.signIn(user, newPassword);
    }
  }

  /// Closes the store after a sync that is still running (restore() starts one).
  Future<void> close() async {
    await s.sync();
    s.dispose();
  }

  Future<Map<String, Object?>> row(String id) async => (await db!.query('voucher', where: 'voucher_id = ?', whereArgs: [id])).first;
}

void main() {
  sqfliteFfiInit();
  final mis = Mis(), admin = Mis();
  String day(int n) => isoDate(today.add(Duration(days: n)));

  setUpAll(() async {
    await mis.signIn('priya.s');
    await admin.signIn('sadhana');
    for (final x in [['L01', 'CXR'], ['L02', 'IGRA'], ['L02', 'TST'], ['L10', 'IGRA']]) {
      await admin.call('PUT', '/labs/${x[0]}/tests/${x[1]}', {'home_visit': true});
    }
  });

  Future<Map<String, dynamic>> issueHome(String test, String lab, {String? on, String mode = 'Home'}) async {
    final b = await mis.call('POST', '/beneficiaries', {'facility_id': 'F01', 'name': 'Home Person', 'age': 40, 'gender': 'F', 'mobile': '98409${(70000 + ++_n)}', 'ben_type': 'HR', 'consent_given': true, 'test_location': 'Home', 'address': home});
    final out = await mis.call('POST', '/beneficiaries/${b['beneficiary_id']}/vouchers', {'advised_by': 'Dr. Priya Raman', 'items': [{'test_id': test, 'lab_id': lab, 'visit_mode': mode, 'visit_on': on}]});
    return ((out['vouchers'] as List).first as Map).cast<String, dynamic>()..['mobile'] = b['mobile'];
  }

  test('home visits are listed by date, and the contact goes when the sample is collected, also offline', () async {
    final p = TestPhone();
    final late = await issueHome('IGRA', 'L02', on: day(5)), none = await issueHome('IGRA', 'L02'), soon = await issueHome('IGRA', 'L02', on: day(1));
    final atLab = await issueHome('IGRA', 'L02', mode: 'Lab');
    await p.signIn('divya.lab');
    final mine = [late, none, soon, atLab].map((v) => v['voucher_id']).toSet();
    expect(p.s.homeVisits.where((v) => mine.contains(v.id)).map((v) => v.id).toList(), [soon['voucher_id'], late['voucher_id'], none['voucher_id']]);
    final v = p.s.voucher('${soon['voucher_id']}')!;
    expect((v.visitAddress, v.contactMobile, v.isHome), (home, soon['mobile'], true));
    final lab = p.s.voucher('${atLab['voucher_id']}')!;
    expect((lab.visitAddress, lab.contactMobile, lab.isHome), (null, null, false));

    p.net.on = false;                                                     // at the person's home, without a connection
    expect((await p.s.lookup('TBS:${v.qrToken}')).ok, isTrue);
    await p.s.markTestDone(v);
    final row = await p.row(v.id);
    expect((row['status'], row['visit_address'], row['contact_mobile']), ('Report pending', null, null));
    expect(p.s.homeVisits.any((x) => x.id == v.id), isFalse);
    p.net.on = true;
    await settle(p.s);
    expect(p.s.waiting, 0);
    expect((await mis.call('GET', '/vouchers/${v.id}'))['status'], 'Report pending');
    expect((await p.row(v.id))['visit_address'], isNull);
    await p.close();
  });

  test('a skin test keeps the contact until the reading is submitted', () async {
    final p = TestPhone();
    final t = await issueHome('TST', 'L02', on: day(0));
    await p.signIn('divya.lab');
    final id = '${t['voucher_id']}';
    await p.s.markTestDone(p.s.voucher(id)!);
    await settle(p.s);
    var v = p.s.voucher(id)!;
    expect((v.visitAddress, v.contactMobile, v.isReadingVisit), (home, t['mobile'], true));
    expect(v.nextVisit, DateTime(v.readFrom.year, v.readFrom.month, v.readFrom.day));
    expect(p.s.homeVisits.any((x) => x.id == id), isTrue);
    p.net.on = false;
    final type = tests['TST']!;
    await p.s.submitResult(v, type.results.firstWhere((r) => !r.contains('Not read') && r.toLowerCase().contains('neg')), readingMm: 2);
    expect((await p.row(id))['visit_address'], isNull);                   // removed at once, before the upload
    p.net.on = true;
    await settle(p.s);
    v = p.s.voucher(id)!;
    expect((v.visitAddress, v.contactMobile, v.homeVisitDue, v.status), (null, null, false, VStatus.used));
    await p.close();
  });

  test('cancelled, switched, moved and ended visits leave no contact on the phone', () async {
    final p = TestPhone();
    final cancelled = await issueHome('IGRA', 'L02'), switched = await issueHome('IGRA', 'L02'), moved = await issueHome('IGRA', 'L02'), ended = await issueHome('IGRA', 'L02');
    await p.signIn('divya.lab');
    await mis.call('POST', '/vouchers/${cancelled['voucher_id']}/cancel', {'reason': 'Not needed'});
    await mis.call('POST', '/vouchers/${switched['voucher_id']}/change-visit', {'visit_mode': 'Lab'});
    await mis.call('POST', '/vouchers/${moved['voucher_id']}/change-visit', {'visit_mode': 'Home', 'lab_id': 'L10'});
    await settle(p.s);
    for (final v in [cancelled, switched]) {
      expect((await p.row('${v['voucher_id']}'))['visit_address'], isNull);
    }
    expect(p.s.voucher('${moved['voucher_id']}'), isNull);
    // the last day passes while the phone is offline
    p.net.on = false;
    await p.db!.update('voucher', {'issued_on': day(-20), 'valid_till': day(-1)}, where: 'voucher_id = ?', whereArgs: [ended['voucher_id']]);
    await p.close();
    p.s = p.make();
    await p.s.restore();
    final row = await p.row('${ended['voucher_id']}');
    expect((row['visit_address'], row['contact_mobile']), (null, null));
    expect(p.s.homeVisits.any((x) => x.id == ended['voucher_id']), isFalse);
    await p.close();
  });

  test('updating from 1.1.1 keeps unsent work, brings the new details, and drops vouchers cancelled or moved before the update', () async {
    final p = TestPhone();
    final stays = await issueHome('IGRA', 'L02', on: day(2)), cancelled = await issueHome('IGRA', 'L02'), moved = await issueHome('IGRA', 'L02'), unsent = await issueHome('IGRA', 'L02');
    await p.signIn('divya.lab');
    p.net.on = false;
    await p.s.markTestDone(p.s.voucher('${unsent['voucher_id']}')!);       // done on 1.1.1, not uploaded yet
    await p.s.sync();
    expect(p.s.waiting, 1);
    await p.close();

    // the same data in a database made by 1.1.1, which has none of the new columns
    final now = p.db!, old = await openSchema('test/fixtures/schema_v2.sql');
    await old.delete('sync_state');
    for (final t in ['lab_profile', 'test_type', 'result_option', 'lab_test', 'voucher', 'lab_result', 'outbox', 'sync_state']) {
      final cols = {for (final c in await old.rawQuery('pragma table_info($t)')) '${c['name']}'};
      for (final r in await now.query(t)) {
        await old.insert(t, {for (final e in r.entries) if (cols.contains(e.key)) e.key: e.value});
      }
    }
    expect((await old.rawQuery('pragma table_info(voucher)')).any((c) => c['name'] == 'visit_mode'), isFalse);
    await mis.call('POST', '/vouchers/${cancelled['voucher_id']}/cancel', {'reason': 'Not needed'});
    await mis.call('POST', '/vouchers/${moved['voucher_id']}/change-visit', {'visit_mode': 'Home', 'lab_id': 'L10'});

    for (final sql in upgradeStatements(2)) {                               // what the app does when 1.2.0 opens the database
      await old.execute(sql);
    }
    p.db = old;
    p.s = p.make();
    await p.s.restore();
    expect((p.s.waiting, p.s.voucher('${stays['voucher_id']}')!.isHome), (1, false));
    p.net.on = true;
    await settle(p.s);
    final v = p.s.voucher('${stays['voucher_id']}')!;
    expect((v.isHome, v.visitAddress, isoDate(v.visitOn!)), (true, home, day(2)));
    expect(p.s.voucher('${cancelled['voucher_id']}')!.status, VStatus.cancelled);
    expect(p.s.voucher('${moved['voucher_id']}'), isNull);
    expect(p.s.waiting, 0);
    expect((await mis.call('GET', '/vouchers/${unsent['voucher_id']}'))['status'], 'Report pending');
    expect((await old.query('sync_state')).first['refresh_needed'], 0);
    await p.close();
  });

  test('a signed-in user stays signed in when the phone data is busy at start-up, and nothing is lost', () async {
    final p = TestPhone();
    final v = await issueHome('IGRA', 'L02');
    await p.signIn('divya.lab');
    p.net.on = false;
    await p.s.markTestDone(p.s.voucher('${v['voucher_id']}')!);
    await p.close();
    var fails = 3, tries = 0;
    LabStore start() => LabStore(api: ApiClient(base: base, keys: p.keys, client: p.net), wipeDb: () async => fail('the data must not be deleted'), openDb: () async {
          tries++;
          if (fails-- > 0) throw StateError('busy');
          return p.db!;
        });
    p.s = start();
    await p.s.restore(wait: Duration.zero);
    expect((p.s.lab?.id, p.s.startProblem, p.s.waiting, tries), ('L02', false, 1, 4));
    await p.close();

    fails = 5;
    p.s = start();
    await p.s.restore(wait: Duration.zero);
    expect((p.s.lab, p.s.startProblem, await p.s.api.hasSession), (null, true, true));       // a message with "Try again", not the sign-in page
    await p.s.restore(wait: Duration.zero);
    expect((p.s.lab?.id, p.s.startProblem, p.s.waiting), ('L02', false, 1));
    p.net.on = true;
    await settle(p.s);
    expect((await mis.call('GET', '/vouchers/${v['voucher_id']}'))['status'], 'Report pending');
    await p.close();
  });

  test('an upgraded database has the same columns as a new one', () async {
    final fresh = await openSchema('assets/db/schema.sql'), old = await openSchema('test/fixtures/schema_v2.sql');
    for (final sql in upgradeStatements(2)) {
      await old.execute(sql);
    }
    for (final t in (await fresh.rawQuery("select name from sqlite_master where type = 'table' and name not like 'sqlite_%'")).map((r) => '${r['name']}')) {
      Future<Set<String>> cols(Database d) async => {for (final c in await d.rawQuery('pragma table_info($t)')) '${c['name']} ${c['type']} ${c['notnull']} ${c['dflt_value']}'};
      expect(await cols(old), await cols(fresh), reason: t);
    }
    expect(upgradeStatements(phoneDbVersion), isEmpty);
  });
}
