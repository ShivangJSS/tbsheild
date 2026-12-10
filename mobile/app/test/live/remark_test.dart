// The lab's remark that a beneficiary did not come (7 Dec 2026), against a real server. Run with backend/scripts/app_live_test.sh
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
    await admin.call('PUT', '/labs/L02/tests/IGRA', {'home_visit': true});
  });

  Future<String> issue({String mode = 'Lab'}) async {
    final b = await mis.call('POST', '/beneficiaries', {'facility_id': 'F01', 'name': 'Remark Person', 'age': 40, 'gender': 'F', 'mobile': '98408${(70000 + ++_n)}', 'ben_type': 'HR', 'consent_given': true,
      'test_location': mode, 'address': '14 Second Street, Anna Nagar, Chennai 600040'});
    final out = await mis.call('POST', '/beneficiaries/${b['beneficiary_id']}/vouchers', {'advised_by': 'Dr. Priya Raman', 'items': [{'test_id': 'IGRA', 'lab_id': 'L02', 'visit_mode': mode}]});
    return '${((out['vouchers'] as List).first as Map)['voucher_id']}';
  }

  test('a remark made offline is uploaded once, changes no status, and is seen on another phone', () async {
    final p = TestPhone();
    final waiting = await issue(), visit = await issue(mode: 'Home'), walkIn = await issue();
    await p.signIn('divya.lab');
    await p.s.markTestDone(p.s.voucher(waiting)!);
    await settle(p.s);
    expect((p.s.voucher(waiting)!.canRemark, p.s.voucher(visit)!.canRemark, p.s.voucher(walkIn)!.canRemark), (true, true, false));

    p.net.on = false;
    await p.s.addRemark(p.s.voucher(waiting)!, 'Did not come', note: ' Called twice ');
    await p.s.addRemark(p.s.voucher(visit)!, 'Not at home');
    await p.s.sync();
    expect(p.s.waiting, 2);
    expect(p.s.voucher(waiting)!.labRemarks.single.text, 'Did not come: Called twice');
    expect((p.s.voucher(waiting)!.status, p.s.voucher(visit)!.status), (VStatus.reportPending, VStatus.issued));

    p.net.on = true;
    await settle(p.s);
    expect(p.s.waiting, 0);
    expect(((await mis.call('GET', '/vouchers/$waiting'))['status'], (await mis.call('GET', '/vouchers/$visit'))['status']), ('Report pending', 'Issued'));
    expect((p.s.voucher(waiting)!.labRemarks.length, p.s.voucher(visit)!.labRemarks.single.reason), (1, 'Not at home'));
    expect(p.s.homeVisits.any((v) => v.id == visit), isTrue, reason: 'the visit is still to be made');
    expect((await p.db!.query('lab_remark', where: "sync_status <> 'synced'")), isEmpty);

    await p.s.addRemark(p.s.voucher(waiting)!, 'Asked for another day');
    await settle(p.s);
    expect(p.s.voucher(waiting)!.labRemarks.map((r) => r.reason).toList(), ['Did not come', 'Asked for another day']);
    await p.close();

    final other = TestPhone();                                            // a colleague at the same lab
    await other.signIn('divya.lab');
    expect(other.s.voucher(waiting)!.labRemarks.map((r) => r.text).toList(), ['Did not come: Called twice', 'Asked for another day']);
    expect(other.s.voucher(waiting)!.labRemarks.first.by, isNotNull);
    await other.close();
  });

  test('a remark the server refuses does not stay on the phone as if recorded', () async {
    final p = TestPhone();
    final id = await issue(mode: 'Home');
    await p.signIn('divya.lab');
    p.net.on = false;
    await p.s.addRemark(p.s.voucher(id)!, 'Not at home');
    await mis.call('POST', '/vouchers/$id/cancel', {'reason': 'Not needed'});
    p.net.on = true;
    await settle(p.s);
    expect((p.s.voucher(id)!.status, p.s.voucher(id)!.labRemarks.length, p.s.voucher(id)!.canRemark), (VStatus.cancelled, 0, false));
    expect(await p.db!.query('lab_remark', where: 'voucher_id = ?', whereArgs: [id]), isEmpty);
    await p.close();
  });

  test('a phone updated from 1.3.1 keeps what waits for upload and can add remarks', () async {
    final p = TestPhone();
    final done = await issue(), visit = await issue(mode: 'Home');
    await p.signIn('divya.lab');
    p.net.on = false;
    await p.s.markTestDone(p.s.voucher(done)!);                           // done on 1.3.1, not uploaded yet
    await p.s.sync();
    await p.close();

    final now = p.db!, old = await openSchema('test/fixtures/schema_v3.sql');
    await old.delete('sync_state');
    for (final t in (await old.rawQuery("select name from sqlite_master where type = 'table' and name not like 'sqlite_%'")).map((r) => '${r['name']}')) {
      final cols = {for (final c in await old.rawQuery('pragma table_info($t)')) '${c['name']}'};      // 1.3.1 has no home-visit switch column
      for (final r in await now.query(t)) {
        await old.insert(t, {for (final e in r.entries) if (cols.contains(e.key)) e.key: e.value});
      }
    }
    final before = await old.query('outbox', orderBy: 'seq');
    expect(before.single['action'], 'test_done');
    await expectLater(old.insert('outbox', {...before.single, 'seq': 99, 'client_uuid': 'x', 'action': 'remark'}), throwsA(anything), reason: '1.3.1 cannot queue a remark');

    for (final sql in upgradeStatements(3)) {                               // what the app does when 1.3.2 opens the database
      await old.execute(sql);
    }
    expect(await old.query('outbox', orderBy: 'seq'), before);
    final fresh = await openSchema('assets/db/schema.sql');
    for (final t in ['outbox', 'lab_remark']) {
      Future<Set<String>> cols(Database d) async => {for (final c in await d.rawQuery('pragma table_info($t)')) '${c['name']} ${c['type']} ${c['notnull']} ${c['dflt_value']} ${c['pk']}'};
      expect(await cols(old), await cols(fresh), reason: t);
    }
    expect((await old.rawQuery("select count(*) n from sqlite_master where name = 'ix_outbox_state'")).first['n'], 1);

    p.db = old;
    p.s = p.make();
    await p.s.restore();
    expect(p.s.waiting, 1);
    await p.s.addRemark(p.s.voucher(visit)!, 'Could not be reached by phone');
    await p.s.addRemark(p.s.voucher(done)!, 'Other', note: 'Sample to be taken again');
    p.net.on = true;
    await settle(p.s);
    expect(p.s.waiting, 0);
    expect((await mis.call('GET', '/vouchers/$done'))['status'], 'Report pending');
    expect((p.s.voucher(done)!.labRemarks.single.text, p.s.voucher(visit)!.labRemarks.single.reason), ('Other: Sample to be taken again', 'Could not be reached by phone'));
    expect((await old.query('sync_state')).first['refresh_needed'], 0);
    await p.close();
  });
}
