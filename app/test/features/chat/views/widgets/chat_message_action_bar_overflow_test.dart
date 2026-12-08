import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:veraxi_app/core/theme.dart';
import 'package:veraxi_app/core/theme_extension.dart';
import 'package:veraxi_app/features/chat/view_models/chat_state.dart';
import 'package:veraxi_app/features/chat/views/widgets/chat_message_list_item.dart';

void main() {
  testWidgets(
      'ChatMessageListItem action bar does not overflow on 360dp phone screen',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final theme = AppTheme.darkTheme;
    final ext = theme.extension<AppThemeExtension>()!;
    final msg = ChatMessage(
      id: 'm-overflow',
      role: 'assistant',
      content: 'Grounded response about NVIDIA.',
      toolEvents: [
        ToolEvent(
          id: 'run-1',
          name: 'mcp_web_search',
          isComplete: true,
          result: const [
            {
              'title': 'Jensen Huang - Wikipedia',
              'url': 'https://en.wikipedia.org/wiki/Jensen_Huang',
              'content': 'CEO of NVIDIA.',
            },
            {
              'title': 'NVIDIA Newsroom',
              'url': 'https://nvidianews.nvidia.com',
              'content': 'Official bio.',
            },
          ],
        ),
      ],
      metrics: {
        'response_at': DateTime.now()
                .subtract(const Duration(hours: 1))
                .millisecondsSinceEpoch /
            1000.0,
        'grounding_score': 0.94,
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
                ),
              ],
            ),
          ),
        ),
      ),
    );
    await tester.pump();

    expect(tester.takeException(), isNull);
  });
}
