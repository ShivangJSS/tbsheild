// Shared helpers for the qa_*_test.dart files (copied from app_server_test.dart and extended).
// Not a test of the app in itself; it has one trivial test so that `flutter test test/live` can load it.
//
// Run the QA files one after another (they share one server, one lab and one user):
//   backend/scripts/app_live_test.sh --concurrency=1
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:sqflite_common_ffi/sqflite_ffi.dart';
import 'package:tbshield_lab/data/api_client.dart';
import 'package:tbshield_lab/data/store.dart';

final base = Platform.environment['API_BASE'] ?? 'http://127.0.0.1:8001/api/v1';
const seedPassword = 'Test-only-password-1', newPassword = 'Maroon-Lantern-22'; // test-only values, as in backend/tests/conftest.py

/// A web MIS user (cookies + CSRF header).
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

  Future<List<Map<String, dynamic>>> issue(String name, String mobile, List<List<String>> testAtLab) async {
    final b = await call('POST', '/beneficiaries', {'facility_id': 'F01', 'name': name, 'age': 40, 'gender': 'F', 'mobile': mobile, 'ben_type': 'HHC', 'consent_given': true});
    final out = await call('POST', '/beneficiaries/${b['beneficiary_id']}/vouchers', {'advised_by': 'Dr. Priya Raman', 'items': [for (final x in testAtLab) {'test_id': x[0], 'lab_id': x[1]}]});
    return (out['vouchers'] as List).cast<Map<String, dynamic>>();
  }

  /// The result the server holds for a voucher, or null.
  Future<Map<String, dynamic>?> resultOf(String voucherId) async {
    final results = await call('GET', '/results?facility=F01&size=200');
    final rows = (results['items'] as List).where((r) => r['voucher_id'] == voucherId).toList();
    if (rows.length > 1) fail('the server holds ${rows.length} results for $voucherId');
    return rows.isEmpty ? null : (rows.single as Map).cast<String, dynamic>();
  }
}

typedef Hook = Future<http.StreamedResponse>? Function(http.BaseRequest request, Future<http.StreamedResponse> Function() forward);

/// A network that can be switched off, counts what was sent, and can be made to misbehave for one request.
class Net extends http.BaseClient {
  final _inner = http.Client();
  bool on = true;
  final log = <String>[];
  Hook? hook;
  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) async {
    if (!on) throw const SocketException('network is off');
    log.add('${request.method} ${request.url.path}');
    final h = hook;
    if (h != null) {
      final r = h(request, () => _inner.send(request));
      if (r != null) return r;
    }
    return _inner.send(request);
  }

  int count(String method, String pathEnd) => log.where((l) => l.startsWith('$method ') && l.endsWith(pathEnd)).length;

  /// The next matching request reaches the server and is handled there, but the reply never reaches the phone.
  void loseNextReply(String method, String pathEnd) {
    hook = (req, forward) {
      if (req.method != method || !req.url.path.endsWith(pathEnd)) return null;
      hook = null;
      return () async {
        final r = await forward();
        await r.stream.drain<void>();
        throw const SocketException('connection dropped before the reply arrived');
      }();
    };
  }

  /// The next matching request is answered by a broken gateway instead of the server.
  void failNext(String method, String pathPart, int status) {
    hook = (req, forward) {
      if (req.method != method || !req.url.path.contains(pathPart)) return null;
      hook = null;
      return Future.value(http.StreamedResponse(Stream.value(utf8.encode('{"detail":"Service unavailable","code":"unavailable"}')), status, headers: {'content-type': 'application/json'}));
    };
  }
}

var _phones = 0;

/// A phone: its own secure storage and its own database FILE, both of which outlive the LabStore (so the app can be "restarted").
class Phone {
  Phone(this.username, {Net? net}) : net = net ?? Net() {
    newStore();
  }
  final String username;
  final Net net;
  final keys = MemoryStore();
  final String dbPath = '${Directory.systemTemp.path}/tbshield-qa-$pid-${DateTime.now().microsecondsSinceEpoch}-${++_phones}.db';
  Database? db;
  late LabStore store;

  /// Simulates a database that cannot be opened (its key is gone from secure storage).
  bool failOpen = false;

  Future<Database> _open() async {
    if (failOpen) throw StateError('the database key is missing');
    if (db != null && db!.isOpen) return db!;
    final schema = File('assets/db/schema.sql').readAsStringSync();
    db = await databaseFactoryFfi.openDatabase(dbPath,
        options: OpenDatabaseOptions(version: 1, singleInstance: false, onConfigure: (d) => d.execute('PRAGMA foreign_keys = ON'), onCreate: (d, _) async {
          for (final sql in schemaStatements(schema)) {
            await d.execute(sql);
          }
        }));
    return db!;
  }

  LabStore newStore() => store = LabStore(
      api: ApiClient(base: base, keys: keys, client: net),
      openDb: _open,
      wipeDb: () async {
        await db?.close();
        db = null;
        await databaseFactoryFfi.deleteDatabase(dbPath);
      });

  Future<LabStore> signIn() async {
    try {
      if (await store.signIn(username, seedPassword) == SignIn.mustChangePassword) await store.changePassword(newPassword);
    } on ApiException catch (e) {
      if (e.status != 401) rethrow;
      await store.signIn(username, newPassword);
    }
    return store;
  }

  /// The app is closed and opened again: a NEW LabStore over the same database file and secure storage.
  Future<LabStore> restart() async {
    await store.sync(); // let a running sync end, so the old object is quiet
    store.dispose();
    await db?.close();
    db = null;
    newStore();
    await store.restore();
    return store;
  }

  Future<int> scalar(String sql) async => ((await db!.rawQuery(sql)).first.values.first as int?) ?? 0;
}

Future<Phone> phoneFor(String username, {Net? net}) async {
  final p = Phone(username, net: net);
  await p.signIn();
  return p;
}

var _n = 0;

/// A mobile number not used by another test file (each file passes its own two digits).
String mobileNo(int file) => '98${file.toString().padLeft(2, '0')}${(100000 + ++_n)}';

Future<void> settle(LabStore s) async {
  await s.sync();
  await s.sync();
  expect(s.lastSyncError, isNull, reason: 'the sync must not hit an unexpected fault');
}

Future<void> needServer() async {
  final ok = await http.get(Uri.parse('$base/health')).then((r) => r.statusCode == 200).catchError((_) => false);
  if (!ok) fail('No TB Shield server at $base. Start it with backend/scripts/app_live_test.sh');
}

/// A file the server takes for a complete JPEG: start marker, filler, end marker.
File tempJpeg([int size = 4000]) =>
    File('${Directory.systemTemp.path}/tbshield-qa-${DateTime.now().microsecondsSinceEpoch}-${++_n}.jpg')..writeAsBytesSync([0xFF, 0xD8, 0xFF, 0xE0, ...List.filled(size, 7), 0xFF, 0xD9]);

void main() {
  test('qa support file loads', () => expect(mobileNo(99).length, 10));
}
