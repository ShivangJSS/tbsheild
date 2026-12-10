import 'package:flutter/material.dart';

import '../data/store.dart';
import '../theme.dart';
import '../widgets/common.dart';
import 'home_visits.dart';
import 'result_screen.dart';
import 'scan_screen.dart';
import 'success_screen.dart';

/// Shown after a scan: either the validation error, or the beneficiary +
/// test details with identity check and "Confirm test done".
class VoucherScreen extends StatefulWidget {
  const VoucherScreen({super.key, required this.check});
  final VoucherCheck check;

  @override
  State<VoucherScreen> createState() => _VoucherScreenState();
}

class _VoucherScreenState extends State<VoucherScreen> {
  bool _nameAge = false;
  bool _mobile = false;

  void _scanAgain() => Navigator.of(context).pushReplacement(MaterialPageRoute<void>(builder: (_) => const ScanScreen()));

  Future<void> _confirm() async {
    final scanned = widget.check.voucher!;
    final t = tests[scanned.test]!;
    try {
      await store.markTestDone(scanned);
    } catch (_) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(backgroundColor: Brand.red, content: Text('This could not be saved on the phone. Please try again.')));
      return;
    }
    if (!mounted) return;
    final v = store.voucher(scanned.id) ?? scanned;     // the saved copy, with the test date
    final now = await showModalBottomSheet<bool>(
      context: context,
      showDragHandle: true,
      builder: (ctx) => Padding(
        padding: const EdgeInsets.fromLTRB(20, 0, 20, 28),
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          const Icon(Icons.check_circle, color: Brand.green, size: 48),
          const SizedBox(height: 8),
          Text(t.skinTest ? 'Skin test placed' : (t.imaging ? 'X-ray taken' : 'Sample collected'), textAlign: TextAlign.center, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w800)),
          const SizedBox(height: 4),
          Text(
            t.skinTest
                ? 'Voucher marked used. ${v.isHome ? 'Visit the home again' : 'Ask the beneficiary to return'} on ${fmtShort(v.readFrom)}–${fmtShort(v.dueBy)}${v.isHome ? ' to read the test' : ''}. Record the reading from "Pending".'
                : 'Voucher marked used. Submit the report now, or later from "Pending" when it is ready (expected by ${fmtShort(v.dueBy)}).',
            textAlign: TextAlign.center,
            style: const TextStyle(color: Brand.muted),
          ),
          const SizedBox(height: 18),
          if (t.skinTest)
            FilledButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('OK – read later'))
          else ...[
            FilledButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Submit report later')),
            const SizedBox(height: 8),
            OutlinedButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Report is ready – submit now')),
          ],
        ]),
      ),
    );
    if (!mounted) return;
    if (now == true) {
      Navigator.of(context).pushReplacement(MaterialPageRoute<void>(builder: (_) => ResultScreen(voucher: v)));
    } else {
      Navigator.of(context).pushReplacement(MaterialPageRoute<void>(builder: (_) => SuccessScreen(voucher: v, pending: true)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final check = widget.check;
    return Scaffold(
      appBar: AppBar(title: Text(check.ok ? 'Verify beneficiary' : 'Voucher check')),
      body: check.ok ? _valid(check.voucher!) : _invalid(check),
    );
  }

  Widget _invalid(VoucherCheck c) {
    final v = c.voucher;
    return ListView(padding: const EdgeInsets.all(16), children: [
      Container(
        padding: const EdgeInsets.all(20),
        decoration: BoxDecoration(color: Brand.redSoft, borderRadius: BorderRadius.circular(20), border: Border.all(color: const Color(0xFFFECACA))),
        child: Column(children: [
          const CircleAvatar(radius: 30, backgroundColor: Colors.white, child: Icon(Icons.error_outline, color: Brand.red, size: 36)),
          const SizedBox(height: 12),
          Text(c.error!, style: const TextStyle(fontSize: 19, fontWeight: FontWeight.w800, color: Brand.red)),
          const SizedBox(height: 6),
          Text(c.detail ?? '', textAlign: TextAlign.center, style: const TextStyle(color: Brand.ink, height: 1.4)),
        ]),
      ),
      if (v != null) ...[
        const SizedBox(height: 14),
        SectionCard(
          title: 'Voucher details',
          child: Column(children: [
            InfoRow('Voucher', v.id),
            InfoRow('Test', tests[v.test]!.name),
            InfoRow('Beneficiary', '${v.ben.name}, ${v.ben.age}${v.ben.sex}'),
            InfoRow('Valid till', fmtDate(v.validTill)),
          ]),
        ),
      ],
      const SizedBox(height: 18),
      FilledButton.icon(onPressed: _scanAgain, icon: const Icon(Icons.qr_code_scanner), label: const Text('Scan another voucher')),
      const SizedBox(height: 8),
      OutlinedButton(onPressed: () => Navigator.pop(context), child: const Text('Back to home')),
    ]);
  }

  Widget _valid(Voucher v) {
    final b = v.ben;
    final t = tests[v.test]!;
    final ready = _nameAge && _mobile;
    return Column(children: [
      Expanded(
        child: ListView(padding: const EdgeInsets.all(16), children: [
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(color: Brand.greenSoft, borderRadius: BorderRadius.circular(16), border: Border.all(color: const Color(0xFFA7F3D0))),
            child: const Row(children: [
              Icon(Icons.verified, color: Brand.green),
              SizedBox(width: 10),
              Expanded(child: Text('Valid voucher for your lab · no payment by the beneficiary', style: TextStyle(color: Brand.green, fontWeight: FontWeight.w700))),
            ]),
          ),
          const SizedBox(height: 14),
          SectionCard(
            child: Row(children: [
              TestBadge(v.test, large: true),
              const SizedBox(width: 12),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(t.name, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w800)),
                  Text('${v.id} · valid till ${fmtDate(v.validTill)}', style: const TextStyle(fontSize: 12.5, color: Brand.muted)),
                ]),
              ),
            ]),
          ),
          const SizedBox(height: 12),
          SectionCard(
            title: 'Beneficiary',
            child: Column(children: [
              Row(children: [
                CircleAvatar(radius: 26, backgroundColor: Brand.blueSoft, child: Text(b.name.split(' ').map((s) => s[0]).take(2).join(), style: const TextStyle(fontWeight: FontWeight.w800, color: Brand.blue))),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(b.name, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w800)),
                    Text('${b.age} years · ${b.sex == 'F' ? 'Female' : 'Male'} · ${b.id}', style: const TextStyle(color: Brand.muted)),
                  ]),
                ),
              ]),
              const Divider(height: 24),
              InfoRow('Mobile', b.maskedMobile),
              InfoRow('Category', b.category),
              InfoRow('Referred by', '${b.doctor}\n${b.facility}'),
              InfoRow('Issued on', fmtDate(v.issued)),
            ]),
          ),
          if (v.isHome) ...[
            const SizedBox(height: 12),
            SectionCard(
              title: 'Home visit',
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(visitWhen(v).$1, style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: Brand.tealDark)),
                const SizedBox(height: 8),
                HomeContact(v),
              ]),
            ),
          ],
          const SizedBox(height: 12),
          SectionCard(
            title: 'Identity check',
            child: Column(children: [
              CheckboxListTile(
                contentPadding: EdgeInsets.zero,
                value: _nameAge,
                onChanged: (x) => setState(() => _nameAge = x ?? false),
                title: const Text('Name and age confirmed with the beneficiary', style: TextStyle(fontSize: 14)),
                controlAffinity: ListTileControlAffinity.leading,
              ),
              CheckboxListTile(
                contentPadding: EdgeInsets.zero,
                value: _mobile,
                onChanged: (x) => setState(() => _mobile = x ?? false),
                title: Text('Last 4 digits of mobile match (${b.maskedMobile.substring(b.maskedMobile.length - 4)})', style: const TextStyle(fontSize: 14)),
                controlAffinity: ListTileControlAffinity.leading,
              ),
            ]),
          ),
        ]),
      ),
      SafeArea(
        top: false,
        child: Container(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 12),
          decoration: const BoxDecoration(color: Colors.white, border: Border(top: BorderSide(color: Brand.line))),
          child: FilledButton.icon(
            onPressed: ready ? _confirm : null,
            icon: const Icon(Icons.task_alt),
            label: Text(t.imaging ? 'Confirm X-ray done' : (t.skinTest ? 'Confirm skin test placed' : 'Confirm sample collected')),
          ),
        ),
      ),
    ]);
  }
}
