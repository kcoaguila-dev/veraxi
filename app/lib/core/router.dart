import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:material_ui/material_ui.dart';
import 'package:go_router/go_router.dart';
import 'package:supabase_flutter/supabase_flutter.dart';
import 'package:veraxi_app/features/auth/views/login_screen.dart';
import 'package:veraxi_app/features/chat/views/chat_screen.dart';
import 'package:veraxi_app/features/chat/views/shared_chat_screen.dart';
import 'package:veraxi_app/features/knowledge_hub/views/checkout_screen.dart';
import 'package:veraxi_app/features/knowledge_hub/views/knowledge_hub_screen.dart';
import 'package:veraxi_app/features/docs/views/docs_screen.dart';
import 'package:veraxi_app/features/landing/views/landing_screen.dart';
import 'package:veraxi_app/core/local_mode_storage.dart';

final GlobalKey<NavigatorState> _rootNavigatorKey =
    GlobalKey<NavigatorState>(debugLabel: 'root');

const bool isAuthEnabled =
    bool.fromEnvironment('AUTH_ENABLED', defaultValue: true);

const bool isSelfHosted =
    bool.fromEnvironment('IS_SELF_HOSTED', defaultValue: false);

const bool skipLanding = !kIsWeb || isSelfHosted;

bool? mockIsAuth;

/// Validates a post-login `?next=` redirect path to prevent open redirects and loops.
String resolvePostLoginRedirect(String? rawNext) {
  if (rawNext == null || rawNext.isEmpty) {
    return '/chat';
  }
  if (!rawNext.startsWith('/') ||
      rawNext.startsWith('//') ||
      rawNext.startsWith('/login')) {
    return '/chat';
  }
  return rawNext;
}

final goRouter = GoRouter(
  navigatorKey: _rootNavigatorKey,
  initialLocation: skipLanding ? '/login' : '/',
  redirect: (context, state) async {
    bool isSessionValid = false;
    try {
      if (isAuthEnabled) {
        isSessionValid = Supabase.instance.client.auth.currentSession != null;
      }
    } catch (e) {
      // Supabase is not initialized yet
      isSessionValid = false;
    }

    final isLocalMode = await LocalModeStorage().isLocalMode();
    final isAuth =
        mockIsAuth ?? (!isAuthEnabled || isSessionValid || isLocalMode);

    final isLoggingIn = state.matchedLocation == '/login';
    final isLanding = state.matchedLocation == '/';
    final isDocs = state.matchedLocation == '/docs';
    final isShared = state.matchedLocation.startsWith('/share');

    // Native apps and self-hosted deployments skip the web marketing landing page
    if (skipLanding && isLanding) {
      return '/login';
    }

    if (!isAuth && !isLoggingIn && !isLanding && !isDocs && !isShared) {
      final target = state.uri.toString();
      if (target.startsWith('/checkout') || target.startsWith('/admin')) {
        return '/login?next=${Uri.encodeQueryComponent(target)}';
      }
      return '/login';
    }

    if (isAuth && (isLoggingIn || isLanding)) {
      return resolvePostLoginRedirect(state.uri.queryParameters['next']);
    }

    return null;
  },
  routes: <RouteBase>[
    GoRoute(
      path: '/',
      builder: (BuildContext context, GoRouterState state) =>
          const LandingScreen(),
    ),
    GoRoute(
      path: '/docs',
      builder: (BuildContext context, GoRouterState state) =>
          const DocsScreen(),
    ),
    GoRoute(
      path: '/share/:shareId',
      builder: (BuildContext context, GoRouterState state) {
        final shareId = state.pathParameters['shareId']!;
        return SharedChatScreen(shareId: shareId);
      },
    ),
    GoRoute(
      path: '/login',
      builder: (BuildContext context, GoRouterState state) =>
          const LoginScreen(),
    ),
    GoRoute(
      path: '/chat',
      builder: (BuildContext context, GoRouterState state) =>
          const ChatScreen(),
    ),
    GoRoute(
      path: '/knowledge-hub',
      builder: (BuildContext context, GoRouterState state) =>
          const KnowledgeHubScreen(),
    ),
    GoRoute(
      path: '/checkout',
      builder: (BuildContext context, GoRouterState state) {
        final q = state.uri.queryParameters;
        return CheckoutScreen(
          initialPlan: q['plan'],
          checkoutSuccess: q['success'] == 'true',
          checkoutCanceled: q['canceled'] == 'true',
        );
      },
    ),
    GoRoute(
      path: '/admin',
      redirect: (BuildContext context, GoRouterState state) {
        final q = state.uri.queryParameters;
        if (q.containsKey('plan') ||
            q.containsKey('success') ||
            q.containsKey('canceled')) {
          return Uri(path: '/checkout', queryParameters: q).toString();
        }
        return '/knowledge-hub';
      },
    ),
  ],
);
