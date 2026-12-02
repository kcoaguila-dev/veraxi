import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart' show rootBundle;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:veraxi_app/core/api_key_storage.dart';
import 'package:veraxi_app/core/models/model_catalog_entry.dart';
import 'package:veraxi_app/core/repositories/model_config_repository.dart';
import 'package:veraxi_app/features/chat/view_models/model_download_provider.dart';

const _cachedCatalogPrefsKey = 'veraxi_model_catalog_cache_v1';
const _customModelsPrefsKey = 'veraxi_custom_models_v1';
const _bundledFallbackAssetPath = 'assets/models_catalog_fallback.json';

/// Holds the merged 3-layer model catalog, live BYOK discovery state,
/// and user-defined custom model IDs.
class ModelCatalogState {
  final Map<String, ProviderCatalog> providers;
  final Map<String, List<String>> customModelsByProvider;
  final Set<String> refreshingProviders;
  final bool isLoading;
  final String? catalogUpdatedAt;

  const ModelCatalogState({
    this.providers = const {},
    this.customModelsByProvider = const {},
    this.refreshingProviders = const {},
    this.isLoading = false,
    this.catalogUpdatedAt,
  });

  ModelCatalogState copyWith({
    Map<String, ProviderCatalog>? providers,
    Map<String, List<String>>? customModelsByProvider,
    Set<String>? refreshingProviders,
    bool? isLoading,
    String? catalogUpdatedAt,
  }) {
    return ModelCatalogState(
      providers: providers ?? this.providers,
      customModelsByProvider:
          customModelsByProvider ?? this.customModelsByProvider,
      refreshingProviders: refreshingProviders ?? this.refreshingProviders,
      isLoading: isLoading ?? this.isLoading,
      catalogUpdatedAt: catalogUpdatedAt ?? this.catalogUpdatedAt,
    );
  }

  /// Returns merged models for [providerKey], with custom models prepended.
  List<CatalogModelEntry> modelsForProvider(String providerKey) {
    final key = providerKey.toLowerCase();
    final base = providers[key]?.models ?? const <CatalogModelEntry>[];
    final customIds = customModelsByProvider[key] ?? const <String>[];
    if (customIds.isEmpty) return base;

    final existingIds = base.map((m) => m.id).toSet();
    final customEntries = customIds
        .where((id) => !existingIds.contains(id))
        .map(
          (id) => CatalogModelEntry(
            id: id,
            provider: key,
            displayName: id,
            source: 'custom',
          ),
        )
        .toList();
    return [...customEntries, ...base];
  }

  /// Projects a simple `{provider: [modelId, ...]}` map for legacy callers.
  Map<String, List<String>> toProviderModelIdsMap(
      {bool includeLegacy = false}) {
    final out = <String, List<String>>{};
    for (final key in providers.keys) {
      final merged = modelsForProvider(key);
      out[key] = merged
          .where((m) => includeLegacy || !m.isLegacy)
          .map((m) => m.id)
          .toList();
    }
    return out;
  }

  /// Picks a sensible default model ID for [providerKey] (or across all).
  String? firstActiveModel({String? providerKey}) {
    if (providerKey != null) {
      final models = modelsForProvider(providerKey);
      for (final m in models) {
        if (!m.isLegacy && !m.isDeprecated) return m.id;
      }
      return models.isNotEmpty ? models.first.id : null;
    }
    for (final key in ['google', 'openai', 'anthropic', 'deepseek']) {
      final candidate = firstActiveModel(providerKey: key);
      if (candidate != null) return candidate;
    }
    for (final key in providers.keys) {
      final candidate = firstActiveModel(providerKey: key);
      if (candidate != null) return candidate;
    }
    return null;
  }
}

final modelCatalogProvider =
    NotifierProvider<ModelCatalogNotifier, ModelCatalogState>(
  () => ModelCatalogNotifier(),
);

class ModelCatalogNotifier extends Notifier<ModelCatalogState> {
  static const _cloudProviders = [
    'openai',
    'anthropic',
    'google',
    'deepseek',
    'kimi',
    'mistral',
    'groq',
  ];

