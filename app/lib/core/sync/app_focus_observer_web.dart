import 'dart:js_interop';

import 'package:veraxi_app/core/sync/app_focus_observer.dart';
import 'package:web/web.dart' as web;

AppFocusObserver createAppFocusObserver({
  required void Function() onForeground,
  required void Function() onBackground,
}) =>
    _WebAppFocusObserver(
      onForeground: onForeground,
      onBackground: onBackground,
    );

class _WebAppFocusObserver implements AppFocusObserver {
  final void Function() onForeground;
  final void Function() onBackground;
  bool _isForeground = true;
  late final JSFunction _focusListener;
  late final JSFunction _visibilityListener;

  _WebAppFocusObserver({
    required this.onForeground,
    required this.onBackground,
  }) {
    _isForeground = web.document.visibilityState != 'hidden';
    _focusListener = ((web.Event _) {
      if (!_isForeground) {
        _isForeground = true;
      }
      onForeground();
    }).toJS;
    _visibilityListener = ((web.Event _) {
      if (web.document.visibilityState == 'hidden') {
        if (_isForeground) {
          _isForeground = false;
          onBackground();
        }
      } else {
        if (!_isForeground) {
          _isForeground = true;
          onForeground();
        }
      }
    }).toJS;

    web.window.addEventListener('focus', _focusListener);
    web.document.addEventListener('visibilitychange', _visibilityListener);
  }

  @override
  bool get isForeground => _isForeground;

  @override
  void dispose() {
    web.window.removeEventListener('focus', _focusListener);
    web.document.removeEventListener('visibilitychange', _visibilityListener);
  }
}
