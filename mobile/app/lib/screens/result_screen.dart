import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';
import 'package:path_provider/path_provider.dart';

import '../data/store.dart';
import '../theme.dart';
import '../widgets/common.dart';
import 'success_screen.dart';

/// Result entry for a voucher whose test is done.
/// CXR: images + impression · IGRA: result + optional values · TST/Cy-TB: induration in mm.
/// An X-ray result needs a file from the lab: the image (camera or gallery) or the radiology report as a PDF. Either is enough.
/// A correction may be sent without a new file.
bool xrayFileMissing({required bool imaging, required int images, required bool hasPdf, required bool correcting}) =>
    imaging && images == 0 && !hasPdf && !correcting;

class ResultScreen extends StatefulWidget {
  const ResultScreen({super.key, required this.voucher, this.correcting = false});
  final Voucher voucher;
  /// Replace a result that was already submitted (needs a reason; beneficiary and coordinator are told).
  final bool correcting;

  @override
  State<ResultScreen> createState() => _ResultScreenState();
}

class _ResultScreenState extends State<ResultScreen> {
  String? _result;
  final List<String> _imagePaths = [];      // photos taken or chosen on this phone
  String? _pdfPath;
  int get _images => _imagePaths.length;
  bool get _pdf => _pdfPath != null;
  bool _saving = false;
  final _remarks = TextEditingController();
  final _mm = TextEditingController();
  final _cad = TextEditingController();
  final _reporter = TextEditingController();
  late DateTime _reportDate = today;
  final _reason = TextEditingController();
  bool _keepPrevious = false;

  @override
  void initState() {
    super.initState();
    if (widget.correcting) {
      _result = widget.voucher.result;
      _remarks.text = widget.voucher.remarks ?? '';
    }
  }

  TestType get _t => tests[widget.voucher.test]!;

  void _onMm(String s) {
    final mm = double.tryParse(s);
    if (mm == null) return;
    final cutoff = widget.voucher.test == 'TST' ? 10 : 5;
    setState(() => _result = mm >= cutoff ? _t.results[0] : _t.results[1]);
  }

  /// A skin-test reading and the chosen result must agree (the server checks the same).
  bool get _mismatch {
    final mm = double.tryParse(_mm.text.trim()), cut = _t.cutoffMm;
    if (!_t.skinTest || mm == null || cut == null || _result == null || _result!.startsWith('Not read')) return false;
    return _result!.startsWith('Positive') != (mm >= cut);
  }

  /// What is still missing before the report can be submitted (empty = ready).
  List<String> get _missing => [
        if (xrayFileMissing(imaging: _t.imaging, images: _images, hasPdf: _pdf, correcting: widget.correcting)) 'add the X-ray image or the report PDF',
        if (_t.skinTest && _result != _t.results[2] && _mm.text.trim().isEmpty) 'enter the induration in mm',
        if (_result == null) (_t.imaging ? 'select the impression' : 'select the result'),
        if (_mismatch) 'check the result: it does not match the reading in mm',
        if (widget.correcting && _reason.text.trim().isEmpty) 'give the reason for the correction',
      ];

  Future<void> _pickDate() async {
    final d = await showDatePicker(context: context, initialDate: _reportDate, firstDate: widget.voucher.used ?? today, lastDate: today, helpText: _t.skinTest ? 'Date read' : 'Report date');
    if (d != null) setState(() => _reportDate = d);
  }

  /// Copies a picked file into the app's own folder, so it is still there when the upload happens later.
  Future<String> _keep(String path) async {
    final dir = Directory('${(await getApplicationDocumentsDirectory()).path}/attachments');
    await dir.create(recursive: true);
    final ext = path.contains('.') ? path.substring(path.lastIndexOf('.')).toLowerCase() : '.jpg';
    final to = '${dir.path}/${DateTime.now().microsecondsSinceEpoch}$ext';
    await File(path).copy(to);
    return to;
  }

