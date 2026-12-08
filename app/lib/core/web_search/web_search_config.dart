import 'package:veraxi_app/core/api_key_storage.dart';

const List<String> kWebSearchSecretIds = [
  'tavily',
  'exa',
  'brave',
  'serper',
  'searxng',
  'jina',
  'firecrawl',
];

const Map<String, String> _kLegacyProviderAliases = {
  'auto': 'auto',
  'auto (zero-config)': 'auto',
  'searxng': 'searxng',
  'searxng (self-hosted)': 'searxng',
  'serper': 'serper',
  'serper api': 'serper',
  'tavily': 'tavily',
  'tavily api': 'tavily',
  'exa': 'exa',
  'exa api': 'exa',
  'brave': 'brave',
  'brave search': 'brave',
  'brave search api': 'brave',
  'duckduckgo': 'duckduckgo',
  'ddg': 'duckduckgo',
  'wikipedia': 'wikipedia',
  'webview': 'webview',
};

const Map<String, String> _kLegacyScraperAliases = {
  'auto': 'auto',
  'auto (recommended)': 'auto',
  'none': 'none',
  'none (snippets only)': 'none',
  'readability_webview': 'readability_webview',
  'on-device readability': 'readability_webview',
  'trafilatura': 'trafilatura',
  'trafilatura (local)': 'trafilatura',
  'trafilatura (backend)': 'trafilatura',
  'jina': 'jina',
  'jina reader': 'jina',
  'firecrawl': 'firecrawl',
  'firecrawl api': 'firecrawl',
  'serper scrape api': 'none',
  'tavily extract api': 'none',
};

String normalizeWebSearchProviderId(String? raw) {
  final lower = (raw ?? 'auto').trim().toLowerCase();
  return _kLegacyProviderAliases[lower] ?? 'auto';
}

String normalizeWebScraperId(String? raw) {
  final lower = (raw ?? 'auto').trim().toLowerCase();
  return _kLegacyScraperAliases[lower] ?? 'auto';
}

/// Hydrates the active provider & scraper API keys from [ApiKeyStorage] into
/// [toolSettings] right before dispatching a chat request.
Future<Map<String, dynamic>?> hydrateWebSearchToolSettings(
  Map<String, dynamic>? toolSettings,
  ApiKeyStorage storage,
) async {
  if (toolSettings == null) return null;
  final rawWeb = toolSettings['web_search'];
  if (rawWeb is! Map) return toolSettings;

  final hydrated = Map<String, dynamic>.from(toolSettings);
  final web = Map<String, dynamic>.from(rawWeb);
  final provider = normalizeWebSearchProviderId(web['provider'] as String?);
  final scraper = normalizeWebScraperId(web['scraper'] as String?);
  web['provider'] = provider;
  web['scraper'] = scraper;

  if (kWebSearchSecretIds.contains(provider)) {
    final key = (await storage.getValue('web_search_$provider'))?.trim() ?? '';
    if (key.isNotEmpty) {
      web['${provider}_api_key'] = key;
      web['api_key'] = key;
    }
  }
  if (scraper == 'jina' || scraper == 'firecrawl') {
    final sKey = (await storage.getValue('web_search_$scraper'))?.trim() ?? '';
    if (sKey.isNotEmpty) {
      web['${scraper}_api_key'] = sKey;
    }
  }

  hydrated['web_search'] = web;
  return hydrated;
}
