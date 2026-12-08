import 'package:http/http.dart' as http;
import 'package:veraxi_app/core/web_search/bm25_chunk_ranker.dart';
import 'package:veraxi_app/core/web_search/mobile_page_extractor.dart';
import 'package:veraxi_app/core/web_search/mobile_search_providers.dart';
import 'package:veraxi_app/core/web_search/web_search_config.dart';
import 'package:veraxi_app/core/web_search/web_search_models.dart';
import 'package:veraxi_app/core/web_search/webview/webview_search_engine.dart';

class MobileWebSearchOutput {
  final List<WebSearchResult> results;
  final List<RankedWebChunk> rankedChunks;

  const MobileWebSearchOutput({
    required this.results,
    required this.rankedChunks,
  });

  /// Formats ranked chunks into a compact grounded context block with
  /// canonical `[Title](URL)` citations for local `fllama` models.
  String toPromptContext() {
    if (rankedChunks.isEmpty) return '';
    final buf = StringBuffer();
    for (final chunk in rankedChunks) {
      buf.writeln('[${chunk.title}](${chunk.url})');
      buf.writeln(chunk.text);
      buf.writeln();
    }
    return buf.toString().trim();
  }
}

class MobileWebSearchService {
  final http.Client _client;
  final Bm25ChunkRanker _ranker;
  final MobilePageExtractor _extractor;
  final WebViewSearchEngine _webViewEngine;

  MobileWebSearchService({
    http.Client? client,
    Bm25ChunkRanker? ranker,
    MobilePageExtractor? extractor,
    WebViewSearchEngine? webViewEngine,
  })  : _client = client ?? http.Client(),
        _ranker = ranker ?? const Bm25ChunkRanker(),
        _extractor = extractor ?? MobilePageExtractor(client: client),
        _webViewEngine = webViewEngine ?? WebViewSearchEngine.instance;

  Future<MobileWebSearchOutput> searchAndRank(
    String query, {
    Map<String, dynamic> webSettings = const {},
    int maxResults = 5,
    Duration totalEnrichmentBudget = const Duration(seconds: 8),
    bool Function()? isCancelled,
  }) async {
    final trimmed = query.trim();
    if (trimmed.isEmpty || (isCancelled?.call() ?? false)) {
      return const MobileWebSearchOutput(results: [], rankedChunks: []);
    }

    final providerId = normalizeWebSearchProviderId(
      webSettings['provider'] as String?,
    );
    final scraperId = normalizeWebScraperId(
      webSettings['scraper'] as String?,
    );
    final maxPages =
        ((webSettings['scraper_max_pages'] as num?)?.toInt() ?? 3).clamp(1, 5);

    final results = await _runProvider(
      providerId,
      trimmed,
      maxResults: maxResults,
      webSettings: webSettings,
    );
    if (results.isEmpty || (isCancelled?.call() ?? false)) {
      return const MobileWebSearchOutput(results: [], rankedChunks: []);
    }

    final enriched = await _enrichResults(
      results,
      scraperId: scraperId,
      maxPages: maxPages,
      webSettings: webSettings,
      totalBudget: totalEnrichmentBudget,
      isCancelled: isCancelled,
    );
    final ranked = _ranker.rank(trimmed, enriched);
    return MobileWebSearchOutput(results: enriched, rankedChunks: ranked);
  }

