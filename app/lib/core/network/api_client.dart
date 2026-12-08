import 'dart:async';
import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:flutter/foundation.dart';
import 'package:veraxi_app/core/api_key_storage.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:supabase_flutter/supabase_flutter.dart';

/// Provides the ApiClient. It dynamically fetches the latest session token on
/// every request via [getDefaultHeaders], so we don't need to rebuild this provider
/// when auth state changes (which would destructively reset ViewModels).
final apiClientProvider = Provider<ApiClient>((ref) {
  String? tenantId;
  try {
    final session = Supabase.instance.client.auth.currentSession;
    tenantId = session?.accessToken;
  } catch (_) {}
  return ApiClient(tenantId: tenantId);
});

class PaymentRequiredException implements Exception {
  final String message;
  PaymentRequiredException(
      [this.message =
          'Payment is required to access this feature. Please upgrade your account.']);

  @override
  String toString() => message;
}

class ApiClient {
  final String baseUrl;
  final http.Client client;
  final String? tenantId;

  ApiClient({
    String baseUrl =
        const String.fromEnvironment('API_URL', defaultValue: '/api'),
    http.Client? client,
    this.tenantId,
  })  : baseUrl = _normalizeBaseUrl(baseUrl),
        client = client ?? http.Client();

  static String _normalizeBaseUrl(String url) {
    if (url.startsWith('/')) {
      // In Flutter Web, relative URLs are resolved automatically.
      // On native platforms (Android, iOS, Desktop), they throw 'No host specified'.
      // Native Android uses adb reverse for local emulator and scrcpy access.
      // Physical devices should provide API_URL with their desktop's LAN IP.
      if (kIsWeb) {
        return url;
      }
      if (defaultTargetPlatform == TargetPlatform.android) {
        return 'http://127.0.0.1:8000$url';
      }
      return 'http://localhost:8000$url';
    }
    return url;
  }

  final _apiKeyStorage = ApiKeyStorage();

  Future<Map<String, String>> getDefaultHeaders() async {
    final headers = <String, String>{
      'Cache-Control': 'no-cache, no-store, must-revalidate',
      'Pragma': 'no-cache',
      'Expires': '0',
    };

    String? token = tenantId;
    if (token == null) {
      headers['X-Guest'] = 'true';
    }
    try {
      final session = Supabase.instance.client.auth.currentSession;
      if (session != null) {
        token = session.accessToken;
      }
    } catch (_) {
      // Fallback to tenantId if Supabase is not initialized
    }

    if (token != null) {
      headers['Authorization'] = 'Bearer $token';
    }

    final byod = await _apiKeyStorage.getByodConfig();
    if (byod['neo4j_uri']!.isNotEmpty)
      headers['X-BYOD-Neo4j-URI'] = byod['neo4j_uri']!;
    if (byod['neo4j_user']!.isNotEmpty)
      headers['X-BYOD-Neo4j-User'] = byod['neo4j_user']!;
    if (byod['neo4j_pass']!.isNotEmpty)
      headers['X-BYOD-Neo4j-Pass'] = byod['neo4j_pass']!;
    if (byod['qdrant_url']!.isNotEmpty)
      headers['X-BYOD-Qdrant-URL'] = byod['qdrant_url']!;
    if (byod['qdrant_key']!.isNotEmpty)
      headers['X-BYOD-Qdrant-Key'] = byod['qdrant_key']!;

    final browserbaseKey = await _apiKeyStorage.getKey('browserbase');
    if (browserbaseKey != null && browserbaseKey.isNotEmpty) {
      headers['X-BYOD-Browserbase-Key'] = browserbaseKey;
    }

    final localUrl = await _apiKeyStorage.getValue('local_base_url');
    if (localUrl != null && localUrl.isNotEmpty) {
      headers['X-BYOD-Local-URL'] = localUrl;
    }

    return headers;
  }

