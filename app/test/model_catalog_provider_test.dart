import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:veraxi_app/core/models/model_catalog_entry.dart';
import 'package:veraxi_app/core/network/api_client.dart';
import 'package:veraxi_app/core/providers/model_catalog_provider.dart';
import 'package:veraxi_app/core/repositories/model_config_repository.dart';

class _FakeModelConfigRepository extends ModelConfigRepository {
  _FakeModelConfigRepository()
      : super(apiClient: ApiClient(baseUrl: 'http://localhost'));

  @override
  Future<ModelCatalogData> getModelCatalog({bool refresh = false}) async {
    return ModelCatalogData.fromJson({
      'catalog_updated_at': '2026-12-02T00:00:00Z',
      'providers': {
        'google': {
          'display_name': 'Google',
          'models': [
            {
              'id': 'gemini-3.5-flash',
              'provider': 'google',
              'display_name': 'Gemini 3.5 Flash',
              'context_window': 1048576,
              'supports_tools': true,
              'supports_vision': true,
              'supports_reasoning': true,
              'is_legacy': false,
              'source': 'catalog',
            },
            {
              'id': 'gemini-2.5-pro-20250506',
              'provider': 'google',
              'display_name': 'Gemini 2.5 Pro Snapshot',
              'is_legacy': true,
              'source': 'catalog',
            },
          ],
        },
      },
    });
  }

  @override
  Future<List<CatalogModelEntry>> discoverProviderModels({
    required String provider,
    String? apiKey,
    String? baseUrl,
    bool forceRefresh = false,
  }) async {
    return [
      const CatalogModelEntry(
        id: 'gemini-4-day0',
        provider: 'google',
        displayName: 'Gemini 4 Day0',
        source: 'live',
      ),
    ];
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  test(
      'ModelCatalogNotifier loads catalog, filters legacy, and manages custom models',
      () async {
    final container = ProviderContainer(
      overrides: [
        modelConfigRepositoryProvider
            .overrideWithValue(_FakeModelConfigRepository()),
      ],
    );
    addTearDown(container.dispose);

    final notifier = container.read(modelCatalogProvider.notifier);
    await notifier.refreshCatalog();

    final state = container.read(modelCatalogProvider);
    expect(state.providers['google']?.models.length, 2);

    final activeOnly = state.toProviderModelIdsMap(includeLegacy: false);
    expect(activeOnly['google'], ['gemini-3.5-flash']);

    final withLegacy = state.toProviderModelIdsMap(includeLegacy: true);
    expect(
        withLegacy['google'], ['gemini-3.5-flash', 'gemini-2.5-pro-20250506']);

    await notifier.addCustomModel('google', 'gemini-experimental-day0');
    final afterAdd =
        container.read(modelCatalogProvider).modelsForProvider('google');
    expect(afterAdd.first.id, 'gemini-experimental-day0');
    expect(afterAdd.first.isCustom, isTrue);

    await notifier.removeCustomModel('google', 'gemini-experimental-day0');
    final afterRemove =
        container.read(modelCatalogProvider).modelsForProvider('google');
    expect(afterRemove.any((m) => m.id == 'gemini-experimental-day0'), isFalse);
  });

  test('ModelCatalogNotifier falls back to bundled asset when API returns 404',
      () async {
    final container = ProviderContainer(
      overrides: [
        modelConfigRepositoryProvider
            .overrideWithValue(_FailingModelConfigRepository()),
      ],
    );
    addTearDown(container.dispose);

    final notifier = container.read(modelCatalogProvider.notifier);
    await notifier.initialize();

    final state = container.read(modelCatalogProvider);
    expect(state.providers.keys,
        containsAll(['openai', 'anthropic', 'google', 'groq']));
    expect(state.modelsForProvider('google'), isNotEmpty);
  });
}

class _FailingModelConfigRepository extends ModelConfigRepository {
  _FailingModelConfigRepository()
      : super(apiClient: ApiClient(baseUrl: 'http://localhost'));

  @override
  Future<ModelCatalogData> getModelCatalog({bool refresh = false}) async {
    throw Exception('HTTP 404');
  }
}
