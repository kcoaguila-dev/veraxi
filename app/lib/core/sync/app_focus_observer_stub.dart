import 'package:flutter/widgets.dart';
import 'package:veraxi_app/core/sync/app_focus_observer.dart';

AppFocusObserver createAppFocusObserver({
  required void Function() onForeground,
  required void Function() onBackground,
}) =>
    _NativeAppFocusObserver(
      onForeground: onForeground,
      onBackground: onBackground,
    );

class _NativeAppFocusObserver
    with WidgetsBindingObserver
    implements AppFocusObserver {
  final void Function() onForeground;
  final void Function() onBackground;
  bool _isForeground = true;

  _NativeAppFocusObserver({
    required this.onForeground,
    required this.onBackground,
  }) {
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  bool get isForeground => _isForeground;

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      if (!_isForeground) {
        _isForeground = true;
        onForeground();
      }
    } else if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      if (_isForeground) {
        _isForeground = false;
        onBackground();
      }
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
  }
}
