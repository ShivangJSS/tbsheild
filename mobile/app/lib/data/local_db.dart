import 'dart:convert';
import 'dart:math';

import 'package:flutter/services.dart' show rootBundle;
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:path/path.dart' as p;
import 'package:sqflite_sqlcipher/sqflite.dart';

import 'api_client.dart';
import 'store.dart' show phoneDbVersion, schemaStatements, upgradeStatements;

/// Secrets live in the Android Keystore / iOS Keychain.
class SecureKeys implements KeyValueStore {
  static const _s = FlutterSecureStorage();
  @override
  Future<String?> read(String key) => _s.read(key: key);
  @override
  Future<void> write(String key, String value) => _s.write(key: key, value: value);
  @override
  Future<void> delete(String key) => _s.delete(key: key);
}

const _dbKey = 'db_key', _dbName = 'tbshield_lab.db';

/// Opens the phone database. It is encrypted (SQLCipher) with a random key that never leaves the phone's secure storage.
Future<Database> openPhoneDb(KeyValueStore keys) async {
  var key = await keys.read(_dbKey);
  final path = p.join(await getDatabasesPath(), _dbName);
  if (key == null) {
    await deleteDatabase(path);   // a database without its key cannot be read: start clean
    final r = Random.secure();
    key = base64Encode(List<int>.generate(32, (_) => r.nextInt(256)));
    await keys.write(_dbKey, key);
  }
  final schema = await rootBundle.loadString('assets/db/schema.sql');
  return openDatabase(path, password: key, version: phoneDbVersion, onConfigure: (db) => db.execute('PRAGMA foreign_keys = ON'), onCreate: (db, _) async {
    for (final sql in schemaStatements(schema)) {
      await db.execute(sql);
    }
  }, onUpgrade: (db, from, _) async {
    for (final sql in upgradeStatements(from)) {
      await db.execute(sql);
    }
  });
}

/// Signing out removes this phone's copy of the data and its key.
Future<void> wipePhoneDb(KeyValueStore keys) async {
  await deleteDatabase(p.join(await getDatabasesPath(), _dbName));
  await keys.delete(_dbKey);
}
