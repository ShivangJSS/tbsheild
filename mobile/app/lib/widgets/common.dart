import 'dart:io';

import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter/material.dart';
import 'package:path_provider/path_provider.dart';
import 'package:share_plus/share_plus.dart';

import '../report_pdf.dart';

import '../data/store.dart';
import '../theme.dart';

/// Acknowledgement and disclaimer required by the TIFA branding guideline.
const brandDisclaimer =
    'This product is made possible by the generous support of the United States Government. The contents are the responsibility of REACH and do not necessarily reflect the views of the United States Government. The Tuberculosis Implementation Agreement Framework project is a global cooperative agreement (No:7200AA19CA00013) led by JSI.';

class BrandFooter extends StatelessWidget {
  const BrandFooter({super.key, this.dark = false, this.disclaimer = false});
  final bool dark;
  final bool disclaimer;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 14),
      child: Column(
        children: [
          if (disclaimer)
            Padding(
              padding: const EdgeInsets.fromLTRB(8, 0, 8, 12),
              child: Text(brandDisclaimer,
                  textAlign: TextAlign.center, style: TextStyle(fontSize: 10.5, height: 1.45, color: dark ? Colors.white70 : Brand.muted)),
            ),
          Row(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Text('Technology partner', style: TextStyle(fontSize: 11, color: dark ? Colors.white70 : Brand.muted)),
              const SizedBox(width: 8),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 3),
                decoration: BoxDecoration(color: Colors.white, borderRadius: BorderRadius.circular(4)),
                child: Image.asset('assets/logos/indev-logo.png', height: 18),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

/// Logo lockup as per the TIFA branding guideline: U.S. flag far left, REACH in the middle,
/// JSI far right, in one straight line; the government (NTEP) logo on top.
/// The flag and JSI are the largest logos. Only height is set, so no logo is distorted.
/// The flag and JSI files carry their own clear-space margin; do not crop them.
class PartnerLogos extends StatelessWidget {
  const PartnerLogos({super.key, this.height = 64, this.ntep = true});
  final double height;
  final bool ntep;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(color: Colors.white, borderRadius: BorderRadius.circular(16)),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (ntep) ...[
            Image.asset('assets/logos/ntep.png', height: height * .72, semanticLabel: 'National Tuberculosis Elimination Programme'),
            const Padding(padding: EdgeInsets.symmetric(vertical: 8), child: Divider(height: 1, color: Brand.line)),
          ],
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Image.asset('assets/logos/us-flag.png', height: height, semanticLabel: 'United States flag'),
              Image.asset('assets/logos/reach.png', height: height * .62, semanticLabel: 'REACH'),
              Image.asset('assets/logos/jsi.png', height: height, semanticLabel: 'JSI'),
            ],
          ),
        ],
      ),
    );
  }
}

class SectionCard extends StatelessWidget {
  const SectionCard({super.key, required this.child, this.title, this.trailing, this.padding = const EdgeInsets.all(16)});
  final Widget child;
  final String? title;
  final Widget? trailing;
  final EdgeInsets padding;

  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: padding,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (title != null) ...[
              Row(children: [
                Expanded(child: Text(title!, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: Brand.tealDark))),
                ?trailing,
              ]),
              const SizedBox(height: 12),
            ],
            child,
          ],
        ),
      ),
    );
  }
}

class Pill extends StatelessWidget {
  const Pill(this.label, {super.key, this.fg = Brand.blue, this.bg = Brand.blueSoft});
  final String label;
  final Color fg, bg;

  factory Pill.status(VStatus s) {
    switch (s) {
      case VStatus.issued:
        return const Pill('Valid', fg: Brand.blue, bg: Brand.blueSoft);
      case VStatus.reportPending:
        return const Pill('Report pending', fg: Brand.amber, bg: Brand.amberSoft);
      case VStatus.used:
        return const Pill('Completed', fg: Brand.green, bg: Brand.greenSoft);
      case VStatus.expired:
        return const Pill('Expired', fg: Brand.red, bg: Brand.redSoft);
      case VStatus.cancelled:
        return const Pill('Cancelled', fg: Brand.muted, bg: Color(0xFFF1F5F9));
    }
  }

  factory Pill.history(HStatus s) => switch (s) {
        HStatus.pending => const Pill('Pending', fg: Brand.amber, bg: Brand.amberSoft),
        HStatus.complete => const Pill('Complete', fg: Brand.green, bg: Brand.greenSoft),
        HStatus.edited => const Pill('Edited', fg: Brand.blue, bg: Brand.blueSoft),
      };

  factory Pill.result(String r) {
    final pos = r.contains('Positive') || r.contains('Abnormal');
    return Pill(r, fg: pos ? Brand.orange : Brand.green, bg: pos ? Brand.orangeSoft : Brand.greenSoft);
  }

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(99)),
      child: Text(label, style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.w700, color: fg)),
    );
  }
}

