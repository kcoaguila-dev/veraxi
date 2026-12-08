import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:veraxi_app/core/api_key_storage.dart';
import 'package:veraxi_app/core/network/api_client.dart';
import 'package:veraxi_app/features/chat/data/chat_repository.dart';

class _StubApiKeyStorage extends ApiKeyStorage {
  @override
  Future<String?> getKey(String provider) async => null;

  @override
  Future<String?> getValue(String key) async => null;

  @override
  Future<Map<String, String>> getByodConfig() async => const {
        'neo4j_uri': '',
        'neo4j_user': '',
        'neo4j_pass': '',
        'qdrant_url': '',
        'qdrant_key': '',
      };
}

class _TestApiClient extends ApiClient {
  _TestApiClient({required super.baseUrl, required super.client});

  @override
  Future<Map<String, String>> getDefaultHeaders() async => const {
        'Authorization': 'Bearer test-token',
      };
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('getThreadsIfChanged returns 304 notModified when ETag matches',
      () async {
    var callCount = 0;
    final mockHttp = MockClient((req) async {
      callCount++;
      if (req.headers['If-None-Match'] == 'W/"5::"') {
        return http.Response('', 304, headers: {'etag': 'W/"5::"'});
      }
      return http.Response(
        jsonEncode({
          'threads': [
            {
              'thread_id': 't1',
              'title': 'Jensen Huang biography',
              'timestamp': 100
            }
          ]
        }),
        200,
        headers: {'etag': 'W/"5::"'},
      );
    });

    final client =
        _TestApiClient(baseUrl: 'https://veraxi.test/api', client: mockHttp);
    final repo = CloudChatRepository(
      apiClient: client,
      apiKeyStorage: _StubApiKeyStorage(),
    );

    final first = await repo.getThreadsIfChanged();
    expect(first.notModified, isFalse);
    expect(first.etag, 'W/"5::"');
    expect(first.threads, hasLength(1));

    final second = await repo.getThreadsIfChanged(etag: first.etag);
    expect(second.notModified, isTrue);
    expect(second.etag, 'W/"5::"');
    expect(callCount, 2);
  });

  test('streamSyncEvents emits sse_disabled on HTTP 204', () async {
    final mockHttp = MockClient((req) async {
      expect(req.url.path, '/api/chat/sync');
      return http.Response('', 204);
    });

    final client =
        _TestApiClient(baseUrl: 'https://veraxi.test/api', client: mockHttp);
    final repo = CloudChatRepository(
      apiClient: client,
      apiKeyStorage: _StubApiKeyStorage(),
    );

    final events = await repo.streamSyncEvents().toList();
    expect(events, hasLength(1));
    expect(events.first['event'], 'sse_disabled');
  });

  test('streamSyncEvents parses SSE data frames and ignores ping comments',
      () async {
    final mockHttp = MockClient.streaming((req, _) async {
      final stream = Stream<List<int>>.fromIterable([
        utf8.encode(': ping\n\n'),
        utf8.encode(
            'data: {"event":"message_added","version":"7","data":{"thread_id":"t1"}}\n\n'),
      ]);
      return http.StreamedResponse(stream, 200);
    });

    final client =
        _TestApiClient(baseUrl: 'https://veraxi.test/api', client: mockHttp);
    final repo = CloudChatRepository(
      apiClient: client,
      apiKeyStorage: _StubApiKeyStorage(),
    );

    final events = await repo.streamSyncEvents().toList();
    expect(events, hasLength(1));
    expect(events.first['event'], 'message_added');
    expect((events.first['data'] as Map)['thread_id'], 't1');
  });
}
