import 'package:veraxi_app/core/sync/app_focus_observer_stub.dart'
    if (dart.library.js_interop) 'package:veraxi_app/core/sync/app_focus_observer_web.dart';

/// Cross-platform foreground/focus observer for mobile, desktop, and web.
abstract class AppFocusObserver {
  factory AppFocusObserver({
    required void Function() onForeground,
    required void Function() onBackground,
  }) =>
      createAppFocusObserver(
        onForeground: onForeground,
        onBackground: onBackground,
      );

  bool get isForeground;

  void dispose();
}
