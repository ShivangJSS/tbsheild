import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../data/store.dart';
import '../theme.dart';
import 'voucher_screen.dart';

/// Scans the voucher QR with the phone camera (mobile_scanner package).
/// The voucher number can be typed when the QR cannot be read.
class ScanScreen extends StatefulWidget {
  const ScanScreen({super.key});

  @override
  State<ScanScreen> createState() => _ScanScreenState();
}

class _ScanScreenState extends State<ScanScreen> with SingleTickerProviderStateMixin {
  late final AnimationController _line = AnimationController(vsync: this, duration: const Duration(milliseconds: 1800))..repeat(reverse: true);
  final MobileScannerController _camera = MobileScannerController(formats: const [BarcodeFormat.qrCode]);
  bool _torch = false;
  bool _handled = false;
  bool _checking = false;

  @override
  void dispose() {
    _camera.dispose();
    _line.dispose();
    super.dispose();
  }

  /// First QR seen by the camera opens the voucher; later frames are ignored.
  void _onDetect(BarcodeCapture capture) {
    if (_handled || !mounted) return;
    final code = capture.barcodes.map((b) => b.rawValue).whereType<String>().where((s) => s.trim().isNotEmpty).firstOrNull;
    if (code == null) return;
    _open(code);
  }

  Future<void> _toggleTorch() async {
    try {
      await _camera.toggleTorch();
      if (mounted) setState(() => _torch = !_torch);
    } catch (_) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('The flash is not available on this phone.')));
    }
  }

  Widget _cameraError(BuildContext context, MobileScannerException e) {
    final denied = e.errorCode == MobileScannerErrorCode.permissionDenied;
    return Container(
      color: Colors.black,
      alignment: Alignment.center,
      padding: const EdgeInsets.all(28),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        const Icon(Icons.no_photography, color: Colors.white70, size: 44),
        const SizedBox(height: 12),
        Text(denied ? 'Camera permission is off' : 'The camera could not be opened', textAlign: TextAlign.center, style: const TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.w700)),
        const SizedBox(height: 6),
        Text(
          denied ? 'Allow the camera for TB Shield in the phone settings (Apps → TB Shield → Permissions), then open the scanner again. You can also enter the code below.' : 'You can enter the voucher code below instead.',
          textAlign: TextAlign.center,
          style: const TextStyle(color: Colors.white70, fontSize: 13, height: 1.4),
        ),
      ]),
    );
  }

  Future<void> _open(String code) async {
    if (_handled) return;
    _handled = true;
    setState(() => _checking = true);
    final check = await store.lookup(code);     // from the phone's list; asks the server only for a code the phone does not know
    if (!mounted) return;
    Navigator.of(context).pushReplacement(MaterialPageRoute<void>(builder: (_) => VoucherScreen(check: check)));
  }

  Future<void> _manual() async {
    final c = TextEditingController(text: 'VCH-26-');
    final code = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Enter voucher code'),
        content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('Type the code printed below the QR (e.g. VCH-26-0105).', style: TextStyle(color: Brand.muted, fontSize: 13)),
          const SizedBox(height: 12),
          TextField(key: const Key('voucher-code'), controller: c, autofocus: true, textCapitalization: TextCapitalization.characters, decoration: const InputDecoration(labelText: 'Voucher code')),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(style: FilledButton.styleFrom(minimumSize: const Size(100, 44)), onPressed: () => Navigator.pop(ctx, c.text), child: const Text('Verify')),
        ],
      ),
    );
    if (code != null && code.trim().isNotEmpty && code.trim().toUpperCase() != 'VCH-26-') _open(code);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black,
        title: const Text('Scan voucher QR'),
        actions: [
          IconButton(tooltip: 'Flash', onPressed: _toggleTorch, icon: Icon(_torch ? Icons.flash_on : Icons.flash_off)),
        ],
      ),
      body: Column(
        children: [
          Expanded(
            child: LayoutBuilder(builder: (context, c) {
              final size = (c.maxWidth * .72).clamp(200.0, 320.0);
              return Stack(alignment: Alignment.center, children: [
                Positioned.fill(child: MobileScanner(controller: _camera, onDetect: _onDetect, errorBuilder: _cameraError)),
                SizedBox(
                  width: size,
                  height: size,
                  child: Stack(children: [
                    Positioned.fill(child: CustomPaint(painter: _Corners())),
                    AnimatedBuilder(
                      animation: _line,
                      builder: (_, _) => Positioned(
                        left: 12,
                        right: 12,
                        top: 12 + (size - 24) * _line.value,
                        child: Container(height: 2.5, decoration: BoxDecoration(color: Brand.orange, boxShadow: [BoxShadow(color: Brand.orange.withValues(alpha: .7), blurRadius: 12)])),
                      ),
                    ),
                  ]),
                ),
                const Positioned(
                  bottom: 24,
                  child: Text('Point the camera at the voucher QR code', style: TextStyle(color: Colors.white, fontSize: 14, shadows: [Shadow(blurRadius: 6)])),
                ),
              ]);
            }),
          ),
          Container(
            padding: EdgeInsets.fromLTRB(16, 16, 16, MediaQuery.paddingOf(context).bottom + 16),
            decoration: const BoxDecoration(color: Colors.white, borderRadius: BorderRadius.vertical(top: Radius.circular(24))),
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              const Text('The camera reads the QR code by itself. QR not readable?', textAlign: TextAlign.center, style: TextStyle(fontSize: 12.5, color: Brand.muted)),
              const SizedBox(height: 8),
              OutlinedButton.icon(onPressed: _manual, icon: const Icon(Icons.keyboard), label: const Text('Enter code manually')),
              if (_checking) const Padding(padding: EdgeInsets.only(top: 10), child: Center(child: Text('Checking the voucher…', style: TextStyle(color: Brand.muted)))),
            ]),
          ),
        ],
      ),
    );
  }
}

class _Corners extends CustomPainter {
  @override
  void paint(Canvas canvas, Size s) {
    final p = Paint()
      ..color = Colors.white
      ..strokeWidth = 4
      ..style = PaintingStyle.stroke
      ..strokeCap = StrokeCap.round;
    const l = 34.0;
    for (final c in [
      [Offset.zero, const Offset(l, 0), const Offset(0, l)],
      [Offset(s.width, 0), Offset(s.width - l, 0), const Offset(0, l) + Offset(s.width, 0)],
      [Offset(0, s.height), Offset(l, s.height), Offset(0, s.height - l)],
      [Offset(s.width, s.height), Offset(s.width - l, s.height), Offset(s.width, s.height - l)],
    ]) {
      canvas.drawLine(c[0], c[1], p);
      canvas.drawLine(c[0], c[2], p);
    }
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}
