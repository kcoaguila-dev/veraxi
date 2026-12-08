import 'package:http/http.dart' as http;
import 'package:veraxi_app/core/network/sse_stream_client_io.dart'
    if (dart.library.js_interop) 'package:veraxi_app/core/network/sse_stream_client_web.dart';

/// Opens a streaming GET SSE connection on both native (dart:io) and Web
/// (using `fetch` + `ReadableStream` so Chrome does not buffer infinite SSE).
Stream<Map<String, dynamic>> openSseStream(
  Uri uri, {
  required Map<String, String> headers,
  http.Client? client,
}) =>
    openPlatformSseStream(uri, headers: headers, client: client);
