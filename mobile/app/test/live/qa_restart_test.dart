// QA: the app is closed and opened again with work still in the upload queue.
import 'package:flutter_test/flutter_test.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';
import 'package:tbshield_lab/data/api_client.dart';
import 'package:tbshield_lab/data/store.dart';

import 'qa_support_test.dart';

void main() {
  sqfliteFfiInit();
  final mis = Mis();
  setUpAll(() async {
    await needServer();
    await mis.signIn('priya.s');
  });

  test('restart: work done offline survives closing the app and is uploaded exactly once', () async {
    final v = (await mis.issue('Restart Meena', mobileNo(11), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    var s = p.store;
    p.net.on = false;
    final image = tempJpeg();
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', remarks: 'Entered before the restart', images: [image.path]);
    expect(s.waiting, 3);

    s = await p.restart(); // still offline
    expect(s.lab, isNotNull, reason: 'a signed-in phone opens on the dashboard without a connection');
    expect(s.waiting, 3, reason: 'the queue is in the database, not in memory');
    expect(s.voucher(id)!.status, VStatus.used);
    expect(s.voucher(id)!.waiting, isTrue);
    expect(s.voucher(id)!.result, 'Normal');
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Issued');

    p.net.on = true;
    await settle(s);
    expect(s.waiting, 0);
    expect(s.problems, isEmpty);
    expect(s.voucher(id)!.resultId, isNotNull);
    final onServer = (await mis.resultOf(id))!;
    expect(onServer['result'], 'Normal');
    final detail = await mis.call('GET', '/results/${s.voucher(id)!.resultId}');
    expect(detail['remarks'], 'Entered before the restart');
    expect((detail['attachments'] as List).length, 1);
    final messages = await mis.call('GET', '/messages?beneficiary=${v['beneficiary_id']}');
    expect((messages['items'] as List).where((m) => m['template_id'] == 'result_shared').length, 1, reason: 'uploaded exactly once');

    s = await p.restart(); // a second restart must not send anything again
    await settle(s);
    expect(p.net.count('POST', '/lab/sync'), 1, reason: 'one upload in total');
    expect(await p.scalar('select count(*) from outbox'), 0);
  });

  test('restart: the reply to an upload is lost, the app is closed; after the restart the work is on the server once and the phone agrees', () async {
    final v = (await mis.issue('Restart Nila', mobileNo(11), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    var s = p.store;
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal');
    p.net.on = true;
    p.net.loseNextReply('POST', '/lab/sync');
    await s.sync();
    expect(s.waiting, 2, reason: 'no reply, so the phone must keep the work');
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Used', reason: 'the server did receive it');

    s = await p.restart();
    await settle(s);
    expect(s.waiting, 0);
    expect(s.problems, isEmpty);
    expect(s.voucher(id)!.status, VStatus.used);
    expect(s.voucher(id)!.resultId, isNotNull, reason: 'the phone learns the server id of the result');
    final messages = await mis.call('GET', '/messages?beneficiary=${v['beneficiary_id']}');
    expect((messages['items'] as List).where((m) => m['template_id'] == 'result_shared').length, 1);
  });

  test('restore: a phone that is not signed in, or whose database cannot be opened, stays on the sign-in screen without an error', () async {
    final fresh = Phone('ramesh.lab');
    await fresh.store.restore();
    expect(fresh.store.lab, isNull);

    final p = await phoneFor('ramesh.lab');
    await p.store.sync();
    p.store.dispose();
    await p.db?.close();
    p.db = null;
    p.failOpen = true; // the database key is gone
    p.newStore();
    await p.store.restore(); // must not throw
    expect(p.store.lab, isNull);
    await p.store.sync(); // and a sync with no database is a no-op
    p.failOpen = false;
    await p.signIn(); // signing in again works
    expect(p.store.lab, isNotNull);
  });

  test('restore: an expired access token at start-up is renewed quietly', () async {
    final p = await phoneFor('ramesh.lab');
    await p.keys.write(ApiClient.kAccess, 'not-a-token');
    final s = await p.restart();
    expect(s.lab, isNotNull);
    await settle(s);
    expect(s.problems, isEmpty);
    expect(s.online, isTrue);
    expect(await p.keys.read(ApiClient.kAccess), isNot('not-a-token'));
  });

  test('restart: something the server refused is still shown to the user after the app is opened again', () async {
    // DEFECT: LabStore.problems lives only in memory (store.dart:49, filled in _push at store.dart:400). The refused action stays in the
    // outbox as state 'failed' with its error text, but restore()/_load() never reads those rows back. If the app is closed (or killed by
    // Android) before the user has read the banner, the user is never told that the test they recorded was refused by the server.
    final v = (await mis.issue('Restart Oviya', mobileNo(11), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    var s = p.store;
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    await mis.call('POST', '/vouchers/$id/cancel', {'reason': 'Issued by mistake'});
    p.net.on = true;
    await settle(s);
    expect(s.problems, isNotEmpty);
    expect(await p.scalar("select count(*) from outbox where state = 'failed'"), 1);

    s = await p.restart();
    await settle(s);
    expect(s.problems, isNotEmpty, reason: 'the refusal was never acknowledged by the user; it must still be shown after a restart');
  });
}
