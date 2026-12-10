import 'dart:async';

import 'package:flutter/material.dart';
import 'package:local_auth/local_auth.dart';

/// How the lock asks "is this the phone's owner?". The app uses the phone's own fingerprint / face / PIN prompt.
abstract class Unlocker {
  /// False when the phone has no screen lock at all: then there is nothing to ask.
  Future<bool> available();
  Future<bool> ask();
}

class PhoneUnlocker implements Unlocker {
  final _auth = LocalAuthentication();
  @override
  Future<bool> available() async {
    try {
      return await _auth.isDeviceSupported();
    } catch (_) {
      return false;
    }
  }

  @override
  Future<bool> ask() async {
    try {
      return await _auth.authenticate(localizedReason: 'Unlock TB Shield', options: const AuthenticationOptions(stickyAuth: true, biometricOnly: false));
    } catch (_) {
      return false;
    }
  }
}

/// Covers the app after [after] without a touch, or when the app comes back from the background after that long.
/// Nothing of the screen behind is shown until the phone's own lock is passed. Signing out is always offered.
/// Work on the phone is not lost by the lock: nothing is closed, only covered.
class LockGate extends StatefulWidget {
  const LockGate({super.key, required this.child, required this.onSignOut, this.after = const Duration(minutes: 5), this.unlocker, this.rooted = false, this.now});
  final Widget child;
  final Future<void> Function() onSignOut;
  final Duration after;
  final Unlocker? unlocker;
  final bool rooted;
  final DateTime Function()? now;

  @override
  State<LockGate> createState() => LockGateState();
}

class LockGateState extends State<LockGate> with WidgetsBindingObserver {
  late final Unlocker _unlocker = widget.unlocker ?? PhoneUnlocker();
  late DateTime _lastUse;      // set in initState: a 'late' value given here would only be set at first use
  Timer? _tick;
  bool locked = false, _asking = false, noPhoneLock = false, _warned = false;

  DateTime _now() => (widget.now ?? DateTime.now)();

  @override
  void initState() {
    super.initState();
    _lastUse = _now();
    WidgetsBinding.instance.addObserver(this);
    _tick = Timer.periodic(const Duration(seconds: 15), (_) => check());
    _unlocker.available().then((ok) {
      if (mounted) setState(() => noPhoneLock = !ok);
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _tick?.cancel();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) check();
  }

  void _used() {
    if (!locked) _lastUse = _now();
  }

  /// Locks if the app has not been used for long enough. Called on a timer and when the app comes back to the front.
  void check() {
    if (!locked && !noPhoneLock && _now().difference(_lastUse) >= widget.after) setState(() => locked = true);
  }

  Future<void> unlock() async {
    if (_asking) return;
    _asking = true;
    final ok = await _unlocker.ask();
    _asking = false;
    if (ok && mounted) {
      setState(() {
        locked = false;
        _lastUse = _now();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    if (locked) {
      return Scaffold(
        body: SafeArea(
          child: Center(
            child: Padding(
              padding: const EdgeInsets.all(32),
              child: Column(mainAxisSize: MainAxisSize.min, children: [
                const Icon(Icons.lock_outline, size: 56),
                const SizedBox(height: 16),
                const Text('TB Shield is locked', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
                const SizedBox(height: 8),
                const Text('It locks after 5 minutes without use. Your work on this phone is safe.', textAlign: TextAlign.center),
                const SizedBox(height: 24),
                FilledButton.icon(onPressed: unlock, icon: const Icon(Icons.fingerprint), label: const Text('Unlock')),
                const SizedBox(height: 8),
                TextButton(onPressed: widget.onSignOut, child: const Text('Sign out')),
              ]),
            ),
          ),
        ),
      );
    }
    final notes = <String>[
      if (noPhoneLock) 'This phone has no screen lock, so TB Shield cannot lock itself. Please set a PIN or fingerprint in the phone\'s settings.',
      if (widget.rooted) 'This phone appears to be rooted. Other apps may be able to read TB Shield\'s data. Use another phone if you can.',
    ];
    return Listener(
      behavior: HitTestBehavior.translucent,
      onPointerDown: (_) => _used(),
      child: notes.isEmpty || _warned
          ? widget.child
          : Column(children: [
              Material(
                color: const Color(0xFFFEF3C7),
                child: SafeArea(
                  bottom: false,
                  child: Padding(
                    padding: const EdgeInsets.fromLTRB(16, 8, 4, 8),
                    child: Row(children: [
                      const Icon(Icons.warning_amber_rounded, color: Color(0xFF92400E)),
                      const SizedBox(width: 12),
                      Expanded(child: Text(notes.join('\n'), style: const TextStyle(color: Color(0xFF78350F), fontSize: 13))),
                      IconButton(tooltip: 'Close', onPressed: () => setState(() => _warned = true), icon: const Icon(Icons.close, color: Color(0xFF92400E))),
                    ]),
                  ),
                ),
              ),
              Expanded(child: MediaQuery.removePadding(context: context, removeTop: true, child: widget.child)),
            ]),
    );
  }
}
