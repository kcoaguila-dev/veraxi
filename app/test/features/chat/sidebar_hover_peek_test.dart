import 'package:flutter/gestures.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:veraxi_app/core/providers/workspace_mode_provider.dart';
import 'package:veraxi_app/core/sidebar_provider.dart';
import 'package:veraxi_app/core/theme.dart';
import 'package:veraxi_app/core/widgets/desktop_sidebar_shell.dart';
import 'package:veraxi_app/features/chat/views/widgets/chat_sidebar.dart';

void main() {
  group('DesktopSidebarShell', () {
    testWidgets(
      'hides docked sidebar to 0 px when collapsed, shows hover overlay after 150 ms without shifting body, and hides after 200 ms on exit',
      (tester) async {
        await tester.binding.setSurfaceSize(const Size(1440, 900));
        addTearDown(() => tester.binding.setSurfaceSize(null));

        var pinnedOpen = false;
        const bodyKey = Key('workspace-body');
        const sidebarKey = Key('sidebar-content');

        await tester.pumpWidget(
          MaterialApp(
            theme: AppTheme.darkTheme,
            home: Scaffold(
              body: DesktopSidebarShell(
                isSidebarOpen: false,
                onOpenSidebar: () => pinnedOpen = true,
                sidebar: const SizedBox(key: sidebarKey, width: 260),
                body: const SizedBox.expand(key: bodyKey),
              ),
            ),
          ),
        );

        // Body spans full 1440 px when collapsed.
        final initialBodyRect = tester.getRect(find.byKey(bodyKey));
        expect(initialBodyRect.left, 0.0);
        expect(initialBodyRect.width, 1440.0);

        // Top-left toggle button is visible.
        final toggleFinder = find.byKey(kSidebarCollapsedToggleKey);
        expect(toggleFinder, findsOneWidget);

        // Hover over the toggle button.
        final gesture =
            await tester.createGesture(kind: PointerDeviceKind.mouse);
        await gesture.addPointer(location: Offset.zero);
        addTearDown(gesture.removePointer);
        await gesture.moveTo(tester.getCenter(toggleFinder));
        await tester.pump();

        // Not peeking immediately before 150 ms delay.
        await tester.pump(const Duration(milliseconds: 100));
        expect(
          tester.getRect(find.byKey(kSidebarPeekOverlayKey)).left,
          lessThan(0),
        );

        // After 150 ms hover delay + animation, overlay slides to left == 0
        // without shifting the body.
        await tester.pump(const Duration(milliseconds: 80));
        await tester.pumpAndSettle();
        expect(tester.getRect(find.byKey(kSidebarPeekOverlayKey)).left, 0.0);
        expect(tester.getRect(find.byKey(bodyKey)), initialBodyRect);

        // Move pointer away; overlay hides after 200 ms grace period.
        await gesture.moveTo(const Offset(800, 450));
        await tester.pump(const Duration(milliseconds: 220));
        await tester.pumpAndSettle();
        expect(
          tester.getRect(find.byKey(kSidebarPeekOverlayKey)).left,
          lessThan(0),
        );

        // Tapping the toggle pins the sidebar open.
        await tester.tap(toggleFinder);
        await tester.pump();
        expect(pinnedOpen, isTrue);
      },
    );

    testWidgets(
      'clicking the ChatSidebar toggle while peeking pins sidebarStateProvider open',
      (tester) async {
        await tester.binding.setSurfaceSize(const Size(1440, 900));
        addTearDown(() => tester.binding.setSurfaceSize(null));

        late WidgetRef capturedRef;
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              sidebarStateProvider.overrideWith((ref) => false),
              workspaceModeProvider.overrideWith((ref) => WorkspaceMode.chat),
              indexedReposProvider.overrideWith((ref) => const []),
              selectedIndexedRepoProvider.overrideWith((ref) => null),
              activeKevCountProvider.overrideWith((ref) => 0),
              ingestionQueueProvider.overrideWith((ref) => const []),
            ],
            child: MaterialApp(
              theme: AppTheme.darkTheme,
              home: Scaffold(
                body: Consumer(
                  builder: (context, ref, _) {
                    capturedRef = ref;
                    final isOpen = ref.watch(sidebarStateProvider);
                    return DesktopSidebarShell(
                      isSidebarOpen: isOpen,
                      onOpenSidebar: () =>
                          ref.read(sidebarStateProvider.notifier).state = true,
                      sidebar: const ChatSidebar(
                        isSidebarOpen: true,
                        isMobile: false,
                      ),
                      body: const SizedBox.expand(),
                    );
                  },
                ),
              ),
            ),
          ),
        );

        // Hover over collapsed toggle to reveal peek overlay.
        final gesture =
            await tester.createGesture(kind: PointerDeviceKind.mouse);
        await gesture.addPointer(location: Offset.zero);
        addTearDown(gesture.removePointer);
        await gesture
            .moveTo(tester.getCenter(find.byKey(kSidebarCollapsedToggleKey)));
        await tester.pump(const Duration(milliseconds: 180));
        await tester.pumpAndSettle();

        // Click the toggle icon inside the peeking ChatSidebar overlay.
        final overlayToggle = find
            .descendant(
              of: find.byKey(kSidebarPeekOverlayKey),
              matching: find.byTooltip('Open sidebar'),
            )
            .hitTestable();
        expect(overlayToggle, findsOneWidget);
        await tester.tap(overlayToggle);
        await tester.pumpAndSettle();

        expect(capturedRef.read(sidebarStateProvider), isTrue);
      },
    );
  });
}
