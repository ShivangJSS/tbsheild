// The lab's own switch for home visits (9 Dec 2026, app 1.4.0), against a real server. Run with backend/scripts/app_live_test.sh
import 'package:flutter_test/flutter_test.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';
import 'package:tbshield_lab/data/store.dart';

import 'app_server_test.dart' show Mis, settle;
import 'home_visit_test.dart' show TestPhone, openSchema;

var _n = 0;

void main() {
  sqfliteFfiInit();
  final mis = Mis(), admin = Mis();

  setUpAll(() async {
    await mis.signIn('priya.s');
    await admin.signIn('sadhana');
  });

  Future<Map<String, dynamic>> onServer() async => ((await admin.call('GET', '/labs/L02/tests')) as List).cast<Map<String, dynamic>>().firstWhere((t) => t['test_id'] == 'IGRA');
  Future<List<String>> homeLabs() async => [for (final x in (await mis.call('GET', '/labs/available?test=IGRA&facility=F01&visit_mode=Home')) as List) '${x['lab_id']}'];
  Future<Map<String, dynamic>> issueHome() async {
    final b = await mis.call('POST', '/beneficiaries', {'facility_id': 'F01', 'name': 'Home Switch Person', 'age': 40, 'gender': 'F', 'mobile': '98407${(70000 + ++_n)}', 'ben_type': 'HR', 'consent_given': true,
      'test_location': 'Home', 'address': '14 Second Street, Anna Nagar, Chennai 600040'});
    return (await mis.call('POST', '/beneficiaries/${b['beneficiary_id']}/vouchers', {'advised_by': 'Dr. Priya Raman', 'items': [{'test_id': 'IGRA', 'lab_id': 'L02', 'visit_mode': 'Home'}]}) as Map).cast<String, dynamic>();
  }

  test('the lab switches home visits on and off from the phone, also when offline', () async {
    await admin.call('PUT', '/labs/L02/tests/IGRA', {'home_visit': false});                 // a known start, whatever ran before
    final p = TestPhone(), other = TestPhone();
    await p.signIn('divya.lab');
    await settle(p.s);
    expect((p.s.doesHome('IGRA'), p.s.doesNow('IGRA'), (await homeLabs()).contains('L02')), (false, true, false));
    await expectLater(issueHome(), throwsA(predicate((e) => '$e'.contains('home_visit_not_offered'))));

    p.net.on = false;                                                                        // switched on with no network
    await p.s.setHomeVisit('IGRA', true);
    await p.s.sync();
    expect((p.s.doesHome('IGRA'), p.s.waiting, (await onServer())['home_visit']), (true, 1, false));
    p.net.on = true;
    await settle(p.s);
    expect((p.s.waiting, p.s.doesHome('IGRA'), p.s.doesNow('IGRA')), (0, true, true));
    expect(((await onServer())['home_visit'], (await onServer())['doing_now'], (await homeLabs()).contains('L02')), (true, true, true));

    final made = await issueHome();                                                          // now a home visit can be given to this lab
    final id = '${((made['vouchers'] as List).first as Map)['voucher_id']}';
    await settle(p.s);
    expect((p.s.voucher(id)!.isHome, p.s.unusedHomeFor('IGRA') >= 1), (true, true));

    await other.signIn('divya.lab');                                                         // the lab's other phone shows the same switch
    await settle(other.s);
    expect(other.s.doesHome('IGRA'), isTrue);

    await p.s.setHomeVisit('IGRA', false);
    await settle(p.s);
    await settle(other.s);
    expect(((await onServer())['home_visit'], (await onServer())['doing_now'], other.s.doesHome('IGRA'), p.s.doesNow('IGRA')), (false, true, false, true));
    expect(((await mis.call('GET', '/vouchers/$id'))['lab_stopped_test'], (await homeLabs()).contains('L02')), (true, false));   // the MIS flags the voucher for a change

    await admin.call('PUT', '/labs/L02/tests/IGRA', {'home_visit': true});                  // a Super Admin can still switch it; the phones follow
    await settle(p.s);
    expect(p.s.doesHome('IGRA'), isTrue);
    await p.close();
    await other.close();
  });

  test('a database made by 1.3.2 is upgraded: the switch is off until the server says otherwise, and nothing queued is lost', () async {
    await admin.call('PUT', '/labs/L02/tests/IGRA', {'home_visit': true});
    final p = TestPhone();
    await p.signIn('divya.lab');
    await settle(p.s);
    p.net.on = false;
    await p.s.setTest('TST', false);                                                         // a test switch changed on 1.3.2, not uploaded yet
    await p.s.sync();
    await p.close();

    final now = p.db!, old = await openSchema('test/fixtures/schema_v4.sql');
    await old.delete('sync_state');
    for (final t in (await old.rawQuery("select name from sqlite_master where type = 'table' and name not like 'sqlite_%'")).map((r) => '${r['name']}')) {
      final cols = {for (final c in await old.rawQuery('pragma table_info($t)')) '${c['name']}'};
      for (final r in await now.query(t)) {
        await old.insert(t, {for (final e in r.entries) if (cols.contains(e.key)) e.key: e.value});
      }
    }
    expect((await old.rawQuery('pragma table_info(lab_test)')).any((c) => c['name'] == 'home_visit'), isFalse);
    final queued = await old.query('outbox', orderBy: 'seq');
    for (final sql in upgradeStatements(4)) {                                                // what the app does when 1.4.0 opens the database
      await old.execute(sql);
    }
    final fresh = await openSchema('assets/db/schema.sql');
    for (final t in (await fresh.rawQuery("select name from sqlite_master where type = 'table' and name not like 'sqlite_%'")).map((r) => '${r['name']}')) {
      Future<Set<String>> cols(Database d) async => {for (final c in await d.rawQuery('pragma table_info($t)')) '${c['name']} ${c['type']} ${c['notnull']} ${c['dflt_value']}'};
      expect(await cols(old), await cols(fresh), reason: t);
    }
    expect(await old.query('outbox', orderBy: 'seq'), queued);
    expect((await old.query('lab_test')).every((r) => r['home_visit'] == 0), isTrue);
    expect(upgradeStatements(phoneDbVersion), isEmpty);

    p.db = old;
    p.s = p.make();
    await p.s.restore();
    expect((p.s.doesHome('IGRA'), p.s.doesNow('TST'), p.s.waiting), (false, false, 1));
    p.net.on = true;
    await settle(p.s);
    expect((p.s.doesHome('IGRA'), p.s.doesNow('TST'), p.s.waiting), (true, false, 0));       // the server's value arrives; the queued switch was uploaded
    await p.s.setTest('TST', true);
    await settle(p.s);
    await admin.call('PUT', '/labs/L02/tests/IGRA', {'home_visit': false});
    await p.close();
  });
}
