// QA: skin tests (TST) at lab L02 as divya.lab, and the "tests we do now" switches from both sides.
import 'package:flutter_test/flutter_test.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';
import 'package:tbshield_lab/data/store.dart';

import 'qa_support_test.dart';

void main() {
  sqfliteFfiInit();
  final mis = Mis(), admin = Mis();
  setUpAll(() async {
    await needServer();
    await mis.signIn('priya.s');
    await admin.signIn('sadhana');
  });

  Future<bool> igraOnServer() async => ((await mis.call('GET', '/labs/L02/tests')) as List).firstWhere((t) => t['test_id'] == 'IGRA')['doing_now'] == true;

  test('skin test: the lab profile of L02 has IGRA, TST and Cy-TB, with Cy-TB switched off', () async {
    final p = await phoneFor('divya.lab');
    final s = p.store;
    expect(s.lab!.id, 'L02');
    expect(s.lab!.tests.toSet(), {'IGRA', 'TST', 'CYTB'});
    expect(s.doesNow('CYTB'), isFalse);
    expect(s.testsNow.toSet(), {'IGRA', 'TST'});
    expect(tests['TST']!.skinTest, isTrue);
    expect(tests['TST']!.cutoffMm, 10);
    expect(tests['TST']!.results, ['Positive (≥10 mm)', 'Negative (<10 mm)', 'Not read']);
    expect(tests['IGRA']!.skinTest, isFalse);
  });

  test('skin test: TST placed, read in mm, then the reading corrected', () async {
    final v = (await mis.issue('Skin Anitha', mobileNo(14), [['TST', 'L02']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('divya.lab');
    final s = p.store;
    expect((await s.lookup('${v['qr_payload']}')).ok, isTrue);
    await s.markTestDone(s.voucher(id)!);
    await settle(s);
    final placed = s.voucher(id)!;
    expect(placed.status, VStatus.reportPending);
    expect(placed.pendingState, PendingState.early, reason: 'a skin test is read 48 to 72 hours after it is placed');
    expect(placed.pendingNote, startsWith('Placed today · read from'));

    await s.submitResult(s.voucher(id)!, 'Positive (≥10 mm)', readingMm: 14, remarks: 'Induration measured');
    await settle(s);
    expect(s.problems, isEmpty);
    var mine = s.voucher(id)!;
    expect(mine.status, VStatus.used);
    expect(mine.result, 'Positive (≥10 mm)');
    expect(mine.readingMm, 14);
    var onServer = await mis.call('GET', '/results/${mine.resultId}');
    expect(onServer['result'], 'Positive (≥10 mm)');
    expect(num.parse('${onServer['reading_mm']}'), 14);

    // correction of the reading only: same wording, other mm
    await s.correctResult(s.voucher(id)!, 'Positive (≥10 mm)', 'Read from the wrong arm', readingMm: 16.5);
    await settle(s);
    expect(s.problems, isEmpty);
    mine = s.voucher(id)!;
    expect(mine.readingMm, 16.5);
    expect(mine.historyStatus, HStatus.edited);
    expect(mine.corrections.single, contains('Read from the wrong arm'));
    expect(mine.remarks, 'Induration measured', reason: 'a correction that does not mention the remarks keeps them');
    onServer = await mis.call('GET', '/results/${mine.resultId}');
    expect(onServer['status'], 'Edited');
    expect(num.parse('${onServer['reading_mm']}'), 16.5);
    expect(onServer['remarks'], 'Induration measured');

    // correction from positive to negative with a new reading
    await s.correctResult(s.voucher(id)!, 'Negative (<10 mm)', 'Decimal point misplaced', readingMm: 1.6);
    await settle(s);
    mine = s.voucher(id)!;
    expect(mine.result, 'Negative (<10 mm)');
    expect(mine.readingMm, 1.6);
    expect(mine.corrections.length, 2);
    expect(mine.corrections.last, startsWith('Positive (≥10 mm) (16.5 mm) → Negative (<10 mm) (1.6 mm)'));
    expect((await mis.call('GET', '/results/${mine.resultId}'))['result'], 'Negative (<10 mm)');
    expect(s.waiting, 0);
  });

  test('skin test: a correction of the reading only says what changed', () async {
    // DEFECT (minor, display): the correction line is built from the option labels only (store.dart:186). When only the mm reading is
    // corrected the History line reads "Positive (≥10 mm) → Positive (≥10 mm) · reason", which says nothing; old_reading_mm / new_reading_mm
    // are stored on the phone (store.dart:331) but dropped when the server's copy is written back (store.dart:509 does not save them) and
    // never shown.
    final v = (await mis.issue('Skin Bharathi', mobileNo(14), [['TST', 'L02']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('divya.lab');
    final s = p.store;
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Positive (≥10 mm)', readingMm: 14);
    await settle(s);
    await s.correctResult(s.voucher(id)!, 'Positive (≥10 mm)', 'Misread', readingMm: 18);
    await settle(s);
    final line = s.voucher(id)!.corrections.single;
    expect(line, allOf(contains('14'), contains('18')), reason: 'got: $line');
  });

  test('skin test: "Not read" is accepted without a reading, offline, and a reading is required otherwise', () async {
    final a = (await mis.issue('Skin Chandra', mobileNo(14), [['TST', 'L02']])).first, b = (await mis.issue('Skin Dhanam', mobileNo(14), [['TST', 'L02']])).first;
    final ida = '${a['voucher_id']}', idb = '${b['voucher_id']}';
    final p = await phoneFor('divya.lab');
    final s = p.store;
    p.net.on = false;
    await s.markTestDone(s.voucher(ida)!);
    await s.submitResult(s.voucher(ida)!, 'Not read', remarks: 'Did not return within 72 hours');
    await s.markTestDone(s.voucher(idb)!);
    await s.submitResult(s.voucher(idb)!, 'Negative (<10 mm)'); // no reading: the screen prevents this; the server must refuse it
    p.net.on = true;
    await settle(s);
    final notRead = s.voucher(ida)!;
    expect(notRead.status, VStatus.used);
    expect(notRead.result, 'Not read');
    expect(notRead.readingMm, isNull);
    expect((await mis.call('GET', '/results/${notRead.resultId}'))['result'], 'Not read');
    // the refused one: the server holds "test done, report pending" and so does the phone
    expect(s.problems.single, contains('induration'));
    expect(s.voucher(idb)!.status, VStatus.reportPending);
    expect((await mis.call('GET', '/vouchers/$idb'))['status'], 'Report pending');
    expect(s.waiting, 0);
    // and the report can then be submitted properly
    await s.submitResult(s.voucher(idb)!, 'Negative (<10 mm)', readingMm: 4);
    await settle(s);
    expect(s.voucher(idb)!.status, VStatus.used);
    expect((await mis.call('GET', '/vouchers/$idb'))['status'], 'Used');
  });

  test('skin test: an unknown result wording or a missing result row fails cleanly, without leaving half-saved data', () async {
    final v = (await mis.issue('Skin Elango', mobileNo(14), [['TST', 'L02']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('divya.lab');
    final s = p.store;
    // the wording is not one of this test's options (e.g. the options changed on the server between screens)
    await expectLater(s.submitResult(s.voucher(id)!, 'Positive'), throwsA(anything));
    await expectLater(s.correctResult(s.voucher(id)!, 'Not read', 'no result yet'), throwsA(anything));
    expect(await p.scalar('select count(*) from outbox'), 0);
    expect(await p.scalar('select count(*) from lab_result where voucher_id = \'$id\''), 0);
    expect(s.voucher(id)!.status, VStatus.issued);
    // a reading outside 0..99 is stopped by the phone database
    await expectLater(s.submitResult(s.voucher(id)!, 'Positive (≥10 mm)', readingMm: 140), throwsA(anything));
    expect(await p.scalar('select count(*) from outbox'), 0);
    expect(s.voucher(id)!.status, VStatus.issued);
  });

  test('switch: a test switched off on the phone while offline reaches the server at the next sync, and back on', () async {
    final v = (await mis.issue('Switch Fathima', mobileNo(14), [['IGRA', 'L02']])).first;
    final p = await phoneFor('divya.lab');
    final s = p.store;
    addTearDown(() => admin.call('PUT', '/labs/L02/tests/IGRA', {'doing_now': true}));
    p.net.on = false;
    await s.setTest('IGRA', false);
    expect(s.doesNow('IGRA'), isFalse);
    expect(s.waiting, 1);
    expect((await s.lookup('${v['voucher_id']}')).error, 'IGRA is switched off');
    expect(await igraOnServer(), isTrue);
    p.net.on = true;
    await settle(s);
    expect(s.waiting, 0);
    expect(s.doesNow('IGRA'), isFalse);
    expect(await igraOnServer(), isFalse);

    p.net.on = false;
    await s.setTest('IGRA', true);
    await s.setTest('IGRA', false);
    await s.setTest('IGRA', true); // three changes queued: the last one must win
    p.net.on = true;
    await settle(s);
    expect(s.doesNow('IGRA'), isTrue);
    expect(await igraOnServer(), isTrue);
    expect((await s.lookup('${v['voucher_id']}')).ok, isTrue);
    expect(s.problems, isEmpty);
  });

  test('switch: a change made by the Super Admin in the MIS arrives on the phone', () async {
    final v = (await mis.issue('Switch Gowri', mobileNo(14), [['IGRA', 'L02']])).first;
    final p = await phoneFor('divya.lab');
    final s = p.store;
    addTearDown(() => admin.call('PUT', '/labs/L02/tests/IGRA', {'doing_now': true}));
    expect(s.doesNow('IGRA'), isTrue);
    await admin.call('PUT', '/labs/L02/tests/IGRA', {'doing_now': false});
    await settle(s);
    expect(s.doesNow('IGRA'), isFalse);
    expect((await s.lookup('${v['voucher_id']}')).error, 'IGRA is switched off');
    expect(s.unusedFor('IGRA'), greaterThanOrEqualTo(1));
    await admin.call('PUT', '/labs/L02/tests/IGRA', {'doing_now': true});
    await settle(s);
    expect(s.doesNow('IGRA'), isTrue);
    expect((await s.lookup('${v['voucher_id']}')).ok, isTrue);
  });

  test('switch: the phone switched a test ON offline while the Super Admin switched it OFF; the later action (the phone\'s upload) wins on both sides', () async {
    final p = await phoneFor('divya.lab');
    final s = p.store;
    addTearDown(() => admin.call('PUT', '/labs/L02/tests/IGRA', {'doing_now': true}));
    await s.setTest('IGRA', false);
    await settle(s);
    p.net.on = false;
    await s.setTest('IGRA', true);
    await admin.call('PUT', '/labs/L02/tests/IGRA', {'doing_now': false});
    p.net.on = true;
    await settle(s);
    expect(s.doesNow('IGRA'), await igraOnServer(), reason: 'phone and server must agree');
  });
}
