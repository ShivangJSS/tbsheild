// QA: many actions in one upload (the outbox is sent 100 at a time), and the phone database with thousands of vouchers.
import 'package:flutter_test/flutter_test.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';
import 'package:tbshield_lab/data/store.dart';

import 'qa_support_test.dart';

String letters(int i) => String.fromCharCodes([65 + i ~/ 26, 97 + i % 26]);

void main() {
  sqfliteFfiInit();
  final mis = Mis();
  setUpAll(() async {
    await needServer();
    await mis.signIn('priya.s');
  });

  test('bulk: 60 vouchers, 60 tests done + 60 reports + 10 corrections offline (130 actions, two pages), one sync: all applied in order, none lost', () async {
    const labels = ['Normal', 'Abnormal – other findings'];
    final ids = <String>[], people = <String>[];
    for (var i = 0; i < 60; i++) {
      final v = (await mis.issue('Bulk ${letters(i)}', mobileNo(15), [['CXR', 'L01']])).first;
      ids.add('${v['voucher_id']}');
      people.add('${v['beneficiary_id']}');
    }
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    expect(ids.every((id) => s.voucher(id) != null), isTrue);
    p.net.on = false;
    for (final id in ids) {
      await s.markTestDone(s.voucher(id)!);
    }
    for (var i = 0; i < 60; i++) {
      await s.submitResult(s.voucher(ids[i])!, labels[i % 2], remarks: 'Report number $i');
    }
    for (var i = 0; i < 10; i++) {
      await s.correctResult(s.voucher(ids[i])!, labels[(i + 1) % 2], 'Films swapped $i');
    }
    await s.sync();
    expect(s.waiting, 130);
    expect(s.history.first.id, ids[9], reason: 'the voucher acted on last is on top of History');

    p.net.on = true;
    p.net.log.clear();
    final watch = Stopwatch()..start();
    await s.sync(); // ONE sync
    printOnFailure('one sync of 130 actions took ${watch.elapsedMilliseconds} ms');
    expect(s.lastSyncError, isNull);
    expect(p.net.count('POST', '/lab/sync'), 2, reason: '130 actions = two pages of the outbox');
    expect(s.waiting, 0);
    expect(s.problems, isEmpty);
    expect(await p.scalar('select count(*) from outbox'), 0);
    final onServer = await mis.call('GET', '/results?facility=F01&size=200');
    final byVoucher = {for (final r in onServer['items'] as List) '${r['voucher_id']}': r as Map};
    for (var i = 0; i < 60; i++) {
      final mine = s.voucher(ids[i])!, theirs = byVoucher[ids[i]];
      final want = i < 10 ? labels[(i + 1) % 2] : labels[i % 2];
      expect(theirs, isNotNull, reason: 'result $i is missing on the server');
      expect(theirs!['result'], want, reason: 'result $i on the server');
      expect(theirs['status'], i < 10 ? 'Edited' : 'Complete');
      expect(mine.status, VStatus.used);
      expect(mine.result, want);
      expect(mine.resultId, theirs['result_id']);
      expect(mine.waiting, isFalse);
      expect(mine.corrections.length, i < 10 ? 1 : 0);
    }
    expect((await mis.call('GET', '/results/${s.voucher(ids[37])!.resultId}'))['remarks'], 'Report number 37');
    // each person got exactly one report message (and the corrected ones one correction message)
    for (final i in [0, 9, 10, 59]) {
      final messages = (await mis.call('GET', '/messages?beneficiary=${people[i]}'))['items'] as List;
      expect(messages.where((m) => m['template_id'] == 'result_shared').length, 1, reason: 'person $i');
      expect(messages.where((m) => m['template_id'] == 'result_corrected').length, i < 10 ? 1 : 0, reason: 'person $i');
    }
    expect(s.history.first.id, ids[9], reason: 'History keeps its order after the sync');
    expect(s.history.take(10).map((v) => v.id).toList(), ids.sublist(0, 10).reversed.toList());

    // a second sync sends nothing more
    await s.sync();
    expect(p.net.count('POST', '/lab/sync'), 2);
  }, timeout: const Timeout(Duration(minutes: 3)));

  test('bulk: with 5,000 vouchers in the phone database, reloading and the dashboard counts stay fast', () async {
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    final option = tests['CXR']!.optionIds['Normal']!;
    final batch = p.db!.batch();
    for (var i = 0; i < 5000; i++) {
      final id = 'VCH-25-${i.toString().padLeft(4, '0')}', used = i % 5 != 0;
      batch.insert('voucher', {'voucher_id': id, 'qr_token': 'perf-$i', 'test_id': 'CXR', 'status': used ? 'Used' : 'Issued', 'issued_on': '2025-11-01', 'valid_till': '2027-01-31', 'used_at': used ? '2025-11-02T05:00:00' : null,
          'beneficiary_id': 'B$i', 'beneficiary_name': 'Perf Person', 'age': 40, 'gender': 'F', 'updated_at': '2025-11-02T05:00:00'});
      if (used) {
        batch.insert('lab_result', {'client_uuid': 'perf-$i', 'result_id': 900000 + i, 'voucher_id': id, 'option_id': option, 'test_done_on': '2025-11-02', 'reported_on': '2025-11-03', 'status': 'Complete',
            'touched_at': '2025-11-03T05:00:00.${i.toString().padLeft(6, '0')}', 'sync_status': 'synced'});
      }
    }
    await batch.commit(noResult: true);
    p.net.on = false;
    var watch = Stopwatch()..start();
    await s.sync(); // offline: this is one _load()
    final load = watch.elapsedMilliseconds;
    expect(s.unusedCount, greaterThanOrEqualTo(1000));
    watch = Stopwatch()..start();
    for (var i = 0; i < 10; i++) {
      // what one build of the Home screen asks for
      s.pending.length;
      s.overdueCount;
      s.doneToday;
      s.doneThisMonth;
      s.unusedCount;
      s.history.length;
    }
    final getters = watch.elapsedMilliseconds / 10;
    // ignore: avoid_print
    print('QA perf, 5000 vouchers on a desktop CPU: _load ${load} ms, one Home build of getters ${getters.toStringAsFixed(1)} ms');
    expect(load, lessThan(1500), reason: '_load() re-reads every table after every action and every sync');
    expect(getters, lessThan(100));
    final v = s.voucher('VCH-25-0001')!;
    watch = Stopwatch()..start();
    expect((await s.lookup('TBS:perf-4999')).error, 'Voucher already used');
    expect(watch.elapsedMilliseconds, lessThan(200));
    expect(v.result, 'Normal');
  });
}
