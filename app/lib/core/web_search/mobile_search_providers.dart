import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:veraxi_app/core/web_search/web_search_models.dart';

abstract class MobileSearchProvider {
  Future<List<WebSearchResult>> search(
    String query, {
    required int maxResults,
    required Map<String, dynamic> webSettings,
    required http.Client client,
  });
}

class TavilyMobileProvider implements MobileSearchProvider {
  @override
  Future<List<WebSearchResult>> search(
    String query, {
    required int maxResults,
    required Map<String, dynamic> webSettings,
    required http.Client client,
  }) async {
    final apiKey = _resolveKey(webSettings, 'tavily_api_key');
    if (apiKey.isEmpty) return const [];

    try {
      final resp = await client
          .post(
            Uri.parse('https://api.tavily.com/search'),
            headers: const {'Content-Type': 'application/json'},
            body: jsonEncode({
              'api_key': apiKey,
              'query': query,
              'search_depth': 'basic',
              'max_results': maxResults,
              'include_answer': false,
            }),
          )
          .timeout(const Duration(seconds: 10));
      if (resp.statusCode != 200) return const [];
      final data = jsonDecode(resp.body) as Map<String, dynamic>;
      final raw = data['results'] as List<dynamic>? ?? const [];
      return raw
          .whereType<Map>()
          .map((item) {
            final url = (item['url'] ?? '').toString().trim();
            final content = (item['content'] ?? '').toString().trim();
            return WebSearchResult(
              title: (item['title'] ?? url).toString().trim(),
              url: url,
              snippet: content,
              content: content,
              source: 'tavily',
            );
          })
          .where((r) => r.url.isNotEmpty)
          .take(maxResults)
          .toList();
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      debugPrint('[TavilyMobileProvider] $e');
      return const [];
    }
  }
}

class ExaMobileProvider implements MobileSearchProvider {
  @override
  Future<List<WebSearchResult>> search(
    String query, {
    required int maxResults,
    required Map<String, dynamic> webSettings,
    required http.Client client,
  }) async {
    final apiKey = _resolveKey(webSettings, 'exa_api_key');
    if (apiKey.isEmpty) return const [];

    try {
      final resp = await client
          .post(
            Uri.parse('https://api.exa.ai/search'),
            headers: {
              'Content-Type': 'application/json',
              'x-api-key': apiKey,
            },
            body: jsonEncode({
              'query': query,
              'numResults': maxResults,
              'contents': {
                'text': {'maxCharacters': 1500}
              },
            }),
          )
          .timeout(const Duration(seconds: 10));
      if (resp.statusCode != 200) return const [];
      final data = jsonDecode(resp.body) as Map<String, dynamic>;
      final raw = data['results'] as List<dynamic>? ?? const [];
      return raw
          .whereType<Map>()
          .map((item) {
            final url = (item['url'] ?? '').toString().trim();
            final text = (item['text'] ?? '').toString().trim();
            final snippet = text.length > 300 ? text.substring(0, 300) : text;
            return WebSearchResult(
              title: (item['title'] ?? url).toString().trim(),
              url: url,
              snippet: snippet,
              content: text,
              source: 'exa',
            );
          })
          .where((r) => r.url.isNotEmpty)
          .take(maxResults)
          .toList();
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      debugPrint('[ExaMobileProvider] $e');
      return const [];
    }
  }
}

class BraveMobileProvider implements MobileSearchProvider {
  @override
  Future<List<WebSearchResult>> search(
    String query, {
    required int maxResults,
    required Map<String, dynamic> webSettings,
    required http.Client client,
  }) async {
    final apiKey = _resolveKey(webSettings, 'brave_api_key');
    if (apiKey.isEmpty) return const [];

    try {
      final uri = Uri.https('api.search.brave.com', '/res/v1/web/search', {
        'q': query,
        'count': '${maxResults.clamp(1, 20)}',
      });
      final resp = await client.get(uri, headers: {
        'Accept': 'application/json',
        'X-Subscription-Token': apiKey,
      }).timeout(const Duration(seconds: 10));
      if (resp.statusCode != 200) return const [];
      final data = jsonDecode(resp.body) as Map<String, dynamic>;
      final web = data['web'] as Map<String, dynamic>?;
      final raw = web?['results'] as List<dynamic>? ?? const [];
      return raw
          .whereType<Map>()
          .map((item) {
            final url = (item['url'] ?? '').toString().trim();
            final desc = (item['description'] ?? '').toString().trim();
            return WebSearchResult(
              title: (item['title'] ?? url).toString().trim(),
              url: url,
              snippet: desc,
              content: desc,
              source: 'brave',
            );
          })
          .where((r) => r.url.isNotEmpty)
          .take(maxResults)
          .toList();
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      debugPrint('[BraveMobileProvider] $e');
      return const [];
    }
  }
}

