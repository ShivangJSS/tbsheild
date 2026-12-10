/// What the lab app shows. Filled from the phone's own database (SQLite), which is kept in step with the server.

DateTime get today {
  final n = DateTime.now();
  return DateTime(n.year, n.month, n.day);
}

class Lab {
  const Lab(this.id, this.name, this.district, this.tests, this.phone, this.user, this.username);
  final String id, name, district, phone, user, username;
  final List<String> tests;
}

class TestType {
  const TestType(this.id, this.short, this.name, this.results, this.optionIds, {this.skinTest = false, this.imaging = false, this.tatDays, this.cutoffMm});
  final String id, short, name;
  final List<String> results;

  /// Result wording -> the server's id for it.
  final Map<String, int> optionIds;
  final bool skinTest, imaging;
  final int? tatDays;
  final double? cutoffMm;
  String? labelOf(int? optionId) {
    for (final e in optionIds.entries) {
      if (e.value == optionId) return e.key;
    }
    return null;
  }
}

/// The few details a lab may see about the person.
class Beneficiary {
  const Beneficiary(this.id, this.name, this.age, this.sex, this.maskedMobile, this.facility, this.doctor, {this.indexName, this.relation, this.condition, this.type});
  final String id, name, sex, maskedMobile, facility, doctor;
  final int age;
  final String? indexName, relation, condition, type;
  bool get isContact => type == 'HHC' || (type == null && indexName != null);

  /// "Household contact (Wife)" or "High-risk · Diabetes", leaving out what is not known.
  String get category => isContact ? 'Household contact${relation == null || relation!.isEmpty ? '' : ' ($relation)'}' : 'High-risk${condition == null || condition!.isEmpty ? '' : ' · $condition'}';
  String get coordinator => 'the care coordinator';
}

enum VStatus { issued, reportPending, used, expired, cancelled }

enum PendingState { early, due, overdue }

/// Status shown in History: Pending (test done, report awaited) -> Complete (report submitted) -> Edited (result corrected later).
enum HStatus { pending, complete, edited }

const voucherStatusText = {'Issued': VStatus.issued, 'Report pending': VStatus.reportPending, 'Used': VStatus.used, 'Expired': VStatus.expired, 'Cancelled': VStatus.cancelled};

/// All tests this lab is registered for, by id. Filled when the phone syncs.
final Map<String, TestType> tests = {};

class Voucher {
  Voucher(this.id, this.ben, this.test, this.issued, this.validTill, this.status, {required this.qrToken, this.labId, this.used, this.result, this.resultDate, this.remarks, this.readingMm,
      this.resultUuid, this.resultId, this.touchedAt = '', this.waiting = false, this.attachments = 0, this.isHome = false, this.visitOn, this.visitAddress, this.contactMobile, List<String>? corrections, List<LabRemark>? labRemarks})
      : corrections = corrections ?? [],
        labRemarks = labRemarks ?? [];
  final String id, test, qrToken;
  final Beneficiary ben;
  final DateTime issued, validTill;
  VStatus status;
  String? labId;
  String? get forLab => labId;
  DateTime? used;
  String? result;
  DateTime? resultDate;
  String? remarks;
  double? readingMm;
  String? resultUuid;
  int? resultId;
  String touchedAt;

  /// True while something done on this phone has not reached the server yet.
  bool waiting;
  int attachments;

  /// The lab goes to the person's home. The address and full number are on the phone only while a visit is still to be made.
  final bool isHome;
  final DateTime? visitOn;
  final String? visitAddress, contactMobile;

  /// Before the test; and for a skin test also after it, because someone must go back to read it.
  bool get homeVisitDue => isHome && ((status == VStatus.issued && !validTill.isBefore(today)) || (status == VStatus.reportPending && isSkinTest));
  bool get isReadingVisit => isHome && status == VStatus.reportPending;

  /// The day of the next visit: the reading day for a skin test that was placed, otherwise the preferred date (may be empty).
  DateTime? get nextVisit => isReadingVisit ? DateTime(readFrom.year, readFrom.month, readFrom.day) : visitOn;

  /// Notes by the lab that the person did not come, oldest first. They change no status.
  final List<LabRemark> labRemarks;

  /// A remark can be added while something is still waiting: the report or reading, or a home visit not yet made.
  bool get canRemark => status == VStatus.reportPending || (isHome && status == VStatus.issued && !validTill.isBefore(today));

