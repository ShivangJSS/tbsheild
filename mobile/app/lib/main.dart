import 'package:flutter/material.dart';

import 'config.dart';
import 'data/api_client.dart';
import 'data/device_signer.dart';
import 'data/local_db.dart';
import 'data/phone_check.dart';
import 'data/pinned_http.dart';
import 'data/store.dart';
import 'screens/home_screen.dart';
import 'screens/login_screen.dart';
import 'theme.dart';
import 'widgets/lock_gate.dart';

bool phoneLooksRooted = false;

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final keys = SecureKeys();
  // The connection accepts only the server's own certificate authority, and the phone signs with a key held in its key store.
  store = LabStore(
      api: ApiClient(base: apiBase, keys: keys, client: await clientFor(apiBase), signer: const KeystoreSigner(), version: appVersion),
      openDb: () => openPhoneDb(keys),
      wipeDb: () => wipePhoneDb(keys));
  phoneLooksRooted = await looksRooted();
  await store.restore();     // signed in already: straight to the dashboard, even without a connection
  runApp(const TbShieldApp());
}

class TbShieldApp extends StatefulWidget {
  const TbShieldApp({super.key});

  @override
  State<TbShieldApp> createState() => _TbShieldAppState();
}

class _TbShieldAppState extends State<TbShieldApp> with WidgetsBindingObserver {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// Coming back to the app: upload what is waiting and fetch what changed.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) store.sync();
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'TB Shield',
      debugShowCheckedModeBanner: false,
      theme: buildTheme(),
      home: ListenableBuilder(
        listenable: store,
        builder: (context, _) => store.lab != null
            ? LockGate(onSignOut: store.logout, rooted: phoneLooksRooted, child: const HomeScreen())
            : store.startProblem
                ? const StartProblemScreen()
                : const LoginScreen(),
      ),
    );
  }
}

/// Shown instead of the sign-in screen when the user is signed in but the phone's data could not be opened.
/// Signing in is not offered here: the work waiting on this phone is safe and only needs to be opened again.
class StartProblemScreen extends StatefulWidget {
  const StartProblemScreen({super.key});

  @override
  State<StartProblemScreen> createState() => _StartProblemScreenState();
}

class _StartProblemScreenState extends State<StartProblemScreen> {
  bool _busy = false;

  Future<void> _retry() async {
    setState(() => _busy = true);
    await store.restore();
    if (mounted) setState(() => _busy = false);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('TB Shield')),
        body: Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              const Icon(Icons.info_outline, size: 48, color: Brand.amber),
              const SizedBox(height: 12),
              const Text('The data on this phone could not be opened', textAlign: TextAlign.center, style: TextStyle(fontSize: 18, fontWeight: FontWeight.w800)),
              const SizedBox(height: 6),
              const Text('You are still signed in and nothing has been deleted. Try again. If it does not help, close the app fully and open it again. Do not uninstall it.', textAlign: TextAlign.center, style: TextStyle(color: Brand.muted, height: 1.4)),
              const SizedBox(height: 18),
              FilledButton(onPressed: _busy ? null : _retry, child: Text(_busy ? 'Opening…' : 'Try again')),
            ]),
          ),
        ),
      );
}
