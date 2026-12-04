import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:veraxi_app/features/chat/views/widgets/conversation_column.dart';

void main() {
  group('ConversationColumn', () {
    testWidgets(
      'constrains content to 768 px (800 maxWidth minus 16 px horizontal gutters) at 1440 px',
      (tester) async {
        await tester.binding.setSurfaceSize(const Size(1440, 900));
        addTearDown(() => tester.binding.setSurfaceSize(null));

        const childKey = Key('content');
        await tester.pumpWidget(
          const MaterialApp(
            home: Scaffold(
              body: ConversationColumn(
                child:
                    SizedBox(key: childKey, width: double.infinity, height: 48),
              ),
            ),
          ),
        );

        final box = tester.getRect(find.byKey(childKey));
        expect(box.width, kConversationMaxWidth - (kConversationGutter * 2));
        expect(box.width, 768.0);
        // Centered in 1440 px viewport: (1440 - 768) / 2 = 336.0
        expect(box.left, 336.0);
      },
    );

    testWidgets(
      'preserves 16 px horizontal gutters on narrow viewports (600 px)',
      (tester) async {
        await tester.binding.setSurfaceSize(const Size(600, 900));
        addTearDown(() => tester.binding.setSurfaceSize(null));

        const childKey = Key('content');
        await tester.pumpWidget(
          const MaterialApp(
            home: Scaffold(
              body: ConversationColumn(
                child:
                    SizedBox(key: childKey, width: double.infinity, height: 48),
              ),
            ),
          ),
        );

        final box = tester.getRect(find.byKey(childKey));
        expect(box.width, 600.0 - (kConversationGutter * 2));
        expect(box.left, kConversationGutter);
      },
    );
  });
}
