import 'dart:convert';
import 'dart:math';

import 'package:cryptography/cryptography.dart';
import 'package:flutter/services.dart';

import 'api_client.dart' show ApiException, KeyValueStore;

/// Signs each /lab request as this phone. The server holds only the public key.
abstract class DeviceSigner {
  /// Kept apart per kind of key, so the phone gets a new device id when the kind changes (the server never replaces a known device's key).
  String get kind;

  /// The public key as the server expects it (base64).
  Future<String> publicKey(String user);

  /// The signature of [text] (base64).
  Future<String> sign(String user, List<int> text);

  Future<void> forget(String user);
}

/// The key is made and kept inside the phone's hardware-backed key store (ECDSA P-256). It cannot be read or copied out,
/// not even by this app: the app can only ask the key store to sign. See MainActivity.kt.
class KeystoreSigner implements DeviceSigner {
  const KeystoreSigner([this._channel = const MethodChannel('org.reach.tbshield/keystore')]);
  final MethodChannel _channel;
  @override
  String get kind => 'p256';
  String _alias(String user) => 'tbshield_device_${base64Url.encode(utf8.encode(user)).replaceAll('=', '')}';

  @override
  Future<String> publicKey(String user) async => (await _channel.invokeMethod<String>('publicKey', {'alias': _alias(user)}))!;
  @override
  Future<String> sign(String user, List<int> text) async {
    try {
      return (await _channel.invokeMethod<String>('sign', {'alias': _alias(user), 'data': Uint8List.fromList(text)}))!;
    } on PlatformException catch (e) {
      // No key for this user: the app was updated from a version that kept its key elsewhere, or the phone's key store was cleared.
      // Treated like an ended session: the app keeps its queued work and asks for the password, which registers the new key.
      if (e.code == 'no_key') throw ApiException(401, 'device_key_missing', 'This phone needs to be confirmed again. Please sign in again.');
      rethrow;
    }
  }
  @override
  Future<void> forget(String user) => _channel.invokeMethod<void>('delete', {'alias': _alias(user)});

  /// True if the phone keeps this key in secure hardware (shown on the About screen; older phones may only have a software key store).
  Future<bool> inHardware(String user) async => (await _channel.invokeMethod<bool>('inHardware', {'alias': _alias(user)})) ?? false;
}

/// An Ed25519 key whose seed is kept in the secret store. Used by the tests, and by app versions before 1.3.0.
class SoftSigner implements DeviceSigner {
  SoftSigner(this.keys);
  final KeyValueStore keys;
  final _ed = Ed25519();
  final _random = Random.secure();
  @override
  String get kind => 'ed25519';

  Future<SimpleKeyPair> _pair(String user) async {
    final k = 'device_key_seed:$user';
    var seed = await keys.read(k);
    if (seed == null) {
      seed = base64Encode(List<int>.generate(32, (_) => _random.nextInt(256)));
      await keys.write(k, seed);
    }
    return _ed.newKeyPairFromSeed(base64Decode(seed));
  }

  @override
  Future<String> publicKey(String user) async => base64Encode((await (await _pair(user)).extractPublicKey()).bytes);
  @override
  Future<String> sign(String user, List<int> text) async => base64Encode((await _ed.sign(text, keyPair: await _pair(user))).bytes);
  @override
  Future<void> forget(String user) => keys.delete('device_key_seed:$user');
}
