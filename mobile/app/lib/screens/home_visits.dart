import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../data/store.dart';
import '../theme.dart';
import '../widgets/common.dart';
import '../widgets/remark.dart';

/// Home visits still to be made, the earliest first. Works offline.
class HomeVisitsScreen extends StatelessWidget {
  const HomeVisitsScreen({super.key});

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Home visits')),
        body: ListenableBuilder(
          listenable: store,
          builder: (context, _) {
            final visits = store.homeVisits;
            if (visits.isEmpty) {
              return const Center(child: Padding(padding: EdgeInsets.all(24), child: Text('No home visits to make.', style: TextStyle(color: Brand.muted))));
            }
            return ListView.separated(
              padding: const EdgeInsets.all(16),
              itemCount: visits.length,
              separatorBuilder: (_, _) => const SizedBox(height: 12),
              itemBuilder: (_, i) => SectionCard(child: HomeVisitTile(visits[i])),
            );
          },
        ),
      );
}

/// When the next visit is, in words, and whether that day has passed.
(String, bool) visitWhen(Voucher v) {
  if (v.isReadingVisit) {
    final late = v.pendingState == PendingState.overdue;
    return (late ? 'Second visit to read the skin test: 72 h window passed' : 'Second visit to read the skin test: ${fmtShort(v.readFrom)}–${fmtShort(v.dueBy)}', late);
  }
  if (v.visitOn == null) return ('No date given. Call to agree one, by ${fmtShort(v.validTill)}', false);
  if (v.visitOn!.isBefore(today)) return ('Preferred date was ${fmtShort(v.visitOn!)}. Call to agree a new one', true);
  return (isoDate(v.visitOn!) == isoDate(today) ? 'Today' : 'Preferred date: ${fmtDate(v.visitOn!)}', false);
}

Future<void> _open(BuildContext context, Uri uri, String problem) async {
  final messenger = ScaffoldMessenger.of(context);
  var opened = false;
  try {
    opened = await launchUrl(uri, mode: LaunchMode.externalApplication);
  } catch (_) {/* no app on this phone can open it */}
  if (!opened) messenger.showSnackBar(SnackBar(content: Text(problem)));
}

class HomeVisitTile extends StatelessWidget {
  const HomeVisitTile(this.v, {super.key});
  final Voucher v;

  @override
  Widget build(BuildContext context) {
    final (text, late) = visitWhen(v);
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        TestBadge(v.test),
        const SizedBox(width: 12),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(v.ben.name, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 14.5)),
            Text('${v.id} · valid till ${fmtShort(v.validTill)}', style: const TextStyle(fontSize: 12, color: Brand.muted)),
            const SizedBox(height: 2),
            Text(text, style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: late ? Brand.red : Brand.tealDark)),
          ]),
        ),
      ]),
      const SizedBox(height: 8),
      HomeContact(v),
      RemarkBar(v),
    ]);
  }
}

/// Address with call and map buttons. Shown only while a visit is still to be made.
class HomeContact extends StatelessWidget {
  const HomeContact(this.v, {super.key});
  final Voucher v;

  @override
  Widget build(BuildContext context) {
    final address = v.visitAddress, mobile = v.contactMobile;
    if (address == null && mobile == null) {
      return const Text('Connect to the internet to download the address.', style: TextStyle(fontSize: 12.5, color: Brand.amber, fontWeight: FontWeight.w600));
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      if (address != null)
        Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Icon(Icons.home_outlined, size: 18, color: Brand.muted),
          const SizedBox(width: 6),
          Expanded(child: Text(address, style: const TextStyle(fontSize: 13.5, height: 1.35))),
        ]),
      const SizedBox(height: 8),
      Wrap(spacing: 8, runSpacing: 8, children: [
        if (mobile != null)
          OutlinedButton.icon(
            style: _small,
            onPressed: () => _open(context, Uri(scheme: 'tel', path: '+91$mobile'), 'This phone cannot make calls. Number: +91 $mobile'),
            icon: const Icon(Icons.call, size: 18),
            label: const Text('Call'),
          ),
        if (address != null)
          OutlinedButton.icon(
            style: _small,
            onPressed: () => _open(context, Uri.parse('geo:0,0?q=${Uri.encodeComponent(address)}'), 'No maps app was found on this phone.'),
            icon: const Icon(Icons.map_outlined, size: 18),
            label: const Text('Map'),
          ),
      ]),
    ]);
  }

  static final _small = OutlinedButton.styleFrom(minimumSize: const Size(108, 44), padding: const EdgeInsets.symmetric(horizontal: 14));
}
