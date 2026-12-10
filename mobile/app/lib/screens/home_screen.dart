import 'package:flutter/material.dart';

import '../config.dart';
import '../data/store.dart';
import '../theme.dart';
import '../widgets/common.dart';
import '../widgets/remark.dart';
import 'home_visits.dart';
import 'result_screen.dart';
import 'scan_screen.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int _tab = 0;

  void _scan() => Navigator.of(
    context,
  ).push(MaterialPageRoute<void>(builder: (_) => const ScanScreen()));

  @override
  Widget build(BuildContext context) {
    final lab = store.lab!;
    return ListenableBuilder(
      listenable: store,
      builder: (context, _) {
        final pages = [
          _HomeTab(onScan: _scan, onSeePending: () => setState(() => _tab = 1)),
          // Not const: these lists must redraw when a report is submitted or corrected.
          // ignore: prefer_const_constructors
          _PendingTab(),
          // ignore: prefer_const_constructors
          _HistoryTab(),
          const _ProfileTab(),
        ];
        // Back from Pending, History or Profile goes to the dashboard (Home tab). Back on Home leaves the app; the user stays signed in.
        return PopScope(
          canPop: _tab == 0,
          onPopInvokedWithResult: (didPop, _) {
            if (!didPop) setState(() => _tab = 0);
          },
          child: Scaffold(
            appBar: AppBar(
              title: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('TB Shield'),
                  Text(
                    lab.name,
                    style: const TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w500,
                      color: Color(0xFFD5E4E5),
                    ),
                  ),
                ],
              ),
              actions: [
                IconButton(
                  tooltip: 'Help',
                  icon: const Icon(Icons.support_agent),
                  onPressed: () => ScaffoldMessenger.of(context).showSnackBar(
                    const SnackBar(
                      content: Text(
                        'For help, contact your TB care coordinator or the REACH programme team.',
                      ),
                    ),
                  ),
                ),
              ],
            ),
            body: Column(children: [const SyncBanner(), Expanded(child: pages[_tab])]),
            floatingActionButton: _tab == 3
                ? null
                : FloatingActionButton.extended(
                    onPressed: _scan,
                    backgroundColor: Brand.orange,
                    foregroundColor: Colors.white,
                    icon: const Icon(Icons.qr_code_scanner),
                    label: const Text(
                      'Scan voucher',
                      style: TextStyle(fontWeight: FontWeight.w700),
                    ),
                  ),
            bottomNavigationBar: NavigationBar(
              selectedIndex: _tab,
              onDestinationSelected: (i) => setState(() => _tab = i),
              destinations: [
                const NavigationDestination(
                  icon: Icon(Icons.home_outlined),
                  selectedIcon: Icon(Icons.home),
                  label: 'Home',
                ),
                NavigationDestination(
                  icon: Badge(
                    isLabelVisible: store.pending.isNotEmpty,
                    label: Text('${store.pending.length}'),
                    child: const Icon(Icons.pending_actions_outlined),
                  ),
                  selectedIcon: const Icon(Icons.pending_actions),
                  label: 'Pending',
                ),
                const NavigationDestination(
                  icon: Icon(Icons.history),
                  label: 'History',
                ),
                const NavigationDestination(
                  icon: Icon(Icons.person_outline),
                  selectedIcon: Icon(Icons.person),
                  label: 'Profile',
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _HomeTab extends StatelessWidget {
  const _HomeTab({required this.onScan, required this.onSeePending});
  final VoidCallback onScan, onSeePending;

  @override
  Widget build(BuildContext context) {
    final lab = store.lab!;
    final pending = store.pending;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 150),
      children: [
        Container(
          padding: const EdgeInsets.all(18),
          decoration: BoxDecoration(
            gradient: const LinearGradient(
              colors: [Brand.blue, Brand.blueDark],
            ),
            borderRadius: BorderRadius.circular(20),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                '${DateTime.now().hour < 12 ? 'Good morning' : DateTime.now().hour < 17 ? 'Good afternoon' : 'Good evening'}, ${lab.user}',
                style: const TextStyle(
                  color: Colors.white,
                  fontSize: 19,
                  fontWeight: FontWeight.w800,
                ),
              ),
              const SizedBox(height: 4),
              Text(
                '${lab.name} · ${lab.district}',
                style: const TextStyle(color: Color(0xFFDCE6F8), fontSize: 13),
              ),
              const SizedBox(height: 12),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  for (final t in lab.tests)
                    Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 4,
                      ),
                      decoration: BoxDecoration(
                        color: Colors.white.withValues(
                          alpha: store.doesNow(t) ? .15 : .06,
                        ),
                        borderRadius: BorderRadius.circular(99),
                      ),
                      child: Text(
                        store.doesNow(t)
                            ? tests[t]!.name
                            : '${tests[t]!.short} · off',
                        style: TextStyle(
                          color: store.doesNow(t)
                              ? Colors.white
                              : Colors.white60,
                          fontSize: 11.5,
                          fontWeight: FontWeight.w600,
                          decoration: store.doesNow(t)
                              ? null
                              : TextDecoration.lineThrough,
                        ),
                      ),
                    ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(height: 14),
        Row(
          children: [
            _Stat('Today', '${store.doneToday}', 'tests done', Brand.blue),
            const SizedBox(width: 10),
            _Stat('Pending', '${pending.length}', 'reports', Brand.amber),
            const SizedBox(width: 10),
            _Stat(
              'This month',
              '${store.doneThisMonth}',
              'beneficiaries',
              Brand.teal,
            ),
          ],
        ),
        const SizedBox(height: 14),
        InkWell(
          onTap: onScan,
          borderRadius: BorderRadius.circular(20),
          child: Container(
            padding: const EdgeInsets.all(18),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(20),
              border: Border.all(color: Brand.orange, width: 1.5),
            ),
            child: const Row(
              children: [
                CircleAvatar(
                  radius: 28,
                  backgroundColor: Brand.orangeSoft,
                  child: Icon(
                    Icons.qr_code_scanner,
                    color: Brand.orange,
                    size: 30,
                  ),
                ),
                SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'Scan beneficiary QR',
                        style: TextStyle(
                          fontSize: 16,
                          fontWeight: FontWeight.w800,
                          color: Brand.ink,
                        ),
                      ),
                      SizedBox(height: 2),
                      Text(
                        'Ask the beneficiary to open the voucher on WhatsApp and scan it here.',
                        style: TextStyle(fontSize: 12.5, color: Brand.muted),
                      ),
                    ],
                  ),
                ),
                Icon(Icons.chevron_right, color: Brand.orange),
              ],
            ),
          ),
        ),
        const SizedBox(height: 14),
        if (store.homeVisits.isNotEmpty) ...[
          SectionCard(
            title: 'Home visits (${store.homeVisits.length})',
            trailing: TextButton(
              onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => const HomeVisitsScreen())),
              child: const Text('See all'),
            ),
            child: HomeVisitTile(store.homeVisits.first),
          ),
          const SizedBox(height: 14),
        ],
        SectionCard(
          title: 'Reports to upload',
          trailing: pending.isEmpty
              ? null
              : TextButton(
                  onPressed: onSeePending,
                  child: const Text('See all'),
                ),
          child: pending.isEmpty
              ? const Padding(
                  padding: EdgeInsets.symmetric(vertical: 8),
                  child: Text(
                    'All caught up – no pending reports.',
                    style: TextStyle(color: Brand.muted),
                  ),
                )
              : Column(
                  children: [for (final v in pending.take(3)) VoucherTile(v)],
                ),
        ),
        const SizedBox(height: 14),
        SectionCard(
          title: 'Recent activity',
          child: store.activity.isEmpty
              ? const Text(
                  'Scans and uploads you make today will appear here.',
                  style: TextStyle(color: Brand.muted),
                )
              : Column(
                  children: [
                    for (final a in store.activity.take(5))
                      ListTile(
                        dense: true,
                        contentPadding: EdgeInsets.zero,
                        leading: const Icon(
                          Icons.check_circle,
                          color: Brand.green,
                        ),
                        title: Text(a, style: const TextStyle(fontSize: 13.5)),
                        subtitle: const Text('Just now'),
                      ),
                  ],
                ),
        ),
        const BrandFooter(),
      ],
    );
  }
}

