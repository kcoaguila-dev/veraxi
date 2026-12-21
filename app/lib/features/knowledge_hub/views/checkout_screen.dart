import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';
import 'package:veraxi_app/core/theme_extension.dart';
import 'package:veraxi_app/features/knowledge_hub/view_models/payment_view_model.dart';

/// Design contract: docs/design/checkout_screen.svg.
class _PlanOption {
  final String id;
  final String title;
  final String priceLabel;
  final String periodLabel;
  final double amount;
  final String? badge;
  final List<String> highlights;

  const _PlanOption({
    required this.id,
    required this.title,
    required this.priceLabel,
    required this.periodLabel,
    required this.amount,
    this.badge,
    required this.highlights,
  });
}

const List<_PlanOption> _planOptions = [
  _PlanOption(
    id: 'pro_annual',
    title: 'Pro Indie',
    priceLabel: '\$99',
    periodLabel: '/ year (offline Ed25519 key)',
    amount: 99.00,
    badge: 'POPULAR',
    highlights: [
      'Compiler-grade SCIP + Live LSP sidecar',
      'Multi-repo local workspace graphs (5 repos)',
      'OpenVEX & client-ready reachability reports',
    ],
  ),
  _PlanOption(
    id: 'team_monthly',
    title: 'Team CI Monthly',
    priceLabel: '\$49',
    periodLabel: '/ month flat (5 repos)',
    amount: 49.00,
    highlights: [
      'Unlimited developers — zero per-seat tax',
      'GitHub Action PR Blast-Radius + CVE Gate',
      'Shared SCIP cache & Git triage ledger',
    ],
  ),
  _PlanOption(
    id: 'team_annual',
    title: 'Team CI Annual',
    priceLabel: '\$490',
    periodLabel: '/ year flat (5 repos)',
    amount: 490.00,
    badge: 'Save 17%',
    highlights: [
      '2 months free · Unlimited developers',
      'GitHub Action PR Blast-Radius + CVE Gate',
      'Shared SCIP cache & priority support',
    ],
  ),
];

class CheckoutScreen extends ConsumerStatefulWidget {
  final String? initialPlan;
  final bool checkoutSuccess;
  final bool checkoutCanceled;

  const CheckoutScreen({
    super.key,
    this.initialPlan,
    this.checkoutSuccess = false,
    this.checkoutCanceled = false,
  });

  @override
  ConsumerState<CheckoutScreen> createState() => _CheckoutScreenState();
}

class _CheckoutScreenState extends ConsumerState<CheckoutScreen> {
  late String _selectedPlanId;
  bool _isSubmitting = false;
  bool _isOpeningPortal = false;
  bool _isFetchingLicense = false;

  @override
  void initState() {
    super.initState();
    final validIds = _planOptions.map((p) => p.id).toSet();
    _selectedPlanId =
        (widget.initialPlan != null && validIds.contains(widget.initialPlan))
            ? widget.initialPlan!
            : 'pro_annual';
  }

  _PlanOption get _selectedPlan =>
      _planOptions.firstWhere((p) => p.id == _selectedPlanId);

