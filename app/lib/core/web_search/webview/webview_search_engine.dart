import 'dart:convert';

import 'package:veraxi_app/core/web_search/mobile_search_providers.dart';
import 'package:veraxi_app/core/web_search/web_search_models.dart';
import 'package:veraxi_app/core/web_search/webview/webview_search_engine_stub.dart'
    if (dart.library.io) 'package:veraxi_app/core/web_search/webview/webview_search_engine_mobile.dart';

export 'package:veraxi_app/core/web_search/webview/webview_search_engine_stub.dart'
    if (dart.library.io) 'package:veraxi_app/core/web_search/webview/webview_search_engine_mobile.dart'
    show WebViewSearchHost;

abstract class WebViewSearchEngine {
  static WebViewSearchEngine get instance => createWebViewSearchEngine();

  bool get isSupported;

  Future<List<WebSearchResult>> search(String query, {int maxResults = 5});

  Future<String?> extractPageText(String url);

  void cancelActive();
}

/// Shared pure-Dart parser & bot-challenge detector for JS payloads returned
/// by the mobile WebView extractor (unit-testable on all platforms).
class WebViewDomParser {
  static const String ddgExtractScript = '''
(function() {
  var bodyText = (document.body && document.body.innerText || '').toLowerCase();
  if (bodyText.indexOf('unfortunately, bots use duckduckgo') !== -1 ||
      bodyText.indexOf('select all squares') !== -1 ||
      document.querySelector('form[action*="challenge"]')) {
    return JSON.stringify({ challenge: true, results: [] });
  }
  var out = [];
  var nodes = document.querySelectorAll('.result');
  for (var i = 0; i < nodes.length; i++) {
    var a = nodes[i].querySelector('a.result__a');
    var s = nodes[i].querySelector('.result__snippet');
    if (!a) continue;
    out.push({
      title: (a.innerText || '').trim(),
      url: a.getAttribute('href') || '',
      snippet: s ? (s.innerText || '').trim() : ''
    });
  }
  return JSON.stringify({ challenge: false, results: out });
})();
''';

  static const String braveExtractScript = '''
(function() {
  var bodyText = (document.body && document.body.innerText || '').toLowerCase();
  if (bodyText.indexOf('verify you are human') !== -1 ||
      bodyText.indexOf('unusual traffic') !== -1) {
    return JSON.stringify({ challenge: true, results: [] });
  }
  var out = [];
  var cards = document.querySelectorAll('[data-type="web"] .snippet, .snippet[data-pos]');
  for (var i = 0; i < cards.length; i++) {
    var a = cards[i].querySelector('a[href^="http"]');
    var d = cards[i].querySelector('.snippet-description, .content');
    if (!a) continue;
    out.push({
      title: (a.innerText || '').trim(),
      url: a.getAttribute('href') || '',
      snippet: d ? (d.innerText || '').trim() : ''
    });
  }
  return JSON.stringify({ challenge: false, results: out });
})();
''';

  static const String articleExtractScript = '''
(function() {
  var root = document.querySelector('article, main, [role="main"]') || document.body;
  if (!root) return '';
  var clone = root.cloneNode(true);
  var junk = clone.querySelectorAll('script, style, nav, footer, aside, noscript, iframe');
  for (var i = 0; i < junk.length; i++) junk[i].remove();
  var text = (clone.innerText || '').replace(/\\s+/g, ' ').trim();
  return text;
})();
''';

  static List<WebSearchResult> parseSearchPayload(
    dynamic rawResult, {
    int maxResults = 5,
  }) {
    final normalized = _unwrapJsString(rawResult);
    if (normalized.isEmpty) return const [];
    try {
      final decoded = jsonDecode(normalized);
      if (decoded is! Map<String, dynamic>) return const [];
      if (decoded['challenge'] == true) {
        // Honest anti-bot stop: never attempt automated CAPTCHA bypass.
        return const [];
      }
      final rawList = decoded['results'] as List<dynamic>? ?? const [];
      final out = <WebSearchResult>[];
      for (final item in rawList) {
        if (item is! Map) continue;
        final rawUrl = (item['url'] ?? '').toString().trim();
        final url =
            DuckDuckGoLiteMobileProvider.decodeDuckDuckGoRedirect(rawUrl);
        if (!url.startsWith('http')) continue;
        final title = (item['title'] ?? url).toString().trim();
        final snippet = (item['snippet'] ?? '').toString().trim();
        out.add(WebSearchResult(
          title: title.isNotEmpty ? title : url,
          url: url,
          snippet: snippet,
          content: snippet,
          source: 'webview_ddg',
        ));
        if (out.length >= maxResults) break;
      }
      return out;
    } catch (_) {
      return const [];
    }
  }

  static String? parseExtractedText(dynamic rawResult) {
    final text = _unwrapJsString(rawResult).trim();
    return text.length > 50 ? text : null;
  }

  static String _unwrapJsString(dynamic raw) {
    if (raw == null) return '';
    var s = raw.toString().trim();
    if (s.startsWith('"') && s.endsWith('"')) {
      try {
        final decoded = jsonDecode(s);
        if (decoded is String) s = decoded;
      } catch (_) {}
    }
    return s;
  }
}
