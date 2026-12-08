import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

Stream<Map<String, dynamic>> openPlatformSseStream(
  Uri uri, {
  required Map<String, String> headers,
  http.Client? client,
}) async* {
  final httpClient = client ?? http.Client();
  final ownsClient = client == null;
  try {
    final request = http.Request('GET', uri);
    request.headers.addAll(headers);
    final response = await httpClient.send(request);

    if (response.statusCode == 204) {
      yield const {'event': 'sse_disabled', 'data': {}};
      return;
    }
    if (response.statusCode != 200) {
      throw Exception('Sync stream error: ${response.statusCode}');
    }

    await for (final chunk in response.stream
        .transform(utf8.decoder)
        .transform(const LineSplitter())) {
      if (chunk.isEmpty || chunk.startsWith(':')) continue;
      if (chunk.startsWith('data: ')) {
        final raw = chunk.substring(6);
        try {
          final parsed = jsonDecode(raw);
          if (parsed is Map<String, dynamic>) {
            yield parsed;
          }
        } catch (_) {
          continue;
        }
      }
    }
  } catch (e) {
    debugPrint('[SseStreamClientIO] error: $e');
  } finally {
    if (ownsClient) {
      httpClient.close();
    }
  }
}
