import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:veraxi_app/core/models/model_catalog_entry.dart';
import 'package:veraxi_app/core/models/model_thinking_capability.dart';
import 'package:veraxi_app/core/network/api_client.dart';

final modelConfigRepositoryProvider = Provider<ModelConfigRepository>((ref) {
  final apiClient = ref.watch(apiClientProvider);
  return ModelConfigRepository(apiClient: apiClient);
});

/// Repository for model discovery and UI configuration endpoints.
class ModelConfigRepository {
  final ApiClient apiClient;

  ModelConfigRepository({required this.apiClient});

  Future<Map<String, dynamic>> getUIConfig() async {
    final url =
        '/config/ui?_=' + DateTime.now().millisecondsSinceEpoch.toString();
    try {
      final data = await apiClient.get(url);
      return data;
    } catch (e) {
      debugPrint('[ModelConfigRepository] getUIConfig error: $e');
      return {};
    }
  }

  Future<Map<String, List<String>>> getProviderModels() async {
    final url = '/models?_=' + DateTime.now().millisecondsSinceEpoch.toString();
    final data = await apiClient.get(url);
    if (data is! Map) {
      throw Exception('Expected Map but got ${data.runtimeType}');
    }

    Map<String, List<String>> result = {};
    for (var entry in data.entries) {
      result[entry.key.toString()] = List<String>.from(entry.value as Iterable);
    }
    return result;
  }

  Future<ModelCatalogData> getModelCatalog({bool refresh = false}) async {
    final suffix = refresh ? '&refresh=true' : '';
    final url =
        '/models/catalog?_=${DateTime.now().millisecondsSinceEpoch}$suffix';
    final data = await apiClient.get(url);
    if (data is! Map) {
      throw Exception('Expected Map but got ${data.runtimeType}');
    }
    return ModelCatalogData.fromJson(Map<String, dynamic>.from(data));
  }

  Future<List<CatalogModelEntry>> discoverProviderModels({
    required String provider,
    String? apiKey,
    String? baseUrl,
    bool forceRefresh = false,
  }) async {
    final response = await apiClient.post('/models/discover', body: {
      'provider': provider,
      if (apiKey != null && apiKey.isNotEmpty) 'api_key': apiKey,
      if (baseUrl != null && baseUrl.isNotEmpty) 'base_url': baseUrl,
      'force_refresh': forceRefresh,
    });
    if (response is! Map || response['models'] is! List) {
      return [];
    }
    return (response['models'] as List)
        .whereType<Map>()
        .map((m) => CatalogModelEntry.fromJson(Map<String, dynamic>.from(m)))
        .toList();
  }

  Future<Map<String, ModelThinkingCapability>> getModelCapabilities() async {
    final url =
        '/models/capabilities?_=${DateTime.now().millisecondsSinceEpoch}';
    try {
      final data = await apiClient.get(url);
      if (data is! Map) return {};
      final result = <String, ModelThinkingCapability>{};
      for (final entry in data.entries) {
        if (entry.value is Map) {
          result[entry.key.toString()] = ModelThinkingCapability.fromJson(
            Map<String, dynamic>.from(entry.value as Map),
          );
        }
      }
      return result;
    } catch (e) {
      debugPrint('[ModelConfigRepository] getModelCapabilities error: $e');
      return {};
    }
  }
}
