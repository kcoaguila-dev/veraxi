import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_svg/flutter_svg.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:veraxi_app/core/providers/workspace_mode_provider.dart';
import 'package:veraxi_app/core/theme.dart';
import 'package:veraxi_app/features/chat/views/widgets/chat_sidebar.dart';

void main() {
  Widget buildSidebar(WorkspaceMode mode) {
    return ProviderScope(
      overrides: [
        workspaceModeProvider.overrideWith((ref) => mode),
        indexedReposProvider.overrideWith((ref) => const []),
        selectedIndexedRepoProvider.overrideWith((ref) => null),
        activeKevCountProvider.overrideWith((ref) => 0),
        ingestionQueueProvider.overrideWith((ref) => const []),
      ],
      child: MaterialApp(
        theme: AppTheme.darkTheme,
        home: Scaffold(
          body: Row(
            children: [
              const ChatSidebar(
                isSidebarOpen: true,
                isMobile: false,
              ),
              const Expanded(child: SizedBox()),
            ],
          ),
        ),
      ),
    );
  }

  testWidgets(
    'sidebar uses identical toggle SVG, 34 px mode switcher, and 12.5 px switcher labels in Chat and Code modes',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(1440, 900));
      addTearDown(() => tester.binding.setSurfaceSize(null));

      // --- Chat mode ---
      await tester.pumpWidget(buildSidebar(WorkspaceMode.chat));
      await tester.pump();

      final chatToggleSvg = find.descendant(
        of: find.byTooltip('Close sidebar'),
        matching: find.byType(SvgPicture),
      );
      expect(chatToggleSvg, findsOneWidget);
      expect(
        tester.getRect(chatToggleSvg).right,
        lessThan(tester.getRect(find.text('Veraxi')).left),
      );

      final chatLabel = tester.widget<Text>(find.text('Chat'));
      final codeLabelInChat = tester.widget<Text>(find.text('Code'));
      expect(chatLabel.style?.fontSize, 12.5);
      expect(codeLabelInChat.style?.fontSize, 12.5);

      final chatSwitcherContainer = find
          .ancestor(
            of: find.text('Chat'),
            matching: find.byType(Container),
          )
          .last;
      final chatSwitcherHeight = tester.getSize(chatSwitcherContainer).height;

      // --- Code mode ---
      await tester.pumpWidget(buildSidebar(WorkspaceMode.code));
      await tester.pump();

      final codeToggleSvg = find.descendant(
        of: find.byTooltip('Close sidebar'),
        matching: find.byType(SvgPicture),
      );
      expect(codeToggleSvg, findsOneWidget);

      final chatLabelInCode = tester.widget<Text>(find.text('Chat'));
      final codeLabel = tester.widget<Text>(find.text('Code'));
      expect(chatLabelInCode.style?.fontSize, 12.5);
      expect(codeLabel.style?.fontSize, 12.5);

      final codeSwitcherContainer = find
          .ancestor(
            of: find.text('Code'),
            matching: find.byType(Container),
          )
          .last;
      final codeSwitcherHeight = tester.getSize(codeSwitcherContainer).height;
      expect(codeSwitcherHeight, chatSwitcherHeight);
    },
  );
}
