import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:veraxi_app/core/api_key_storage.dart';
import 'package:veraxi_app/core/web_search/web_search_config.dart';

export 'package:veraxi_app/core/web_search/web_search_config.dart'
    show
        hydrateWebSearchToolSettings,
        kWebSearchSecretIds,
        normalizeWebScraperId,
        normalizeWebSearchProviderId;

/// Canonical provider options exposed in the Web Search settings dialog.
class WebSearchProviderOption {
  final String id;
  final String label;
  final String badge;
  final String description;
  final String? signupUrl;

  const WebSearchProviderOption({
    required this.id,
    required this.label,
    required this.badge,
    required this.description,
    this.signupUrl,
  });
}

/// Canonical scraper options exposed in the Web Search settings dialog.
class WebScraperOption {
  final String id;
  final String label;
  final String description;
  final String? signupUrl;

  const WebScraperOption({
    required this.id,
    required this.label,
    required this.description,
    this.signupUrl,
  });
}

const List<WebSearchProviderOption> kWebSearchProviders = [
  WebSearchProviderOption(
    id: 'auto',
    label: 'Auto (Zero-Config)',
    badge: 'No setup needed',
    description:
        'Mobile: On-device WebView (DuckDuckGo) + Wikipedia fallback.\n'
        'Backend: SearXNG (if configured) → DuckDuckGo → Wikipedia.',
  ),
  WebSearchProviderOption(
    id: 'tavily',
    label: 'Tavily API',
    badge: '1,000 free/mo · No card',
    description: 'AI-agent search API with clean LLM-ready snippets.',
    signupUrl: 'https://app.tavily.com/home',
  ),
  WebSearchProviderOption(
    id: 'exa',
    label: 'Exa API',
    badge: r'$10 free/mo · No card',
    description: 'Neural/semantic search engine built for AI grounding.',
    signupUrl: 'https://dashboard.exa.ai/api-keys',
  ),
  WebSearchProviderOption(
    id: 'brave',
    label: 'Brave Search API',
    badge: r'$5 credit/mo · Card req.',
    description: 'Independent privacy-focused web index.',
    signupUrl: 'https://api-dashboard.search.brave.com/',
  ),
  WebSearchProviderOption(
    id: 'serper',
    label: 'Serper API',
    badge: '2,500 free queries',
    description: 'Fast Google SERP JSON API.',
    signupUrl: 'https://serper.dev/api-keys',
  ),
  WebSearchProviderOption(
    id: 'duckduckgo',
    label: 'DuckDuckGo',
    badge: 'Zero-key',
    description: 'Direct DuckDuckGo search without an API key.',
  ),
  WebSearchProviderOption(
    id: 'wikipedia',
    label: 'Wikipedia',
    badge: 'Zero-key · Academic',
    description: 'High-veracity encyclopedia REST API.',
  ),
  WebSearchProviderOption(
    id: 'searxng',
    label: 'SearXNG (Self-Hosted)',
    badge: 'Self-hosted',
    description: 'Connect to your own private SearXNG Docker instance.',
  ),
];

const List<WebScraperOption> kWebScrapers = [
  WebScraperOption(
    id: 'auto',
    label: 'Auto (Recommended)',
    description:
        'Mobile: On-device Readability / Jina fallback. Backend: Trafilatura.',
  ),
  WebScraperOption(
    id: 'none',
    label: 'None (Snippets Only)',
    description: 'Uses search snippets only. Fastest, lowest bandwidth.',
  ),
  WebScraperOption(
    id: 'readability_webview',
    label: 'On-Device Readability',
    description:
        'Renders pages locally in hidden WebView (Android/iOS). 100% private.',
  ),
  WebScraperOption(
    id: 'trafilatura',
    label: 'Trafilatura (Backend)',
    description: 'Runs on Veraxi backend — no API key needed. No JS rendering.',
  ),
  WebScraperOption(
    id: 'jina',
    label: 'Jina Reader',
    description: 'Handles JavaScript-rendered pages via r.jina.ai.',
    signupUrl: 'https://jina.ai/reader/',
  ),
  WebScraperOption(
    id: 'firecrawl',
    label: 'Firecrawl API',
    description: 'Managed or self-hosted Firecrawl markdown extraction.',
    signupUrl: 'https://docs.firecrawl.dev/introduction#api-key',
  ),
];

String normalizeProviderId(String? raw) => normalizeWebSearchProviderId(raw);

String normalizeScraperId(String? raw) => normalizeWebScraperId(raw);

class WebSearchSettingsState {
  final bool enabled;
  final String provider;
  final String scraper;
  final int scraperMaxPages;
  final String searxngUrl;
  final String firecrawlUrl;
  final Map<String, String> apiKeys;
  final bool isLoading;

  const WebSearchSettingsState({
    this.enabled = true,
    this.provider = 'auto',
    this.scraper = 'auto',
    this.scraperMaxPages = 3,
    this.searxngUrl = '',
    this.firecrawlUrl = '',
    this.apiKeys = const {},
    this.isLoading = false,
  });

  WebSearchSettingsState copyWith({
    bool? enabled,
    String? provider,
    String? scraper,
    int? scraperMaxPages,
    String? searxngUrl,
    String? firecrawlUrl,
    Map<String, String>? apiKeys,
    bool? isLoading,
  }) {
    return WebSearchSettingsState(
      enabled: enabled ?? this.enabled,
      provider: provider ?? this.provider,
      scraper: scraper ?? this.scraper,
      scraperMaxPages: scraperMaxPages ?? this.scraperMaxPages,
      searxngUrl: searxngUrl ?? this.searxngUrl,
      firecrawlUrl: firecrawlUrl ?? this.firecrawlUrl,
      apiKeys: apiKeys ?? this.apiKeys,
      isLoading: isLoading ?? this.isLoading,
    );
  }

