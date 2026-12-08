import 'package:flutter/widgets.dart';
import 'package:veraxi_app/core/web_search/web_search_models.dart';
import 'package:veraxi_app/core/web_search/webview/webview_search_engine.dart';

WebViewSearchEngine createWebViewSearchEngine() => _StubWebViewSearchEngine();

/// Pass-through host on Desktop/Web where hidden WebView search is not used.
class WebViewSearchHost extends StatelessWidget {
  final Widget child;
  const WebViewSearchHost({super.key, required this.child});

  @override
  Widget build(BuildContext context) => child;
}

class _StubWebViewSearchEngine implements WebViewSearchEngine {
  @override
  bool get isSupported => false;

  @override
  Future<List<WebSearchResult>> search(String query,
          {int maxResults = 5}) async =>
      const [];

  @override
  Future<String?> extractPageText(String url) async => null;

  @override
  void cancelActive() {}
}
