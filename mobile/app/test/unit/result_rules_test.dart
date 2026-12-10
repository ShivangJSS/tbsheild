// What a lab must attach before an X-ray result can be submitted.
import 'package:flutter_test/flutter_test.dart';
import 'package:tbshield_lab/screens/result_screen.dart';

void main() {
  test('X-ray result: an image or the report PDF is enough; with neither it cannot be submitted', () {
    expect(xrayFileMissing(imaging: true, images: 0, hasPdf: false, correcting: false), isTrue);
    expect(xrayFileMissing(imaging: true, images: 0, hasPdf: true, correcting: false), isFalse, reason: 'a PDF alone is accepted');
    expect(xrayFileMissing(imaging: true, images: 1, hasPdf: false, correcting: false), isFalse);
    expect(xrayFileMissing(imaging: true, images: 2, hasPdf: true, correcting: false), isFalse);
  });

  test('other tests and corrections do not need a file', () {
    expect(xrayFileMissing(imaging: false, images: 0, hasPdf: false, correcting: false), isFalse);
    expect(xrayFileMissing(imaging: true, images: 0, hasPdf: false, correcting: true), isFalse);
  });
}
