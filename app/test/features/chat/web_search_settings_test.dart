import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:veraxi_app/core/api_key_storage.dart';
import 'package:veraxi_app/features/chat/view_models/web_search_settings_view_model.dart';

class _InMemoryApiKeyStorage extends ApiKeyStorage {
  final Map<String, String> store = {};

  @override
  Future<void> saveValue(String key, String value) async {
    if (value.isEmpty) {
      store.remove(key);
    } else {
      store[key] = value;
    }
  }

  @override
  Future<String?> getValue(String key) async => store[key];
}

void main() {
  test('normalizes legacy and canonical provider and scraper IDs', () {
    expect(normalizeWebSearchProviderId(null), 'auto');
    expect(normalizeWebSearchProviderId('Auto (Zero-Config)'), 'auto');
    expect(normalizeWebSearchProviderId('Tavily API'), 'tavily');
    expect(normalizeWebSearchProviderId('Serper API'), 'serper');
    expect(normalizeWebSearchProviderId('Exa'), 'exa');
    expect(normalizeWebSearchProviderId('Brave Search'), 'brave');
    expect(normalizeWebSearchProviderId('SearXNG'), 'searxng');

    expect(normalizeWebScraperId(null), 'auto');
    expect(normalizeWebScraperId('Trafilatura (local)'), 'trafilatura');
    expect(normalizeWebScraperId('Jina Reader'), 'jina');
    expect(normalizeWebScraperId('Firecrawl API'), 'firecrawl');
    expect(normalizeWebScraperId('None'), 'none');
  });

  test('hydrateWebSearchToolSettings injects only active provider/scraper keys',
      () async {
    final storage = _InMemoryApiKeyStorage();
    await storage.saveValue('web_search_tavily', 'tvly-secret');
    await storage.saveValue('web_search_serper', 'serper-secret');
    await storage.saveValue('web_search_jina', 'jina-secret');

    final hydrated = await hydrateWebSearchToolSettings({
      'web_search': {
        'enabled': true,
        'provider': 'Tavily API',
        'scraper': 'Jina Reader',
      }
    }, storage);

    final web = hydrated!['web_search'] as Map<String, dynamic>;
    expect(web['provider'], 'tavily');
    expect(web['scraper'], 'jina');
    expect(web.containsKey('api_key'), isFalse);
    expect(web['tavily_api_key'], 'tvly-secret');
    expect(web['jina_api_key'], 'jina-secret');
    expect(web.containsKey('serper_api_key'), isFalse);
  });

  test('WebSearchSettingsNotifier migrates and scrubs legacy plaintext keys',
      () async {
    SharedPreferences.setMockInitialValues({
      'tool_settings': jsonEncode({
        'web_search': {
          'enabled': true,
          'provider': 'Tavily API',
          'scraper': 'Trafilatura (local)',
          'tavily_api_key': 'legacy-tvly',
          'serper_api_key': 'legacy-serp',
        }
      }),
    });

    final storage = _InMemoryApiKeyStorage();
    final container = ProviderContainer(
      overrides: [apiKeyStorageProvider.overrideWithValue(storage)],
    );
    addTearDown(container.dispose);

    await container.read(webSearchSettingsProvider.notifier).load();
    final state = container.read(webSearchSettingsProvider);

    expect(state.provider, 'tavily');
    expect(state.scraper, 'trafilatura');
    expect(state.keyFor('tavily'), 'legacy-tvly');
    expect(state.keyFor('serper'), 'legacy-serp');
    expect(await storage.getValue('web_search_tavily'), 'legacy-tvly');
    expect(await storage.getValue('web_search_serper'), 'legacy-serp');

    final prefs = await SharedPreferences.getInstance();
    final cleaned = jsonDecode(prefs.getString('tool_settings')!) as Map;
    final web = cleaned['web_search'] as Map;
    expect(web.containsKey('tavily_api_key'), isFalse);
    expect(web.containsKey('serper_api_key'), isFalse);
  });
}
