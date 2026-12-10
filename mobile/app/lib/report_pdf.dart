import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart' show rootBundle;
import 'package:pdf/pdf.dart';
import 'package:pdf/widgets.dart' as pw;

import 'data/store.dart';
import 'widgets/common.dart' show brandDisclaimer;

/// The PDF's built-in font covers Latin-1 only, so a few symbols are written in plain text.
String _a(String s) => s.replaceAll('–', '-').replaceAll('—', '-').replaceAll('≥', '>= ').replaceAll('≤', '<= ').replaceAll('→', 'to').replaceAll('’', "'").replaceAll(RegExp(r'[^\x00-\xFF]'), '');

String reportFileName(Voucher v) => '${tests[v.test]!.short.replaceAll('-', '')}-report-${v.id}.pdf';

Future<pw.ImageProvider?> _logo(String file) async {
  try {
    return pw.MemoryImage((await rootBundle.load('assets/logos/$file')).buffer.asUint8List());
  } catch (_) {
    return null;
  }
}

/// One-page test report that goes to the beneficiary with the WhatsApp message.
Future<Uint8List> buildReportPdf(Voucher v) async {
  final t = tests[v.test]!;
  final flag = await _logo('us-flag.png'), reach = await _logo('reach.png'), jsi = await _logo('jsi.png');
  const ink = PdfColor.fromInt(0xFF102D68);
  const muted = PdfColor.fromInt(0xFF64748B);
  final positive = (v.result ?? '').contains('Positive') || (v.result ?? '').contains('Abnormal');

  pw.Widget row(String k, String val) => pw.Padding(
        padding: const pw.EdgeInsets.symmetric(vertical: 4),
        child: pw.Row(crossAxisAlignment: pw.CrossAxisAlignment.start, children: [
          pw.SizedBox(width: 150, child: pw.Text(k, style: const pw.TextStyle(color: muted, fontSize: 11))),
          pw.Expanded(child: pw.Text(_a(val), style: pw.TextStyle(fontSize: 11, fontWeight: pw.FontWeight.bold))),
        ]),
      );

  pw.Widget section(String title, List<pw.Widget> rows) => pw.Container(
        margin: const pw.EdgeInsets.only(top: 14),
        padding: const pw.EdgeInsets.all(12),
        decoration: pw.BoxDecoration(border: pw.Border.all(color: PdfColors.grey400, width: .6), borderRadius: pw.BorderRadius.circular(6)),
        child: pw.Column(crossAxisAlignment: pw.CrossAxisAlignment.start, children: [
          pw.Text(title.toUpperCase(), style: pw.TextStyle(fontSize: 9, color: ink, fontWeight: pw.FontWeight.bold, letterSpacing: .8)),
          pw.SizedBox(height: 4),
          ...rows,
        ]),
      );

  final doc = pw.Document(title: '${t.name} report ${v.id}', author: labNameOf(v.labId));
  doc.addPage(pw.Page(
    pageFormat: PdfPageFormat.a4,
    margin: const pw.EdgeInsets.all(36),
    build: (_) => pw.Column(crossAxisAlignment: pw.CrossAxisAlignment.stretch, children: [
      // Branding guideline: U.S. flag far left, REACH in the middle, JSI far right, one line.
      pw.Row(mainAxisAlignment: pw.MainAxisAlignment.spaceBetween, crossAxisAlignment: pw.CrossAxisAlignment.center, children: [
        if (flag != null) pw.Image(flag, height: 44) else pw.SizedBox(),
        if (reach != null) pw.Image(reach, height: 28) else pw.SizedBox(),
        if (jsi != null) pw.Image(jsi, height: 44) else pw.SizedBox(),
      ]),
      pw.SizedBox(height: 14),
      pw.Container(
        padding: const pw.EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        color: ink,
        child: pw.Row(mainAxisAlignment: pw.MainAxisAlignment.spaceBetween, children: [
          pw.Text(_a('${t.name} report'), style: pw.TextStyle(color: PdfColors.white, fontSize: 15, fontWeight: pw.FontWeight.bold)),
          pw.Text(v.id, style: const pw.TextStyle(color: PdfColors.white, fontSize: 11)),
        ]),
      ),
      section('Beneficiary', [
        row('Name', v.ben.name),
        row('Beneficiary ID', v.ben.id),
        row('Age / Gender', '${v.ben.age} / ${v.ben.sex}'),
        row('Referred by', '${v.ben.doctor}, ${v.ben.facility}'),
      ]),
      section('Test', [
        row('Test', t.name),
        row('Lab', labNameOf(v.labId)),
        row('Test done on', fmtDate(v.used ?? today)),
        row('Reported on', fmtDate(v.resultDate ?? today)),
      ]),
      pw.Container(
        margin: const pw.EdgeInsets.only(top: 14),
        padding: const pw.EdgeInsets.all(14),
        decoration: pw.BoxDecoration(color: positive ? const PdfColor.fromInt(0xFFFFF1E6) : const PdfColor.fromInt(0xFFE8F6EE), borderRadius: pw.BorderRadius.circular(6)),
        child: pw.Column(crossAxisAlignment: pw.CrossAxisAlignment.start, children: [
          pw.Text('RESULT', style: pw.TextStyle(fontSize: 9, color: ink, fontWeight: pw.FontWeight.bold, letterSpacing: .8)),
          pw.SizedBox(height: 4),
          pw.Text(_a(v.result ?? 'Report pending'), style: pw.TextStyle(fontSize: 18, fontWeight: pw.FontWeight.bold)),
          if ((v.remarks ?? '').trim().isNotEmpty) ...[pw.SizedBox(height: 6), pw.Text(_a('Remarks: ${v.remarks}'), style: const pw.TextStyle(fontSize: 11))],
          if (t.imaging && v.attachments > 0) ...[pw.SizedBox(height: 6), pw.Text('X-ray image or report uploaded to the MIS for the referring doctor.', style: const pw.TextStyle(fontSize: 10, color: muted))],
        ]),
      ),
      if (v.corrections.isNotEmpty)
        section('Corrected report', [
          pw.Text('This report replaces the earlier one.', style: const pw.TextStyle(fontSize: 11)),
          for (final c in v.corrections) pw.Text(_a(c), style: const pw.TextStyle(fontSize: 10, color: muted)),
        ]),
      pw.SizedBox(height: 14),
      pw.Text(_a('Please show this report to your doctor at ${v.ben.facility}. Do not start or stop any medicine on your own.'), style: const pw.TextStyle(fontSize: 11)),
      pw.Spacer(),
      pw.Divider(color: PdfColors.grey400, thickness: .6),
      pw.Text(_a('Generated from the TB Shield lab app. Prototype with sample data - not a real medical report.'), style: const pw.TextStyle(fontSize: 8, color: muted)),
      pw.SizedBox(height: 3),
      pw.Text(_a(brandDisclaimer), style: const pw.TextStyle(fontSize: 7.5, color: muted)),
    ]),
  ));
  return doc.save();
}