  Future<List<WebSearchResult>> _runProvider(
    String providerId,
    String query, {
    required int maxResults,
    required Map<String, dynamic> webSettings,
  }) async {
    switch (providerId) {
      case 'tavily':
        return TavilyMobileProvider().search(query,
            maxResults: maxResults, webSettings: webSettings, client: _client);
      case 'exa':
        return ExaMobileProvider().search(query,
            maxResults: maxResults, webSettings: webSettings, client: _client);
      case 'brave':
        return BraveMobileProvider().search(query,
            maxResults: maxResults, webSettings: webSettings, client: _client);
      case 'serper':
        return SerperMobileProvider().search(query,
            maxResults: maxResults, webSettings: webSettings, client: _client);
      case 'searxng':
        return SearxngMobileProvider().search(query,
            maxResults: maxResults, webSettings: webSettings, client: _client);
      case 'wikipedia':
        return WikipediaMobileProvider().search(query,
            maxResults: maxResults, webSettings: webSettings, client: _client);
      case 'duckduckgo':
        return DuckDuckGoLiteMobileProvider().search(query,
            maxResults: maxResults, webSettings: webSettings, client: _client);
      case 'webview':
        if (_webViewEngine.isSupported) {
          final wv = await _webViewEngine.search(query, maxResults: maxResults);
          if (wv.isNotEmpty) return wv;
        }
        return DuckDuckGoLiteMobileProvider().search(query,
            maxResults: maxResults, webSettings: webSettings, client: _client);
      case 'auto':
      default:
        if (_webViewEngine.isSupported) {
          final wv = await _webViewEngine.search(query, maxResults: maxResults);
          if (wv.isNotEmpty) return wv;
        }
        final ddg = await DuckDuckGoLiteMobileProvider().search(query,
            maxResults: maxResults, webSettings: webSettings, client: _client);
        if (ddg.isNotEmpty) return ddg;
        return WikipediaMobileProvider().search(query,
            maxResults: maxResults, webSettings: webSettings, client: _client);
    }
  }

  Future<List<WebSearchResult>> _enrichResults(
    List<WebSearchResult> results, {
    required String scraperId,
    required int maxPages,
    required Map<String, dynamic> webSettings,
    required Duration totalBudget,
    bool Function()? isCancelled,
  }) async {
    if (scraperId == 'none') return results;

    final out = List<WebSearchResult>.from(results);
    final jinaKey = (webSettings['jina_api_key'] as String?) ?? '';
    final limit = maxPages.clamp(1, out.length);
    final stopwatch = Stopwatch()..start();

    final useWebView = scraperId == 'readability_webview' ||
        (scraperId == 'auto' && _webViewEngine.isSupported);

    if (useWebView) {
      // Single WebView host: cap at 2 pages and respect total budget.
      final wvLimit = limit.clamp(1, 2);
      for (var i = 0; i < wvLimit; i++) {
        if ((isCancelled?.call() ?? false) ||
            stopwatch.elapsed >= totalBudget) {
          break;
        }
        final remaining = totalBudget - stopwatch.elapsed;
        final extracted = await _webViewEngine
            .extractPageText(out[i].url)
            .timeout(remaining, onTimeout: () => null);
        if (extracted != null && extracted.isNotEmpty) {
          out[i] = out[i].copyWith(
            content: extracted.length > 4000
                ? extracted.substring(0, 4000)
                : extracted,
          );
        }
      }
      return out;
    }

    // Concurrent HTTP enrichment bounded by totalBudget.
    final futures = <Future<void>>[];
    for (var i = 0; i < limit; i++) {
      final index = i;
      futures.add(() async {
        if ((isCancelled?.call() ?? false) ||
            stopwatch.elapsed >= totalBudget) {
          return;
        }
        final remaining = totalBudget - stopwatch.elapsed;
        String? extracted;
        if (scraperId == 'jina' || scraperId == 'auto') {
          extracted = await _extractor
              .fetchViaJina(out[index].url, apiKey: jinaKey)
              .timeout(remaining, onTimeout: () => null);
        }
        if (extracted == null &&
            !(isCancelled?.call() ?? false) &&
            stopwatch.elapsed < totalBudget) {
          final rem2 = totalBudget - stopwatch.elapsed;
          extracted = await _extractor
              .fetchDirectText(out[index].url)
              .timeout(rem2, onTimeout: () => null);
        }
        if (extracted != null && extracted.isNotEmpty) {
          out[index] = out[index].copyWith(
            content: extracted.length > 4000
                ? extracted.substring(0, 4000)
                : extracted,
          );
        }
      }());
    }
    await Future.wait(futures);
    return out;
  }
}