class _Stat extends StatelessWidget {
  const _Stat(this.label, this.value, this.sub, this.color);
  final String label, value, sub;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Expanded(
      child: Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(16),
          border: Border.all(color: Brand.line),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              label,
              style: const TextStyle(
                fontSize: 11.5,
                color: Brand.muted,
                fontWeight: FontWeight.w600,
              ),
            ),
            Text(
              value,
              style: TextStyle(
                fontSize: 24,
                fontWeight: FontWeight.w800,
                color: color,
              ),
            ),
            Text(sub, style: const TextStyle(fontSize: 11, color: Brand.muted)),
          ],
        ),
      ),
    );
  }
}

/// List row for a voucher handled by this lab.
class VoucherTile extends StatelessWidget {
  const VoucherTile(this.v, {super.key, this.history = false});
  final Voucher v;

  /// History rows show the Pending / Complete / Edited status and the result as text.
  final bool history;

  @override
  Widget build(BuildContext context) {
    final pending = v.status == VStatus.reportPending;
    return InkWell(
      onTap: pending
          ? () => Navigator.of(context).push(
              MaterialPageRoute<void>(builder: (_) => ResultScreen(voucher: v)),
            )
          : v.canCorrect && v.labId == store.lab?.id
          ? () => _askCorrect(context, v)
          : null,
      borderRadius: BorderRadius.circular(12),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 10),
        child: Row(
          children: [
            TestBadge(v.test),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    v.ben.name,
                    style: const TextStyle(
                      fontWeight: FontWeight.w700,
                      fontSize: 14.5,
                    ),
                  ),
                  Text(
                    '${v.id} · ${v.used != null ? fmtDate(v.used!) : ''}',
                    style: const TextStyle(fontSize: 12, color: Brand.muted),
                  ),
                  if (history && v.result != null)
                    Text(
                      'Result: ${v.result}',
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: Brand.tealDark,
                      ),
                    ),
                  if (!history && v.corrections.isNotEmpty)
                    const Text(
                      'Edited',
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: Brand.blue,
                      ),
                    ),
                  if (v.waiting) const Text('Waiting to upload', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Brand.amber)),
                  if (pending)
                    Text(
                      v.pendingNote,
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: switch (v.pendingState) {
                          PendingState.overdue => Brand.red,
                          PendingState.early => Brand.muted,
                          PendingState.due => Brand.amber,
                        },
                      ),
                    ),
                ],
              ),
            ),
            if (history)
              Pill.history(v.historyStatus)
            else if (pending)
              switch (v.pendingState) {
                PendingState.early => const Pill(
                  'Wait',
                  fg: Brand.muted,
                  bg: Color(0xFFF1F5F9),
                ),
                PendingState.overdue => Pill(
                  v.isSkinTest ? 'Read' : 'Overdue',
                  fg: Brand.red,
                  bg: Brand.redSoft,
                ),
                PendingState.due => Pill(
                  v.isSkinTest ? 'Read' : 'Submit',
                  fg: Brand.blue,
                  bg: Brand.blueSoft,
                ),
              }
            else if (v.result != null)
              Pill.result(v.result!),
          ],
        ),
      ),
    );
  }
}