class TestBadge extends StatelessWidget {
  const TestBadge(this.testId, {super.key, this.large = false});
  final String testId;
  final bool large;

  static Color colorFor(String id) => switch (id) {
        'CXR' => Brand.blue,
        'IGRA' => Brand.teal,
        'TST' => Brand.orange,
        _ => Brand.sky,
      };

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: EdgeInsets.symmetric(horizontal: large ? 12 : 8, vertical: large ? 6 : 3),
      decoration: BoxDecoration(color: colorFor(testId), borderRadius: BorderRadius.circular(8)),
      child: Text(tests[testId]!.short, style: TextStyle(color: Colors.white, fontWeight: FontWeight.w800, fontSize: large ? 15 : 11.5)),
    );
  }
}

class InfoRow extends StatelessWidget {
  const InfoRow(this.label, this.value, {super.key});
  final String label, value;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 5),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(width: 118, child: Text(label, style: const TextStyle(fontSize: 13, color: Brand.muted))),
          Expanded(child: Text(value, style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600, color: Brand.ink))),
        ],
      ),
    );
  }
}

/// Selectable option tile used instead of radio buttons (big touch targets for lab staff).
class OptionTile extends StatelessWidget {
  const OptionTile({super.key, required this.label, required this.selected, required this.onTap, this.color = Brand.blue, this.subtitle});
  final String label;
  final String? subtitle;
  final bool selected;
  final VoidCallback onTap;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(14),
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 150),
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
          decoration: BoxDecoration(
            color: selected ? color.withValues(alpha: .08) : Colors.white,
            borderRadius: BorderRadius.circular(14),
            border: Border.all(color: selected ? color : Brand.line, width: selected ? 2 : 1),
          ),
          child: Row(children: [
            Icon(selected ? Icons.radio_button_checked : Icons.radio_button_off, color: selected ? color : Brand.muted, size: 22),
            const SizedBox(width: 12),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(label, style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w600, color: selected ? color : Brand.ink)),
                if (subtitle != null) Text(subtitle!, style: const TextStyle(fontSize: 12, color: Brand.muted)),
              ]),
            ),
          ]),
        ),
      ),
    );
  }
}

/// Simple drawn chest X-ray used as a placeholder for captured images.
class XrayThumb extends StatelessWidget {
  const XrayThumb({super.key, this.size = 96, this.label});
  final double size;
  final String? label;

  @override
  Widget build(BuildContext context) {
    return ClipRRect(
      borderRadius: BorderRadius.circular(12),
      child: SizedBox(
        width: size,
        height: size * 1.1,
        child: Stack(children: [
          Positioned.fill(child: CustomPaint(painter: _XrayPainter())),
          if (label != null)
            Positioned(
              left: 6,
              bottom: 5,
              child: Text(label!, style: const TextStyle(color: Colors.white70, fontSize: 9, fontWeight: FontWeight.w600)),
            ),
        ]),
      ),
    );
  }
}

