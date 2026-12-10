import 'package:flutter/material.dart';

import '../data/store.dart';
import '../theme.dart';
import '../widgets/common.dart';
import 'scan_screen.dart';

class SuccessScreen extends StatelessWidget {
  const SuccessScreen({super.key, required this.voucher, this.pending = false, this.corrected = false});
  final Voucher voucher;
  final bool pending, corrected;

  @override
  Widget build(BuildContext context) {
    final t = tests[voucher.test]!;
    return Scaffold(
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(20),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            const Spacer(),
            CircleAvatar(
              radius: 46,
              backgroundColor: pending ? Brand.amberSoft : Brand.greenSoft,
              child: Icon(pending ? Icons.schedule : Icons.check_circle, size: 60, color: pending ? Brand.amber : Brand.green),
            ),
            const SizedBox(height: 18),
            Text(pending ? 'Saved – report pending' : corrected ? 'Result corrected' : 'Report submitted', textAlign: TextAlign.center, style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w800, color: Brand.tealDark)),
            const SizedBox(height: 8),
            Text(
              pending
                  ? (t.skinTest
                      ? 'The voucher is marked as used. Read the skin test between ${fmtShort(voucher.readFrom)} and ${fmtShort(voucher.dueBy)} and record it from the Pending tab.'
                      : 'The voucher is marked as used. Submit the ${t.short} report from the Pending tab when it is ready (expected by ${fmtShort(voucher.dueBy)}).')
                  : corrected
                      ? '${voucher.ben.name}\'s ${t.short} result has been replaced. The earlier result is kept in the history.'
                      : '${voucher.ben.name}\'s ${t.short} result has been saved. It goes to the MIS as soon as there is a connection.',
              textAlign: TextAlign.center,
              style: const TextStyle(color: Brand.muted, height: 1.4),
            ),
            const SizedBox(height: 20),
            SectionCard(
              child: Column(children: [
                InfoRow('Beneficiary', '${voucher.ben.name} (${voucher.ben.id})'),
                InfoRow('Test', t.name),
                InfoRow('Voucher', '${voucher.id} · used'),
                if (!pending && voucher.result != null) ...[
                  const SizedBox(height: 4),
                  Row(children: [const SizedBox(width: 118, child: Text('Result', style: TextStyle(color: Brand.muted))), Pill.result(voucher.result!)]),
                ],
              ]),
            ),
            if (!pending) ...[
              const SizedBox(height: 12),
              _Shared(icon: Icons.chat, color: const Color(0xFF25D366), text: corrected ? 'Corrected report message for the beneficiary' : 'Report message for the beneficiary'),
              _Shared(icon: Icons.notifications_active, color: Brand.orange, text: 'Alert and task for the care coordinator'),
              _Shared(icon: Icons.local_hospital, color: Brand.blue, text: 'Visible to ${voucher.ben.facility} in the MIS'),
            ],
            const Spacer(),
            if (!pending) ...[WhatsAppShareButton(voucher), const SizedBox(height: 8)],
            FilledButton.icon(
              style: FilledButton.styleFrom(backgroundColor: Brand.orange),
              onPressed: () => Navigator.of(context).pushReplacement(MaterialPageRoute<void>(builder: (_) => const ScanScreen())),
              icon: const Icon(Icons.qr_code_scanner),
              label: const Text('Scan next voucher'),
            ),
            const SizedBox(height: 8),
            OutlinedButton(onPressed: () => Navigator.of(context).popUntil((r) => r.isFirst), child: const Text('Back to home')),
          ]),
        ),
      ),
    );
  }
}

class _Shared extends StatelessWidget {
  const _Shared({required this.icon, required this.color, required this.text});
  final IconData icon;
  final Color color;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(children: [
        Icon(icon, color: color, size: 20),
        const SizedBox(width: 10),
        Expanded(child: Text(text, style: const TextStyle(fontWeight: FontWeight.w600))),
        const Icon(Icons.done_all, color: Brand.sky, size: 18),
      ]),
    );
  }
}