void _askCorrect(BuildContext context, Voucher v) {
  showModalBottomSheet<void>(
    context: context,
    builder: (ctx) => SafeArea(
      child: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              '${tests[v.test]!.short} · ${v.ben.name}',
              style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w800),
            ),
            const SizedBox(height: 4),
            Text(
              'Submitted result: ${v.result}',
              style: const TextStyle(color: Brand.muted),
            ),
            for (final c in v.corrections)
              Text(
                'Edited: $c',
                style: const TextStyle(fontSize: 12.5, color: Brand.blue),
              ),
            const SizedBox(height: 16),
            WhatsAppShareButton(v),
            const SizedBox(height: 8),
            FilledButton.icon(
              onPressed: () {
                Navigator.of(ctx).pop();
                Navigator.of(context).push(
                  MaterialPageRoute<void>(
                    builder: (_) => ResultScreen(voucher: v, correcting: true),
                  ),
                );
              },
              icon: const Icon(Icons.edit),
              label: const Text('Correct this result'),
            ),
            const SizedBox(height: 8),
            OutlinedButton(
              onPressed: () => Navigator.of(ctx).pop(),
              child: const Text('Close'),
            ),
          ],
        ),
      ),
    ),
  );
}

class _PendingTab extends StatelessWidget {
  const _PendingTab();

