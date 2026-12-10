// The app's own protections: which addresses are pinned, the rooted-phone check and the app lock.
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:tbshield_lab/data/api_client.dart';
import 'package:tbshield_lab/data/device_signer.dart';
import 'package:tbshield_lab/data/phone_check.dart';
import 'package:tbshield_lab/data/pinned_http.dart';
import 'package:tbshield_lab/widgets/lock_gate.dart';

class FakeUnlocker implements Unlocker {
  FakeUnlocker({this.hasLock = true, this.answer = true});
  bool hasLock, answer;
  int asked = 0;
  @override
  Future<bool> available() async => hasLock;
  @override
  Future<bool> ask() async {
    asked++;
    return answer;
  }
}

void main() {
  testWidgets('phone key: an app updated from 1.2 has no key yet, which asks for a fresh sign-in and is not a fault', (t) async {
    const channel = MethodChannel('org.reach.tbshield/keystore');
    t.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'sign') throw PlatformException(code: 'no_key');
      return null;
    });
    await expectLater(const KeystoreSigner().sign('ramesh.lab', [1, 2, 3]),
        throwsA(isA<ApiException>().having((e) => e.status, 'status', 401).having((e) => e.code, 'code', 'device_key_missing')));
    t.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async => throw PlatformException(code: 'keystore'));
    await expectLater(const KeystoreSigner().sign('ramesh.lab', [1, 2, 3]), throwsA(isA<PlatformException>()));
    t.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
  });

  test('pinning: the real server is pinned, a local test server is not', () {
    expect(shouldPin('https://istage.indevconsultancy.com/tbshield/api/v1'), isTrue);
    expect(shouldPin('http://127.0.0.1:8001/api/v1'), isFalse);
    expect(shouldPin('http://10.0.2.2:8001/api/v1'), isFalse);
    expect(shouldPin('https://localhost:8443/api/v1'), isFalse);
  });

  test('pinning: an unencrypted address that is not this machine is refused', () async {
    await expectLater(clientFor('http://example.org/api/v1'), throwsStateError);
    expect(await clientFor('http://127.0.0.1:8001/api/v1'), isNull);
  });

  test('pinning: the bundled authorities are two certificates and nothing else', () {
    final pem = File(pinnedRoots).readAsStringSync();
    expect('-----BEGIN CERTIFICATE-----'.allMatches(pem).length, 2);
    expect(() => pinnedClientFrom(pem.codeUnits), returnsNormally);
  });

  test('rooted phone: a known sign is found, a clean phone is not flagged, a fault is not a sign', () async {
    expect(await looksRooted(exists: (p) async => p == '/data/adb/magisk'), isTrue);
    expect(await looksRooted(exists: (p) async => false), isFalse);
    expect(await looksRooted(exists: (p) async => throw const FileSystemException('denied')), isFalse);
  });

  Future<LockGateState> pump(WidgetTester t, Unlocker u, DateTime Function() now, {bool rooted = false, Future<void> Function()? out}) async {
    await t.pumpWidget(MaterialApp(home: LockGate(unlocker: u, now: now, rooted: rooted, onSignOut: out ?? () async {}, child: const Scaffold(body: Text('PATIENT LIST')))));
    await t.pump();
    return t.state<LockGateState>(find.byType(LockGate));
  }

  testWidgets('lock: after 5 minutes without use the screen is covered until the phone lock is passed', (t) async {
    var now = DateTime(2026, 12, 5, 10);
    final u = FakeUnlocker();
    final s = await pump(t, u, () => now);
    expect(find.text('PATIENT LIST'), findsOneWidget);
    now = now.add(const Duration(minutes: 4, seconds: 59));
    s.check();
    await t.pump();
    expect(find.text('PATIENT LIST'), findsOneWidget);
    now = now.add(const Duration(seconds: 1));
    s.check();
    await t.pump();
    expect(find.text('PATIENT LIST'), findsNothing, reason: 'nothing of the screen behind is shown');
    expect(find.text('TB Shield is locked'), findsOneWidget);
    u.answer = false;
    await t.tap(find.text('Unlock'));
    await t.pump();
    expect(find.text('TB Shield is locked'), findsOneWidget, reason: 'a failed or cancelled prompt keeps it locked');
    u.answer = true;
    await t.tap(find.text('Unlock'));
    await t.pump();
    expect(find.text('PATIENT LIST'), findsOneWidget);
    expect(u.asked, 2);
  });

  testWidgets('lock: a touch counts as use', (t) async {
    var now = DateTime(2026, 12, 5, 10);
    final s = await pump(t, FakeUnlocker(), () => now);
    now = now.add(const Duration(minutes: 4));
    await t.tap(find.text('PATIENT LIST'));
    now = now.add(const Duration(minutes: 4));
    s.check();
    await t.pump();
    expect(find.text('PATIENT LIST'), findsOneWidget);
  });

  testWidgets('lock: sign out is offered on the lock screen', (t) async {
    var now = DateTime(2026, 12, 5, 10);
    var out = 0;
    final s = await pump(t, FakeUnlocker(), () => now, out: () async => out++);
    now = now.add(const Duration(minutes: 6));
    s.check();
    await t.pump();
    await t.tap(find.text('Sign out'));
    expect(out, 1);
  });

  testWidgets('lock: a phone with no screen lock is warned and not locked out', (t) async {
    var now = DateTime(2026, 12, 5, 10);
    final s = await pump(t, FakeUnlocker(hasLock: false), () => now);
    expect(find.textContaining('no screen lock'), findsOneWidget);
    now = now.add(const Duration(hours: 1));
    s.check();
    await t.pump();
    expect(find.text('PATIENT LIST'), findsOneWidget);
  });

  testWidgets('rooted phone: the user is warned and can still work', (t) async {
    await pump(t, FakeUnlocker(), DateTime.now, rooted: true);
    expect(find.textContaining('appears to be rooted'), findsOneWidget);
    expect(find.text('PATIENT LIST'), findsOneWidget);
  });
}