class _XrayPainter extends CustomPainter {
  @override
  void paint(Canvas canvas, Size s) {
    canvas.drawRect(Offset.zero & s, Paint()..shader = const RadialGradient(colors: [Color(0xFF3B4252), Color(0xFF0F1115)]).createShader(Offset.zero & s));
    final lung = Paint()..color = const Color(0xFF1F2430);
    final edge = Paint()
      ..color = const Color(0xFF6B7385)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.4;
    for (final cx in [s.width * .33, s.width * .67]) {
      final r = Rect.fromCenter(center: Offset(cx, s.height * .52), width: s.width * .36, height: s.height * .66);
      canvas.drawOval(r, lung);
      canvas.drawOval(r, edge);
    }
    canvas.drawRRect(RRect.fromRectAndRadius(Rect.fromLTWH(s.width * .47, s.height * .12, s.width * .06, s.height * .8), const Radius.circular(3)), Paint()..color = const Color(0x998B93A3));
    for (var i = 0; i < 6; i++) {
      final y = s.height * (.25 + i * .1);
      final p = Path()
        ..moveTo(s.width * .14, y)
        ..quadraticBezierTo(s.width * .3, y - s.height * .07, s.width * .5, y)
        ..quadraticBezierTo(s.width * .7, y - s.height * .07, s.width * .86, y);
      canvas.drawPath(p, edge);
    }
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

/// Shares the report message with the test-result PDF attached. The phone's share sheet opens;
/// the lab user picks WhatsApp and the chat (prototype numbers are dummy, so none is filled in).
Future<void> shareReportOnWhatsApp(BuildContext context, Voucher v) async {
  final messenger = ScaffoldMessenger.of(context);
  try {
    final bytes = await buildReportPdf(v);
    final name = reportFileName(v);
    XFile file;
    if (kIsWeb) {
      file = XFile.fromData(bytes, mimeType: 'application/pdf', name: name);
    } else {
      final path = '${(await getTemporaryDirectory()).path}/$name';
      await File(path).writeAsBytes(bytes, flush: true);
      file = XFile(path, mimeType: 'application/pdf', name: name);
    }
    await SharePlus.instance.share(ShareParams(text: reportShareText(v), subject: '${tests[v.test]!.name} report', files: [file], fileNameOverrides: [name]));
  } catch (_) {
    messenger.showSnackBar(const SnackBar(content: Text('Could not share the report from this phone.')));
  }
}

class WhatsAppShareButton extends StatelessWidget {
  const WhatsAppShareButton(this.voucher, {super.key});
  final Voucher voucher;

  @override
  Widget build(BuildContext context) {
    return OutlinedButton.icon(
      key: const Key('share-whatsapp'),
      style: OutlinedButton.styleFrom(foregroundColor: const Color(0xFF128C7E), side: const BorderSide(color: Color(0xFF25D366))),
      onPressed: () => shareReportOnWhatsApp(context, voucher),
      icon: const Icon(Icons.chat),
      label: const Text('Share report + PDF on WhatsApp'),
    );
  }
}

/// Tells the lab user, in words, when the phone is offline, what is waiting to upload, anything the server refused,
/// and when the phone must sign in again (queued work is kept).
class SyncBanner extends StatelessWidget {
  const SyncBanner({super.key});

  Future<void> _signInAgain(BuildContext context) async {
    final c = TextEditingController();
    String? error;
    var busy = false;
    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, set) => AlertDialog(
          title: const Text('Sign in again'),
          content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('Enter the password for ${store.lab?.username ?? 'your account'}. Work waiting on this phone is kept and uploaded.', style: const TextStyle(color: Brand.muted, fontSize: 13)),
            const SizedBox(height: 12),
            TextField(key: const Key('again-password'), controller: c, obscureText: true, autofocus: true, decoration: const InputDecoration(labelText: 'Password')),
            if (error != null) Padding(padding: const EdgeInsets.only(top: 10), child: Text(error!, style: const TextStyle(color: Brand.red, fontWeight: FontWeight.w600))),
          ]),
          actions: [
            TextButton(onPressed: busy ? null : () => Navigator.pop(ctx), child: const Text('Not now')),
            FilledButton(
              style: FilledButton.styleFrom(minimumSize: const Size(110, 44)),
              onPressed: busy
                  ? null
                  : () async {
                      set(() => busy = true);
                      try {
                        await store.signInAgain(c.text);
                        if (ctx.mounted) Navigator.pop(ctx);
                      } on ApiException catch (e) {
                        set(() {
                          busy = false;
                          error = e.offline ? 'No connection. Try again when the phone is online.' : e.message;
                        });
                      } catch (_) {
                        set(() {
                          busy = false;
                          error = 'Something went wrong. Please try again.';
                        });
                      }
                    },
              child: Text(busy ? 'Signing in…' : 'Sign in'),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: store,
      builder: (context, _) {
        final problem = store.problems.isEmpty ? null : store.problems.first;
        if (store.online && store.waiting == 0 && problem == null && !store.needsSignIn) return const SizedBox.shrink();
        final String text;
        if (store.needsSignIn) {
          text = 'Sign in again to keep uploading${store.waiting == 0 ? '' : ' (${store.waiting} item${store.waiting == 1 ? '' : 's'} waiting)'}. If this keeps appearing, check the phone\'s date and time.';
        } else {
          text = problem ?? (store.online
              ? '${store.waiting} item${store.waiting == 1 ? '' : 's'} waiting to upload'
              : 'Offline${store.waiting == 0 ? ' – you can keep working' : ' – ${store.waiting} item${store.waiting == 1 ? '' : 's'} waiting to upload'}');
        }
        final bad = problem != null || store.needsSignIn;
        return Semantics(
          liveRegion: true,
          child: Material(
            color: bad ? Brand.redSoft : Brand.amberSoft,
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
              child: Row(children: [
                Icon(bad ? Icons.error_outline : (store.online ? Icons.cloud_upload_outlined : Icons.cloud_off), size: 20, color: bad ? Brand.red : Brand.amber),
                const SizedBox(width: 10),
                Expanded(child: Text(text, key: const Key('sync-banner'), style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: bad ? Brand.red : Brand.amber))),
                if (store.needsSignIn)
                  TextButton(key: const Key('sign-in-again'), onPressed: () => _signInAgain(context), child: const Text('Sign in'))
                else if (problem != null)
                  TextButton(onPressed: () => store.dismissProblem(), child: const Text('OK'))
                else
                  TextButton(onPressed: store.syncing ? null : () => store.sync(), child: Text(store.syncing ? 'Syncing…' : 'Sync')),
              ]),
            ),
          ),
        );
      },
    );
  }
}