class SerperMobileProvider implements MobileSearchProvider {
  @override
  Future<List<WebSearchResult>> search(
    String query, {
    required int maxResults,
    required Map<String, dynamic> webSettings,
    required http.Client client,
  }) async {
    final apiKey = _resolveKey(webSettings, 'serper_api_key');
    if (apiKey.isEmpty) return const [];

    try {
      final resp = await client
          .post(
            Uri.parse('https://google.serper.dev/search'),
            headers: {
              'Content-Type': 'application/json',
              'X-API-KEY': apiKey,
            },
            body: jsonEncode({'q': query, 'num': maxResults}),
          )
          .timeout(const Duration(seconds: 10));
      if (resp.statusCode != 200) return const [];
      final data = jsonDecode(resp.body) as Map<String, dynamic>;
      final raw = data['organic'] as List<dynamic>? ?? const [];
      return raw
          .whereType<Map>()
          .map((item) {
            final url = (item['link'] ?? '').toString().trim();
            final snippet = (item['snippet'] ?? '').toString().trim();
            return WebSearchResult(
              title: (item['title'] ?? url).toString().trim(),
              url: url,
              snippet: snippet,
              content: snippet,
              source: 'serper',
            );
          })
          .where((r) => r.url.isNotEmpty)
          .take(maxResults)
          .toList();
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      debugPrint('[SerperMobileProvider] $e');
      return const [];
    }
  }
}

class SearxngMobileProvider implements MobileSearchProvider {
  @override
  Future<List<WebSearchResult>> search(
    String query, {
    required int maxResults,
    required Map<String, dynamic> webSettings,
    required http.Client client,
  }) async {
    final baseUrl = (webSettings['searxng_url'] as String? ?? '').trim();
    if (baseUrl.isEmpty) return const [];

    try {
      final parsed = Uri.parse(baseUrl);
      final uri = parsed.replace(queryParameters: {
        ...parsed.queryParameters,
        'q': query,
        'format': 'json',
      });
      final apiKey = _resolveKey(webSettings, 'searxng_api_key');
      final headers = <String, String>{
        'Accept': 'application/json',
        if (apiKey.isNotEmpty) 'Authorization': 'Bearer $apiKey',
      };
      final resp = await client
          .get(uri, headers: headers)
          .timeout(const Duration(seconds: 10));
      if (resp.statusCode != 200) return const [];
      final data = jsonDecode(resp.body) as Map<String, dynamic>;
      final raw = data['results'] as List<dynamic>? ?? const [];
      return raw
          .whereType<Map>()
          .map((item) {
            final url = (item['url'] ?? '').toString().trim();
            final content = (item['content'] ?? '').toString().trim();
            return WebSearchResult(
              title: (item['title'] ?? url).toString().trim(),
              url: url,
              snippet: content,
              content: content,
              source: 'searxng',
            );
          })
          .where((r) => r.url.isNotEmpty)
          .take(maxResults)
          .toList();
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      debugPrint('[SearxngMobileProvider] $e');
      return const [];
    }
  }
}

class WikipediaMobileProvider implements MobileSearchProvider {
  @override
  Future<List<WebSearchResult>> search(
    String query, {
    required int maxResults,
    required Map<String, dynamic> webSettings,
    required http.Client client,
  }) async {
    try {
      final uri = Uri.https('en.wikipedia.org', '/w/api.php', {
        'action': 'opensearch',
        'search': query.trim(),
        'limit': '$maxResults',
        'namespace': '0',
        'format': 'json',
      });
      final resp = await client.get(uri, headers: const {
        'Accept': 'application/json'
      }).timeout(const Duration(seconds: 8));
      if (resp.statusCode != 200) return const [];
      final data = jsonDecode(resp.body) as List<dynamic>;
      final titles = (data.length > 1 ? data[1] as List<dynamic> : const []);
      final links = (data.length > 3 ? data[3] as List<dynamic> : const []);

      final results = <WebSearchResult>[];
      for (var i = 0; i < titles.length && i < links.length; i++) {
        final title = titles[i].toString().trim();
        final url = links[i].toString().trim();
        if (url.isEmpty) continue;
        final summary = await _fetchSummary(title, client);
        if (summary.isNotEmpty) {
          results.add(WebSearchResult(
            title: title,
            url: url,
            snippet: summary,
            content: summary,
            source: 'wikipedia',
          ));
        }
      }
      return results;
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      debugPrint('[WikipediaMobileProvider] $e');
      return const [];
    }
  }

