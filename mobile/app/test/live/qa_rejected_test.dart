// QA: the server refuses work that was done on the phone while offline. Afterwards the phone must agree with the server, and the user must be told.
import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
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

  test('rejected: voucher cancelled by the coordinator while the phone had a test, a report and an image queued', () async {
    final v = (await mis.issue('Reject Aruna', mobileNo(13), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', images: [tempJpeg().path]);
    expect(s.waiting, 3);
    await mis.call('POST', '/vouchers/$id/cancel', {'reason': 'Issued by mistake'});
    p.net.on = true;
    await settle(s);

    // the server
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Cancelled');
    expect(await mis.resultOf(id), isNull);
    // the phone agrees
    final after = s.voucher(id)!;
    expect(after.status, VStatus.cancelled);
    expect(after.result, isNull);
    expect(after.waiting, isFalse);
    expect(s.history.map((x) => x.id), isNot(contains(id)));
    expect(s.pending.map((x) => x.id), isNot(contains(id)));
    expect(s.waiting, 0, reason: 'nothing may stay "waiting to upload" for ever');
    expect(await p.scalar('select count(*) from lab_result where voucher_id = \'$id\''), 0);
    expect(await p.scalar("select count(*) from attachment_queue where sync_status = 'pending'"), 0);
    // the user is told, with the voucher number and the reason
    expect(s.problems, isNotEmpty);
    expect(s.problems.every((x) => x.contains(id) && x.contains('cancelled')), isTrue, reason: '${s.problems}');
    expect((await s.lookup(id)).error, 'Voucher cancelled');
  });

  test('rejected: one refused voucher gives the user one message, not one per queued step', () async {
    // DEFECT (minor): test_done and submit_result for the same cancelled voucher are refused separately and _push() adds a problem line for
    // each (store.dart:400), so the user must press OK twice on identical text for one voucher. The Home banner shows only problems.first,
    // so the second identical line looks like the first OK did not work.
    final v = (await mis.issue('Reject Bala', mobileNo(13), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal');
    await mis.call('POST', '/vouchers/$id/cancel', {'reason': 'Issued by mistake'});
    p.net.on = true;
    await settle(s);
    expect(s.problems.where((x) => x.contains(id)).length, 1);
  });

  test('rejected: voucher moved to another lab while the phone had work queued for it', () async {
    final v = (await mis.issue('Reject Chitra', mobileNo(13), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', images: [tempJpeg().path]);
    await mis.call('POST', '/vouchers/$id/change-lab', {'lab_id': 'L06'});
    p.net.on = true;
    await settle(s);

    final onServer = await mis.call('GET', '/vouchers/$id');
    expect(onServer['status'], 'Issued');
    expect(await mis.resultOf(id), isNull);
    expect(s.voucher(id), isNull, reason: 'the voucher is no longer this lab\'s');
    expect(s.history.map((x) => x.id), isNot(contains(id)));
    expect(s.waiting, 0);
    expect(s.problems, isNotEmpty);
    expect(s.problems.first, contains(id));
    expect(s.problems.first, contains('works only there'));
    expect((await s.lookup(id)).error, 'Voucher is for another lab');
  });

  test('rejected: a test done on the phone with tomorrow\'s date (phone clock or time zone ahead of India) is refused and the phone goes back to "unused"', () async {
    final v = (await mis.issue('Reject Deepa', mobileNo(13), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    // what the phone would have written if its calendar date were one day ahead of the server's India date
    final tomorrow = isoDate(DateTime.now().add(const Duration(days: 2)));
    await p.db!.update('outbox', {'payload_json': jsonEncode({'test_done_on': tomorrow})}, where: 'ref_id = ?', whereArgs: [id]);
    p.net.on = true;
    await settle(s);
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Issued');
    expect(s.voucher(id)!.status, VStatus.issued);
    expect(s.problems.single, contains('future'));
    expect(s.waiting, 0);
  });

  test('rejected + lost reply: a refusal whose reply was lost is still reported and the phone ends up in step with the server', () async {
    // DEFECT: when the reply to POST /lab/sync is lost, the retry gets outcome 'Duplicate' for every action. _push() treats every
    // non-'Rejected' outcome as accepted (store.dart:398-405): it deletes the outbox row and reports nothing - even when the server says
    // first_outcome = 'Rejected' and repeats the message. The user is never told that the test they recorded was refused; the voucher just
    // silently goes back to "unused" (or to whatever the server holds).
    // History of this test: against the server as it was until 24 Nov 23:22 the phone ALSO stayed out of step for ever (phone "Report
    // pending", server "Issued", nothing shown), because a Duplicate row carried no 'voucher'. The server now sends the voucher with a
    // Duplicate (routers/lab.py sync_up), so the phone's copy is corrected; the missing message is the app's part and is still open.
    final v = (await mis.issue('Reject Eswari', mobileNo(13), [['IGRA', 'L02']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('divya.lab');
    final s = p.store;
    addTearDown(() => admin.call('PUT', '/labs/L02/tests/IGRA', {'doing_now': true}));
    // As in real use, the voucher was issued a while before the phone's last sync (the download overlaps by 2 seconds).
    await Future<void>.delayed(const Duration(seconds: 4));
    await settle(s);
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!); // the phone is offline and does not know yet that ...
    await admin.call('PUT', '/labs/L02/tests/IGRA', {'doing_now': false}); // ... the Super Admin switched IGRA off at this lab
    p.net.on = true;
    p.net.loseNextReply('POST', '/lab/sync'); // the upload reaches the server (which refuses it); the reply is lost
    await s.sync();
    await settle(s);

    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Issued', reason: 'the server refused the test');
    expect(s.waiting, 0);
    expect({'user told': s.problems.isNotEmpty, 'status on the phone': s.voucher(id)!.status, 'in Pending reports': s.pending.any((x) => x.id == id), 'in History': s.history.any((x) => x.id == id)},
        {'user told': true, 'status on the phone': VStatus.issued, 'in Pending reports': false, 'in History': false});
  });

  test('rejected (reply not lost): a test done offline after the Super Admin switched the test off is refused, reported, and the phone is in step', () async {
    final v = (await mis.issue('Reject Fathima', mobileNo(13), [['IGRA', 'L02']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('divya.lab');
    final s = p.store;
    addTearDown(() => admin.call('PUT', '/labs/L02/tests/IGRA', {'doing_now': true}));
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    await admin.call('PUT', '/labs/L02/tests/IGRA', {'doing_now': false});
    p.net.on = true;
    await settle(s);
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Issued');
    expect(s.voucher(id)!.status, VStatus.issued);
    expect(s.problems.single, contains('switched'));
    expect(s.doesNow('IGRA'), isFalse);
    expect(s.waiting, 0);
  });

  test('upload: a server reply that leaves one action out does not make the phone send the same batch in an endless loop', () async {
    // DEFECT (robustness): _push() loops `while (true)` until no outbox row is 'pending' (store.dart:388-390). A row the reply does not
    // mention stays 'pending', so the same batch is sent again at once, without limit or pause, for as long as the reply stays incomplete.
    // The `attempts` column of the outbox is never used. (Simulated here by removing one entry from a real reply; the real server answers
    // every action today, so this needs a server fault or a version mismatch to happen.)
    final v = (await mis.issue('Reject Gowri', mobileNo(13), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal');
    p.net.on = true;
    p.net.hook = (req, forward) {
      if (req.method != 'POST' || !req.url.path.endsWith('/lab/sync')) return null;
      return () async {
        final r = await http.Response.fromStream(await forward());
        final body = jsonDecode(r.body) as Map<String, dynamic>;
        (body['results'] as List).removeLast();
        return http.StreamedResponse(Stream.value(utf8.encode(jsonEncode(body))), r.statusCode, headers: {'content-type': 'application/json'});
      }();
    };
    var ended = true;
    await s.sync().timeout(const Duration(seconds: 4), onTimeout: () => ended = false);
    final sent = p.net.count('POST', '/lab/sync');
    p.net.hook = null; // let the loop end
    await s.sync();
    expect(ended, isTrue, reason: 'sync() did not return in 4 seconds; it sent POST /lab/sync $sent times');
    expect(sent, lessThanOrEqualTo(2));
  });
}
