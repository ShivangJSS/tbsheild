import 'package:flutter/material.dart';

import '../config.dart';
import '../data/store.dart';
import '../theme.dart';
import '../widgets/common.dart';

/// Sign-in with the username and password given by the administrator.
/// The first sign-in (or a sign-in after a reset) asks for a new password before anything else.
class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _user = TextEditingController(), _pass = TextEditingController(), _new1 = TextEditingController(), _new2 = TextEditingController();
  bool _busy = false, _show = false, _change = false;
  String? _error;

  @override
  void dispose() {
    for (final c in [_user, _pass, _new1, _new2]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _run(Future<void> Function() work) async {
    FocusScope.of(context).unfocus();
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await work();
    } on ApiException catch (e) {
      _error = e.offline ? 'No connection. Connect to the internet to sign in.' : (e.code == 'wrong_app' ? 'This account is for the web MIS, not the lab app.' : e.message);
    } catch (_) {
      _error = 'Something went wrong. Please try again.';
    }
    if (mounted) setState(() => _busy = false);
  }

  void _signIn() {
    if (_user.text.trim().isEmpty || _pass.text.isEmpty) {
      setState(() => _error = 'Enter your username and password.');
      return;
    }
    _run(() async {
      final r = await store.signIn(_user.text, _pass.text);
      if (r == SignIn.mustChangePassword && mounted) setState(() => _change = true);
    });
  }

  void _savePassword() {
    if (_new1.text.length < 10) {
      setState(() => _error = 'The new password must be at least 10 characters.');
      return;
    }
    if (_new1.text != _new2.text) {
      setState(() => _error = 'The two new passwords are not the same.');
      return;
    }
    _run(() => store.changePassword(_new1.text));
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SingleChildScrollView(
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Container(
            padding: EdgeInsets.fromLTRB(20, MediaQuery.paddingOf(context).top + 20, 20, 28),
            decoration: const BoxDecoration(
              gradient: LinearGradient(colors: [Brand.tealDark, Brand.blue], begin: Alignment.topLeft, end: Alignment.bottomRight),
              borderRadius: BorderRadius.vertical(bottom: Radius.circular(28)),
            ),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              const PartnerLogos(),
              const SizedBox(height: 22),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                decoration: BoxDecoration(color: Colors.white.withValues(alpha: .16), borderRadius: BorderRadius.circular(20)),
                child: const Text('LAB USER APP', style: TextStyle(color: Color(0xFFFDC713), fontSize: 11, fontWeight: FontWeight.w800, letterSpacing: 1)),
              ),
              const SizedBox(height: 10),
              const Text('TB Shield', style: TextStyle(color: Colors.white, fontSize: 28, fontWeight: FontWeight.w800)),
              const SizedBox(height: 4),
              const Text('Scan e-vouchers, confirm tests and upload results for TB preventive treatment beneficiaries.', style: TextStyle(color: Color(0xFFD5E4E5), height: 1.35)),
            ]),
          ),
          Padding(
            padding: const EdgeInsets.all(20),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Semantics(header: true, child: Text(_change ? 'Choose a new password' : 'Sign in', style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w800, color: Brand.tealDark))),
              const SizedBox(height: 4),
              Text(
                _change ? 'You are signing in for the first time, or your password was reset. Choose your own password to continue.' : 'Use the username and password given to you by the administrator.',
                style: const TextStyle(color: Brand.muted),
              ),
              const SizedBox(height: 16),
              if (_error != null)
                Semantics(
                  liveRegion: true,
                  child: Container(
                    margin: const EdgeInsets.only(bottom: 14),
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(color: Brand.redSoft, borderRadius: BorderRadius.circular(12)),
                    child: Row(children: [
                      const Icon(Icons.error_outline, color: Brand.red),
                      const SizedBox(width: 10),
                      Expanded(child: Text(_error!, key: const Key('login-error'), style: const TextStyle(color: Brand.red, fontWeight: FontWeight.w600))),
                    ]),
                  ),
                ),
              if (!_change) ...[
                TextField(
                  key: const Key('username'),
                  controller: _user,
                  autocorrect: false,
                  enableSuggestions: false,
                  textInputAction: TextInputAction.next,
                  autofillHints: const [AutofillHints.username],
                  decoration: const InputDecoration(labelText: 'Username', prefixIcon: Icon(Icons.person_outline)),
                ),
                const SizedBox(height: 12),
                TextField(
                  key: const Key('password'),
                  controller: _pass,
                  obscureText: !_show,
                  autofillHints: const [AutofillHints.password],
                  onSubmitted: (_) => _signIn(),
                  decoration: InputDecoration(
                    labelText: 'Password',
                    prefixIcon: const Icon(Icons.lock_outline),
                    suffixIcon: IconButton(tooltip: _show ? 'Hide password' : 'Show password', icon: Icon(_show ? Icons.visibility_off : Icons.visibility), onPressed: () => setState(() => _show = !_show)),
                  ),
                ),
                const SizedBox(height: 18),
                FilledButton(key: const Key('sign-in'), onPressed: _busy ? null : _signIn, child: Text(_busy ? 'Signing in…' : 'Sign in')),
                const SizedBox(height: 12),
                const Text('Forgot your password? Ask the programme administrator to reset it. The account locks for 15 minutes after 5 wrong attempts.', style: TextStyle(fontSize: 12.5, color: Brand.muted)),
              ] else ...[
                TextField(key: const Key('new-password'), controller: _new1, obscureText: !_show, autofillHints: const [AutofillHints.newPassword], decoration: const InputDecoration(labelText: 'New password', prefixIcon: Icon(Icons.lock_outline))),
                const SizedBox(height: 6),
                const Text('At least 10 characters, with a letter and a number. Not your username, and not a common password.', style: TextStyle(fontSize: 12.5, color: Brand.muted)),
                const SizedBox(height: 12),
                TextField(key: const Key('new-password-again'), controller: _new2, obscureText: !_show, onSubmitted: (_) => _savePassword(), decoration: const InputDecoration(labelText: 'New password again', prefixIcon: Icon(Icons.lock_outline))),
                CheckboxListTile(value: _show, onChanged: (v) => setState(() => _show = v ?? false), title: const Text('Show passwords'), controlAffinity: ListTileControlAffinity.leading, contentPadding: EdgeInsets.zero, dense: true),
                const SizedBox(height: 8),
                FilledButton(key: const Key('save-password'), onPressed: _busy ? null : _savePassword, child: Text(_busy ? 'Saving…' : 'Save and continue')),
              ],
              const SizedBox(height: 22),
              const Text(buildLabel, textAlign: TextAlign.center, style: TextStyle(fontSize: 11.5, color: Brand.muted)),
              const SizedBox(height: 10),
              const BrandFooter(),
            ]),
          ),
        ]),
      ),
    );
  }
}
