// The app's data layer talking to a real TB Shield server (started by backend/scripts/app_live_test.sh on the TEST database).
// The phone side is real: SQLite database, upload queue, Ed25519-signed requests. Only the screen is missing.
//
//   API_BASE=http://127.0.0.1:8001/api/v1 flutter test test/live
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:sqflite_common_ffi/sqflite_ffi.dart';
import 'package:tbshield_lab/data/api_client.dart';
import 'package:tbshield_lab/data/store.dart';

final base = Platform.environment['API_BASE'] ?? 'http://127.0.0.1:8001/api/v1';
const seedPassword = 'Test-only-password-1', newPassword = 'Maroon-Lantern-22';     // test-only values, as in backend/tests/conftest.py

/// A coordinator using the web MIS (cookies + CSRF header), to issue vouchers and read what the lab did.
class Mis {
  final _c = http.Client();
  final _cookies = <String, String>{};
  String _csrf = '';
  Future<dynamic> call(String method, String path, [Object? body]) async {
    final req = http.Request(method, Uri.parse(base + path))
      ..headers.addAll({'Content-Type': 'application/json', 'Cookie': _cookies.entries.map((e) => '${e.key}=${e.value}').join('; '), 'X-CSRF-Token': _csrf});
    if (body != null) req.body = jsonEncode(body);
    final r = await http.Response.fromStream(await _c.send(req));
    for (final m in RegExp(r'(tbs_[a-z]+)=([^;,\s]+)').allMatches(r.headers['set-cookie'] ?? '')) {
      _cookies[m.group(1)!] = m.group(2)!;
    }
    final out = r.body.isEmpty ? null : jsonDecode(r.body);
    if (out is Map && out['csrf_token'] != null) _csrf = '${out['csrf_token']}';
    if (r.statusCode >= 400) throw StateError('$method $path -> ${r.statusCode} ${r.body}');
    return out;
  }

  Future<void> signIn(String username) async {
    try {
      final out = await call('POST', '/auth/login', {'username': username, 'password': seedPassword});
      if (out['user']['must_change_password'] == true) await call('POST', '/auth/change-password', {'current_password': seedPassword, 'new_password': newPassword});
    } on StateError {
      await call('POST', '/auth/login', {'username': username, 'password': newPassword});
    }
  }

  /// Registers a new person and issues vouchers; returns the vouchers as the server describes them.
  Future<List<Map<String, dynamic>>> issue(String name, String mobile, List<List<String>> testAtLab) async {
    final b = await call('POST', '/beneficiaries', {'facility_id': 'F01', 'name': name, 'age': 40, 'gender': 'F', 'mobile': mobile, 'ben_type': 'HHC', 'consent_given': true});
    final out = await call('POST', '/beneficiaries/${b['beneficiary_id']}/vouchers', {'advised_by': 'Dr. Priya Raman', 'items': [for (final x in testAtLab) {'test_id': x[0], 'lab_id': x[1]}]});
    return (out['vouchers'] as List).cast<Map<String, dynamic>>();
  }
}

/// A phone: its own keys and its own (in-memory) database.
Future<LabStore> phone(String username, {http.Client? client}) async {
  final keys = MemoryStore();
  Database? db;
  final s = LabStore(
    api: ApiClient(base: base, keys: keys, client: client),
    openDb: () async {
      if (db != null && db!.isOpen) return db!;
      db = await databaseFactoryFfi.openDatabase(inMemoryDatabasePath, options: OpenDatabaseOptions(singleInstance: false, onConfigure: (d) => d.execute('PRAGMA foreign_keys = ON')));
      for (final sql in schemaStatements(File('assets/db/schema.sql').readAsStringSync())) {
        await db!.execute(sql);
      }
      return db!;
    },
    wipeDb: () async => db = null,
  );
  try {
    if (await s.signIn(username, seedPassword) == SignIn.mustChangePassword) await s.changePassword(newPassword);
  } on ApiException catch (e) {
    if (e.status != 401) rethrow;
    await s.signIn(username, newPassword);        // this user changed the password earlier in the run
  }
  return s;
}

/// A network that can be switched off, to test working offline.
class Switchable extends http.BaseClient {
  final _inner = http.Client();
  bool on = true;
  int requests = 0;
  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) {
    if (!on) throw const SocketException('network is off');
    requests++;
    return _inner.send(request);
  }
}

