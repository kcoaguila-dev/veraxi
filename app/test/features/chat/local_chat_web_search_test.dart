import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:veraxi_app/core/web_search/mobile_web_search_service.dart';

void main() {
  test('MobileWebSearchService degrades gracefully when offline/failing',
      () async {
    final offlineClient = MockClient((_) async {
      throw http.ClientException('No internet connection');
    });

    final service = MobileWebSearchService(client: offlineClient);
    final out = await service.searchAndRank(
      'latest news',
      webSettings: const {'provider': 'auto', 'scraper': 'none'},
    );

    expect(out.results, isEmpty);
    expect(out.rankedChunks, isEmpty);
    expect(out.toPromptContext(), isEmpty);
  });

  test('MobileWebSearchService formats grounded [Title](URL) citations',
      () async {
    final mockClient = MockClient((req) async {
      return http.Response(
        jsonEncode({
          'results': [
            {
              'title': 'NVIDIA Newsroom',
              'url': 'https://nvidianews.nvidia.com/jensen',
              'content': 'Jensen Huang is the founder and CEO of NVIDIA.',
            }
          ]
        }),
        200,
      );
    });

    final service = MobileWebSearchService(client: mockClient);
    final out = await service.searchAndRank(
      'Who is Jensen Huang',
      webSettings: const {
        'provider': 'tavily',
        'scraper': 'none',
        'tavily_api_key': 'tvly-test',
      },
    );

    expect(out.results, hasLength(1));
    expect(
      out.toPromptContext(),
      contains('[NVIDIA Newsroom](https://nvidianews.nvidia.com/jensen)'),
    );
  });
}
