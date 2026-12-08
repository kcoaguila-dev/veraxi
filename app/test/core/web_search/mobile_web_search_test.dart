import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:veraxi_app/core/web_search/bm25_chunk_ranker.dart';
import 'package:veraxi_app/core/web_search/mobile_search_providers.dart';
import 'package:veraxi_app/core/web_search/mobile_web_search_service.dart';
import 'package:veraxi_app/core/web_search/web_search_models.dart';
import 'package:veraxi_app/core/web_search/webview/webview_search_engine.dart';

void main() {
  test('Bm25ChunkRanker ranks relevant chunks highest within budget', () {
    const ranker = Bm25ChunkRanker(chunkSizeChars: 120, chunkOverlapChars: 20);
    final results = [
      const WebSearchResult(
        title: 'Cooking Blog',
        url: 'https://food.test/pasta',
        snippet: 'Boil water and add salt for pasta.',
        content: 'Boil water and add salt for pasta. Fresh basil is great.',
      ),
      const WebSearchResult(
        title: 'Veraxi Architecture',
        url: 'https://veraxi.test/arch',
        snippet: 'Hybrid GraphRAG with Neo4j and Qdrant.',
        content:
            'Veraxi combines Neo4j knowledge graphs and Qdrant sparse-dense vectors for grounded retrieval.',
      ),
    ];

    final ranked = ranker.rank('Neo4j Qdrant GraphRAG', results, maxChunks: 2);
    expect(ranked, isNotEmpty);
    expect(ranked.first.url, 'https://veraxi.test/arch');
  });

  test('DuckDuckGoLiteMobileProvider decodes uddg URLs and preserves titles',
      () {
    const html = '''
      <div class="result">
        <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Farticle">Example Title</a>
        <a class="result__snippet">Useful &amp; clean snippet.</a>
      </div>
    ''';

    final parsed = DuckDuckGoLiteMobileProvider.parseDuckDuckGoHtml(html);
    expect(parsed.length, 1);
    expect(parsed.first.title, 'Example Title');
    expect(parsed.first.url, 'https://example.com/article');
    expect(parsed.first.snippet, 'Useful & clean snippet.');
  });

  test('MobileWebSearchService executes Tavily BYOK and formats citations',
      () async {
    final mockClient = MockClient((req) async {
      expect(req.url.toString(), 'https://api.tavily.com/search');
      return http.Response(
        jsonEncode({
          'results': [
            {
              'title': 'Tavily Doc',
              'url': 'https://docs.tavily.com',
              'content': 'Tavily provides real-time search for AI agents.',
            }
          ]
        }),
        200,
      );
    });

    final service = MobileWebSearchService(client: mockClient);
    final out = await service.searchAndRank(
      'AI agents search',
      webSettings: {
        'provider': 'tavily',
        'scraper': 'none',
        'tavily_api_key': 'tvly-test',
      },
    );

    expect(out.results.length, 1);
    expect(out.toPromptContext(),
        contains('[Tavily Doc](https://docs.tavily.com)'));
  });

  test('WebViewDomParser parses results and stops on bot challenge', () {
    final ok = WebViewDomParser.parseSearchPayload(jsonEncode({
      'challenge': false,
      'results': [
        {
          'title': 'Dart Docs',
          'url': 'https://dart.dev',
          'snippet': 'Client-optimized language.',
        }
      ]
    }));
    expect(ok.length, 1);
    expect(ok.first.url, 'https://dart.dev');

    final blocked = WebViewDomParser.parseSearchPayload(jsonEncode({
      'challenge': true,
      'results': [
        {'title': 'Should ignore', 'url': 'https://x.test', 'snippet': ''}
      ]
    }));
    expect(blocked, isEmpty);
  });

  test('MobileWebSearchService respects totalEnrichmentBudget on slow pages',
      () async {
    final mockClient = MockClient((req) async {
      if (req.url.toString() == 'https://api.tavily.com/search') {
        return http.Response(
          jsonEncode({
            'results': [
              {
                'title': 'Slow Site',
                'url': 'https://slow.test/1',
                'content': 'Original snippet 1',
              },
              {
                'title': 'Slow Site 2',
                'url': 'https://slow.test/2',
                'content': 'Original snippet 2',
              },
            ]
          }),
          200,
        );
      }
      // Simulate hanging page scrape
      await Future<void>.delayed(const Duration(seconds: 5));
      return http.Response('Too late', 200);
    });

    final sw = Stopwatch()..start();
    final service = MobileWebSearchService(client: mockClient);
    final out = await service.searchAndRank(
      'Original snippet',
      webSettings: const {
        'provider': 'tavily',
        'scraper': 'jina',
        'scraper_max_pages': 2,
        'tavily_api_key': 'tvly-test',
      },
      totalEnrichmentBudget: const Duration(milliseconds: 150),
    );
    sw.stop();

    expect(sw.elapsedMilliseconds, lessThan(1000));
    expect(out.results, hasLength(2));
    expect(out.results.first.content, 'Original snippet 1');
  });
}