  /// Earlier results replaced by the lab, newest last (e.g. "Normal → Abnormal · reason · 24 Nov").
  final List<String> corrections;
  bool get canCorrect => result != null && status == VStatus.used;
  HStatus get historyStatus => status == VStatus.reportPending ? HStatus.pending : (corrections.isEmpty ? HStatus.complete : HStatus.edited);
  DateTime get lastDate => resultDate ?? used ?? issued;

  // ----- report-later tracking (test done today, report submitted days later) -----
  int get daysSinceTest => used == null ? 0 : today.difference(DateTime(used!.year, used!.month, used!.day)).inDays;
  bool get isSkinTest => tests[test]?.skinTest ?? false;

  /// Skin tests are read 48–72 h after placement; other tests have a report turnaround.
  DateTime get readFrom => used!.add(const Duration(days: 2));
  DateTime get dueBy => used!.add(Duration(days: isSkinTest ? 3 : (tests[test]?.tatDays ?? 3)));

  PendingState get pendingState {
    if (isSkinTest && today.isBefore(DateTime(readFrom.year, readFrom.month, readFrom.day))) return PendingState.early;
    return today.isAfter(DateTime(dueBy.year, dueBy.month, dueBy.day)) ? PendingState.overdue : PendingState.due;
  }

  String get pendingNote {
    final ago = daysSinceTest == 0 ? 'today' : (daysSinceTest == 1 ? '1 day ago' : '$daysSinceTest days ago');
    final done = isSkinTest ? 'Placed $ago' : (test == 'CXR' ? 'X-ray taken $ago' : 'Sample collected $ago');
    switch (pendingState) {
      case PendingState.early:
        return '$done · ${isHome ? 'visit again' : 'read'} from ${fmtShort(readFrom)}';
      case PendingState.due:
        return isSkinTest ? '$done · ${isHome ? 'visit again' : 'read'} by ${fmtShort(dueBy)}' : '$done · report due ${fmtShort(dueBy)}';
      case PendingState.overdue:
        final late = today.difference(DateTime(dueBy.year, dueBy.month, dueBy.day)).inDays;
        return isSkinTest ? '$done · 72 h window passed' : '$done · overdue by $late day${late == 1 ? '' : 's'}';
    }
  }

  String get qrPayload => 'TBS:$qrToken';
}

/// What a lab user can say about a test that is still waiting. The server accepts exactly these.
const remarkReasons = ['Did not come', 'Not at home', 'Asked for another day', 'Could not be reached by phone', 'Other'];

class LabRemark {
  const LabRemark(this.reason, this.note, this.by, this.at);
  final String reason;
  final String? note, by;
  final DateTime at;
  String get text => '$reason${note == null || note!.isEmpty ? '' : ': $note'}';
}

/// Why a remark cannot be saved, or null if it can.
String? remarkProblem(String? reason, String note) {
  if (reason == null || !remarkReasons.contains(reason)) return 'Choose a reason.';
  if (reason == 'Other' && note.trim().isEmpty) return 'Write what happened.';
  if (note.trim().length > 300) return 'The note is too long (300 characters at most).';
  return null;
}

/// Result of looking up a scanned / typed code.
class VoucherCheck {
  VoucherCheck(this.code, {this.voucher, this.error, this.detail});
  final String code;
  final Voucher? voucher;
  final String? error, detail;
  bool get ok => error == null;
}

const _months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
String fmtShort(DateTime d) => '${d.day.toString().padLeft(2, '0')} ${_months[d.month - 1]}';
String fmtDate(DateTime d) => '${d.day.toString().padLeft(2, '0')} ${_months[d.month - 1]} ${d.year}';
String isoDate(DateTime d) => '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
/// A time the server sent without a zone is UTC.
DateTime? parseUtc(Object? s) {
  if (s == null || '$s'.isEmpty) return null;
  final t = '$s'.replaceFirst(' ', 'T');
  return DateTime.parse(RegExp(r'(Z|[+-]\d\d:?\d\d)$').hasMatch(t) ? t : '${t}Z').toLocal();
}

/// Digits typed in an Indian script (for example १०५) as 105.
String asciiDigits(String s) {
  const zeros = [0x0660, 0x06F0, 0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66, 0x0CE6, 0x0D66];
  return String.fromCharCodes(s.runes.map((r) {
    for (final z in zeros) {
      if (r >= z && r <= z + 9) return 0x30 + (r - z);
    }
    return r;
  }));
}

DateTime? parseDate(Object? s) => (s == null || '$s'.isEmpty) ? null : DateTime.parse('$s'.length > 10 && !'$s'.contains('T') ? '$s'.replaceFirst(' ', 'T') : '$s');