  Future<void> _launchExternalUrl(String url, String errorLabel) async {
    final uri = Uri.parse(url);
    if (await canLaunchUrl(uri)) {
      await launchUrl(uri, mode: LaunchMode.externalApplication);
      return;
    }
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(errorLabel)),
      );
    }
  }

  Future<void> _handleCheckout() async {
    setState(() => _isSubmitting = true);
    try {
      final vm = ref.read(paymentViewModelProvider);
      final url = await vm.startCheckout(_selectedPlanId);
      if (url != null) {
        await _launchExternalUrl(url, 'Could not launch Stripe Checkout.');
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Error starting checkout: $e')),
        );
      }
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Future<void> _handleOpenPortal() async {
    setState(() => _isOpeningPortal = true);
    try {
      final vm = ref.read(paymentViewModelProvider);
      final url = await vm.openBillingPortal();
      if (url != null) {
        await _launchExternalUrl(url, 'Could not open Stripe Billing Portal.');
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Billing portal unavailable: $e')),
        );
      }
    } finally {
      if (mounted) setState(() => _isOpeningPortal = false);
    }
  }

  Future<void> _handleCopyOfflineLicense() async {
    setState(() => _isFetchingLicense = true);
    try {
      final vm = ref.read(paymentViewModelProvider);
      final key = await vm.fetchOfflineLicenseKey();
      if (key != null && key.isNotEmpty) {
        await Clipboard.setData(
          ClipboardData(text: 'vx license activate $key'),
        );
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(
              content: Text('Copied `vx license activate ...` to clipboard.'),
            ),
          );
        }
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Could not issue offline license: $e')),
        );
      }
    } finally {
      if (mounted) setState(() => _isFetchingLicense = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final ext = Theme.of(context).extension<AppThemeExtension>();
    final bg = ext?.dialogBackground ?? const Color(0xFF09090B);
    final statusAsync = ref.watch(billingStatusProvider);
    final isSubscribed = statusAsync.valueOrNull?.isSubscribed ?? false;
    final hasCustomer = statusAsync.valueOrNull?.hasCustomer ?? false;

    return Scaffold(
      backgroundColor: bg,
      appBar: AppBar(
        backgroundColor: bg,
        elevation: 0,
        leading: IconButton(
          icon: const Icon(Icons.arrow_back, color: Colors.white),
          onPressed: () {
            if (Navigator.of(context).canPop()) {
              Navigator.of(context).pop();
            } else {
              context.go('/chat');
            }
          },
        ),
        title: const Text(
          'Upgrade & Billing',
          style: TextStyle(color: Colors.white, fontSize: 16),
        ),
        centerTitle: false,
      ),
      body: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 1040),
          child: ListView(
            padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 32),
            children: [
              if (widget.checkoutSuccess)
                _buildBanner(
                  icon: Icons.check_circle_outline,
                  color: const Color(0xFF22C55E),
                  text:
                      'Subscription active! You can now copy your offline Ed25519 CLI license key below.',
                ),
              if (widget.checkoutCanceled)
                _buildBanner(
                  icon: Icons.info_outline,
                  color: const Color(0xFFF59E0B),
                  text: 'Checkout was canceled. No charges were made.',
                ),
              LayoutBuilder(
                builder: (context, constraints) {
                  if (constraints.maxWidth > 800) {
                    return Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Expanded(flex: 3, child: _buildLeftColumn(ext)),
                        const SizedBox(width: 48),
                        Expanded(
                          flex: 2,
                          child: _buildRightColumn(
                            ext,
                            isSubscribed: isSubscribed,
                            hasCustomer: hasCustomer,
                          ),
                        ),
                      ],
                    );
                  }
                  return Column(
                    children: [
                      _buildLeftColumn(ext),
                      const SizedBox(height: 36),
                      _buildRightColumn(
                        ext,
                        isSubscribed: isSubscribed,
                        hasCustomer: hasCustomer,
                      ),
                    ],
                  );
                },
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildBanner({
    required IconData icon,
    required Color color,
    required String text,
  }) {
    return Container(
      margin: const EdgeInsets.only(bottom: 24),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: color.withValues(alpha: 0.4)),
      ),
      child: Row(
        children: [
          Icon(icon, color: color, size: 20),
          const SizedBox(width: 12),
          Expanded(
            child: Text(
              text,
              style: const TextStyle(color: Colors.white, fontSize: 13),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildLeftColumn(AppThemeExtension? ext) {
    final cardBg = ext?.cardBackground ?? const Color(0xFF121216);
    final border = ext?.borderColor ?? const Color(0xFF27272A);
    final muted = ext?.textTertiary ?? const Color(0xFFA1A1AA);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          'Choose your plan',
          style: TextStyle(
            color: Colors.white,
            fontSize: 24,
            fontWeight: FontWeight.w600,
          ),
        ),
        const SizedBox(height: 8),
        Text(
          'Flat, predictable pricing. Zero per-seat traps. Checkout is handled securely by Stripe.',
          style: TextStyle(color: muted, fontSize: 14),
        ),
        const SizedBox(height: 24),
        ..._planOptions.map(
          (plan) => Padding(
            padding: const EdgeInsets.only(bottom: 14),
            child: _buildPlanCard(plan,
                cardBg: cardBg, border: border, muted: muted),
          ),
        ),
        const SizedBox(height: 12),
        Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: cardBg,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: border),
          ),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Icon(Icons.lock_outline,
                  color: Color(0xFF8B5CF6), size: 20),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'Secured by Stripe Hosted Checkout',
                      style: TextStyle(
                        color: Colors.white,
                        fontSize: 14,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      'Payment details are entered directly on Stripe. Veraxi never touches or stores card numbers.',
                      style: TextStyle(color: muted, fontSize: 13),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildPlanCard(
    _PlanOption plan, {
    required Color cardBg,
    required Color border,
    required Color muted,
  }) {
    final isSelected = _selectedPlanId == plan.id;
    return GestureDetector(
      onTap: () => setState(() => _selectedPlanId = plan.id),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 160),
        padding: const EdgeInsets.all(18),
        decoration: BoxDecoration(
          color: isSelected ? const Color(0xFF1A1625) : cardBg,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(
            color: isSelected ? const Color(0xFF8B5CF6) : border,
            width: isSelected ? 2 : 1,
          ),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Row(
                  children: [
                    Icon(
                      isSelected
                          ? Icons.radio_button_checked
                          : Icons.radio_button_unchecked,
                      color: isSelected ? const Color(0xFF8B5CF6) : muted,
                      size: 20,
                    ),
                    const SizedBox(width: 10),
                    Text(
                      plan.title,
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 16,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ],
                ),
                if (plan.badge != null)
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 3,
                    ),
                    decoration: BoxDecoration(
                      color: const Color(0xFF8B5CF6).withValues(alpha: 0.18),
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Text(
                      plan.badge!,
                      style: const TextStyle(
                        color: Color(0xFFA78BFA),
                        fontSize: 11,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 10),
            Row(
              crossAxisAlignment: CrossAxisAlignment.baseline,
              textBaseline: TextBaseline.alphabetic,
              children: [
                Text(
                  plan.priceLabel,
                  style: const TextStyle(
                    color: Colors.white,
                    fontSize: 24,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(width: 6),
                Text(
                  plan.periodLabel,
                  style: TextStyle(color: muted, fontSize: 13),
                ),
              ],
            ),
            const SizedBox(height: 10),
            ...plan.highlights.map(
              (item) => Padding(
                padding: const EdgeInsets.only(bottom: 4),
                child: Text(
                  '• $item',
                  style: TextStyle(color: muted, fontSize: 12.5),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildRightColumn(
    AppThemeExtension? ext, {
    required bool isSubscribed,
    required bool hasCustomer,
  }) {
    final cardBg = ext?.cardBackground ?? const Color(0xFF121216);
    final border = ext?.borderColor ?? const Color(0xFF27272A);
    final muted = ext?.textTertiary ?? const Color(0xFFA1A1AA);
    final plan = _selectedPlan;

    return Container(
      padding: const EdgeInsets.all(28),
      decoration: BoxDecoration(
        color: cardBg,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'Order Summary',
            style: TextStyle(
              color: Colors.white,
              fontSize: 22,
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 24),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Expanded(
                child: Text(plan.title,
                    style: TextStyle(color: muted, fontSize: 14)),
              ),
              const SizedBox(width: 8),
              Text(
                '\$${plan.amount.toStringAsFixed(2)}',
                style: const TextStyle(
                  color: Colors.white,
                  fontSize: 14,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ],
          ),
          const SizedBox(height: 16),
          Divider(color: border),
          const SizedBox(height: 16),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              const Expanded(
                child: Text(
                  'Total due today',
                  style: TextStyle(
                    color: Colors.white,
                    fontSize: 15,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Text(
                '\$${plan.amount.toStringAsFixed(2)}',
                style: const TextStyle(
                  color: Colors.white,
                  fontSize: 16,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Text(
            'Applicable taxes calculated at Stripe Checkout. Cancel anytime.',
            style: TextStyle(color: muted, fontSize: 12),
          ),
          const SizedBox(height: 24),
          SizedBox(
            width: double.infinity,
            child: ElevatedButton(
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF8B5CF6),
                foregroundColor: Colors.white,
                padding: const EdgeInsets.symmetric(vertical: 15),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(8),
                ),
                elevation: 0,
              ),
              onPressed: _isSubmitting ? null : _handleCheckout,
              child: Text(
                _isSubmitting
                    ? 'Redirecting to Stripe...'
                    : 'Continue to Stripe Checkout',
                style: const TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
          ),
          if (hasCustomer || isSubscribed) ...[
            const SizedBox(height: 12),
            SizedBox(
              width: double.infinity,
              child: OutlinedButton(
                style: OutlinedButton.styleFrom(
                  foregroundColor: Colors.white,
                  side: BorderSide(color: border),
                  padding: const EdgeInsets.symmetric(vertical: 13),
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(8),
                  ),
                ),
                onPressed: _isOpeningPortal ? null : _handleOpenPortal,
                child: Text(
                  _isOpeningPortal
                      ? 'Opening Portal...'
                      : 'Manage Billing (Stripe Portal)',
                ),
              ),
            ),
          ],
          if (isSubscribed || widget.checkoutSuccess) ...[
            const SizedBox(height: 12),
            SizedBox(
              width: double.infinity,
              child: OutlinedButton.icon(
                style: OutlinedButton.styleFrom(
                  foregroundColor: const Color(0xFF22C55E),
                  side: BorderSide(
                    color: const Color(0xFF22C55E).withValues(alpha: 0.4),
                  ),
                  padding: const EdgeInsets.symmetric(vertical: 13),
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(8),
                  ),
                ),
                onPressed:
                    _isFetchingLicense ? null : _handleCopyOfflineLicense,
                icon: const Icon(Icons.vpn_key_outlined, size: 16),
                label: Text(
                  _isFetchingLicense
                      ? 'Issuing key...'
                      : 'Copy Offline CLI License Key',
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}
