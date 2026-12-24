import 'package:flutter/material.dart';

import '../data/store.dart';
import '../theme.dart';

/// Under a waiting test: the latest remark, and a button to note that the beneficiary did not come.
/// The test stays as it is (pending); the care coordinator sees the remark in the MIS.
class RemarkBar extends StatelessWidget {
  const RemarkBar(this.v, {super.key});
  final Voucher v;

  @override
  Widget build(BuildContext context) {
    if (!v.canRemark && v.labRemarks.isEmpty) return const SizedBox.shrink();
    final last = v.labRemarks.isEmpty ? null : v.labRemarks.last;
    return Padding(
      padding: const EdgeInsets.only(top: 2, bottom: 8),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (last != null)
          Container(
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
            decoration: BoxDecoration(color: Brand.amberSoft, borderRadius: BorderRadius.circular(10)),
            child: Text(
              'Remark: ${last.text}\n${fmtShort(last.at)}${last.by == null ? '' : ' · ${last.by}'}${v.labRemarks.length > 1 ? ' · ${v.labRemarks.length} remarks in all' : ''}',
              style: const TextStyle(fontSize: 12.5, color: Brand.amber, height: 1.35),
            ),
          ),
        if (v.canRemark)
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton.icon(
              onPressed: () => askRemark(context, v),
              icon: const Icon(Icons.person_off_outlined, size: 18),
              label: Text(last == null ? 'Beneficiary did not come' : 'Add another remark'),
              style: TextButton.styleFrom(minimumSize: const Size(0, 44), padding: const EdgeInsets.symmetric(horizontal: 4)),
            ),
          ),
      ]),
    );
  }
}

/// Asks for the reason and an optional note, then saves the remark on the phone (it is uploaded at the next sync).
Future<void> askRemark(BuildContext context, Voucher v) async {
  final messenger = ScaffoldMessenger.of(context);
  final note = TextEditingController();
  String? reason = v.isHome && v.status == VStatus.issued ? 'Not at home' : 'Did not come';
  String? problem;
  final ok = await showDialog<bool>(
    context: context,
    builder: (context) => StatefulBuilder(
      builder: (context, setState) => AlertDialog(
        title: const Text('Beneficiary did not come'),
        content: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('${v.ben.name} · ${v.id}', style: const TextStyle(fontSize: 13, color: Brand.muted)),
            const SizedBox(height: 4),
            Text(
              v.status == VStatus.issued
                  ? 'This beneficiary will move to History with this remark. The care coordinator will see it.'
                  : 'The test stays in Pending. The care coordinator will see this remark.',
              style: const TextStyle(fontSize: 12.5, color: Brand.muted),
            ),
            const SizedBox(height: 12),
            DropdownButtonFormField<String>(
              key: const Key('remark-reason'),
              initialValue: reason,
              isExpanded: true,
              decoration: const InputDecoration(labelText: 'Reason'),
              items: [for (final r in remarkReasons) DropdownMenuItem(value: r, child: Text(r))],
              onChanged: (x) => setState(() => reason = x),
            ),
            const SizedBox(height: 12),
            TextField(
              key: const Key('remark-note'),
              controller: note,
              maxLength: 300,
              minLines: 2,
              maxLines: 4,
              textCapitalization: TextCapitalization.sentences,
              decoration: InputDecoration(labelText: reason == 'Other' ? 'What happened *' : 'Note (optional)', errorText: problem),
            ),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.of(context).pop(false), child: const Text('Back')),
          FilledButton(
            onPressed: () {
              final wrong = remarkProblem(reason, note.text);
              if (wrong != null) {
                setState(() => problem = wrong);
                return;
              }
              Navigator.of(context).pop(true);
            },
            child: const Text('Save remark'),
          ),
        ],
      ),
    ),
  );
  if (ok != true) return;
  await store.addRemark(v, reason!, note: note.text);
  messenger.showSnackBar(const SnackBar(content: Text('Remark saved. The test stays pending.')));
}
