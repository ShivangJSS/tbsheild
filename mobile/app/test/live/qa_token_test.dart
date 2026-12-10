// QA: access token and refresh token running out or being lost.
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

  test('token: an invalid access token is renewed once and the call succeeds', () async {
    final v = (await mis.issue('Token Anbu', mobileNo(12), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    final oldRefresh = await p.keys.read(ApiClient.kRefresh);
    await p.keys.write(ApiClient.kAccess, 'not-a-token');
    await s.markTestDone(s.voucher(id)!);
    await settle(s);
    expect(s.problems, isEmpty);
    expect(s.waiting, 0);
    expect(s.online, isTrue);
    expect(p.net.count('POST', '/auth/refresh'), 1, reason: 'one renewal, not one per request');
    expect(await p.keys.read(ApiClient.kRefresh), isNot(oldRefresh), reason: 'the rotated refresh token is stored');
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Report pending');
  });

  test('token: with an invalid refresh token the user is told once, nothing queued is lost, and signing in again uploads it', () async {
    final v = (await mis.issue('Token Bhavani', mobileNo(12), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    await p.keys.write(ApiClient.kAccess, 'not-a-token');
    await p.keys.write(ApiClient.kRefresh, 'not-a-refresh-token');
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal');
    await s.sync();
    expect(s.needsSignIn, isTrue, reason: 'the user must be told (banner with a Sign in button)');
    expect(s.problems, isEmpty);
    expect(s.waiting, 2, reason: 'the queued work stays on the phone');
    expect(s.lab, isNotNull);
    expect(s.voucher(id)!.status, VStatus.used);
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Issued');

    // Signing in again on the same store (no sign-out, so no wipe) keeps the queue and uploads it.
    await s.signInAgain(newPassword);
    expect(s.needsSignIn, isFalse);
    await settle(s);
    expect(s.waiting, 0);
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Used');
  });

  test('token: the "sign in again" problem is not repeated on every sync', () async {
    // DEFECT: _sync() inserts a new 'This phone needs to sign in again' line into problems on EVERY failed sync (store.dart:373).
    // sync() runs every 2 minutes, on every app resume and after every action, and the banner's OK button itself calls store.sync()
    // (widgets/common.dart:358) - so pressing OK removes one line and immediately adds another: the banner can never be dismissed,
    // and the list grows without bound.
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    await p.keys.write(ApiClient.kAccess, 'not-a-token');
    await p.keys.write(ApiClient.kRefresh, 'not-a-refresh-token');
    await s.sync();
    await s.sync();
    await s.sync();
    expect(s.needsSignIn, isTrue);
    expect(s.problems, isEmpty, reason: 'fixed: one banner state, not a new line per sync');
  });

  test('token: two calls that find the access token expired at the same moment do not end the session', () async {
    // Not single-flight: ApiClient._refresh() (api_client.dart:108) is called by each request on its own, so a sync and a voucher check
    // running together both send the SAME refresh token. Against the server as it was until 24 Nov 23:22 this ended the session (the
    // second use of the token was treated as theft). The server now accepts the just-replaced token for a short grace period, so the
    // session survives; the phone still sends two renewals where one is enough (printed below, not asserted).
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    await p.keys.write(ApiClient.kAccess, 'not-a-token');
    await Future.wait([s.sync(), s.lookup('VCH-26-9998')]); // the timer's sync and a typed code the phone does not know
    await s.sync();
    Object? after;
    try {
      await s.api.lab('GET', '/lab/pending');
    } catch (e) {
      after = e;
    }
    // ignore: avoid_print
    print('QA note: renewals sent for two simultaneous calls: ${p.net.count('POST', '/auth/refresh')} (one would be enough)');
    expect({'problems': s.problems, 'next call': after?.toString()}, {'problems': isEmpty, 'next call': isNull}, reason: 'the session must still be valid');
  });

  test('token: a renewal whose reply is lost on a bad connection does not end the session', () async {
    // Passes now. Against the server as it was until 24 Nov 23:22 this failed: the reply to POST /auth/refresh was lost, the phone kept
    // the old refresh token (api_client.dart:108-115), and its next renewal was treated as a stolen token and ended the session.
    // The server now accepts the just-replaced token once more within a grace period (routers/auth.py refresh()). If the phone is offline
    // for longer than that grace period between the lost reply and its next renewal, the session is still lost - see the report.
    final v = (await mis.issue('Token Chandra', mobileNo(12), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    await p.keys.write(ApiClient.kAccess, 'not-a-token');
    p.net.loseNextReply('POST', '/auth/refresh');
    await s.markTestDone(s.voucher(id)!);
    await s.sync(); // renewal reached the server; the reply did not reach the phone
    expect(s.waiting, 1);
    await s.sync(); // connection is fine again
    await s.sync();
    expect(s.problems, isEmpty, reason: 'one dropped reply must not cost the session');
    expect(s.waiting, 0);
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Report pending');
  });

  test('token: a renewal whose reply is lost, followed by half a minute without a connection, does not end the session', () async {
    // DEFECT (app + server together): the server forgives a re-used refresh token for only 20 seconds (routers/auth.py
    // REFRESH_GRACE_SECONDS). A reply is lost exactly when the connection is bad, and then the phone is typically offline for longer than
    // that. Its next renewal still presents the old token (the phone has no other: api_client.dart:108-115) and the server ends the
    // session. The work in the queue is kept, but the Home banner says "sign in again" and the only way the screens offer to reach the
    // sign-in screen is Sign out (home_screen.dart:641-657), which wipes the queue ("Sign out and lose them").
    final v = (await mis.issue('Token Deepa', mobileNo(12), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    await p.keys.write(ApiClient.kAccess, 'not-a-token');
    p.net.loseNextReply('POST', '/auth/refresh');
    await s.markTestDone(s.voucher(id)!);
    await s.sync(); // the renewal reached the server; the reply did not reach the phone
    p.net.on = false;
    await Future<void>.delayed(const Duration(seconds: 25)); // no signal for a while
    p.net.on = true;
    await s.sync();
    await s.sync();
    expect({'problems': s.problems.toSet(), 'waiting': s.waiting, 'on the server': (await mis.call('GET', '/vouchers/$id'))['status']}, {'problems': isEmpty, 'waiting': 0, 'on the server': 'Report pending'});
  }, timeout: const Timeout(Duration(minutes: 2)));

  test('token: a phone used by one lab user can be used by another after sign-out', () async {
    // DEFECT (or a rule the product owner must confirm): the device id and key are kept across sign-out (api_client.dart:126 forget()),
    // and /devices/register refuses a device id that belongs to another user (routers/lab.py:52-53, 409 device_refused). So once ramesh.lab
    // has used a phone, no other lab user can ever sign in on it (blocking the phone in the MIS does not help: a revoked device is refused too).
    // Also: signIn() has already stored the new user's tokens when registerDevice fails (store.dart:74 then :90), so a live session is left
    // on the phone although the user sees an error.
    final p = await phoneFor('ramesh.lab');
    await p.store.logout();
    final other = Phone('divya.lab');
    other.keys.map.addAll(p.keys.map); // the same physical phone: same secure storage (device id + key), no session
    Object? error;
    try {
      await other.signIn();
    } catch (e) {
      error = e;
    }
    final code = error is ApiException ? error.code : error?.toString();
    expect({'sign-in error': code, 'session left on the phone after the error': error != null && await other.keys.read(ApiClient.kRefresh) != null},
        {'sign-in error': isNull, 'session left on the phone after the error': false}, reason: 'the next lab user should be able to sign in on the same phone');
    if (error == null) await other.store.logout();
  });
}
