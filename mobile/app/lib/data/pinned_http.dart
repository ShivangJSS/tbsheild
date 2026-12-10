import 'dart:io';

import 'package:flutter/services.dart' show rootBundle;
import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';

/// The certificate authorities the app accepts for the TB Shield server: ISRG Root X1 and X2 (Let's Encrypt), nothing else.
/// The server's own certificate changes about every 90 days, so the authority is pinned, not the single certificate.
/// If the server ever moves to another authority, add that authority's root here and release the app BEFORE the server changes.
const pinnedRoots = 'assets/certs/server_roots.pem';

/// Pinning is for the real server. A local test server (http, or an address on this machine) is not pinned.
bool shouldPin(String base) {
  final u = Uri.parse(base);
  return u.scheme == 'https' && !{'localhost', '127.0.0.1', '10.0.2.2'}.contains(u.host);
}

/// An http client that trusts only [pem]. A certificate from any other authority (for example one added to the phone
/// to read the traffic) is refused, and the app then shows "No connection to the server".
http.Client pinnedClientFrom(List<int> pem) {
  final context = SecurityContext(withTrustedRoots: false)..setTrustedCertificatesBytes(pem);
  return IOClient(HttpClient(context: context));
}

Future<http.Client?> clientFor(String base) async {
  if (!shouldPin(base)) {
    if (Uri.parse(base).scheme != 'https' && !{'localhost', '127.0.0.1', '10.0.2.2'}.contains(Uri.parse(base).host)) {
      throw StateError('The server address must start with https://');      // never send a password or a token unencrypted
    }
    return null;
  }
  final data = await rootBundle.load(pinnedRoots);
  return pinnedClientFrom(data.buffer.asUint8List());
}
