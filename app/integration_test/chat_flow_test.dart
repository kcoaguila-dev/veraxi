import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:mocktail/mocktail.dart';
import 'package:supabase_flutter/supabase_flutter.dart';
import 'package:veraxi_app/core/widgets/model_selector_menu.dart';
import 'dart:async';

import 'package:veraxi_app/main.dart';
import 'package:veraxi_app/core/router.dart';
import 'package:veraxi_app/features/auth/data/auth_repository.dart';
import 'package:veraxi_app/features/chat/data/chat_repository.dart';

import 'package:veraxi_app/core/models/model_catalog_entry.dart';
import 'package:veraxi_app/core/repositories/model_config_repository.dart';
import 'package:veraxi_app/features/project/data/project_repository.dart';
import 'package:veraxi_app/core/repositories/memory_repository.dart';

class MockAuthRepository extends Mock implements AuthRepository {}

class MockChatRepository extends Mock implements IChatRepository {
  @override
  Stream<Map<String, dynamic>> streamSyncEvents() => const Stream.empty();
}

class MockModelConfigRepository extends Mock implements ModelConfigRepository {}

class MockProjectRepository extends Mock implements ProjectRepository {}

class MockMemoryRepository extends Mock implements MemoryRepository {}

class MockUser extends Mock implements User {}

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  // Mock secure storage for headless CI environments
  FlutterSecureStorage.setMockInitialValues({});

  // Mock SpeechToText platform channel to prevent MissingPluginException on Linux
  TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
      .setMockMethodCallHandler(
          const MethodChannel('plugin.csdcorp.com/speech_to_text'),
          (MethodCall methodCall) async {
    if (methodCall.method == 'initialize') {
      return true;
    }
    return null;
  });

  late MockAuthRepository mockAuthRepo;
  late MockChatRepository mockChatRepo;
  late MockModelConfigRepository mockModelConfigRepo;
  late MockProjectRepository mockProjectRepo;
  late MockMemoryRepository mockMemoryRepo;
  late StreamController<AuthState> authStateController;

  setUp(() {
    mockAuthRepo = MockAuthRepository();
    mockChatRepo = MockChatRepository();
    mockModelConfigRepo = MockModelConfigRepository();
    mockProjectRepo = MockProjectRepository();
    mockMemoryRepo = MockMemoryRepository();
    authStateController = StreamController<AuthState>.broadcast();

    when(() => mockAuthRepo.authStateChanges)
        .thenAnswer((_) => authStateController.stream);

    when(() => mockAuthRepo.currentUser).thenReturn(null);

    when(() => mockModelConfigRepo.getProviderModels())
        .thenAnswer((_) async => {
              'OpenAI': ['gpt-4o', 'gpt-4o-mini'],
              'Anthropic': ['claude-3-5-sonnet-latest'],
              'Google': ['gemini-3.5-flash'],
            });

    when(() => mockModelConfigRepo.getModelCatalog(
          refresh: any(named: 'refresh'),
        )).thenAnswer(
      (_) async => const ModelCatalogData(
        providers: {
          'openai': ProviderCatalog(
            key: 'openai',
            displayName: 'OpenAI',
            models: [
              CatalogModelEntry(
                id: 'gpt-4o',
                provider: 'openai',
                displayName: 'gpt-4o',
              ),
            ],
          ),
          'anthropic': ProviderCatalog(
            key: 'anthropic',
            displayName: 'Anthropic',
            models: [
              CatalogModelEntry(
                id: 'claude-3-5-sonnet-latest',
                provider: 'anthropic',
                displayName: 'claude-3-5-sonnet-latest',
              ),
            ],
          ),
          'google': ProviderCatalog(
            key: 'google',
            displayName: 'Google',
            models: [
              CatalogModelEntry(
                id: 'gemini-3.5-flash',
                provider: 'google',
                displayName: 'gemini-3.5-flash',
              ),
            ],
          ),
        },
      ),
    );

    when(() => mockModelConfigRepo.getModelCapabilities())
        .thenAnswer((_) async => {});

    when(() => mockChatRepo.getThreads()).thenAnswer((_) async => []);
    when(() => mockProjectRepo.getProjects()).thenAnswer((_) async => []);

    when(() => mockChatRepo.getThreadHistory(any()))
        .thenAnswer((_) async => []);

    when(() => mockModelConfigRepo.getUIConfig()).thenAnswer((_) async => {});

    when(() => mockChatRepo.streamChat(
          any(),
          threadId: any(named: 'threadId'),
          isTemporary: any(named: 'isTemporary'),
          model: any(named: 'model'),
          calculateGrounding: any(named: 'calculateGrounding'),
          toolSettings: any(named: 'toolSettings'),
        )).thenAnswer((_) {
      return Stream.fromIterable([
        {
          'event': 'on_chat_model_stream',
          'data': {
            'chunk': {'content': 'Hello '}
          }
        },
        {
          'event': 'on_chat_model_stream',
          'data': {
            'chunk': {'content': 'from Mock '}
          }
        },
        {
          'event': 'on_chat_model_stream',
          'data': {
            'chunk': {'content': 'API!'}
          }
        },
        {'event': 'on_chain_end', 'data': {}}
      ]);
    });
  });

  tearDown(() {
    authStateController.close();
  });

  testWidgets('E2E Chat Flow: Login -> Chat -> Change Model',
      (WidgetTester tester) async {
    // 1. Bypass Supabase Initialization by setting mockIsAuth = false initially (unauthenticated)
    mockIsAuth = false;

    // Start App with overridden providers
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          authRepositoryProvider.overrideWithValue(mockAuthRepo),
          chatRepositoryProvider.overrideWithValue(mockChatRepo),
          modelConfigRepositoryProvider.overrideWithValue(mockModelConfigRepo),
          projectRepositoryProvider.overrideWithValue(mockProjectRepo),
          memoryRepositoryProvider.overrideWithValue(mockMemoryRepo),
        ],
        child: const VeraxiApp(),
      ),
    );

    await tester.pumpAndSettle();

    // Navigate from landing page to Login Screen on web (native opens directly on Login)
    final startBuilding = find.text('Start Building');
    if (startBuilding.evaluate().isNotEmpty) {
      await tester.tap(startBuilding);
      await tester.pumpAndSettle();
    }

    // 2. Assert we are on the Login Screen
    expect(find.text('Welcome Back'), findsOneWidget);
    expect(find.byType(TextField), findsNWidgets(2)); // Email and Password

    // Mock SignIn interaction
    when(() => mockAuthRepo.signInWithEmail(any(), any()))
        .thenAnswer((_) async {
      // Simulate successful login by emitting an auth event and changing the mockAuth
      final mockUser = MockUser();
      when(() => mockUser.id).thenReturn('mock_user_123');
      when(() => mockUser.email).thenReturn('test@example.com');
      when(() => mockAuthRepo.currentUser).thenReturn(mockUser);

      final mockSession = Session(
        accessToken: 'mock_access_token',
        expiresIn: 3600,
        refreshToken: 'mock_refresh_token',
        tokenType: 'bearer',
        user: mockUser,
      );

      mockIsAuth = true; // Tell router to allow access
      authStateController.add(AuthState(AuthChangeEvent.signedIn, mockSession));
    });

    // Enter credentials
    await tester.enterText(find.byType(TextField).first, 'test@example.com');
    await tester.enterText(find.byType(TextField).last, 'password123');

    // Tap Sign In button
    await tester.tap(find.text('Sign In'));

    // Allow the router redirect and animations to settle
    await tester.pumpAndSettle(const Duration(seconds: 2));

    // 3. Assert we are on the Chat Screen
    expect(find.text('Chats'), findsOneWidget); // Sidebar thread list
    expect(find.text('Message Veraxi...'), findsOneWidget); // Chat input

    // 4. Test Model Provider Selector
    // By default, OpenAI is selected (Select a model / OpenAI)
    // Tap the model selector pill to open the dropdown
    await tester.tap(find.byType(ModelSelectorMenu));
    await tester.pumpAndSettle();

    // Tap the 'anthropic' provider row to reveal models
    await tester.tap(find.text('anthropic').last);
    await tester.pumpAndSettle();

    // Select Anthropic model
    await tester.tap(find.text('claude-3-5-sonnet-latest').last);
    await tester.pumpAndSettle();

    // 5. Test Sending a message
    await tester.enterText(find.byType(TextField).last, 'Write me a poem');
    await tester.pumpAndSettle(); // Wait for send button to enable

    // Tap Send Button (Send icon)
    await tester.tap(find.byIcon(Icons.arrow_upward).first);
    await tester.pump(); // Start the send process

    // Wait for stream to emit
    await tester.pumpAndSettle();

    // Assert the mocked response appears
    expect(find.text('Write me a poem'), findsOneWidget); // User message
    expect(find.text('Hello from Mock API!'), findsOneWidget); // Bot response
  });
}
