import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:veraxi_app/features/knowledge_hub/data/payment_repository.dart';

/// Clean-architecture ViewModel mediating billing/checkout actions so views
/// never import ``data/payment_repository.dart`` directly.
class PaymentViewModel {
  final PaymentRepository _repository;

  PaymentViewModel(this._repository);

  Future<String?> startCheckout(String plan) {
    return _repository.createCheckoutSession(plan: plan);
  }

  Future<String?> openBillingPortal() {
    return _repository.createBillingPortalSession();
  }

  Future<BillingStatus> fetchStatus() {
    return _repository.fetchBillingStatus();
  }

  Future<String?> fetchOfflineLicenseKey() {
    return _repository.issueOfflineLicenseKey();
  }
}

final paymentViewModelProvider = Provider<PaymentViewModel>((ref) {
  final repo = ref.watch(paymentRepositoryProvider);
  return PaymentViewModel(repo);
});

final billingStatusProvider = FutureProvider.autoDispose<BillingStatus>((ref) {
  return ref.watch(paymentViewModelProvider).fetchStatus();
});