  /// Performs a GET request supporting `If-None-Match` / `304 Not Modified`.
  Future<({int statusCode, String? etag, dynamic body})> getConditional(
    String path, {
    String? ifNoneMatch,
    Map<String, String>? headers,
  }) async {
    final requestHeaders = Map<String, String>.from(await getDefaultHeaders());
    if (headers != null) requestHeaders.addAll(headers);
    if (ifNoneMatch != null && ifNoneMatch.isNotEmpty) {
      requestHeaders['If-None-Match'] = ifNoneMatch;
    }

    final response = await client
        .get(Uri.parse('$baseUrl$path'), headers: requestHeaders)
        .timeout(const Duration(seconds: 15));

    final etag = response.headers['etag'];
    if (response.statusCode == 304) {
      return (statusCode: 304, etag: etag ?? ifNoneMatch, body: null);
    }
    if (response.statusCode >= 200 && response.statusCode < 300) {
      final decoded =
          response.body.isNotEmpty ? jsonDecode(response.body) : null;
      return (statusCode: response.statusCode, etag: etag, body: decoded);
    }
    throw Exception('HTTP ${response.statusCode}: ${response.body}');
  }

  Future<dynamic> get(String path, {Map<String, String>? headers}) async {
    try {
      final requestHeaders =
          Map<String, String>.from(await getDefaultHeaders());
      if (headers != null) requestHeaders.addAll(headers);

      final response = await client
          .get(
            Uri.parse('$baseUrl$path'),
            headers: requestHeaders,
          )
          .timeout(const Duration(seconds: 30));

      if (response.statusCode == 200) {
        return jsonDecode(response.body);
      }
      if (response.statusCode == 402) {
        throw PaymentRequiredException();
      }
      throw Exception('Server error: ${response.statusCode}');
    } catch (e, stackTrace) {
      Sentry.captureException(e, stackTrace: stackTrace);
      rethrow;
    }
  }

  Future<dynamic> post(String path,
      {Map<String, dynamic>? body,
      Map<String, String>? headers,
      Duration timeout = const Duration(seconds: 30)}) async {
    try {
      final requestHeaders = await getDefaultHeaders()
        ..['Content-Type'] = 'application/json';
      if (headers != null) requestHeaders.addAll(headers);

      final response = await client
          .post(
            Uri.parse('$baseUrl$path'),
            headers: requestHeaders,
            body: body != null ? jsonEncode(body) : null,
          )
          .timeout(timeout);

      // 201: several create endpoints (API keys, integrations) return
      // 201 Created with the created resource as JSON.
      // 202: async job-enqueue endpoints (e.g. GitHub App indexing) return
      // 202 Accepted with queued job metadata.
      if (response.statusCode == 200 ||
          response.statusCode == 201 ||
          response.statusCode == 202) {
        if (response.body.isEmpty) return <String, dynamic>{};
        return jsonDecode(response.body);
      }
      if (response.statusCode == 402) {
        throw PaymentRequiredException();
      }
      throw Exception('Server error: ${response.statusCode}');
    } catch (e, stackTrace) {
      Sentry.captureException(e, stackTrace: stackTrace);
      rethrow;
    }
  }

  /// POSTs a JSON body and returns the raw response bytes, for the
  /// endpoints whose payload is a binary file rather than JSON
  /// (artifact Office/PDF export). The timeout is longer than the
  /// JSON calls': the backend renders documents server-side.
  Future<Uint8List> postBytes(String path,
      {Map<String, dynamic>? body, Map<String, String>? headers}) async {
    try {
      final requestHeaders = await getDefaultHeaders()
        ..['Content-Type'] = 'application/json';
      if (headers != null) requestHeaders.addAll(headers);

      final response = await client
          .post(
            Uri.parse('$baseUrl$path'),
            headers: requestHeaders,
            body: body != null ? jsonEncode(body) : null,
          )
          .timeout(const Duration(seconds: 60));

      if (response.statusCode == 200) {
        return response.bodyBytes;
      }
      if (response.statusCode == 402) {
        throw PaymentRequiredException();
      }
      throw Exception('Server error: ${response.statusCode}');
    } catch (e, stackTrace) {
      Sentry.captureException(e, stackTrace: stackTrace);
      rethrow;
    }
  }

  Future<dynamic> put(String path,
      {Map<String, dynamic>? body, Map<String, String>? headers}) async {
    try {
      final requestHeaders = await getDefaultHeaders()
        ..['Content-Type'] = 'application/json';
      if (headers != null) requestHeaders.addAll(headers);

      final response = await client
          .put(
            Uri.parse('$baseUrl$path'),
            headers: requestHeaders,
            body: body != null ? jsonEncode(body) : null,
          )
          .timeout(const Duration(seconds: 30));

      if (response.statusCode == 200) {
        return jsonDecode(response.body);
      }
      if (response.statusCode == 402) {
        throw PaymentRequiredException();
      }
      throw Exception('Server error: ${response.statusCode}');
    } catch (e, stackTrace) {
      Sentry.captureException(e, stackTrace: stackTrace);
      rethrow;
    }
  }

