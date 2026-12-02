import 'package:veraxi_app/core/models/model_thinking_capability.dart';

/// Single model entry from the 3-layer backend catalog or user custom input.
class CatalogModelEntry {
  final String id;
  final String provider;
  final String displayName;
  final String? releaseDate;
  final int? contextWindow;
  final int? maxOutputTokens;
  final bool supportsTools;
  final bool supportsVision;
  final bool supportsReasoning;
  final bool isLegacy;
  final bool isDeprecated;
  final String source; // "catalog" | "live" | "local" | "custom"
  final ModelThinkingCapability? thinking;

  const CatalogModelEntry({
    required this.id,
    required this.provider,
    required this.displayName,
    this.releaseDate,
    this.contextWindow,
    this.maxOutputTokens,
    this.supportsTools = false,
    this.supportsVision = false,
    this.supportsReasoning = false,
    this.isLegacy = false,
    this.isDeprecated = false,
    this.source = 'catalog',
    this.thinking,
  });

  bool get isCustom => source == 'custom';

  factory CatalogModelEntry.fromJson(Map<String, dynamic> json) {
    final thinkingJson = json['thinking'];
    return CatalogModelEntry(
      id: (json['id'] ?? '').toString(),
      provider: (json['provider'] ?? '').toString().toLowerCase(),
      displayName: (json['display_name'] ?? json['id'] ?? '').toString(),
      releaseDate: json['release_date']?.toString(),
      contextWindow: (json['context_window'] as num?)?.toInt(),
      maxOutputTokens: (json['max_output_tokens'] as num?)?.toInt(),
      supportsTools: json['supports_tools'] == true,
      supportsVision: json['supports_vision'] == true,
      supportsReasoning: json['supports_reasoning'] == true,
      isLegacy: json['is_legacy'] == true,
      isDeprecated: json['is_deprecated'] == true,
      source: (json['source'] ?? 'catalog').toString(),
      thinking: thinkingJson is Map
          ? ModelThinkingCapability.fromJson(
              Map<String, dynamic>.from(thinkingJson),
            )
          : null,
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'provider': provider,
        'display_name': displayName,
        if (releaseDate != null) 'release_date': releaseDate,
        if (contextWindow != null) 'context_window': contextWindow,
        if (maxOutputTokens != null) 'max_output_tokens': maxOutputTokens,
        'supports_tools': supportsTools,
        'supports_vision': supportsVision,
        'supports_reasoning': supportsReasoning,
        'is_legacy': isLegacy,
        'is_deprecated': isDeprecated,
        'source': source,
        if (thinking != null) 'thinking': thinking!.toJson(),
      };
}

/// Models grouped under one provider in the catalog.
class ProviderCatalog {
  final String key;
  final String displayName;
  final List<CatalogModelEntry> models;
  final bool isLiveSynced;

  const ProviderCatalog({
    required this.key,
    required this.displayName,
    required this.models,
    this.isLiveSynced = false,
  });

  factory ProviderCatalog.fromJson(String key, Map<String, dynamic> json) {
    final rawModels = json['models'];
    final parsed = <CatalogModelEntry>[];
    if (rawModels is List) {
      for (final item in rawModels) {
        if (item is Map) {
          parsed.add(
            CatalogModelEntry.fromJson(Map<String, dynamic>.from(item)),
          );
        }
      }
    }
    return ProviderCatalog(
      key: key.toLowerCase(),
      displayName: (json['display_name'] ?? key).toString(),
      models: parsed,
      isLiveSynced: json['is_live_synced'] == true,
    );
  }

  Map<String, dynamic> toJson() => {
        'display_name': displayName,
        'is_live_synced': isLiveSynced,
        'models': models.map((m) => m.toJson()).toList(),
      };
}

/// Top-level catalog response returned by GET /api/models/catalog.
class ModelCatalogData {
  final String? catalogUpdatedAt;
  final Map<String, ProviderCatalog> providers;

  const ModelCatalogData({
    this.catalogUpdatedAt,
    required this.providers,
  });

  factory ModelCatalogData.fromJson(Map<String, dynamic> json) {
    final rawProviders = json['providers'];
    final providersMap = <String, ProviderCatalog>{};
    if (rawProviders is Map) {
      for (final entry in rawProviders.entries) {
        if (entry.value is Map) {
          final key = entry.key.toString().toLowerCase();
          providersMap[key] = ProviderCatalog.fromJson(
            key,
            Map<String, dynamic>.from(entry.value as Map),
          );
        }
      }
    }
    return ModelCatalogData(
      catalogUpdatedAt: json['catalog_updated_at']?.toString(),
      providers: providersMap,
    );
  }

  Map<String, dynamic> toJson() => {
        if (catalogUpdatedAt != null) 'catalog_updated_at': catalogUpdatedAt,
        'providers': {
          for (final entry in providers.entries)
            entry.key: entry.value.toJson(),
        },
      };
}
