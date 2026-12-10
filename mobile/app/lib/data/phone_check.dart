import 'dart:io';

/// A quick look for the usual signs of a rooted phone. On such a phone other apps may be able to read this app's data,
/// so the user is warned. It is only a warning: a determined person can hide these signs, and the server never relies on it.
Future<bool> looksRooted({Future<bool> Function(String path)? exists}) async {
  if (exists == null && !Platform.isAndroid) return false;
  exists ??= (p) => File(p).exists();
  const signs = ['/system/bin/su', '/system/xbin/su', '/sbin/su', '/system/su', '/system/bin/.ext/.su', '/system/app/Superuser.apk', '/system/app/SuperSU.apk',
    '/data/local/xbin/su', '/data/local/bin/su', '/su/bin/su', '/data/adb/magisk', '/sbin/.magisk'];
  for (final p in signs) {
    try {
      if (await exists(p)) return true;
    } catch (_) {}
  }
  return false;
}
