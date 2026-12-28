import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:veraxi_app/features/chat/view_models/chat_view_model.dart';

void main() {
  testWidgets(
    'outer scaffold and sidebar selectors do not rebuild during streamed token updates',
    (tester) async {
      final stateProvider = StateProvider<ChatState>(
        (ref) => ChatState(
          threadId: 'thread-1',
          messages: [
            ChatMessage(id: 'u1', role: 'user', content: 'Hello'),
            ChatMessage(
              id: 'a1',
              role: 'assistant',
              content: 'Initial',
              isStreaming: true,
            ),
          ],
          isLoading: true,
        ),
      );

      var outerScaffoldBuilds = 0;
      var sidebarBuilds = 0;
      var messageListBuilds = 0;

      await tester.pumpWidget(
        ProviderScope(
          child: MaterialApp(
            home: Scaffold(
              body: Column(
                children: [
                  // Mirrors ChatScreen outer scaffold .select(...)
                  Consumer(
                    builder: (context, ref, _) {
                      outerScaffoldBuilds++;
                      final outer = ref.watch(
                        stateProvider.select(
                          (s) => (
                            hasMessages: s.messages.isNotEmpty,
                            threadId: s.threadId,
                            showProjectDashboard: s.showProjectDashboard,
                            showAllProjectsDashboard:
                                s.showAllProjectsDashboard,
                            isTemporary: s.isTemporary,
                            isLoadingHistory: s.isLoadingHistory,
                            error: s.error,
                            showTelemetry: s.showTelemetry,
                            activeProjectName: s.activeProjectName,
                          ),
                        ),
                      );
                      return Text('outer:${outer.hasMessages}');
                    },
                  ),
                  // Mirrors ChatSidebar .select(...)
                  Consumer(
                    builder: (context, ref, _) {
                      sidebarBuilds++;
                      final sidebar = ref.watch(
                        stateProvider.select(
                          (s) =>
                              (s.threadId, s.pastThreads, s.isLoadingThreads),
                        ),
                      );
                      return Text('sidebar:${sidebar.$1}');
                    },
                  ),
                  // Mirrors inner message ListView Consumer
                  Consumer(
                    builder: (context, ref, _) {
                      messageListBuilds++;
                      final messages = ref.watch(
                        stateProvider.select((s) => s.messages),
                      );
                      return Text(messages.last.content);
                    },
                  ),
                ],
              ),
            ),
          ),
        ),
      );

      expect(outerScaffoldBuilds, 1);
      expect(sidebarBuilds, 1);
      expect(messageListBuilds, 1);
      expect(find.text('Initial'), findsOneWidget);

      final container = ProviderScope.containerOf(
        tester.element(find.byType(Scaffold)),
      );

      // Stream 10 sequential token deltas
      for (var i = 1; i <= 10; i++) {
        final current = container.read(stateProvider);
        container.read(stateProvider.notifier).state = current.copyWith(
          messages: [
            current.messages.first,
            ChatMessage(
              id: 'a1',
              role: 'assistant',
              content: 'Streamed token $i',
              isStreaming: i < 10,
            ),
          ],
          isLoading: i < 10,
        );
        await tester.pump();
      }

      // Outer scaffold and sidebar must NOT rebuild during streaming deltas
      expect(outerScaffoldBuilds, 1);
      expect(sidebarBuilds, 1);
      // Inner message list Consumer updates on every streamed delta
      expect(messageListBuilds, 11);
      expect(find.text('Streamed token 10'), findsOneWidget);
    },
  );
}
