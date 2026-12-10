// QA: X-ray images and report PDFs queued on the phone.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';
import 'package:tbshield_lab/data/store.dart';

import 'qa_support_test.dart';

void main() {
  sqfliteFfiInit();
  final mis = Mis();
  setUpAll(() async {
    await needServer();
    await mis.signIn('priya.s');
  });

  Future<List> attachmentsOnServer(Voucher v) async => (await mis.call('GET', '/results/${v.resultId}'))['attachments'] as List;

  test('attachment: image and PDF queued offline are uploaded once when the connection returns', () async {
    final v = (await mis.issue('Attach Anjali', mobileNo(16), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    final image = tempJpeg(5000);
    final pdf = File('${Directory.systemTemp.path}/tbshield-qa-${DateTime.now().microsecondsSinceEpoch}.pdf')..writeAsBytesSync([...'%PDF-1.4\n'.codeUnits, ...List.filled(2000, 32), ...'\n%%EOF\n'.codeUnits]);
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', images: [image.path], pdf: pdf.path);
    await s.sync();
    expect(s.waiting, 4, reason: 'two actions and two files');
    expect(s.voucher(id)!.attachments, 2);
    p.net.on = true;
    await settle(s);
    expect(s.waiting, 0);
    expect(s.problems, isEmpty);
    final files = await attachmentsOnServer(s.voucher(id)!);
    expect(files.map((a) => a['kind']).toSet(), {'X-ray image', 'Report PDF'});
    expect(files.firstWhere((a) => a['kind'] == 'X-ray image')['size_bytes'], image.lengthSync());
    await settle(s);
    expect(p.net.log.where((l) => l.endsWith('/attachments')).length, 2, reason: 'each file is sent once');
  });

  test('attachment: an X-ray result with only the report PDF, and no image, reaches the server', () async {
    final v = (await mis.issue('Attach Pdf Only', mobileNo(18), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    final pdf = File('${Directory.systemTemp.path}/tbshield-qa-${DateTime.now().microsecondsSinceEpoch}.pdf')..writeAsBytesSync([...'%PDF-1.4\n'.codeUnits, ...List.filled(3000, 32), ...'\n%%EOF\n'.codeUnits]);
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', pdf: pdf.path);
    await settle(s);
    expect(s.waiting, 0);
    expect(s.problems, isEmpty);
    final files = await attachmentsOnServer(s.voucher(id)!);
    expect(files.map((a) => [a['kind'], a['mime_type'], a['size_bytes']]).toList(), [['Report PDF', 'application/pdf', pdf.lengthSync()]]);
    expect((await mis.call('GET', '/results/${s.voucher(id)!.resultId}'))['result'], isNotNull, reason: 'the result itself is saved');
  });

  test('attachment: an image added with a correction while offline is uploaded', () async {
    final v = (await mis.issue('Attach Banu', mobileNo(16), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal');
    await settle(s);
    p.net.on = false;
    await s.correctResult(s.voucher(id)!, 'Abnormal – other findings', 'Second reading', images: [tempJpeg().path]);
    expect(s.waiting, 2);
    p.net.on = true;
    await settle(s);
    expect(s.waiting, 0);
    expect((await attachmentsOnServer(s.voucher(id)!)).length, 1);
  });

  test('attachment: the reply to an image upload is lost; the retry does not store the image twice', () async {
    final v = (await mis.issue('Attach Chitra', mobileNo(16), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    p.net.loseNextReply('POST', '/attachments');
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', images: [tempJpeg().path]);
    await s.sync();
    await settle(s);
    expect(s.waiting, 0);
    expect(s.problems, isEmpty);
    expect((await attachmentsOnServer(s.voucher(id)!)).length, 1);
  });

  test('attachment: file deleted from the phone before the upload - the user is told, the report itself is uploaded, nothing stays waiting', () async {
    final v = (await mis.issue('Attach Devi', mobileNo(16), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    final image = tempJpeg();
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', images: [image.path]);
    image.deleteSync(); // e.g. the cache was cleared by the system
    p.net.on = true;
    await settle(s);
    expect(s.waiting, 0);
    expect(s.problems.single, contains('could not be found'));
    expect((await mis.call('GET', '/vouchers/$id'))['status'], 'Used');
    expect(await attachmentsOnServer(s.voucher(id)!), isEmpty);
  });

  test('attachment: a file that was NOT uploaded is not counted as an attachment of the result', () async {
    // DEFECT: Voucher.attachments counts every attachment_queue row of the result, whatever its sync_status (store.dart:154-157), so a file
    // that failed ('failed': missing on the phone, or refused by the server) still counts. report_pdf.dart:90 prints
    // "X-ray image uploaded to the MIS for the referring doctor." on the patient's report when attachments > 0 - a false statement here.
    // The problem message (store.dart:426) also does not say WHICH voucher lost its image, so the lab cannot attach it again.
    final v = (await mis.issue('Attach Eswari', mobileNo(16), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    final image = tempJpeg();
    p.net.on = false;
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', images: [image.path]);
    image.deleteSync();
    p.net.on = true;
    await settle(s);
    expect(await attachmentsOnServer(s.voucher(id)!), isEmpty);
    expect(s.voucher(id)!.attachments, 0, reason: 'the server holds no image for this result');
    expect(s.problems.single, contains(id), reason: 'the message must say which voucher');
  });

  test('attachment: a temporary server fault (503) during the upload is retried at the next sync', () async {
    // DEFECT: _pushFiles() marks the attachment 'failed' for EVERY answer other than "offline" or 401 (store.dart:431-434) - including
    // 429 (rate limit, which is on in production), 500, 502, 503 and 504. A 'failed' attachment is never tried again (the query at
    // store.dart:420 takes only 'pending'; the attempts column is counted but never used) and is no longer counted in "waiting to upload".
    // One gateway hiccup and the X-ray never reaches the doctor; the only trace is a one-time banner that names no voucher.
    final v = (await mis.issue('Attach Fathima', mobileNo(16), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    p.net.failNext('POST', '/attachments', 503);
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', images: [tempJpeg().path]);
    await settle(s);
    await settle(s);
    expect((await attachmentsOnServer(s.voucher(id)!)).length, 1, reason: 'the image must reach the server once the fault has passed');
  });

  test('attachment: a file of the wrong type is refused by the server and the user is told', () async {
    final v = (await mis.issue('Attach Gowri', mobileNo(16), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    final notAnImage = File('${Directory.systemTemp.path}/tbshield-qa-${DateTime.now().microsecondsSinceEpoch}.jpg')..writeAsStringSync('this is not a picture');
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', images: [notAnImage.path]);
    await settle(s);
    expect(s.waiting, 0);
    expect(s.problems.single, contains('JPG'));
    expect(await attachmentsOnServer(s.voucher(id)!), isEmpty);
  });

  test('attachment: after sign-out and sign-in the phone still knows that the result has an image', () async {
    // DEFECT (minor): the attachment count comes only from this phone's own upload queue (store.dart:154-157, :183); the server's voucher
    // payload carries no attachment information (services/lab.py voucher_payload). After a sign-out/sign-in, on a second phone, or after a
    // restore, Voucher.attachments is 0 for a result whose X-ray IS on the server, so the report PDF made on the phone (report_pdf.dart:90)
    // leaves out the "X-ray image uploaded" line.
    final v = (await mis.issue('Attach Hema', mobileNo(16), [['CXR', 'L01']])).first;
    final id = '${v['voucher_id']}';
    final p = await phoneFor('ramesh.lab');
    final s = p.store;
    await s.markTestDone(s.voucher(id)!);
    await s.submitResult(s.voucher(id)!, 'Normal', images: [tempJpeg().path]);
    await settle(s);
    expect(s.voucher(id)!.attachments, 1);
    expect((await attachmentsOnServer(s.voucher(id)!)).length, 1);
    await s.logout();
    await p.signIn();
    expect(s.voucher(id)!.status, VStatus.used);
    expect(s.voucher(id)!.attachments, 1);
  });
}