  @override
  ModelCatalogState build() {
    ref.listen<AsyncValue<List<String>>>(localGgufModelsProvider, (_, next) {
      final gguf = next.valueOrNull ?? const <String>[];
      _mergeLocalGgufModels(gguf);
    });
    Future.microtask(() => initialize());
    return const ModelCatalogState(isLoading: true);
  }

  Future<void> initialize() async {
    await _loadCachedAndCustom();
    await refreshCatalog();
  }

  Future<void> _loadCachedAndCustom() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final customRaw = prefs.getString(_customModelsPrefsKey);
      var customMap = <String, List<String>>{};
      if (customRaw != null && customRaw.isNotEmpty) {
        final decoded = jsonDecode(customRaw);
        if (decoded is Map) {
          customMap = {
            for (final e in decoded.entries)
              e.key.toString().toLowerCase():
                  List<String>.from(e.value as Iterable),
          };
        }
      }

      final cachedRaw = prefs.getString(_cachedCatalogPrefsKey);
      if (cachedRaw != null && cachedRaw.isNotEmpty) {
        final decoded = jsonDecode(cachedRaw);
        if (decoded is Map) {
          final parsed =
              ModelCatalogData.fromJson(Map<String, dynamic>.from(decoded));
          if (parsed.providers.isNotEmpty) {
            state = state.copyWith(
              providers: parsed.providers,
              customModelsByProvider: customMap,
              catalogUpdatedAt: parsed.catalogUpdatedAt,
              isLoading: false,
            );
            return;
          }
        }
      }
      state = state.copyWith(customModelsByProvider: customMap);
    } catch (e) {
      debugPrint('[ModelCatalogNotifier] cache load error: $e');
    }
    await _loadBundledFallbackAsset();
  }

  Future<void> _loadBundledFallbackAsset() async {
    try {
      final raw = await rootBundle.loadString(_bundledFallbackAssetPath);
      if (raw.isEmpty) return;
      final decoded = jsonDecode(raw);
      if (decoded is Map) {
        final parsed =
            ModelCatalogData.fromJson(Map<String, dynamic>.from(decoded));
        if (parsed.providers.isNotEmpty) {
          state = state.copyWith(
            providers: parsed.providers,
            catalogUpdatedAt: parsed.catalogUpdatedAt,
            isLoading: false,
          );
          _mergeLocalGgufModels(
            ref.read(localGgufModelsProvider).valueOrNull ?? const [],
          );
        }
      }
    } catch (e) {
      debugPrint('[ModelCatalogNotifier] bundled fallback error: $e');
    }
  }

  Future<void> refreshCatalog({bool forceRefresh = false}) async {
    state = state.copyWith(isLoading: state.providers.isEmpty);
    try {
      final repo = ref.read(modelConfigRepositoryProvider);
      final data = await repo.getModelCatalog(refresh: forceRefresh);
      final merged = Map<String, ProviderCatalog>.from(data.providers);

      // Preserve any already-live-synced providers until re-discovered
      for (final entry in state.providers.entries) {
        if (entry.value.isLiveSynced && merged.containsKey(entry.key)) {
          merged[entry.key] = entry.value;
        }
      }

      state = state.copyWith(
        providers: merged,
        catalogUpdatedAt: data.catalogUpdatedAt,
        isLoading: false,
      );
      _mergeLocalGgufModels(
        ref.read(localGgufModelsProvider).valueOrNull ?? const [],
      );
      await _persistCatalog(data);
      await discoverConfiguredProviders();
    } catch (e) {
      debugPrint('[ModelCatalogNotifier] refreshCatalog error: $e');
      if (state.providers.isEmpty) {
        await _loadBundledFallbackAsset();
      }
      state = state.copyWith(isLoading: false);
    }
  }

  Future<void> discoverConfiguredProviders() async {
    final storage = ApiKeyStorage();
    for (final provider in _cloudProviders) {
      final key = await storage.getKey(provider);
      if (key != null && key.trim().isNotEmpty) {
        await refreshProvider(provider, apiKey: key);
      }
    }
  }

  Future<void> refreshProvider(
    String provider, {
    String? apiKey,
    String? baseUrl,
    bool forceRefresh = false,
  }) async {
    final key = provider.toLowerCase();
    state = state.copyWith(
      refreshingProviders: {...state.refreshingProviders, key},
    );
    try {
      final storage = ApiKeyStorage();
      final effectiveKey =
          apiKey ?? (key == 'local' ? null : await storage.getKey(key));
      final effectiveUrl = baseUrl ??
          (key == 'local' ? await storage.getValue('local_base_url') : null);
      if (key != 'local' &&
          (effectiveKey == null || effectiveKey.trim().isEmpty)) {
        return;
      }
      if (key == 'local' &&
          (effectiveUrl == null || effectiveUrl.trim().isEmpty)) {
        return;
      }

      final repo = ref.read(modelConfigRepositoryProvider);
      final discovered = await repo.discoverProviderModels(
        provider: key,
        apiKey: effectiveKey,
        baseUrl: effectiveUrl,
        forceRefresh: forceRefresh,
      );
      if (discovered.isEmpty) return;

      final updatedProviders =
          Map<String, ProviderCatalog>.from(state.providers);
      final existingDisplay = updatedProviders[key]?.displayName ??
          (key == 'local' ? 'Local' : key.toUpperCase());
      updatedProviders[key] = ProviderCatalog(
        key: key,
        displayName: existingDisplay,
        models: discovered,
        isLiveSynced: true,
      );
      state = state.copyWith(providers: updatedProviders);
      if (key == 'local') {
        _mergeLocalGgufModels(
          ref.read(localGgufModelsProvider).valueOrNull ?? const [],
        );
      }
    } catch (e) {
      debugPrint('[ModelCatalogNotifier] refreshProvider($key) error: $e');
    } finally {
      final nextRefreshing = {...state.refreshingProviders}..remove(key);
      state = state.copyWith(refreshingProviders: nextRefreshing);
    }
  }

  Future<void> addCustomModel(String provider, String modelId) async {
    final key = provider.toLowerCase();
    final trimmed = modelId.trim();
    if (trimmed.isEmpty) return;

    final updated = {
      for (final e in state.customModelsByProvider.entries)
        e.key: List<String>.from(e.value),
    };
    final list = updated.putIfAbsent(key, () => []);
    if (!list.contains(trimmed)) {
      list.insert(0, trimmed);
      state = state.copyWith(customModelsByProvider: updated);
      await _persistCustomModels(updated);
    }
  }

  Future<void> removeCustomModel(String provider, String modelId) async {
    final key = provider.toLowerCase();
    final updated = {
      for (final e in state.customModelsByProvider.entries)
        e.key: List<String>.from(e.value),
    };
    final list = updated[key];
    if (list == null || !list.remove(modelId)) return;
    if (list.isEmpty) updated.remove(key);
    state = state.copyWith(customModelsByProvider: updated);
    await _persistCustomModels(updated);
  }

  void _mergeLocalGgufModels(List<String> ggufModels) {
    if (ggufModels.isEmpty) return;
    final updated = Map<String, ProviderCatalog>.from(state.providers);
    final currentLocal = updated['local'];
    final existing = currentLocal?.models ?? const <CatalogModelEntry>[];
    final existingIds = existing.map((m) => m.id).toSet();
    final added = ggufModels
        .where((id) => !existingIds.contains(id))
        .map(
          (id) => CatalogModelEntry(
            id: id,
            provider: 'local',
            displayName: id,
            source: 'local',
          ),
        )
        .toList();
    if (added.isEmpty) return;
    updated['local'] = ProviderCatalog(
      key: 'local',
      displayName: currentLocal?.displayName ?? 'Local',
      models: [...added, ...existing],
      isLiveSynced: currentLocal?.isLiveSynced ?? false,
    );
    state = state.copyWith(providers: updated);
  }

  Future<void> _persistCatalog(ModelCatalogData data) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_cachedCatalogPrefsKey, jsonEncode(data.toJson()));
    } catch (e) {
      debugPrint('[ModelCatalogNotifier] persist error: $e');
    }
  }

  Future<void> _persistCustomModels(Map<String, List<String>> custom) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_customModelsPrefsKey, jsonEncode(custom));
    } catch (e) {
      debugPrint('[ModelCatalogNotifier] persist custom error: $e');
    }
  }
}
