import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:veraxi_app/core/api_key_storage.dart';
import 'package:veraxi_app/core/web_search/mobile_search_providers.dart';
import 'package:veraxi_app/core/web_search/web_search_config.dart';

class _MemoryApiKeyStorage extends ApiKeyStorage {
  _MemoryApiKeyStorage(this._values);

  final Map<String, String> _values;

  @override
  Future<String?> getValue(String key) async => _values[key];
}

void main() {
  test('hydrateWebSearchToolSettings never emits generic api_key', () async {
    final storage = _MemoryApiKeyStorage({'web_search_tavily': 'tvly-secret'});
    final hydrated = await hydrateWebSearchToolSettings({
      'web_search': {'provider': 'tavily', 'scraper': 'none'},
    }, storage);

    final web = hydrated?['web_search'] as Map<String, dynamic>;
    expect(web['tavily_api_key'], 'tvly-secret');
    expect(web.containsKey('api_key'), isFalse);
  });

  test('mobile search providers ignore generic api_key fallback', () async {
    var called = false;
    final client = MockClient((request) async {
      called = true;
      return http.Response('{}', 200);
    });

    final settings = {
      'api_key': 'generic-secret',
      'tavily_api_key': 'tvly-only'
    };
    final braveResults = await BraveMobileProvider().search(
      'test',
      maxResults: 3,
      webSettings: settings,
      client: client,
    );
    final exaResults = await ExaMobileProvider().search(
      'test',
      maxResults: 3,
      webSettings: settings,
      client: client,
    );
    final serperResults = await SerperMobileProvider().search(
      'test',
      maxResults: 3,
      webSettings: settings,
      client: client,
    );

    expect(braveResults, isEmpty);
    expect(exaResults, isEmpty);
    expect(serperResults, isEmpty);
    expect(called, isFalse);
  });
}
