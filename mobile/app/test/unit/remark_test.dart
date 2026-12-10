// A lab user's remark that the beneficiary did not come (7 Dec 2026): what can be saved, and when it is offered.
import 'package:flutter_test/flutter_test.dart';
import 'package:tbshield_lab/data/models.dart';

Voucher voucher(VStatus status, {bool home = false, int validDays = 5}) =>
    Voucher('V1', const Beneficiary('B1', 'Test Person', 40, 'F', '98xxxxxx01', 'Clinic', 'Doctor'), 'IGRA', today, today.add(Duration(days: validDays)), status, qrToken: 't', isHome: home);

void main() {
  test('a remark needs a reason from the list; "Other" needs a note', () {
    expect(remarkProblem(null, ''), isNotNull);
    expect(remarkProblem('Went on holiday', ''), isNotNull);
    expect(remarkProblem('Did not come', ''), isNull);
    expect(remarkProblem('Other', '   '), isNotNull);
    expect(remarkProblem('Other', 'Shifted to another town'), isNull);
    expect(remarkProblem('Did not come', 'x' * 301), isNotNull);
  });

  test('a remark is offered only while something is waiting', () {
    expect(voucher(VStatus.reportPending).canRemark, isTrue);
    expect(voucher(VStatus.issued, home: true).canRemark, isTrue, reason: 'a home visit not yet made');
    expect(voucher(VStatus.issued).canRemark, isFalse, reason: 'the lab does not know who is expected to walk in');
    expect(voucher(VStatus.issued, home: true, validDays: -1).canRemark, isFalse);
    expect(voucher(VStatus.used).canRemark, isFalse);
    expect(voucher(VStatus.cancelled).canRemark, isFalse);
  });

  test('a remark reads as reason and note', () {
    expect(LabRemark('Not at home', null, 'Divya', DateTime(2026, 12, 7)).text, 'Not at home');
    expect(LabRemark('Other', 'Shifted', null, DateTime(2026, 12, 7)).text, 'Other: Shifted');
  });
}
