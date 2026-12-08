import 'dart:async';
import 'dart:convert';
import 'dart:js_interop';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:web/web.dart' as web;

/// Web SSE transport using `window.fetch` + `ReadableStreamDefaultReader` +
/// `AbortController` so Chrome streams events live without `XMLHttpRequest`
/// response buffering.
Stream<Map<String, dynamic>> openPlatformSseStream(
  Uri uri, {
  required Map<String, String> headers,
  http.Client? client,
}) {
  final controller = StreamController<Map<String, dynamic>>();
  final abortController = web.AbortController();
  var cancelled = false;

  Future<void> run() async {
    try {
      final jsHeaders = web.Headers();
      for (final entry in headers.entries) {
        jsHeaders.set(entry.key, entry.value);
      }
      final init = web.RequestInit(
        method: 'GET',
        headers: jsHeaders,
        signal: abortController.signal,
      );
      final response = await web.window.fetch(uri.toString().toJS, init).toDart;
      if (cancelled) return;

      if (response.status == 204) {
        controller.add(const {'event': 'sse_disabled', 'data': {}});
        return;
      }
      if (response.status != 200 || response.body == null) {
        debugPrint('[SseStreamClientWeb] HTTP ${response.status}');
        return;
      }

      final reader =
          response.body!.getReader() as web.ReadableStreamDefaultReader;
      final decoder = web.TextDecoder('utf-8');
      var buffer = '';

      while (!cancelled) {
        final chunk = await reader.read().toDart;
        if (chunk.done) break;
        final value = chunk.value;
        if (value == null) continue;

        buffer += decoder.decode(
          value as JSUint8Array,
          web.TextDecodeOptions(stream: true),
        );

        final lines = buffer.split('\n');
        buffer = lines.removeLast();
        for (final rawLine in lines) {
          final line = rawLine.trimRight();
          if (line.isEmpty || line.startsWith(':')) continue;
          if (line.startsWith('data: ')) {
            final payload = line.substring(6);
            try {
              final parsed = jsonDecode(payload);
              if (parsed is Map<String, dynamic> && !controller.isClosed) {
                controller.add(parsed);
              }
            } catch (_) {
              continue;
            }
          }
        }
      }
    } catch (e) {
      if (!cancelled) {
        debugPrint('[SseStreamClientWeb] error: $e');
      }
    } finally {
      if (!controller.isClosed) {
        await controller.close();
      }
    }
  }

  controller.onCancel = () {
    cancelled = true;
    try {
      abortController.abort();
    } catch (_) {}
  };

  unawaited(run());
  return controller.stream;
}