  String keyFor(String id) => apiKeys[id] ?? '';
}

final webSearchSettingsProvider =
    NotifierProvider<WebSearchSettingsNotifier, WebSearchSettingsState>(
  WebSearchSettingsNotifier.new,
);

class WebSearchSettingsNotifier extends Notifier<WebSearchSettingsState> {
  @override
  WebSearchSettingsState build() {
    Future.microtask(load);
    return const WebSearchSettingsState(isLoading: true);
  }

  ApiKeyStorage get _storage => ref.read(apiKeyStorageProvider);

  Future<void> load() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final rawJson = prefs.getString('tool_settings');
      Map<String, dynamic> settings = {};
      if (rawJson != null) {
        settings = jsonDecode(rawJson) as Map<String, dynamic>;
      }
      final web = settings['web_search'] is Map
          ? Map<String, dynamic>.from(settings['web_search'] as Map)
          : <String, dynamic>{};

      await _migrateLegacyPlaintextKeys(prefs, settings, web);

      final keys = <String, String>{};
      for (final id in kWebSearchSecretIds) {
        final v = await _storage.getValue('web_search_$id');
        if (v != null && v.isNotEmpty) {
          keys[id] = v;
        }
      }

      state = WebSearchSettingsState(
        enabled: web['enabled'] as bool? ?? true,
        provider: normalizeProviderId(web['provider'] as String?),
        scraper: normalizeScraperId(web['scraper'] as String?),
        scraperMaxPages:
            ((web['scraper_max_pages'] as num?)?.toInt() ?? 3).clamp(1, 10),
        searxngUrl: (web['searxng_url'] as String?) ?? '',
        firecrawlUrl: (web['firecrawl_url'] as String?) ?? '',
        apiKeys: keys,
        isLoading: false,
      );
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      debugPrint('[WebSearchSettings] Failed to load: $e');
      state = state.copyWith(isLoading: false);
    }
  }

  Future<void> _migrateLegacyPlaintextKeys(
    SharedPreferences prefs,
    Map<String, dynamic> rootSettings,
    Map<String, dynamic> web,
  ) async {
    const legacyToSecure = <String, String>{
      'serper_api_key': 'serper',
      'tavily_api_key': 'tavily',
      'exa_api_key': 'exa',
      'brave_api_key': 'brave',
      'searxng_api_key': 'searxng',
      'jina_api_key': 'jina',
      'firecrawl_api_key': 'firecrawl',
    };
    var migrated = false;
    for (final entry in legacyToSecure.entries) {
      final legacyVal = (web[entry.key] as String?)?.trim() ?? '';
      if (legacyVal.isNotEmpty) {
        await _storage.saveValue('web_search_${entry.value}', legacyVal);
        web.remove(entry.key);
        migrated = true;
      } else if (web.containsKey(entry.key)) {
        web.remove(entry.key);
        migrated = true;
      }
    }
    if (web.containsKey('serper_scrape_key')) {
      web.remove('serper_scrape_key');
      migrated = true;
    }
    if (migrated) {
      rootSettings['web_search'] = web;
      await prefs.setString('tool_settings', jsonEncode(rootSettings));
    }
  }

  Future<void> save({
    required String provider,
    required String scraper,
    required int scraperMaxPages,
    required String searxngUrl,
    required String firecrawlUrl,
    required Map<String, String> apiKeys,
  }) async {
    final prefs = await SharedPreferences.getInstance();
    final currentJson = prefs.getString('tool_settings');
    Map<String, dynamic> settings = {};
    if (currentJson != null) {
      try {
        settings = jsonDecode(currentJson) as Map<String, dynamic>;
      } catch (e) {
        debugPrint('[WebSearchSettings] Failed to decode tool_settings: $e');
      }
    }

    final existingWeb = settings['web_search'] is Map
        ? Map<String, dynamic>.from(settings['web_search'] as Map)
        : <String, dynamic>{};
    final bool isEnabled = existingWeb['enabled'] as bool? ?? true;

    final normProvider = normalizeProviderId(provider);
    final normScraper = normalizeScraperId(scraper);

    settings['web_search'] = {
      'enabled': isEnabled,
      'provider': normProvider,
      'scraper': normScraper,
      'scraper_max_pages': scraperMaxPages.clamp(1, 10),
      'searxng_url': searxngUrl.trim(),
      'firecrawl_url': firecrawlUrl.trim(),
    };
    await prefs.setString('tool_settings', jsonEncode(settings));

    final cleanedKeys = <String, String>{};
    for (final id in kWebSearchSecretIds) {
      final val = (apiKeys[id] ?? '').trim();
      await _storage.saveValue('web_search_$id', val);
      if (val.isNotEmpty) {
        cleanedKeys[id] = val;
      }
    }

    state = state.copyWith(
      enabled: isEnabled,
      provider: normProvider,
      scraper: normScraper,
      scraperMaxPages: scraperMaxPages.clamp(1, 10),
      searxngUrl: searxngUrl.trim(),
      firecrawlUrl: firecrawlUrl.trim(),
      apiKeys: cleanedKeys,
    );
  }

  Future<void> resetToDefaults() async {
    await save(
      provider: 'auto',
      scraper: 'auto',
      scraperMaxPages: 3,
      searxngUrl: '',
      firecrawlUrl: '',
      apiKeys: state.apiKeys,
    );
  }
}
