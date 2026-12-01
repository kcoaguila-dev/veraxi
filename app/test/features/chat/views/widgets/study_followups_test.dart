import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:veraxi_app/core/theme.dart';
import 'package:veraxi_app/core/theme_extension.dart';
import 'package:veraxi_app/features/chat/view_models/chat_state.dart';
import 'package:veraxi_app/features/chat/views/widgets/chat_message_list_item.dart';

void main() {
  testWidgets(
      'ChatMessageListItem renders clickable follow-up chips and fires callback',
      (tester) async {
    String? tappedQuestion;
    final theme = AppTheme.darkTheme;
    final ext = theme.extension<AppThemeExtension>()!;
    final msg = ChatMessage(
      id: 'm1',
      role: 'assistant',
      content: 'Here is a grounded summary.',
      metrics: const {
        'follow_up_questions': [
          'What are the 7 Earnings Manipulation Shenanigans?',
          'How did WorldCom capitalize operating expenses?',
        ],
      },
    );

    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          theme: theme,
          home: Scaffold(
            body: ListView(
              children: [
                ChatMessageListItem(
                  msg: msg,
                  theme: theme,
                  ext: ext,
                  showTelemetry: false,
                  onFollowUpTap: (q) => tappedQuestion = q,
                ),
              ],
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('EXPLORE FURTHER'), findsOneWidget);
    expect(
      find.text('What are the 7 Earnings Manipulation Shenanigans?'),
      findsOneWidget,
    );

    await tester.tap(
      find.text('What are the 7 Earnings Manipulation Shenanigans?'),
    );
    await tester.pump();
    expect(
      tappedQuestion,
      'What are the 7 Earnings Manipulation Shenanigans?',
    );
  });
}