  @override
  Widget build(BuildContext context) {
    final list = store.pending;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 96),
      children: [
        Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: Brand.amberSoft,
            borderRadius: BorderRadius.circular(14),
          ),
          child: Text(
            '${list.length} report${list.length == 1 ? '' : 's'} to submit${store.overdueCount > 0 ? ' · ${store.overdueCount} overdue' : ''}.\n'
            'Tests done earlier whose report comes later: X-ray reported within 2 days, IGRA within 3 days, skin tests read 48–72 h after placement. Tap a row to submit.',
            style: const TextStyle(
              fontSize: 12.5,
              color: Brand.amber,
              height: 1.4,
            ),
          ),
        ),
        const SizedBox(height: 12),
        if (list.isEmpty)
          const Padding(
            padding: EdgeInsets.all(40),
            child: Center(
              child: Text(
                'No pending reports 🎉',
                style: TextStyle(color: Brand.muted),
              ),
            ),
          )
        else
          SectionCard(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [for (final v in list) ...[VoucherTile(v), RemarkBar(v)]]),
          ),
      ],
    );
  }
}

class _HistoryTab extends StatefulWidget {
  const _HistoryTab();

  @override
  State<_HistoryTab> createState() => _HistoryTabState();
}

class _HistoryTabState extends State<_HistoryTab> {
  String _q = '';

  @override
  Widget build(BuildContext context) {
    final all = store.history;
    final q = _q.trim().toLowerCase();
    final list = q.isEmpty
        ? all
        : all
              .where(
                (v) =>
                    v.ben.name.toLowerCase().contains(q) ||
                    v.id.toLowerCase().contains(q),
              )
              .toList();
    int n(HStatus s) => all.where((v) => v.historyStatus == s).length;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 96),
      children: [
        TextField(
          onChanged: (s) => setState(() => _q = s),
          decoration: const InputDecoration(
            prefixIcon: Icon(Icons.search),
            hintText: 'Search name or voucher ID',
          ),
        ),
        const SizedBox(height: 12),
        Wrap(
          spacing: 8,
          runSpacing: 6,
          children: [
            Pill(
              'Pending ${n(HStatus.pending)}',
              fg: Brand.amber,
              bg: Brand.amberSoft,
            ),
            Pill(
              'Complete ${n(HStatus.complete)}',
              fg: Brand.green,
              bg: Brand.greenSoft,
            ),
            Pill(
              'Edited ${n(HStatus.edited)}',
              fg: Brand.blue,
              bg: Brand.blueSoft,
            ),
          ],
        ),
        const SizedBox(height: 12),
        SectionCard(
          title: '${all.length} ${all.length == 1 ? 'beneficiary' : 'beneficiaries'} served · latest first',
          child: list.isEmpty
              ? Text(
                  all.isEmpty ? 'No tests yet.' : 'Nothing matches "$_q".',
                  style: const TextStyle(color: Brand.muted),
                )
              : Column(
                  children: [
                    for (final v in list) VoucherTile(v, history: true),
                  ],
                ),
        ),
      ],
    );
  }
}

class _ProfileTab extends StatelessWidget {
  const _ProfileTab();

  /// Switching off asks first, and warns about people who already hold a voucher for this lab.
  static String _ago(DateTime t) {
    final m = DateTime.now().toUtc().difference(t.toUtc()).inMinutes;
    if (m < 1) return 'Just now';
    if (m < 60) return '$m min ago';
    if (m < 1440) return '${m ~/ 60} h ago';
    return fmtDate(t.toLocal());
  }

