import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

import 'package:crypto/crypto.dart' as hashes;
import 'package:http/http.dart' as http;
import 'package:uuid/uuid.dart';

import 'device_signer.dart';

/// Small key-value store for secrets (tokens, the phone's signing key, the database key).
/// On a phone this is the Android Keystore / iOS Keychain; tests use a plain map.
abstract class KeyValueStore {
  Future<String?> read(String key);
  Future<void> write(String key, String value);
  Future<void> delete(String key);
}

class MemoryStore implements KeyValueStore {
  final Map<String, String> map = {};
  @override
  Future<String?> read(String key) async => map[key];
  @override
  Future<void> write(String key, String value) async => map[key] = value;
  @override
  Future<void> delete(String key) async => map.remove(key);
}

class ApiException implements Exception {
  ApiException(this.status, this.code, this.message, [this.data]);
  final int status;
  final String code, message;
  final Object? data;

  /// No answer from the server at all (no network, server down, timeout).
  bool get offline => status == 0;
  @override
  String toString() => message;
}

/// Talks to the TB Shield API. Every /lab request is signed with this phone's own key (see [DeviceSigner]):
/// METHOD \n PATH?QUERY \n TIMESTAMP \n NONCE \n SHA-256(body).
class ApiClient {
  ApiClient({required this.base, required this.keys, http.Client? client, DeviceSigner? signer, this.version = '', this.timeout = const Duration(seconds: 25)})
      : _http = client ?? http.Client(),
        signer = signer ?? SoftSigner(keys);
  final String base;
  final KeyValueStore keys;
  final http.Client _http;
  final DeviceSigner signer;

  /// Sent with every request (X-App-Version), so the server can ask an old app to update.
  final String version;
  final Duration timeout;
  final _random = Random.secure();

  static const kAccess = 'access_token', kRefresh = 'refresh_token', kDevice = 'device_id', kSeed = 'device_key_seed', kUser = 'last_user';

  /// Each lab user of a shared phone has their own device identity and key, so a second user can sign in on the same phone.
  Future<String> _mine(String key) async => '$key:${await keys.read(kUser) ?? ''}';

  Future<bool> get hasSession async => (await keys.read(kRefresh)) != null;

  Uri _uri(String path, [Map<String, String>? query]) => Uri.parse(base + path).replace(queryParameters: (query == null || query.isEmpty) ? null : query);

  dynamic _decode(http.Response r) {
    dynamic body;
    try {
      body = r.bodyBytes.isEmpty ? null : jsonDecode(utf8.decode(r.bodyBytes));
    } catch (_) {
      body = null;
    }
    if (r.statusCode >= 200 && r.statusCode < 300) return body;
    final m = body is Map ? body : const {};
    throw ApiException(r.statusCode, '${m['code'] ?? r.statusCode}', '${m['detail'] ?? 'The server could not complete this (${r.statusCode}).'}', m['errors']);
  }

  Future<http.Response> _send(http.Request req) async {
    if (version.isNotEmpty) req.headers['X-App-Version'] = version;
    try {
      return await http.Response.fromStream(await _http.send(req).timeout(timeout));
    } on ApiException {
      rethrow;
    } catch (_) {
      throw ApiException(0, 'offline', 'No connection to the server.');
    }
  }

  http.Request _json(String method, Uri uri, Object? body) {
    final req = http.Request(method, uri)..headers['Accept'] = 'application/json';
    if (body != null || method != 'GET') {
      req.headers['Content-Type'] = 'application/json';
      req.bodyBytes = utf8.encode(jsonEncode(body ?? const {}));
    }
    return req;
  }

  // ---------------------------------------------------------------- sign-in
  Future<Map<String, dynamic>> login(String username, String password) async {
    final out = _decode(await _send(_json('POST', _uri('/auth/login'), {'username': username.trim(), 'password': password, 'app': 'Lab app'}))) as Map<String, dynamic>;
    await keys.write(kUser, username.trim().toLowerCase());
    await _keep(out);
    return out;
  }

  Future<Map<String, dynamic>> changePassword(String current, String next) async {
    final req = _json('POST', _uri('/auth/change-password'), {'current_password': current, 'new_password': next});
    req.headers['Authorization'] = 'Bearer ${await keys.read(kAccess)}';
    final out = _decode(await _send(req)) as Map<String, dynamic>;
    await _keep(out);
    return out;
  }