  Future<void> _pickImage(ImageSource source) async {
    try {
      final x = await ImagePicker().pickImage(source: source, imageQuality: 85, maxWidth: 2400, maxHeight: 2400);
      if (x == null) return;
      final kept = await _keep(x.path);
      if (mounted) setState(() => _imagePaths.add(kept));
    } catch (_) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('The camera or gallery could not be opened. Check the app permissions.')));
    }
  }

  Future<void> _pickPdf() async {
    try {
      final r = await FilePicker.pickFiles(type: FileType.custom, allowedExtensions: const ['pdf']);
      final path = r.isEmpty ? null : r.first.path;
      if (path == null) return;
      if (await File(path).length() > 10 * 1024 * 1024) {
        if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('The PDF is larger than 10 MB.')));
        return;
      }
      final kept = await _keep(path);
      if (mounted) setState(() => _pdfPath = kept);
    } catch (_) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('The file could not be opened.')));
    }
  }

  Future<void> _submit() async {
    final missing = _missing;
    if (missing.isNotEmpty) {
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(SnackBar(behavior: SnackBarBehavior.floating, backgroundColor: Brand.red, content: Text('To submit, please ${missing.join(' and ')}.')));
      return;
    }
    if (_saving) return;
    setState(() => _saving = true);
    // The radiologist's name and the CAD score travel in the remarks.
    final remarks = [_remarks.text.trim(), if (_reporter.text.trim().isNotEmpty) 'Reported by: ${_reporter.text.trim()}', if (_cad.text.trim().isNotEmpty) 'CAD score: ${_cad.text.trim()}'].where((s) => s.isNotEmpty).join(' · ');
    final mm = _t.skinTest ? double.tryParse(_mm.text.trim()) : null;
    final id = widget.voucher.id;
    try {
      if (widget.correcting) {
        await store.correctResult(widget.voucher, _result!, _reason.text.trim(), remarks: remarks, readingMm: mm, images: List.of(_imagePaths), pdf: _pdfPath, keepPrevious: _keepPrevious);
      } else {
        await store.submitResult(widget.voucher, _result!, remarks: remarks, readingMm: mm, reportDate: _reportDate, images: List.of(_imagePaths), pdf: _pdfPath);
      }
    } catch (_) {
      if (mounted) {
        setState(() => _saving = false);
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(backgroundColor: Brand.red, content: Text('The report could not be saved on this phone. Please try again.')));
      }
      return;
    }
    if (!mounted) return;
    Navigator.of(context).pushReplacement(MaterialPageRoute<void>(builder: (_) => SuccessScreen(voucher: store.voucher(id) ?? widget.voucher, corrected: widget.correcting)));
  }

  @override
  Widget build(BuildContext context) {
    final v = widget.voucher;
    return Scaffold(
      appBar: AppBar(title: Text(widget.correcting ? 'Correct ${_t.short} result' : '${_t.short} result')),
      body: Column(children: [
        Expanded(
          child: ListView(padding: const EdgeInsets.all(16), children: [
            SectionCard(
              child: Row(children: [
                TestBadge(v.test, large: true),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(v.ben.name, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w800)),
                    Text('${v.ben.age}${v.ben.sex} · ${v.id}', style: const TextStyle(fontSize: 12.5, color: Brand.muted)),
                  ]),
                ),
              ]),
            ),
            if (widget.correcting) ...[
              const SizedBox(height: 12),
              SectionCard(
                title: 'Correcting a submitted result',
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('Submitted on ${fmtDate(v.resultDate ?? today)}: ${v.result}', style: const TextStyle(fontWeight: FontWeight.w700)),
                  for (final c in v.corrections) Text('Earlier correction: $c', style: const TextStyle(fontSize: 12, color: Brand.muted)),
                  const SizedBox(height: 10),
                  TextField(controller: _reason, onChanged: (_) => setState(() {}), decoration: const InputDecoration(labelText: 'Reason for correction *', hintText: 'e.g. typing mistake – 1500 mm entered instead of 15 mm')),
                  const SizedBox(height: 10),
                  const Text('Final report to send to MIS', style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700)),
                  RadioListTile<bool>(dense: true, contentPadding: EdgeInsets.zero, value: false, groupValue: _keepPrevious, onChanged: (x) => setState(() => _keepPrevious = x ?? false), title: const Text('Use current (corrected) report as Final', style: TextStyle(fontSize: 13))),
                  RadioListTile<bool>(dense: true, contentPadding: EdgeInsets.zero, value: true, groupValue: _keepPrevious, onChanged: (x) => setState(() => _keepPrevious = x ?? false), title: const Text('Keep previous report as Final (discard correction)', style: TextStyle(fontSize: 13))),
                  const SizedBox(height: 4),
                  const Text('Only the Final report is shown to doctors and TB care coordinators. Super Admin can view both.', style: TextStyle(fontSize: 12, color: Brand.amber)),
                ]),
              ),
            ],
            if (!widget.correcting) ...[
            const SizedBox(height: 12),
            SectionCard(
              title: 'Report timeline',
              child: Column(children: [
                InfoRow(_t.skinTest ? 'Placed on' : (_t.imaging ? 'X-ray taken' : 'Sample on'), '${fmtDate(v.used ?? today)} (${v.daysSinceTest == 0 ? 'today' : '${v.daysSinceTest} day${v.daysSinceTest == 1 ? '' : 's'} ago'})'),
                InkWell(
                  onTap: _pickDate,
                  child: Row(children: [
                    SizedBox(width: 118, child: Text(_t.skinTest ? 'Date read' : 'Report date', style: const TextStyle(color: Brand.muted))),
                    Expanded(child: Text(fmtDate(_reportDate), style: const TextStyle(fontWeight: FontWeight.w700))),
                    const Icon(Icons.edit_calendar, size: 20, color: Brand.blue),
                  ]),
                ),
                if (v.used != null && v.pendingState == PendingState.early)
                  Container(
                    margin: const EdgeInsets.only(top: 10),
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(color: Brand.amberSoft, borderRadius: BorderRadius.circular(10)),
                    child: Text('${v.daysSinceTest == 0 ? 'Placed today' : 'Only ${v.daysSinceTest * 24} h since placement'}. Read from ${fmtShort(v.readFrom)} (48–72 h) for a valid result.', style: const TextStyle(fontSize: 12.5, color: Brand.amber)),
                  ),
                if (v.used != null && v.pendingState == PendingState.overdue)
                  Container(
                    margin: const EdgeInsets.only(top: 10),
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(color: Brand.redSoft, borderRadius: BorderRadius.circular(10)),
                    child: Text(v.isSkinTest ? 'The 72 h reading window has passed. Record the reading if taken, otherwise choose "Not read".' : 'Report expected by ${fmtShort(v.dueBy)}. Please submit as soon as possible.', style: const TextStyle(fontSize: 12.5, color: Brand.red)),
                  ),
              ]),
            ),
            ],
            const SizedBox(height: 12),
            if (_t.imaging) ..._xray() else if (_t.skinTest) ..._skin() else ..._igra(),
            const SizedBox(height: 12),
            SectionCard(
              title: 'Remarks (optional)',
              child: TextField(controller: _remarks, maxLines: 3, decoration: const InputDecoration(hintText: 'Any note for the referring doctor')),
            ),
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(color: Brand.tealSoft, borderRadius: BorderRadius.circular(14)),
              child: const Row(children: [
                Icon(Icons.info_outline, color: Brand.teal, size: 20),
                SizedBox(width: 10),
                Expanded(child: Text('The report is saved on this phone first and uploaded when there is a connection. The beneficiary then gets a message (the result is not written in it) and the care coordinator is alerted.', style: TextStyle(fontSize: 12.5, color: Brand.tealDark))),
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
              onPressed: _saving ? null : _submit,
              style: _missing.isEmpty ? null : FilledButton.styleFrom(backgroundColor: Brand.blue.withValues(alpha: .55)),
              icon: const Icon(Icons.cloud_upload),
              label: Text(widget.correcting ? 'Save correction' : 'Submit report'),
            ),
          ),
        ),
      ]),
    );
  }

  List<Widget> _xray() => [
        SectionCard(
          title: 'X-ray image or report (PDF) *',
          trailing: Text('${_images + (_pdf ? 1 : 0)} added', style: const TextStyle(fontSize: 12, color: Brand.muted)),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            if (_images > 0)
              Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: Wrap(spacing: 10, runSpacing: 10, children: [
                  for (var i = 0; i < _images; i++)
                    Stack(children: [
                      ClipRRect(borderRadius: BorderRadius.circular(12), child: Image.file(File(_imagePaths[i]), width: 92, height: 92, fit: BoxFit.cover, semanticLabel: 'X-ray image ${i + 1}')),
                      Positioned(
                        right: 2,
                        top: 2,
                        child: InkWell(
                          onTap: () => setState(() => _imagePaths.removeAt(i)),
                          child: const CircleAvatar(radius: 11, backgroundColor: Colors.white, child: Icon(Icons.close, size: 14, color: Brand.red)),
                        ),
                      ),
                    ]),
                ]),
              ),
            Row(children: [
              Expanded(child: OutlinedButton.icon(onPressed: () => _pickImage(ImageSource.camera), icon: const Icon(Icons.photo_camera), label: const Text('Camera'))),
              const SizedBox(width: 10),
              Expanded(child: OutlinedButton.icon(onPressed: () => _pickImage(ImageSource.gallery), icon: const Icon(Icons.photo_library), label: const Text('Gallery'))),
            ]),
            const SizedBox(height: 8),
            _pdfButton('Attach radiology report (PDF)'),
          ]),
        ),
        const SizedBox(height: 12),
        SectionCard(
          title: 'Impression *',
          child: Column(children: [
            for (final r in _t.results)
              OptionTile(
                label: r,
                selected: _result == r,
                color: r.startsWith('Normal') ? Brand.green : Brand.orange,
                subtitle: r.contains('suggestive') ? 'Beneficiary will be referred for NAAT by the facility' : null,
                onTap: () => setState(() => _result = r),
              ),
          ]),
        ),
        const SizedBox(height: 12),
        SectionCard(
          title: 'Reporting details',
          child: Column(children: [
            TextField(controller: _cad, keyboardType: TextInputType.number, decoration: const InputDecoration(labelText: 'AI / CAD score (optional)', hintText: '0–100')),
            const SizedBox(height: 10),
            TextField(controller: _reporter, decoration: const InputDecoration(labelText: 'Reported by (radiologist)')),
          ]),
        ),
      ];

  List<Widget> _igra() => [
        SectionCard(
          title: 'IGRA result *',
          child: Column(children: [
            for (final r in _t.results)
              OptionTile(
                label: r,
                selected: _result == r,
                color: r == 'Negative' ? Brand.green : (r == 'Positive' ? Brand.orange : Brand.muted),
                onTap: () => setState(() => _result = r),
              ),
          ]),
        ),
        const SizedBox(height: 12),
        SectionCard(
          title: 'Lab report (optional)',
          child: Column(children: [
            _pdfButton('Attach lab report (PDF)'),
          ]),
        ),
      ];

  List<Widget> _skin() => [
        SectionCard(
          title: 'Induration reading *',
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('Read 48–72 h after placement. Cut-off: ≥${widget.voucher.test == 'TST' ? 10 : 5} mm is positive.', style: const TextStyle(fontSize: 12.5, color: Brand.muted)),
            const SizedBox(height: 10),
            TextField(
              controller: _mm,
              onChanged: _onMm,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w700),
              decoration: const InputDecoration(suffixText: 'mm', labelText: 'Induration'),
            ),
            const SizedBox(height: 12),
            for (final r in _t.results)
              OptionTile(
                label: r,
                selected: _result == r,
                color: r.startsWith('Negative') ? Brand.green : (r.startsWith('Positive') ? Brand.orange : Brand.muted),
                subtitle: r == 'Not read' ? (widget.voucher.isHome ? 'The test was not read within 72 h' : 'Beneficiary did not return within 72 h') : null,
                onTap: () => setState(() => _result = r),
              ),
          ]),
        ),
      ];

  Widget _pdfButton(String label) => _pdf
      ? Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(color: const Color(0xFFF1F5F9), borderRadius: BorderRadius.circular(12)),
          child: Row(children: [
            const Icon(Icons.picture_as_pdf, color: Brand.red),
            const SizedBox(width: 10),
            Expanded(child: Text('Report PDF attached', style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13))),
            IconButton(tooltip: 'Remove the PDF', onPressed: () => setState(() => _pdfPath = null), icon: const Icon(Icons.close, size: 18)),
          ]),
        )
      : OutlinedButton.icon(onPressed: _pickPdf, icon: const Icon(Icons.attach_file), label: Text(label));
}
