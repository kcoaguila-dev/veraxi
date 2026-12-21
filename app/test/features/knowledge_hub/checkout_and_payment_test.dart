import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:mocktail/mocktail.dart';
import 'package:veraxi_app/core/network/api_client.dart';
import 'package:veraxi_app/core/router.dart';
import 'package:veraxi_app/features/knowledge_hub/data/payment_repository.dart';
import 'package:veraxi_app/features/knowledge_hub/view_models/payment_view_model.dart';
import 'package:veraxi_app/features/knowledge_hub/views/checkout_screen.dart';

class _MockApiClient extends Mock implements ApiClient {}

class _FakePaymentViewModel extends PaymentViewModel {
  String? lastPlan;
  _FakePaymentViewModel()
      : super(PaymentRepository(apiClient: _MockApiClient()));

  @override
  Future<String?> startCheckout(String plan) async {
    lastPlan = plan;
    return null;
  }

  @override
  Future<BillingStatus> fetchStatus() async {
    return const BillingStatus(
      isSubscribed: false,
      tier: 'community',
      subscriptionStatus: 'inactive',
    );
  }
}

void main() {
  test('PaymentRepository calls canonical payment endpoints', () async {
    final mockApi = _MockApiClient();
    when(() => mockApi.post('/v1/payments/create-checkout-session',
            body: {'plan': 'pro_annual'}))
        .thenAnswer(
            (_) async => {'checkout_url': 'https://checkout.stripe.com/1'});
    when(() => mockApi.post('/v1/payments/portal', body: {})).thenAnswer(
        (_) async => {'portal_url': 'https://billing.stripe.com/1'});
    when(() => mockApi.get('/v1/payments/status')).thenAnswer((_) async => {
          'is_subscribed': true,
          'tier': 'pro',
          'subscription_status': 'active',
          'has_customer': true,
        });
    when(() => mockApi.get('/v1/payments/license'))
        .thenAnswer((_) async => {'license_key': 'vxlic.abc.def'});

    final repo = PaymentRepository(apiClient: mockApi);
    expect(await repo.createCheckoutSession(plan: 'pro_annual'),
        'https://checkout.stripe.com/1');
    expect(await repo.createBillingPortalSession(),
        'https://billing.stripe.com/1');
    final status = await repo.fetchBillingStatus();
    expect(status.isSubscribed, isTrue);
    expect(status.tier, 'pro');
    expect(await repo.issueOfflineLicenseKey(), 'vxlic.abc.def');
  });

  testWidgets(
      'CheckoutScreen preselects team_monthly and has no local card fields',
      (tester) async {
    tester.view.physicalSize = const Size(1280, 900);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fakeVm = _FakePaymentViewModel();
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          paymentViewModelProvider.overrideWithValue(fakeVm),
        ],
        child: const MaterialApp(
          home: CheckoutScreen(initialPlan: 'team_monthly'),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Card number'), findsNothing);
    expect(find.text('Security code'), findsNothing);
    expect(find.text('Team CI Monthly'), findsWidgets);

    await tester.ensureVisible(find.text('Continue to Stripe Checkout'));
    await tester.tap(find.text('Continue to Stripe Checkout'));
    await tester.pumpAndSettle();

    expect(fakeVm.lastPlan, 'team_monthly');
  });

  test(
      'resolvePostLoginRedirect preserves safe relative paths and blocks open redirects',
      () {
    expect(resolvePostLoginRedirect('/checkout?plan=pro_annual'),
        '/checkout?plan=pro_annual');
    expect(resolvePostLoginRedirect('https://evil.com'), '/chat');
    expect(resolvePostLoginRedirect('//evil.com/checkout'), '/chat');
    expect(resolvePostLoginRedirect('/login?next=/chat'), '/chat');
    expect(resolvePostLoginRedirect(null), '/chat');
    expect(resolvePostLoginRedirect(''), '/chat');
  });
}
