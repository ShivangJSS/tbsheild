// QA: typed and scanned codes; signing out with work in the queue.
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

  test('lookup: typed codes - short number, small letters, spaces, tbs: prefix - online and offline', () async {
    final v = (await mis.issue('Lookup Anu', mobileNo(17), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}', qr = '${v['qr_payload']}';
    expect(id, matches(RegExp(r'^VCH-\d\d-\d{4}$')));
    expect(qr, startsWith('TBS:'));
    final number = int.parse(id.substring(7));
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    for (final offline in [false, true]) {
      p.net.on = !offline;
      p.net.log.clear();
      for (final typed in [
        id,
        id.toLowerCase(),
        '  $id  ',
        '\t${id.toLowerCase()}\n',
        '$number', // "105"
        number.toString().padLeft(4, '0'), // "0105"
        ' $number ',
        qr,
        'tbs:${qr.substring(4)}',
        'Tbs:${qr.substring(4)}',
        '  $qr\n',
      ]) {
        final check = await s.lookup(typed);
        expect(check.ok, isTrue, reason: '"$typed" ${offline ? 'offline' : 'online'}: ${check.error} ${check.detail}');
        expect(check.voucher!.id, id, reason: '"$typed"');
      }
      expect(p.net.log, isEmpty, reason: 'a voucher on the phone is checked without asking the server');
    }
    p.net.on = true;
  });

  test('lookup: empty and odd input gives a plain "invalid" answer, never an exception', () async {
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    for (final offline in [false, true]) {
      p.net.on = !offline;
      for (final typed in ['', '   ', 'TBS:', 'tbs:', '0', '00000', '99999', 'VCH-26-', '-1', "'; drop table voucher; --", 'x' * 200]) {
        final check = await s.lookup(typed);
        expect(check.ok, isFalse, reason: '"$typed"');
        expect(check.voucher, isNull, reason: '"$typed"');
        expect(check.error, typed.trim().isEmpty || typed.toUpperCase() == 'TBS:' ? 'Enter the voucher number' : offline ? 'Cannot check this voucher now' : isIn(['Invalid voucher', 'Voucher not accepted']), reason: '"$typed"');
        expect(check.detail, isNotNull);
        expect(check.detail, isNot(anyOf(contains('{'), contains('['), contains('null'))), reason: '"$typed" -> ${check.detail}');
      }
    }
    p.net.on = true;
    expect(await p.scalar('select count(*) from voucher'), greaterThan(0));
  });

  test('lookup: nothing typed is answered on the phone, not sent to the server, and not blamed on the connection', () async {
    // DEFECT (minor): lookup('') / lookup('   ') is not caught on the phone (store.dart:225-237): online it costs a server call that
    // answers 422, shown as "Voucher not accepted"; OFFLINE the user is told "Cannot check this voucher now ... Connect to the internet and
    // scan again", which is wrong advice for an empty box. The same happens for 'TBS:' with nothing after it.
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    p.net.on = false;
    final check = await s.lookup('   ');
    p.net.on = true;
    expect(check.error, isNot('Cannot check this voucher now'));
  });

  test('lookup: a number typed in Hindi digits is understood on the phone as it is on the server', () async {
    // DEFECT (minor): the short-number rule on the phone is RegExp(r'^\d{1,4}$') (store.dart:232), which in Dart matches ASCII digits only;
    // the server uses Python str.isdigit()/int() (services/lab.py:25-26), which accept Devanagari, Tamil ... digits. So "१०५" typed on a
    // Hindi number pad finds VCH-yy-0105 when online for a voucher NOT on the phone (through the server) but is "not in this phone's list"
    // for a voucher that IS on the phone when offline. The two sides should apply one rule.
    final v = (await mis.issue('Lookup Hindi', mobileNo(17), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final typed = '${int.parse(id.substring(7))}'.split('').map((d) => String.fromCharCode(0x966 + int.parse(d))).join();
    final p = await phoneFor('ramesh.lab');
    p.net.on = false;
    final check = await p.store.lookup(typed);
    p.net.on = true;
    expect(check.voucher?.id, id, reason: '"$typed" offline: ${check.error}');
  });

  test('lookup: a voucher issued after the last sync is found through the server, saved on the phone, and usable', () async {
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    final v = (await mis.issue('Lookup Bama', mobileNo(17), [['CXR', 'L01']])).first; // issued after the phone synced
    final id = '${v['voucher_id']}';
    expect(s.voucher(id), isNull);
    final check = await s.lookup(' ${id.toLowerCase()} ');
    expect(check.ok, isTrue, reason: '${check.error}');
    expect(s.voucher(id), isNotNull);
    p.net.on = false;
    expect((await s.lookup('${v['qr_payload']}')).ok, isTrue, reason: 'now it is on the phone');
    await s.markTestDone(s.voucher(id)!);
    p.net.on = true;
    await settle(s);
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Report pending');
  });

  test('sign-out with work in the queue, then sign-in: a clean phone, nothing from the earlier session is shown or uploaded', () async {
    final v = (await mis.issue('Signout Chella', mobileNo(17), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', images: [tempJpeg().path]);
    await s.setTest('CXR', false);
    expect(s.waiting, 4);
    await s.logout(); // offline, with work waiting (the screen warns first)
    expect(s.lab, isNull);
    expect(s.waiting, 0);
    expect(s.voucher(id), isNull);
    expect(s.activity, isEmpty);
    expect(s.problems, isEmpty);
    expect(await s.api.hasSession, isFalse);
    await s.sync(); // a sync after sign-out does nothing and does not throw
    expect(p.db, isNull);

    p.net.on = true;
    await p.signIn();
    expect(s.lab, isNotNull);
    expect(s.waiting, 0);
    expect(s.activity, isEmpty);
    expect(s.problems, isEmpty);
    expect(s.doesNow('CXR'), isTrue, reason: 'the switch change was never uploaded; the phone shows the server\'s value');
    expect(s.voucher(id)!.status, VStatus.issued, reason: 'the test was never uploaded; the phone shows the server\'s value');
    expect(s.voucher(id)!.waiting, isFalse);
    expect(s.history.map((x) => x.id), isNot(contains(id)));
    expect(await p.scalar('select count(*) from outbox'), 0);
    expect(await p.scalar('select count(*) from attachment_queue'), 0);
    await settle(s);
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Issued', reason: 'nothing from the earlier session is uploaded later');
    expect(p.net.count('POST', '/lab/sync'), 0);
  });

  test('sign-out while offline, then sign-in: the phone does not keep saying "Offline"', () async {
    // DEFECT (minor): `online` is only ever set inside _sync() (store.dart:369/372). logout() does not reset it (store.dart:100-114) and
    // _afterSignIn() - which has just talked to the server successfully - does not set it either. After an offline spell followed by
    // sign-out / sign-in the Profile screen shows "Offline - working from this phone" until the next timer sync (up to 2 minutes).
    // lastSyncError is likewise not cleared by logout().
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    p.net.on = false;
    await s.sync();
    expect(s.online, isFalse);
    await s.logout();
    p.net.on = true;
    await p.signIn();
    expect(s.online, isTrue);
  });

  test('sign-out while a sync is running: no error is left behind and the next sign-in is clean', () async {
    // DEFECT (minor): logout() (store.dart:100-114) neither waits for nor cancels a sync that is running. The server ends the session, the
    // running sync then gets 401, fails to renew, and inserts 'This phone needs to sign in again' into problems (store.dart:373) AFTER
    // logout() has cleared the list. The stale message is shown on Home right after the user has signed in again.
    final v = (await mis.issue('Signout Devi', mobileNo(17), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    await s.sync();
    p.net.on = true;
    final running = s.sync(); // the upload is on its way ...
    await s.logout(); // ... when the user signs out
    await running;
    expect(s.lab, isNull);
    await p.signIn();
    await settle(s);
    expect(s.problems, isEmpty);
    expect(s.waiting, 0);
    // The upload may or may not have reached the server before the sign-out; either way phone and server must agree.
    final onServer = '${(await mis.call('GET', '/vouchers/$id'))['status']}';
    expect(s.voucher(id)!.status, voucherStatusText[onServer]);
  });

  test('after sign-out the old tokens are gone from the phone and refused by the server', () async {
    final p = await phoneFor('ramesh.lab');
    final oldRefresh = (await p.keys.read(ApiClient.kRefresh))!, oldAccess = (await p.keys.read(ApiClient.kAccess))!;
    await p.store.logout();
    expect(await p.keys.read(ApiClient.kAccess), isNull);
    expect(await p.keys.read(ApiClient.kRefresh), isNull);
    await p.keys.write(ApiClient.kAccess, oldAccess);
    await p.keys.write(ApiClient.kRefresh, oldRefresh);
    await expectLater(p.store.api.lab('GET', '/lab/pending'), throwsA(isA<ApiException>().having((e) => e.status, 'status', 401)));
  });
}