  Future<String> _fetchSummary(String title, http.Client client) async {
    try {
      final slug = Uri.encodeComponent(title.replaceAll(' ', '_'));
      final uri =
          Uri.parse('https://en.wikipedia.org/api/rest_v1/page/summary/$slug');
      final resp = await client.get(uri).timeout(const Duration(seconds: 5));
      if (resp.statusCode != 200) return '';
      final data = jsonDecode(resp.body) as Map<String, dynamic>;
      return (data['extract'] ?? '').toString().trim();
    } catch (_) {
      return '';
    }
  }
}

class DuckDuckGoLiteMobileProvider implements MobileSearchProvider {
  @override
  Future<List<WebSearchResult>> search(
    String query, {
    required int maxResults,
    required Map<String, dynamic> webSettings,
    required http.Client client,
  }) async {
    try {
      final uri = Uri.parse(
        'https://html.duckduckgo.com/html/?q=${Uri.encodeQueryComponent(query.trim())}',
      );
      final resp = await client.get(uri, headers: const {
        'User-Agent':
            'Mozilla/5.0 (Linux; Android 14; Mobile) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36',
      }).timeout(const Duration(seconds: 10));
      if (resp.statusCode != 200) return const [];
      return parseDuckDuckGoHtml(resp.body, maxResults: maxResults);
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      debugPrint('[DuckDuckGoLiteMobileProvider] $e');
      return const [];
    }
  }

  /// Parses DuckDuckGo HTML results while preserving title, decoded URL, and snippet.
  static List<WebSearchResult> parseDuckDuckGoHtml(
    String html, {
    int maxResults = 5,
  }) {
    final titleRegex = RegExp(
      r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
      dotAll: true,
    );
    final snippetRegex = RegExp(
      r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|td|div)>',
      dotAll: true,
    );

    final titleMatches = titleRegex.allMatches(html).toList();
    final snippetMatches = snippetRegex.allMatches(html).toList();

    final results = <WebSearchResult>[];
    for (var i = 0;
        i < titleMatches.length && results.length < maxResults;
        i++) {
      final rawHref = titleMatches[i].group(1) ?? '';
      final url = decodeDuckDuckGoRedirect(rawHref);
      if (url.isEmpty || !url.startsWith('http')) continue;
      final title = _stripHtml(titleMatches[i].group(2) ?? '');
      final snippet = i < snippetMatches.length
          ? _stripHtml(snippetMatches[i].group(1) ?? '')
          : '';
      results.add(WebSearchResult(
        title: title.isNotEmpty ? title : url,
        url: url,
        snippet: snippet,
        content: snippet,
        source: 'duckduckgo',
      ));
    }
    return results;
  }

  static String decodeDuckDuckGoRedirect(String rawHref) {
    final normalized =
        rawHref.startsWith('//') ? 'https:$rawHref' : rawHref.trim();
    final parsed = Uri.tryParse(normalized);
    if (parsed == null) return normalized;
    final uddg = parsed.queryParameters['uddg'];
    if (uddg != null && uddg.isNotEmpty) {
      return uddg;
    }
    return normalized;
  }

  static String _stripHtml(String raw) {
    return raw
        .replaceAll(RegExp(r'<[^>]*>'), '')
        .replaceAll('&quot;', '"')
        .replaceAll('&amp;', '&')
        .replaceAll('&#x27;', "'")
        .replaceAll('&lt;', '<')
        .replaceAll('&gt;', '>')
        .replaceAll(RegExp(r'\s+'), ' ')
        .trim();
  }
}

String _resolveKey(Map<String, dynamic> webSettings, String specificKey) {
  return ((webSettings[specificKey] as String?) ??
          (webSettings['api_key'] as String?) ??
          '')
      .trim();
}
