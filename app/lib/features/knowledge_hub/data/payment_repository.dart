import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:veraxi_app/core/network/api_client.dart';

final paymentRepositoryProvider = Provider<PaymentRepository>((ref) {
  final apiClient = ref.watch(apiClientProvider);
  return PaymentRepository(apiClient: apiClient);
});

/// Snapshot of the authenticated tenant's subscription status.
class BillingStatus {
  final bool isSubscribed;
  final String tier;
  final String subscriptionStatus;
  final String? currentPeriodEnd;
  final bool hasCustomer;

  const BillingStatus({
    required this.isSubscribed,
    required this.tier,
    required this.subscriptionStatus,
    this.currentPeriodEnd,
    this.hasCustomer = false,
  });

  factory BillingStatus.fromJson(Map<String, dynamic> json) {
    return BillingStatus(
      isSubscribed: json['is_subscribed'] as bool? ?? false,
      tier: json['tier'] as String? ?? 'community',
      subscriptionStatus: json['subscription_status'] as String? ?? 'inactive',
      currentPeriodEnd: json['current_period_end'] as String?,
      hasCustomer: json['has_customer'] as bool? ?? false,
    );
  }
}

/// Repository for Stripe payment, billing portal, and offline license operations.
class PaymentRepository {
  final ApiClient apiClient;

  PaymentRepository({required this.apiClient});

  /// Creates a Stripe checkout session and returns the checkout URL.
  Future<String?> createCheckoutSession({required String plan}) async {
    final response = await apiClient.post(
      '/v1/payments/create-checkout-session',
      body: {'plan': plan},
    );
    return response['checkout_url'] as String?;
  }

  /// Creates a Stripe Customer Portal session URL for managing/canceling billing.
  Future<String?> createBillingPortalSession() async {
    final response = await apiClient.post('/v1/payments/portal', body: {});
    return response['portal_url'] as String?;
  }

  /// Fetches the tenant's current subscription status.
  Future<BillingStatus> fetchBillingStatus() async {
    final response = await apiClient.get('/v1/payments/status');
    return BillingStatus.fromJson(
      Map<String, dynamic>.from(response as Map),
    );
  }

  /// Issues a signed offline Ed25519 ``vxlic.*`` license key for active subscribers.
  Future<String?> issueOfflineLicenseKey() async {
    final response = await apiClient.get('/v1/payments/license');
    return response['license_key'] as String?;
  }
}