var _n = 0;
String mobile() => '98407${(60000 + ++_n).toString()}';
Future<void> settle(LabStore s) async {
  await s.sync();
  await s.sync();
  expect(s.lastSyncError, isNull, reason: 'the sync must not hit an unexpected fault');
}

void main() {
  sqfliteFfiInit();
  final mis = Mis();
  setUpAll(() async {
    final ok = await http.get(Uri.parse('$base/health')).then((r) => r.statusCode == 200).catchError((_) => false);
    if (!ok) fail('No TB Shield server at $base. Start it with backend/scripts/app_live_test.sh');
    await mis.signIn('priya.s');
  });

  test('sign-in is refused for a wrong password and for a web-only account', () async {
    final api = ApiClient(base: base, keys: MemoryStore());
    await expectLater(api.login('ramesh.lab', 'wrong-password-1'), throwsA(isA<ApiException>().having((e) => e.status, 'status', 401)));
    await expectLater(api.login('priya.s', newPassword), throwsA(isA<ApiException>().having((e) => e.code, 'code', 'wrong_app')));
  });

  test('a signed-in phone that is not registered cannot use the lab endpoints', () async {
    final keys = MemoryStore();
    final api = ApiClient(base: base, keys: keys);
    await phone('ramesh.lab');                                       // makes sure the password is the new one
    await api.login('ramesh.lab', newPassword);                      // signed in, but registerDevice was never called
    await expectLater(api.lab('GET', '/lab/pending'), throwsA(isA<ApiException>().having((e) => e.code, 'code', 'device_not_verified')));
  });

  test('first sync brings this lab\'s vouchers only, without personal details the lab should not see', () async {
    final issued = await mis.issue('Asha Devi', mobile(), [['CXR', 'L01'], ['IGRA', 'L02']]);
    final s = await phone('ramesh.lab');
    expect(s.lab!.name, 'Anna Nagar Imaging Centre');
    expect(tests.keys, ['CXR']);
    final mine = s.voucher('${issued[0]['voucher_id']}')!;
    expect(mine.ben.name, 'Asha Devi');
    expect(mine.ben.maskedMobile, isNot(contains('98407')));        // only the last four digits reach the phone
    expect(s.voucher('${issued[1]['voucher_id']}'), isNull);         // the IGRA voucher is for another lab
    expect((await s.lookup('${issued[0]['qr_payload']}')).ok, isTrue);
    final other = await s.lookup('${issued[1]['qr_payload']}');     // not on the phone: the server is asked
    expect(other.error, 'Voucher is for another lab');
    expect(other.detail, contains('Chennai Diagnostics'));
    expect(other.voucher, isNull);
    expect((await s.lookup('https://example.com/promo')).error, 'Invalid voucher');
  });

  test('scan, test done, report and correction reach the server and the MIS', () async {
    final v = (await mis.issue('Bala Kumar', mobile(), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final s = await phone('ramesh.lab');
    await s.markTestDone(s.voucher(id)!);
    await settle(s);
    expect(s.voucher(id)!.status, VStatus.reportPending);
    expect(s.pending.map((x) => x.id), contains(id));
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Report pending');
    expect((await s.lookup(id)).error, 'Voucher already used');

    await s.submitResult(s.voucher(id)!, 'Normal', remarks: 'Clear lung fields');
    await settle(s);
    final done = s.voucher(id)!;
    expect(done.status, VStatus.used);
    expect(done.historyStatus, HStatus.complete);
    expect(done.resultId, isNotNull);
    expect(s.history.first.id, id);
    expect(s.waiting, 0);
    final onServer = await mis.call('GET', '/results/${done.resultId}');
    expect(onServer['result'], 'Normal');
    expect(onServer['status'], 'Complete');
    expect(onServer['remarks'], 'Clear lung fields');

    await s.correctResult(s.voucher(id)!, 'Abnormal – other findings', 'Wrong film read');
    await settle(s);
    expect(s.voucher(id)!.historyStatus, HStatus.edited);
    expect(s.voucher(id)!.corrections.single, contains('Wrong film read'));
    final edited = await mis.call('GET', '/results/${done.resultId}');
    expect(edited['status'], 'Edited');
    expect(edited['corrections'][0]['from'], 'Normal');
    expect(s.problems, isEmpty);
  });

  test('work done offline is kept on the phone and uploaded once when the connection returns', () async {
    final v = (await mis.issue('Chitra Lakshmi', mobile(), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final net = Switchable();
    final s = await phone('ramesh.lab', client: net);
    net.on = false;                                                  // no network from here
    final check = await s.lookup('${v['qr_payload']}');
    expect(check.ok, isTrue, reason: 'a voucher for this lab can be checked without a connection');
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal');
    await s.sync();
    expect(s.online, isFalse);
    expect(s.waiting, 2);
    expect(s.voucher(id)!.status, VStatus.used);
    expect(s.voucher(id)!.waiting, isTrue);
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Issued', reason: 'the server has not heard yet');
    final unknown = await s.lookup('VCH-26-9999');
    expect(unknown.error, 'Cannot check this voucher now');

    net.on = true;                                                   // back online
    await settle(s);
    expect(s.online, isTrue);
    expect(s.waiting, 0);
    expect(s.voucher(id)!.waiting, isFalse);
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Used');
    final messages = await mis.call('GET', '/messages?beneficiary=${v['beneficiary_id']}');
    expect((messages['items'] as List).where((m) => m['template_id'] == 'result_shared').length, 1, reason: 'the report message is queued exactly once');
  });

  test('two phones at one lab: the second is told the voucher is already used and ends up in step', () async {
    final v = (await mis.issue('Devi Priya', mobile(), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final a = await phone('ramesh.lab'), netB = Switchable();
    final b = await phone('ramesh.lab', client: netB);
    netB.on = false;
    await b.markTestDone(b.voucher(id)!);                            // phone B works offline
    await a.markTestDone(a.voucher(id)!);                            // phone A does the same person and uploads first
    await a.submitResult(a.voucher(id)!, 'Normal');
    await settle(a);
    netB.on = true;
    await settle(b);
    expect(b.problems.first, contains('can be used only once'));
    expect(b.voucher(id)!.status, VStatus.used);                     // B now shows what the server holds
    expect(b.voucher(id)!.result, 'Normal');
    expect(b.waiting, 0);
    final results = await mis.call('GET', '/results?facility=F01&size=200');
    expect((results['items'] as List).where((r) => r['voucher_id'] == id).length, 1);
  });

  test('a voucher moved to another lab disappears from the phone; a switched-off test is refused and syncs', () async {
    final v = (await mis.issue('Eswari Raj', mobile(), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final s = await phone('ramesh.lab');
    expect(s.voucher(id), isNotNull);
    await mis.call('POST', '/vouchers/$id/change-lab', {'lab_id': 'L06'});
    await settle(s);
    expect(s.voucher(id), isNull);
    expect((await s.lookup(id)).error, 'Voucher is for another lab');

    final w = (await mis.issue('Fathima Banu', mobile(), [['CXR', 'L01']])).first;
    await settle(s);
    await s.setTest('CXR', false);
    await settle(s);
    expect(s.doesNow('CXR'), isFalse);
    expect((await s.lookup('${w['voucher_id']}')).error, 'CXR is switched off');
    final labs = await mis.call('GET', '/labs/available?test=CXR&facility=F01');
    expect((labs as List).map((l) => l['lab_id']), isNot(contains('L01')));
    await s.setTest('CXR', true);
    await settle(s);
    expect((await s.lookup('${w['voucher_id']}')).ok, isTrue);
  });

  test('an X-ray image attached on the phone is uploaded and can be opened in the MIS', () async {
    final v = (await mis.issue('Gowri Shankar', mobile(), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final s = await phone('ramesh.lab');
    final file = File('${Directory.systemTemp.path}/tbshield-test-${DateTime.now().microsecondsSinceEpoch}.jpg')..writeAsBytesSync([0xFF, 0xD8, 0xFF, 0xE0, ...List.filled(4000, 7), 0xFF, 0xD9]);
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', images: [file.path]);
    await settle(s);
    expect(s.waiting, 0);
    expect(s.problems, isEmpty);
    final detail = await mis.call('GET', '/results/${s.voucher(id)!.resultId}');
    expect((detail['attachments'] as List).single['kind'], 'X-ray image');
    expect((detail['attachments'] as List).single['size_bytes'], 4006);
  });

  test('after signing out, the phone holds no data and its old session no longer works', () async {
    final s = await phone('ramesh.lab');
    final api = s.api;
    await s.logout();
    expect(s.lab, isNull);
    expect(await api.hasSession, isFalse);
    await expectLater(api.lab('GET', '/lab/pending'), throwsA(isA<ApiException>()));
  });
}
