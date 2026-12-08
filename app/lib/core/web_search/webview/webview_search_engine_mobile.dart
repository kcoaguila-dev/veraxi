import 'dart:async';
import 'dart:io';
import 'dart:math';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:veraxi_app/core/web_search/web_search_models.dart';
import 'package:veraxi_app/core/web_search/webview/webview_search_engine.dart';
import 'package:webview_flutter/webview_flutter.dart';

final _MobileWebViewSearchEngine _singletonEngine =
    _MobileWebViewSearchEngine._();

WebViewSearchEngine createWebViewSearchEngine() => _singletonEngine;

/// Invisible 1x1 host mounted at the app root so `webview_flutter` attaches a
/// real native platform view while a search/scrape is active and frees it
/// immediately when idle.
class WebViewSearchHost extends StatefulWidget {
  final Widget child;
  const WebViewSearchHost({super.key, required this.child});

  @override
  State<WebViewSearchHost> createState() => _WebViewSearchHostState();
}

class _WebViewSearchHostState extends State<WebViewSearchHost> {
  @override
  void initState() {
    super.initState();
    _singletonEngine._isHostMounted = true;
  }

  @override
  void dispose() {
    _singletonEngine._isHostMounted = false;
    _singletonEngine.cancelActive();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<WebViewController?>(
      valueListenable: _singletonEngine._activeControllerNotifier,
      builder: (context, controller, _) {
        if (controller == null) return widget.child;
        return Stack(
          textDirection: TextDirection.ltr,
          children: [
            widget.child,
            Positioned(
              left: -10,
              top: -10,
              width: 1,
              height: 1,
              child: IgnorePointer(
                child: Opacity(
                  opacity: 0.01,
                  child: WebViewWidget(controller: controller),
                ),
              ),
            ),
          ],
        );
      },
    );
  }
}

class _MobileWebViewSearchEngine implements WebViewSearchEngine {
  _MobileWebViewSearchEngine._();

  final ValueNotifier<WebViewController?> _activeControllerNotifier =
      ValueNotifier<WebViewController?>(null);
  bool _isHostMounted = false;
  int _activeNonce = 0;
  Completer<void>? _activePageLoad;

  @override
  bool get isSupported =>
      !kIsWeb && (Platform.isAndroid || Platform.isIOS) && _isHostMounted;

  @override
  Future<List<WebSearchResult>> search(String query,
      {int maxResults = 5}) async {
    if (!isSupported) return const [];
    final ddgTarget = Uri.https('html.duckduckgo.com', '/html/', {'q': query});
    final ddgRaw = await _loadAndEval(
      ddgTarget,
      WebViewDomParser.ddgExtractScript,
      timeout: const Duration(seconds: 5),
    );
    final ddgResults =
        WebViewDomParser.parseSearchPayload(ddgRaw, maxResults: maxResults);
    if (ddgResults.isNotEmpty) return ddgResults;

    // Secondary zero-key mobile WebView fallback: Brave Search web
    final braveTarget = Uri.https('search.brave.com', '/search', {'q': query});
    final braveRaw = await _loadAndEval(
      braveTarget,
      WebViewDomParser.braveExtractScript,
      timeout: const Duration(seconds: 5),
    );
    return WebViewDomParser.parseSearchPayload(braveRaw,
        maxResults: maxResults);
  }

  @override
  Future<String?> extractPageText(String url) async {
    if (!isSupported) return null;
    final target = Uri.tryParse(url);
    if (target == null || !target.hasScheme) return null;
    final raw = await _loadAndEval(
      target,
      WebViewDomParser.articleExtractScript,
      timeout: const Duration(milliseconds: 3500),
    );
    return WebViewDomParser.parseExtractedText(raw);
  }

  Future<dynamic> _loadAndEval(
    Uri uri,
    String script, {
    required Duration timeout,
  }) async {
    final nonce = Random.secure().nextInt(1 << 30);
    _activeNonce = nonce;
    final loadCompleter = Completer<void>();
    _activePageLoad = loadCompleter;

    try {
      final controller = WebViewController()
        ..setJavaScriptMode(JavaScriptMode.unrestricted)
        ..setNavigationDelegate(
          NavigationDelegate(
            onPageFinished: (_) {
              if (_activeNonce == nonce && !loadCompleter.isCompleted) {
                loadCompleter.complete();
              }
            },
            onWebResourceError: (err) {
              if (err.isForMainFrame == true &&
                  _activeNonce == nonce &&
                  !loadCompleter.isCompleted) {
                loadCompleter.completeError(
                  StateError('WebView error: ${err.description}'),
                );
              }
            },
          ),
        );

      _activeControllerNotifier.value = controller;
      await WidgetsBinding.instance.endOfFrame;
      if (_activeNonce != nonce) return null;

      await controller.loadRequest(uri);
      await loadCompleter.future.timeout(timeout);
      if (_activeNonce != nonce) return null;

      return await controller
          .runJavaScriptReturningResult(script)
          .timeout(const Duration(seconds: 3));
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      debugPrint('[MobileWebViewSearchEngine] $e');
      return null;
    } finally {
      if (_activeNonce == nonce) {
        _activeControllerNotifier.value = null;
        _activePageLoad = null;
      }
    }
  }

  @override
  void cancelActive() {
    _activeNonce = -1;
    final completer = _activePageLoad;
    if (completer != null && !completer.isCompleted) {
      completer.completeError(StateError('WebView search cancelled'));
    }
    final active = _activeControllerNotifier.value;
    active?.loadRequest(Uri.parse('about:blank'));
    _activeControllerNotifier.value = null;
    _activePageLoad = null;
  }
}