  Future<dynamic> patch(String path,
      {Map<String, dynamic>? body, Map<String, String>? headers}) async {
    try {
      final requestHeaders = await getDefaultHeaders()
        ..['Content-Type'] = 'application/json';
      if (headers != null) requestHeaders.addAll(headers);

      final response = await client
          .patch(
            Uri.parse('$baseUrl$path'),
            headers: requestHeaders,
            body: body != null ? jsonEncode(body) : null,
          )
          .timeout(const Duration(seconds: 30));

      if (response.statusCode == 200) {
        return jsonDecode(response.body);
      }
      if (response.statusCode == 402) {
        throw PaymentRequiredException();
      }
      throw Exception('Server error: ${response.statusCode}');
    } catch (e, stackTrace) {
      Sentry.captureException(e, stackTrace: stackTrace);
      rethrow;
    }
  }

  Future<dynamic> delete(String path, {Map<String, String>? headers}) async {
    try {
      final requestHeaders =
          Map<String, String>.from(await getDefaultHeaders());
      if (headers != null) requestHeaders.addAll(headers);

      final response = await client
          .delete(
            Uri.parse('$baseUrl$path'),
            headers: requestHeaders,
          )
          .timeout(const Duration(seconds: 30));

      if (response.statusCode == 200) {
        return jsonDecode(response.body);
      }
      if (response.statusCode == 402) {
        throw PaymentRequiredException();
      }
      throw Exception('Server error: ${response.statusCode}');
    } catch (e, stackTrace) {
      Sentry.captureException(e, stackTrace: stackTrace);
      rethrow;
    }
  }

  Future<dynamic> postMultipart(String path,
      {required List<int> fileBytes,
      required String fileName,
      String fileField = 'file',
      Map<String, String>? fields,
      Map<String, String>? headers}) async {
    try {
      final requestHeaders =
          Map<String, String>.from(await getDefaultHeaders());
      if (headers != null) requestHeaders.addAll(headers);

      final uri = Uri.parse('$baseUrl$path');
      final request = http.MultipartRequest('POST', uri);
      request.headers.addAll(requestHeaders);

      if (fields != null) {
        request.fields.addAll(fields);
      }

      request.files.add(
        http.MultipartFile.fromBytes(
          fileField,
          fileBytes,
          filename: fileName,
        ),
      );

      final streamedResponse =
          await client.send(request).timeout(const Duration(seconds: 30));
      final response = await http.Response.fromStream(streamedResponse);

      if (response.statusCode == 200) {
        return jsonDecode(response.body);
      }
      if (response.statusCode == 402) {
        throw PaymentRequiredException();
      }
      throw Exception(
          'Server error: ${response.statusCode} - ${response.body}');
    } catch (e, stackTrace) {
      Sentry.captureException(e, stackTrace: stackTrace);
      rethrow;
    }
  }

  /// Opens a GET Server-Sent Events stream at [path] and yields decoded JSON
  /// `data:` payloads until the server closes the stream.
  Stream<Map<String, dynamic>> streamSse(String path) async* {
    final requestHeaders = await getDefaultHeaders()
      ..['Accept'] = 'text/event-stream';
    final request = http.Request('GET', Uri.parse('$baseUrl$path'))
      ..headers.addAll(requestHeaders);
    final streamed = await client.send(request).timeout(
          const Duration(seconds: 30),
        );
    if (streamed.statusCode != 200) {
      throw Exception('SSE stream error: ${streamed.statusCode}');
    }
    final lines =
        streamed.stream.transform(utf8.decoder).transform(const LineSplitter());
    await for (final line in lines) {
      if (!line.startsWith('data:')) continue;
      final payload = line.substring(5).trim();
      if (payload.isEmpty) continue;
      final decoded = jsonDecode(payload);
      if (decoded is Map<String, dynamic>) {
        yield decoded;
      } else if (decoded is Map) {
        yield Map<String, dynamic>.from(decoded);
      }
    }
  }
}