  /// Signing out wipes this phone's copy of the data, so work not yet uploaded would be lost: ask first.
  Future<void> _signOut(BuildContext context) async {
    if (store.waiting > 0) await store.sync();
    if (!context.mounted) return;
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Sign out?'),
        content: Text(store.waiting > 0
            ? '${store.waiting} item${store.waiting == 1 ? ' is' : 's are'} still waiting to upload and would be lost. Connect to the internet and sync first.'
            : 'This phone\'s copy of the data is removed. Sign in again to use the app.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('No, stay signed in')),
          TextButton(onPressed: () => Navigator.pop(c, true), child: Text(store.waiting > 0 ? 'Sign out and lose them' : 'Yes, sign out', style: const TextStyle(color: Brand.red))),
        ],
      ),
    );
    if (ok == true) await store.logout();
  }

  /// Home visits for one test (9 Dec 2026). Switching off asks first when people already hold a home-visit voucher for this lab.
  Future<void> _setHome(BuildContext context, String t, bool on) async {
    final name = tests[t]!.name;
    final messenger = ScaffoldMessenger.of(context);
    if (on) {
      final ok = await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
          title: Text('Do $name at home?'),
          content: const Text(
            'The care coordinator will be able to choose a home visit by your lab for this test. '
            'You will get the person\'s address and mobile number for each home visit.',
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('No')),
            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Yes, switch on')),
          ],
        ),
      );
      if (ok != true) return;
      await store.setHomeVisit(t, true);
      messenger.showSnackBar(SnackBar(content: Text('Home visits for $name switched on')));
      return;
    }
    final n = store.unusedHomeFor(t);
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Stop home visits for $name?'),
        content: Text(
          'No new home visits will be given to your lab for this test until you switch it on again.'
          '${n > 0 ? '\n\n$n ${n == 1 ? 'person already has' : 'people already have'} a home-visit voucher for your lab. The care coordinator will be told to change ${n == 1 ? 'it' : 'them'}.' : ''}',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('No, keep it on')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Yes, switch off')),
        ],
      ),
    );
    if (ok != true) return;
    await store.setHomeVisit(t, false);
    messenger.showSnackBar(SnackBar(content: Text('Home visits for $name switched off${n > 0 ? ' · coordinator alerted about $n voucher${n == 1 ? '' : 's'}' : ''}')));
  }

  Future<void> _setTest(BuildContext context, String t, bool on) async {
    final name = tests[t]!.name;
    if (on) {
      await store.setTest(t, true);
      if (!context.mounted) return;
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('$name switched on')));
      return;
    }
    final n = store.unusedFor(t);
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Switch off $name?'),
        content: Text(
          'No new vouchers will be issued for your lab for this test until you switch it on again.'
          '${n > 0 ? '\n\n$n ${n == 1 ? 'person already has' : 'people already have'} a voucher for your lab. The care coordinator will be told to move ${n == 1 ? 'it' : 'them'} to another lab.' : ''}',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(c, false),
            child: const Text('No, keep it on'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(c, true),
            child: const Text('Yes, switch off'),
          ),
        ],
      ),
    );
    if (ok != true || !context.mounted) return;
    await store.setTest(t, false);
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          '$name switched off${n > 0 ? ' · coordinator alerted about $n voucher${n == 1 ? '' : 's'}' : ''}',
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final lab = store.lab!;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        SectionCard(
          child: Row(
            children: [
              CircleAvatar(
                radius: 28,
                backgroundColor: Brand.tealSoft,
                child: Text(
                  lab.user[0],
                  style: const TextStyle(
                    fontSize: 22,
                    fontWeight: FontWeight.w800,
                    color: Brand.teal,
                  ),
                ),
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '${lab.user} (Lab Technician)',
                      style: const TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                    Text(
                      '+91 ${lab.phone}',
                      style: const TextStyle(color: Brand.muted),
                    ),
                    const SizedBox(height: 4),
                    const Pill(
                      'Lab User',
                      fg: Brand.orange,
                      bg: Brand.orangeSoft,
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        SectionCard(
          title: 'Lab details',
          child: Column(
            children: [
              InfoRow('Lab', lab.name),
              InfoRow('Lab ID', lab.id),
              InfoRow('District', '${lab.district}, Tamil Nadu'),
              InfoRow(
                'Registered for',
                lab.tests.map((t) => tests[t]!.name).join('\n'),
              ),
              const InfoRow('MOU with', 'REACH (TIFA TPT project)'),
            ],
          ),
        ),
        const SizedBox(height: 12),
        SectionCard(
          title: 'Tests we do now',
          // Rebuilds when a switch changes (this tab is const, so it would not redraw by itself).
          child: ListenableBuilder(
            listenable: store,
            builder: (context, _) => Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'Switch a test off when your lab cannot do it for now (kit out of stock, machine under repair, staff away). The facility will stop sending people to you for that test. Switch it on again when you are ready.',
                  style: TextStyle(
                    fontSize: 12.5,
                    height: 1.4,
                    color: Brand.muted,
                  ),
                ),
                const SizedBox(height: 4),
                for (final t in lab.tests)
                  SwitchListTile(
                    key: ValueKey('test-switch-$t'),
                    contentPadding: EdgeInsets.zero,
                    dense: true,
                    activeThumbColor: Colors.white,
                    activeTrackColor: Brand.green,
                    title: Text(
                      tests[t]!.name,
                      style: const TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    subtitle: Text(
                      store.doesNow(t)
                          ? 'On · vouchers can be issued for your lab'
                          : 'Off · no new vouchers for your lab',
                      style: TextStyle(
                        fontSize: 12,
                        color: store.doesNow(t) ? Brand.green : Brand.red,
                      ),
                    ),
                    value: store.doesNow(t),
                    onChanged: (on) => _setTest(context, t, on),
                  ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),
        SectionCard(
          title: 'Home visits',
          child: ListenableBuilder(
            listenable: store,
            builder: (context, _) => Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'Switch on for each test your lab can do at the person\'s home. Only then can the care coordinator choose a home visit by your lab. Switch it off when you cannot make home visits.',
                  style: TextStyle(fontSize: 12.5, height: 1.4, color: Brand.muted),
                ),
                const SizedBox(height: 4),
                for (final t in lab.tests)
                  SwitchListTile(
                    key: ValueKey('home-switch-$t'),
                    contentPadding: EdgeInsets.zero,
                    dense: true,
                    activeThumbColor: Colors.white,
                    activeTrackColor: Brand.green,
                    title: Text(tests[t]!.name, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700)),
                    subtitle: Text(
                      !store.doesNow(t)
                          ? 'The test is switched off, so no vouchers come to your lab'
                          : store.doesHome(t)
                              ? 'On · home visits can be given to your lab'
                              : 'Off · no home visits for your lab',
                      style: TextStyle(fontSize: 12, color: store.doesHome(t) && store.doesNow(t) ? Brand.green : Brand.muted),
                    ),
                    value: store.doesHome(t),
                    onChanged: (on) => _setHome(context, t, on),
                  ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),
        SectionCard(
          title: 'App',
          child: Column(
            children: [
              const InfoRow('Version', '$appVersion · $buildLabel'),
              InfoRow('Signed in as', lab.username),
              InfoRow('Connection', store.online ? 'Online' : 'Offline – working from this phone'),
              InfoRow('Waiting to upload', store.waiting == 0 ? 'Nothing' : '${store.waiting} item${store.waiting == 1 ? '' : 's'}'),
              InfoRow('Last synced', store.lastSynced == null ? 'Not yet' : _ago(store.lastSynced!)),
              if (store.lastSyncError != null) InfoRow('Last sync problem', store.lastSyncError!),
              const SizedBox(height: 8),
              FilledButton.icon(
                key: const Key('sync-now'),
                onPressed: store.syncing ? null : () => store.sync(),
                icon: const Icon(Icons.sync),
                label: Text(store.syncing ? 'Syncing…' : 'Sync now'),
              ),
              const SizedBox(height: 8),
              OutlinedButton.icon(
                onPressed: () => _signOut(context),
                icon: const Icon(Icons.logout, color: Brand.red),
                label: const Text(
                  'Sign out',
                  style: TextStyle(color: Brand.red),
                ),
              ),
            ],
          ),
        ),
        const BrandFooter(disclaimer: true),
      ],
    );
  }
}
