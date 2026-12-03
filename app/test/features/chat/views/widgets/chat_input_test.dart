import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:veraxi_app/core/theme.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import 'package:veraxi_app/features/chat/views/widgets/chat_input.dart';

void main() {
  Widget wrap(Widget child) =>
      MaterialApp(theme: AppTheme.lightTheme, home: Scaffold(body: child));

  group('ChatInput', () {
    testWidgets('shows a text field and send button when there is no error',
        (tester) async {
      await tester.pumpWidget(wrap(ChatInput(
        isLoading: false,
        onSend: (_, {attachments}) {},
      )));

      expect(find.byType(TextField), findsOneWidget);
      expect(find.byIcon(Icons.arrow_upward), findsOneWidget);
      expect(find.byIcon(Icons.add), findsOneWidget);
      expect(find.byIcon(Icons.tune), findsOneWidget);
      expect(find.byIcon(Icons.mic_none_outlined), findsOneWidget);
      expect(find.byIcon(Icons.error_outline), findsNothing);
    });

    testWidgets('calls onSend with the entered text and clears the field',
        (tester) async {
      String? sentText;
      await tester.pumpWidget(wrap(ChatInput(
        isLoading: false,
        onSend: (text, {attachments}) => sentText = text,
      )));

      await tester.enterText(find.byType(TextField), 'Hello Veraxi');
      await tester.pump(); // wait for setState(_hasText = true)
      await tester.tap(find.byIcon(Icons.arrow_upward));
      await tester.pump();

      expect(sentText, 'Hello Veraxi');
      final textField = tester.widget<TextField>(find.byType(TextField));
      expect(textField.controller!.text, isEmpty);
    });

    testWidgets('submitting via the keyboard action also sends the message',
        (tester) async {
      String? sentText;
      await tester.pumpWidget(wrap(ChatInput(
        isLoading: false,
        onSend: (text, {attachments}) => sentText = text,
      )));

      await tester.enterText(find.byType(TextField), 'submitted via enter');
      await tester.pump();
      await tester.testTextInput.receiveAction(TextInputAction.send);
      await tester.pump();

      expect(sentText, 'submitted via enter');
    });

    testWidgets('does not call onSend when the text is empty or whitespace',
        (tester) async {
      var called = false;
      await tester.pumpWidget(wrap(ChatInput(
        isLoading: false,
        onSend: (_, {attachments}) => called = true,
      )));

      await tester.enterText(find.byType(TextField), '   ');
      await tester.pump();
      await tester.tap(find.byIcon(Icons.arrow_upward));
      await tester.pump();

      expect(called, isFalse);
    });

    testWidgets('shows a spinner and disables input while loading',
        (tester) async {
      var called = false;
      await tester.pumpWidget(wrap(ChatInput(
        isLoading: true,
        onSend: (_, {attachments}) => called = true,
      )));

      expect(find.byIcon(Icons.stop_rounded), findsOneWidget);
      expect(find.byIcon(Icons.arrow_upward), findsNothing);

      final textField = tester.widget<TextField>(find.byType(TextField));
      expect(textField.enabled, isFalse);

      await tester.tap(find.byIcon(Icons.add));
      await tester.pump();

      expect(called, isFalse);
      expect(find.text('Add files or photos'), findsNothing);
    });

    group('Add Context (+) Menu', () {
      testWidgets('opens 3-group composer menu with expected items',
          (tester) async {
        await tester.pumpWidget(wrap(ChatInput(
          isLoading: false,
          onSend: (_, {attachments}) {},
        )));

        await tester.tap(find.byIcon(Icons.add));
        await tester.pumpAndSettle();

        expect(find.text('ADD CONTEXT'), findsNothing);
        expect(find.text('Add files or photos'), findsOneWidget);
        expect(find.text('⌘U'), findsOneWidget);
        expect(find.text('Paste text'), findsOneWidget);
        expect(find.text('Skills'), findsOneWidget);
        expect(find.text('Connectors'), findsOneWidget);
        expect(find.text('Web & Browser'), findsOneWidget);
        expect(find.text('Sandbox'), findsOneWidget);
        expect(find.byIcon(Icons.settings_outlined), findsNothing);
        expect(find.text('Mentions'), findsNothing);
        expect(find.text('Commands'), findsNothing);
      });

      testWidgets(
          'Web & Browser flyout toggles checkmark without showing a composer pill',
          (tester) async {
        SharedPreferences.setMockInitialValues({});
        await tester.pumpWidget(wrap(ChatInput(
          isLoading: false,
          onSend: (_, {attachments}) {},
        )));

        await tester.tap(find.byIcon(Icons.add));
        await tester.pumpAndSettle();
        await tester.tap(find.text('Web & Browser'));
        await tester.pumpAndSettle();

        expect(find.text('Enable Web & Browser'), findsOneWidget);
        expect(find.text('Search settings...'), findsOneWidget);
        expect(find.byIcon(Icons.check), findsNothing);

        await tester.tap(find.text('Enable Web & Browser'));
        await tester.pumpAndSettle();

        expect(find.byIcon(Icons.check), findsWidgets);
        expect(find.text('Web Search'), findsNothing);

        // Simulate page refresh with a fresh ChatInput instance.
        await tester.pumpWidget(wrap(ChatInput(
          key: UniqueKey(),
          isLoading: false,
          onSend: (_, {attachments}) {},
        )));
        await tester.pumpAndSettle();

        await tester.tap(find.byIcon(Icons.add));
        await tester.pumpAndSettle();
        expect(find.byIcon(Icons.check), findsOneWidget);
      });

      testWidgets(
          'phone (<600px) opens modal bottom sheet with in-sheet drill-down',
          (tester) async {
        SharedPreferences.setMockInitialValues({});
        tester.view.physicalSize = const Size(390, 844);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(() {
          tester.view.resetPhysicalSize();
          tester.view.resetDevicePixelRatio();
        });

        await tester.pumpWidget(wrap(ChatInput(
          isLoading: false,
          onSend: (_, {attachments}) {},
        )));

        await tester.tap(find.byIcon(Icons.add));
        await tester.pumpAndSettle();

        expect(find.text('Add files or photos'), findsOneWidget);
        expect(find.text('⌘U'), findsNothing);
        expect(find.text('Web & Browser'), findsOneWidget);
        expect(find.text('Sandbox'), findsOneWidget);

        await tester.tap(find.text('Web & Browser'));
        await tester.pumpAndSettle();

        expect(find.text('Enable Web & Browser'), findsOneWidget);
        expect(find.text('Search settings...'), findsOneWidget);

        await tester.tap(find.text('Enable Web & Browser'));
        await tester.pumpAndSettle();

        expect(find.byIcon(Icons.check), findsOneWidget);
        expect(find.text('Web Search'), findsNothing);
      });

      testWidgets('Paste text attaches a conditional snippet chip',
          (tester) async {
        await tester.pumpWidget(wrap(ChatInput(
          isLoading: false,
          onSend: (_, {attachments}) {},
        )));

        // No chips visible in default empty state.
        expect(find.byType(Chip), findsNothing);

        await tester.tap(find.byIcon(Icons.add));
        await tester.pumpAndSettle();
        await tester.tap(find.text('Paste text'));
        await tester.pumpAndSettle();

        await tester.enterText(
          find.byType(TextField).last,
          'Stack trace line 1\nStack trace line 2',
        );
        await tester.tap(find.text('Attach Snippet'));
        await tester.pumpAndSettle();

        expect(find.text('pasted-snippet-1.txt'), findsOneWidget);
        expect(find.text('Expand'), findsOneWidget);

        await tester.tap(find.text('Expand'));
        await tester.pumpAndSettle();

        expect(find.text('pasted-snippet-1.txt'), findsNothing);
        final textField = tester.widget<TextField>(find.byType(TextField));
        expect(
          textField.controller!.text,
          'Stack trace line 1\nStack trace line 2',
        );
      });

      testWidgets('PasteTextIntent falls back to plain-text paste',
          (tester) async {
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
            .setMockMethodCallHandler(SystemChannels.platform, (call) async {
          if (call.method == 'Clipboard.getData') {
            return <String, dynamic>{'text': 'hello from clipboard'};
          }
          return null;
        });
        addTearDown(() {
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
              .setMockMethodCallHandler(SystemChannels.platform, null);
        });

        final controller = TextEditingController();
        await tester.pumpWidget(wrap(ChatInput(
          isLoading: false,
          controller: controller,
          onSend: (_, {attachments}) {},
        )));

        await tester.tap(find.byType(TextField));
        await tester.pump();
        Actions.invoke(
          tester.element(find.byType(TextField)),
          const PasteTextIntent(SelectionChangedCause.keyboard),
        );
        await tester.pumpAndSettle();

        expect(controller.text, 'hello from clipboard');
        controller.dispose();
      });
    });

    testWidgets(
        'shows the error state instead of the text field when '
        'an error is present', (tester) async {
      await tester.pumpWidget(wrap(ChatInput(
        isLoading: false,
        errorText: 'Network error: Unable to connect to the server.',
        onSend: (_, {attachments}) {},
      )));

      expect(find.byType(TextField), findsOneWidget);
      expect(find.byIcon(Icons.error_outline), findsOneWidget);
      expect(
        find.text('Network error: Unable to connect to the server.'),
        findsOneWidget,
      );
    });

    testWidgets('calls onDismissError when the close icon is tapped',
        (tester) async {
      var dismissed = false;
      await tester.pumpWidget(wrap(ChatInput(
        isLoading: false,
        errorText: 'Something went wrong',
        onSend: (_, {attachments}) {},
        onDismissError: () => dismissed = true,
      )));

      await tester.tap(find.byIcon(Icons.close));
      await tester.pump();

      expect(dismissed, isTrue);
    });

    group('Tools Pinning and Active State', () {
      setUp(() {
        SharedPreferences.setMockInitialValues({});
      });

      testWidgets('Sending a message clears unpinned active tools',
          (tester) async {
        await tester.pumpWidget(wrap(ChatInput(
          isLoading: false,
          onSend: (text, {attachments}) {},
        )));

        await tester.pumpAndSettle();

        // Open tools menu
        await tester.tap(find.byIcon(Icons.tune));
        await tester.pumpAndSettle();

        // Tap File Search to make it active
        await tester.tap(find.text('File Search'));
        await tester.pumpAndSettle();

        // Verify chip is visible
        expect(find.text('File Search'), findsWidgets);

        // Enter text and send
        await tester.enterText(find.byType(TextField), 'Test message');
        await tester.pump();
        await tester.tap(find.byIcon(Icons.arrow_upward));
        await tester.pumpAndSettle();

        // Verify chip is gone (since it was not pinned)
        expect(find.text('File Search'), findsNothing);
      });

      testWidgets(
          'Pinning a tool saves it and keeps it active after sending a message',
          (tester) async {
        await tester.pumpWidget(wrap(ChatInput(
          isLoading: false,
          onSend: (text, {attachments}) {},
        )));

        await tester.pumpAndSettle();

        // Open tools menu
        await tester.tap(find.byIcon(Icons.tune));
        await tester.pumpAndSettle();

        // Tap the pin icon for Web Search (which is push_pin outline initially)
        final pinIcons = find.byIcon(LucideIcons.pin);
        expect(
            pinIcons, findsWidgets); // Multiple pins, we can tap the first one
        await tester.tap(pinIcons.first);
        await tester.pumpAndSettle();

        // Enter text and send
        await tester.enterText(find.byType(TextField), 'Test message 2');
        await tester.pump();
        await tester.tap(find.byIcon(Icons.arrow_upward));
        await tester.pumpAndSettle();

        // Verify chip is STILL visible because it was pinned
        expect(find.text('File Search'),
            findsWidgets); // First pin is file_search usually
      });

      testWidgets(
          'Unpinned active File Search persists file_search_enabled during send then restores false',
          (tester) async {
        bool? fileSearchDuringSend;
        await tester.pumpWidget(wrap(ChatInput(
          isLoading: false,
          onSend: (text, {attachments}) async {
            final prefs = await SharedPreferences.getInstance();
            final raw = prefs.getString('tool_settings');
            if (raw != null) {
              fileSearchDuringSend =
                  (jsonDecode(raw) as Map)['file_search_enabled'] as bool?;
            }
          },
        )));
        await tester.pumpAndSettle();

        await tester.tap(find.byIcon(Icons.tune));
        await tester.pumpAndSettle();
        await tester.tap(find.text('File Search'));
        await tester.pumpAndSettle();

        await tester.enterText(find.byType(TextField), 'Check hybrid docs');
        await tester.pump();
        await tester.tap(find.byIcon(Icons.arrow_upward));
        await tester.pumpAndSettle();

        expect(fileSearchDuringSend, isTrue);
        final prefs = await SharedPreferences.getInstance();
        final afterRaw = prefs.getString('tool_settings') ?? '{}';
        expect((jsonDecode(afterRaw) as Map)['file_search_enabled'], isFalse);
      });

      testWidgets(
          'Tools menu shows Vector + Graph subtitle and active chip displays badge',
          (tester) async {
        await tester.pumpWidget(wrap(ChatInput(
          isLoading: false,
          onSend: (text, {attachments}) {},
        )));
        await tester.pumpAndSettle();

        await tester.tap(find.byIcon(Icons.tune));
        await tester.pumpAndSettle();

        expect(find.text('File Search'), findsWidgets);
        expect(find.text('Vector + Graph'), findsOneWidget);

        await tester.tap(find.text('File Search'));
        await tester.pumpAndSettle();

        expect(find.text('File Search'), findsWidgets);
        expect(find.text('Vector + Graph'), findsOneWidget);
      });

      testWidgets('Stop button invokes onStop when isLoading is true',
          (tester) async {
        var stopTapped = false;
        await tester.pumpWidget(wrap(ChatInput(
          isLoading: true,
          onSend: (text, {attachments}) {},
          onStop: () => stopTapped = true,
        )));
        await tester.pumpAndSettle();

        await tester.tap(find.byKey(const Key('chat-input-stop-button')));
        await tester.pump();

        expect(stopTapped, isTrue);
      });
    });
  });
}