  Future<void> _keep(Map out) async {
    if (out['access_token'] != null) await keys.write(kAccess, '${out['access_token']}');
    if (out['refresh_token'] != null) await keys.write(kRefresh, '${out['refresh_token']}');
  }

  /// One renewal at a time: two requests that find the token expired share the same renewal.
  Future<bool>? _renewing;
  Future<bool> _refresh() => _renewing ??= _renew().whenComplete(() => _renewing = null);

  Future<bool> _renew() async {
    final token = await keys.read(kRefresh);
    if (token == null) return false;
    final r = await _send(_json('POST', _uri('/auth/refresh'), {'refresh_token': token}));
    if (r.statusCode != 200) return false;
    await _keep(jsonDecode(utf8.decode(r.bodyBytes)) as Map);
    return true;
  }

  Future<void> logout() async {
    try {
      final req = _json('POST', _uri('/auth/logout'), null);
      req.headers['Authorization'] = 'Bearer ${await keys.read(kAccess)}';
      await _send(req);
    } catch (_) {/* signing out works offline too */}
    await forget();
  }

  /// Removes the session from this phone. The device key is kept, so the same phone is recognised at the next sign-in.
  Future<void> forget() async {
    await keys.delete(kAccess);
    await keys.delete(kRefresh);
  }

  // ---------------------------------------------------------------- this phone's key
  Future<String> get _user async => await keys.read(kUser) ?? '';

  Future<String> deviceId() async {
    // A different kind of key gets a different device id: the server never replaces the key of a device id it knows.
    final k = await _mine(signer.kind == 'ed25519' ? kDevice : '$kDevice.${signer.kind}');
    var id = await keys.read(k);
    if (id == null) {
      id = const Uuid().v4();
      await keys.write(k, id);
    }
    return id;
  }

  /// Tells the server this phone's public key. Done after every sign-in, so the new session is tied to this phone.
  Future<void> registerDevice({String platform = 'android', String model = '', String appVersion = ''}) async {
    final req = _json('POST', _uri('/devices/register'), {'device_id': await deviceId(), 'public_key': await signer.publicKey(await _user), 'platform': platform, 'model': model, 'app_version': appVersion});
    req.headers['Authorization'] = 'Bearer ${await keys.read(kAccess)}';
    _decode(await _send(req));
  }

  Future<void> _sign(http.Request req) async {
    final ts = '${DateTime.now().millisecondsSinceEpoch ~/ 1000}';
    final nonce = base64Url.encode(List<int>.generate(18, (_) => _random.nextInt(256)));
    final path = req.url.path + (req.url.hasQuery ? '?${req.url.query}' : '');
    final text = '${req.method.toUpperCase()}\n$path\n$ts\n$nonce\n${hashes.sha256.convert(req.bodyBytes)}';
    final sig = await signer.sign(await _user, utf8.encode(text));
    req.headers.addAll({'Authorization': 'Bearer ${await keys.read(kAccess)}', 'X-Device-Id': await deviceId(), 'X-Timestamp': ts, 'X-Nonce': nonce, 'X-Signature': sig});
  }

  /// A signed call to a /lab endpoint. Gets a fresh access token once if the old one has run out.
  Future<dynamic> lab(String method, String path, {Object? body, Map<String, String>? query}) async {
    for (var attempt = 0; ; attempt++) {
      final req = _json(method, _uri(path, query), body);
      await _sign(req);
      final r = await _send(req);
      if (r.statusCode == 401 && attempt == 0 && await _refresh()) continue;
      return _decode(r);
    }
  }

  /// Uploads an X-ray image or report PDF. The whole multipart body is signed.
  Future<dynamic> uploadAttachment(int resultId, {required String kind, required String fileName, required Uint8List bytes, required String clientUuid}) async {
    for (var attempt = 0; ; attempt++) {
      final form = http.MultipartRequest('POST', _uri('/lab/results/$resultId/attachments'))
        ..fields['kind'] = kind
        ..fields['client_uuid'] = clientUuid
        ..files.add(http.MultipartFile.fromBytes('file', bytes, filename: fileName));
      final body = await form.finalize().toBytes();
      final req = http.Request('POST', form.url)
        ..headers['Content-Type'] = form.headers['content-type']!
        ..headers['Accept'] = 'application/json'
        ..bodyBytes = body;
      await _sign(req);
      final r = await _send(req);
      if (r.statusCode == 401 && attempt == 0 && await _refresh()) continue;
      return _decode(r);
    }
  }
}
