import 'package:http/http.dart' as http;

class MobilePageExtractor {
  final http.Client _client;

  MobilePageExtractor({http.Client? client})
      : _client = client ?? http.Client();

  Future<String?> fetchViaJina(String url, {String apiKey = ''}) async {
    try {
      final headers = <String, String>{
        'Accept': 'text/plain',
        'X-Return-Format': 'text',
        if (apiKey.trim().isNotEmpty)
          'Authorization': 'Bearer ${apiKey.trim()}',
      };
      final resp = await _client
          .get(Uri.parse('https://r.jina.ai/$url'), headers: headers)
          .timeout(const Duration(seconds: 10));
      if (resp.statusCode == 200 && resp.body.trim().length > 50) {
        return resp.body.trim();
      }
    } catch (_) {
      // Fallback handled by caller.
    }
    return null;
  }

  Future<String?> fetchDirectText(String url) async {
    try {
      final resp = await _client.get(
        Uri.parse(url),
        headers: const {'User-Agent': 'Veraxi Mobile Agent/1.0'},
      ).timeout(const Duration(seconds: 8));
      if (resp.statusCode != 200) return null;
      final cleaned = stripHtmlToText(resp.body);
      return cleaned.length > 50 ? cleaned : null;
    } catch (_) {
      return null;
    }
  }

  static String stripHtmlToText(String html) {
    return html
        .replaceAll(RegExp(r'<script[^>]*>.*?</script>', dotAll: true), ' ')
        .replaceAll(RegExp(r'<style[^>]*>.*?</style>', dotAll: true), ' ')
        .replaceAll(RegExp(r'<noscript[^>]*>.*?</noscript>', dotAll: true), ' ')
        .replaceAll(RegExp(r'<[^>]*>'), ' ')
        .replaceAll('&nbsp;', ' ')
        .replaceAll('&amp;', '&')
        .replaceAll('&quot;', '"')
        .replaceAll('&#x27;', "'")
        .replaceAll(RegExp(r'\s+'), ' ')
        .trim();
  }
}
