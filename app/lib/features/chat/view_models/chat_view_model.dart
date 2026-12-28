import 'package:flutter/foundation.dart';
import 'dart:convert';
import 'dart:async';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:supabase_flutter/supabase_flutter.dart';
import 'package:veraxi_app/core/api_key_storage.dart';
import 'package:veraxi_app/core/models/model_provider_mapper.dart';
import 'package:veraxi_app/core/sync/app_focus_observer.dart';
import 'package:veraxi_app/core/web_search/webview/webview_search_engine.dart';
import 'package:veraxi_app/features/chat/data/chat_repository.dart';
import 'package:veraxi_app/features/chat/data/local_chat_migration_service.dart';
import 'package:veraxi_app/core/repositories/memory_repository.dart';
export 'chat_state.dart';
import 'package:veraxi_app/features/chat/view_models/acp_runtime_view_model.dart';
import 'package:veraxi_app/features/chat/view_models/chat_state.dart';
import 'package:veraxi_app/features/chat/view_models/auto_compact.dart';
import 'package:veraxi_app/features/chat/view_models/token_usage.dart';

part 'chat_stream_event_handler.dart';

final chatViewModelProvider =
    StateNotifierProvider<ChatViewModel, ChatState>((ref) {
  final repo = ref.watch(chatRepositoryProvider);
  final ttsRepo = ref.watch(ttsRepositoryProvider);
  final memoryRepo = ref.watch(memoryRepositoryProvider);
  final migrationService = ref.watch(localChatMigrationServiceProvider);
  return ChatViewModel(
    repo,
    ttsRepo,
    memoryRepo,
    migrationService,
    'last_active_thread_id',
    ref.read(acpRuntimeProvider.notifier),
  );
});

/// Dedicated thread state for Code Mode so Code threads stay isolated from
/// Chat Mode's active conversation and persist their own last-opened thread.
final codeChatViewModelProvider =
    StateNotifierProvider<ChatViewModel, ChatState>((ref) {
  final repo = ref.watch(chatRepositoryProvider);
  final ttsRepo = ref.watch(ttsRepositoryProvider);
  final memoryRepo = ref.watch(memoryRepositoryProvider);
  final migrationService = ref.watch(localChatMigrationServiceProvider);
  return ChatViewModel(
    repo,
    ttsRepo,
    memoryRepo,
    migrationService,
    'last_active_code_thread_id',
    ref.read(acpRuntimeProvider.notifier),
  );
});

class ChatViewModel extends StateNotifier<ChatState> {
  @visibleForTesting
  void setStateForTesting(ChatState s) => state = s;

  final IChatRepository _repository;
  final MemoryRepository _memoryRepository;
  final LocalChatMigrationService? _localChatMigrationService;
  DateTime? _currentRequestStartTime;
  StreamSubscription<AuthState>? _authSubscription;
  StreamSubscription<Map<String, dynamic>>? _syncSubscription;
  StreamSubscription<Map<String, dynamic>>? _activeStreamSubscription;
  Completer<void>? _activeStreamCompleter;
  bool _generationCancelled = false;
  bool _isInitializing = true;
  bool _lastLoadThreadsSucceeded = false;
  AppFocusObserver? _focusObserver;
  String? _lastThreadsEtag;
  DateTime? _lastSyncCheckAt;
  Timer? _syncReconnectTimer;
  int _syncRetrySeconds = 2;
  bool _sseDisabledByServer = false;
  bool _isDisposed = false;

  final String _lastThreadIdKey;
  final AcpRuntimeNotifier? _acpNotifier;

  ChatViewModel(this._repository, TTSRepository? _, this._memoryRepository,
      [this._localChatMigrationService,
      String lastThreadIdKey = 'last_active_thread_id',
      this._acpNotifier])
      : _lastThreadIdKey = lastThreadIdKey,
        super(ChatState(isLoadingHistory: true)) {
    _init();

    // Listen to Auth State changes to reload threads if they failed initially
    // (e.g., due to an expired token on app startup that was just refreshed)
    try {
      _authSubscription =
          Supabase.instance.client.auth.onAuthStateChange.listen((data) {
        if (data.event == AuthChangeEvent.signedIn ||
            data.event == AuthChangeEvent.tokenRefreshed ||
            data.event == AuthChangeEvent.initialSession) {
          if (!_isInitializing &&
              state.pastThreads.isEmpty &&
              !state.isLoadingThreads) {
            _handleAuthRefresh();
          }
        }
      });
    } catch (_) {
      // Ignore in test environments where Supabase is not initialized
    }
  }

  // Thread ID persistence key is passed via constructor (_lastThreadIdKey).

  Future<void> _persistActiveThreadId(String? threadId) async {
    final prefs = await SharedPreferences.getInstance();
    if (threadId != null && threadId.isNotEmpty && !state.isTemporary) {
      await prefs.setString(_lastThreadIdKey, threadId);
    } else {
      await prefs.remove(_lastThreadIdKey);
    }
  }

  bool _canStartInitialThreadRestore(String? savedThreadId) {
    return savedThreadId != null &&
        savedThreadId.isNotEmpty &&
        state.threadId == null &&
        state.messages.isEmpty &&
        !state.isTemporary &&
        !state.showProjectDashboard &&
        !state.showAllProjectsDashboard;
  }

  bool _isCurrentlyLoadingThread() {
    return state.threadId != null &&
        state.messages.isEmpty &&
        state.isLoadingHistory;
  }

  bool _shouldCompleteThreadRestore(String? savedThreadId) {
    return savedThreadId != null &&
        savedThreadId.isNotEmpty &&
        state.threadId == savedThreadId &&
        state.messages.isEmpty &&
        !state.isTemporary &&
        !state.showProjectDashboard &&
        !state.showAllProjectsDashboard;
  }

  bool _threadExistsInLoadedList(String threadId) {
    return state.pastThreads.any(
      (t) => t['thread_id'] == threadId || t['id'] == threadId,
    );
  }

  Future<void> _restoreSavedThread(
    SharedPreferences prefs,
    String? savedThreadId, {
    required bool threadsLoaded,
  }) async {
    if (!_shouldCompleteThreadRestore(savedThreadId)) return;
    if (_threadExistsInLoadedList(savedThreadId!)) {
      await selectThread(savedThreadId);
      return;
    }
    if (threadsLoaded) {
      await prefs.remove(_lastThreadIdKey);
    }
    state = state.copyWith(clearThreadId: true, isLoadingHistory: false);
  }

  Future<void> _handleAuthRefresh() async {
    final prefs = await SharedPreferences.getInstance();
    final savedThreadId = prefs.getString(_lastThreadIdKey);
    final shouldRestore = _canStartInitialThreadRestore(savedThreadId);
    if (shouldRestore) {
      state = state.copyWith(threadId: savedThreadId, isLoadingHistory: true);
    }
    await loadThreads();
    await _restoreSavedThread(
      prefs,
      savedThreadId,
      threadsLoaded: _lastLoadThreadsSucceeded,
    );
  }

  Future<void> _init() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final savedTelemetry = prefs.getBool('show_telemetry') ?? false;
      final savedUsageStyle = TokenUsageIndicatorStyle.fromStorage(
          prefs.getString('token_usage_indicator_style'));
      final savedAutoCompact =
          AutoCompactMode.fromStorage(prefs.getString('auto_compact_mode'));
      final savedThreadId = prefs.getString(_lastThreadIdKey);
      final shouldRestore = _canStartInitialThreadRestore(savedThreadId);

      // Keep isLoadingHistory true while restoring a saved thread so the empty
      // "New chat" screen does not flash before the thread history arrives.
      state = state.copyWith(
        showTelemetry: savedTelemetry,
        tokenUsageStyle: savedUsageStyle.storageValue,
        autoCompactMode: savedAutoCompact.storageValue,
        threadId: shouldRestore ? savedThreadId : null,
        isLoadingHistory: shouldRestore || _isCurrentlyLoadingThread(),
      );
      await _migrateLocalChats();
      await loadThreads();
      await _restoreSavedThread(
        prefs,
        savedThreadId,
        threadsLoaded: _lastLoadThreadsSucceeded,
      );
    } finally {
      _isInitializing = false;
    }

    _focusObserver ??= _tryCreateFocusObserver();
    _connectSyncStream();
  }

  AppFocusObserver? _tryCreateFocusObserver() {
    try {
      return AppFocusObserver(
        onForeground: () {
          if (_isDisposed) return;
          unawaited(syncThreadsIfChanged());
          _connectSyncStream();
        },
        onBackground: _disconnectSyncStream,
      );
    } catch (_) {
      return null;
    }
  }

  void _connectSyncStream() {
    if (_isDisposed || _sseDisabledByServer) return;
    if (_focusObserver != null && !_focusObserver!.isForeground) return;
    _syncReconnectTimer?.cancel();
    _syncSubscription?.cancel();
    _syncSubscription = _repository.streamSyncEvents().listen(
      (event) {
        _syncRetrySeconds = 2;
        final type = event['event'] as String?;
        if (type == 'sse_disabled') {
          _sseDisabledByServer = true;
          _disconnectSyncStream();
          return;
        }
        final data = event['data'] as Map<String, dynamic>?;
        if (type == 'thread_created' ||
            type == 'thread_renamed' ||
            type == 'thread_deleted' ||
            type == 'thread_updated') {
          unawaited(syncThreadsIfChanged(force: true));
        }
        if ((type == 'message_updated' ||
                type == 'message_added' ||
                type == 'thread_updated') &&
            data != null) {
          final threadId = data['thread_id'] as String?;
          if (threadId != null &&
              state.threadId == threadId &&
              !state.isLoading) {
            _refreshActiveThreadSilently(threadId);
          }
        }
      },
      onError: (_) => _scheduleSyncReconnect(),
      onDone: _scheduleSyncReconnect,
      cancelOnError: true,
    );
  }

  void _disconnectSyncStream() {
    _syncReconnectTimer?.cancel();
    _syncReconnectTimer = null;
    _syncSubscription?.cancel();
    _syncSubscription = null;
  }

  void _scheduleSyncReconnect() {
    if (_isDisposed || _sseDisabledByServer) return;
    if (_focusObserver != null && !_focusObserver!.isForeground) return;
    _syncReconnectTimer?.cancel();
    final delay = Duration(seconds: _syncRetrySeconds);
    _syncRetrySeconds = (_syncRetrySeconds * 2).clamp(2, 30);
    _syncReconnectTimer = Timer(delay, () {
      if (_isDisposed) return;
      unawaited(syncThreadsIfChanged(force: true));
      _connectSyncStream();
    });
  }

  /// Silently checks `/api/chat/threads` with `If-None-Match` (`304 Not Modified`).
  /// Also refreshes the currently open thread if its timestamp advanced on another device.
  Future<void> syncThreadsIfChanged({bool force = false}) async {
    if (_isDisposed) return;
    final now = DateTime.now();
    if (!force &&
        _lastSyncCheckAt != null &&
        now.difference(_lastSyncCheckAt!) < const Duration(seconds: 5)) {
      return;
    }
    _lastSyncCheckAt = now;
    try {
      final result = await _repository
          .getThreadsIfChanged(etag: _lastThreadsEtag)
          .timeout(const Duration(seconds: 6));
      if (_isDisposed) return;
      if (result.etag != null) _lastThreadsEtag = result.etag;
      if (result.notModified) return;

      final activeId = state.threadId;
      final prevTs = _timestampForThread(state.pastThreads, activeId);
      final nextTs = _timestampForThread(result.threads, activeId);

      state = state.copyWith(pastThreads: result.threads);

      if (activeId != null &&
          !state.isLoading &&
          nextTs != null &&
          (prevTs == null || nextTs > prevTs)) {
        _refreshActiveThreadSilently(activeId);
      }
    } catch (e) {
      debugPrint('[ChatViewModel] syncThreadsIfChanged error: $e');
    }
  }

  double? _timestampForThread(
      List<Map<String, dynamic>> threads, String? threadId) {
    if (threadId == null) return null;
    for (final t in threads) {
      if (t['thread_id'] == threadId) {
        final raw = t['timestamp'];
        if (raw is num) return raw.toDouble();
        if (raw is String) return double.tryParse(raw);
      }
    }
    return null;
  }

  void _refreshActiveThreadSilently(String threadId) {
    _repository.getThreadHistory(threadId).then((history) {
      if (!_isDisposed && state.threadId == threadId && !state.isLoading) {
        state = state.copyWith(messages: _parseHistory(history));
      }
    }).catchError((e) {
      debugPrint('Failed to sync thread history: $e');
    });
  }

  Future<void> _migrateLocalChats() async {
    Session? session;
    try {
      session = Supabase.instance.client.auth.currentSession;
    } catch (_) {
      return;
    }
    if (session == null) return;
    try {
      await _localChatMigrationService?.migrate();
    } catch (error, stackTrace) {
      Sentry.captureException(error, stackTrace: stackTrace);
      debugPrint(
          'Local chat migration failed; local records remain on the device: $error');
    }
  }

  /// Toggle the response telemetry panel on/off and persist the preference.
  Future<void> toggleTelemetry() async {
    final next = !state.showTelemetry;
    state = state.copyWith(showTelemetry: next);
    final prefs = await SharedPreferences.getInstance();
    await prefs.setBool('show_telemetry', next);
  }

  /// The user's chosen token-usage indicator form (ring / bar / off).
  TokenUsageIndicatorStyle get tokenUsageStyle =>
      TokenUsageIndicatorStyle.fromStorage(state.tokenUsageStyle);

  /// Change how the token-usage indicator renders and persist it.
  AutoCompactMode get autoCompactMode =>
      AutoCompactMode.fromStorage(state.autoCompactMode);

  Future<void> setAutoCompactMode(AutoCompactMode mode) async {
    state = state.copyWith(autoCompactMode: mode.storageValue);
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('auto_compact_mode', mode.storageValue);
  }

  Future<void> setTokenUsageStyle(TokenUsageIndicatorStyle style) async {
    state = state.copyWith(tokenUsageStyle: style.storageValue);
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('token_usage_indicator_style', style.storageValue);
  }

  @override
  void dispose() {
    _isDisposed = true;
    _focusObserver?.dispose();
    _syncReconnectTimer?.cancel();
    unawaited(_activeStreamSubscription?.cancel());
    _authSubscription?.cancel();
    _syncSubscription?.cancel();
    super.dispose();
  }

  Future<bool> _fetchThreads() async {
    state = state.copyWith(isLoadingThreads: true);
    try {
      final threads =
          await _repository.getThreads().timeout(const Duration(seconds: 6));
      state = state.copyWith(pastThreads: threads, isLoadingThreads: false);
      _lastLoadThreadsSucceeded = true;
      return true;
    } catch (e, stackTrace) {
      Sentry.captureException(e, stackTrace: stackTrace);
      state = state.copyWith(isLoadingThreads: false);
      _lastLoadThreadsSucceeded = false;
      return false;
    }
  }

  Future<void> loadThreads() async {
    await _fetchThreads();
  }

  List<ChatMessage> _parseHistory(List<Map<String, dynamic>> history) {
    return history.map((m) {
      List<ToolEvent> toolEvents = [];
      if (m['toolEvents'] != null) {
        final evts = m['toolEvents'] as List;
        toolEvents = evts
            .map((e) => ToolEvent(
                  id: e['id'] as String? ?? '',
                  name: e['name'] as String? ?? '',
                  args: e['args'] is Map
                      ? Map<String, dynamic>.from(e['args'] as Map)
                      : {},
                  result: e['result'],
                  isComplete: e['isComplete'] as bool? ?? true,
                ))
            .toList();
      }
      final activity = _decodeActivity(m['activity']);
      if (toolEvents.isEmpty && activity.isNotEmpty) {
        toolEvents = [
          for (final step in activity) ...step.toolEvents,
        ];
      }
      final restoredActivity = activity.isNotEmpty || toolEvents.isEmpty
          ? activity
          : [
              ActivityStep(
                number: 1,
                name: 'Activity',
                description: 'Tools used while answering',
                status: ActivityStepStatus.complete,
                toolEvents: toolEvents,
              ),
            ];

      final content = m['content'] as String;
      return ChatMessage(
        id: m['id'] as String?,
        role: m['role'] as String,
        content: content,
        isError: m['is_error'] == true || content.startsWith('Error:'),
        feedback: m['feedback'] as int? ?? 0,
        modelName: m['model_name'] as String?,
        toolEvents: toolEvents,
        activity: restoredActivity,
        reasoning: m['reasoning'] as String?,
        reasoningDurationSeconds:
            (m['reasoning_duration_seconds'] as num?)?.toDouble(),
        metrics: m['metrics'] is Map
            ? Map<String, dynamic>.from(m['metrics'] as Map)
            : null,
        filesChanged: m['files_changed'] is Map
            ? FilesChangedSummary.fromJson(
                Map<String, dynamic>.from(m['files_changed'] as Map))
            : null,
      );
    }).toList();
  }

  List<ActivityStep> _decodeActivity(dynamic rawActivity) {
    if (rawActivity is! List) return const [];
    return rawActivity.whereType<Map>().map(ActivityStep.fromJson).toList();
  }

  Future<void> selectThread(String threadId) async {
    _persistActiveThreadId(threadId);
    state = state.copyWith(
        isLoadingHistory: true,
        threadId: threadId,
        messages: [],
        showProjectDashboard: false,
        showAllProjectsDashboard: false);
    try {
      final history = await _repository.getThreadHistory(threadId);
      final messages = _parseHistory(history);
      state = state.copyWith(messages: messages, isLoadingHistory: false);
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(isLoadingHistory: false);
    }
  }

  void startNewChat() {
    _persistActiveThreadId(null);
    state = state.copyWith(
      clearThreadId: true,
      messages: [],
      isLoadingHistory: false,
      clearActiveProject: true,
      showProjectDashboard: false,
      showAllProjectsDashboard: false,
    );
  }

  void selectProject(String id, String name) {
    _persistActiveThreadId(null);
    state = state.copyWith(
      activeProjectId: id,
      activeProjectName: name,
      showProjectDashboard: true,
      showAllProjectsDashboard: false,
      clearThreadId: true,
      messages: [],
      isLoadingHistory: false,
    );
  }

  void startNewChatInProject([String? projectId]) {
    _persistActiveThreadId(null);
    state = state.copyWith(
      activeProjectId: projectId ?? state.activeProjectId,
      showProjectDashboard: false,
      showAllProjectsDashboard: false,
      clearThreadId: true,
      messages: [],
      isLoadingHistory: false,
    );
  }

  void openAllProjectsDashboard() {
    _persistActiveThreadId(null);
    state = state.copyWith(
      showAllProjectsDashboard: true,
      showProjectDashboard: false,
      clearThreadId: true,
      messages: [],
      isLoadingHistory: false,
      clearActiveProject: true,
    );
  }

  void exitProject() {
    _persistActiveThreadId(null);
    state = state.copyWith(
      clearActiveProject: true,
      showProjectDashboard: false,
      showAllProjectsDashboard: false,
      clearThreadId: true,
      messages: [],
      isLoadingHistory: false,
    );
  }

  void toggleTemporaryChat() {
    final newIsTemporary = !state.isTemporary;
    if (newIsTemporary) {
      _persistActiveThreadId(null);
      // If toggling ON, clear the current context
      state = state.copyWith(
        isTemporary: newIsTemporary,
        threadId: null,
        messages: [],
        isLoadingHistory: false,
      );
    } else {
      state = state.copyWith(isTemporary: newIsTemporary);
    }
  }

  Future<void> sendMessage(String text,
      {String? model,
      List<dynamic>? attachments,
      Map<String, dynamic>? codeScope,
      String? thinkingLevel}) async {
    if (text.trim().isEmpty && (attachments == null || attachments.isEmpty))
      return;

    final acpState = _acpNotifier?.state;
    final isAcpActive = acpState?.isAcpActive ?? false;

    if (!isAcpActive &&
        (model == null || model == 'Select a model' || model.isEmpty)) {
      final userMsg = ChatMessage(
          role: 'user', content: text.isEmpty ? '[Attachment]' : text);
      final errorMsg = ChatMessage(
        role: 'assistant',
        content:
            'No AI model selected. Please select a model from the top left menu.',
        isError: true,
      );
      state = state.copyWith(messages: [...state.messages, userMsg, errorMsg]);
      return;
    }

    if (!isAcpActive && model != null) {
      final provider = ModelProviderMapper.resolve(model);
      final hasExpired = await ApiKeyStorage().isKeyExpired(provider);
      if (hasExpired) {
        final expireDate = await ApiKeyStorage().getKeyExpirationDate(provider);
        final userMsg = ChatMessage(role: 'user', content: text);
        final errorMsg = ChatMessage(
          role: 'assistant',
          content:
              'Provided key for $provider expired at $expireDate. Please provide a new key and try again.',
          isError: true,
        );
        state =
            state.copyWith(messages: [...state.messages, userMsg, errorMsg]);
        return;
      }
    }

    final userMsgForUI = ChatMessage(
        role: 'user',
        content: text.isEmpty && attachments != null && attachments.isNotEmpty
            ? '[Sent ${attachments.length} attachment(s)]'
            : text);
    // Add user message and empty AI message, and set loading state
    state = state.copyWith(
      messages: [
        ...state.messages,
        userMsgForUI,
        ChatMessage(
            role: 'assistant', content: '', isStreaming: true, modelName: model)
      ],
      isLoading: true,
      error: null,
    );

    _currentRequestStartTime = DateTime.now();
    String queryText = text;

    if (attachments != null && attachments.isNotEmpty) {
      try {
        final List<String> extractedTexts = [];
        for (final attachment in attachments) {
          final fileBytes = attachment.bytes as List<int>?;
          final fileName = attachment.name as String;
          if (fileBytes != null) {
            final extracted =
                await _repository.uploadAttachment(fileBytes, fileName);
            if (extracted.isNotEmpty) {
              extractedTexts.add("--- Attachment: $fileName ---\n$extracted");
            }
          }
        }

        if (extractedTexts.isNotEmpty) {
          final attachmentsStr = extractedTexts.join("\n\n");
          if (queryText.isEmpty) {
            queryText =
                "Please analyze the following attached document(s):\n\n$attachmentsStr";
          } else {
            queryText =
                "Here are the attached document(s) for context:\n\n$attachmentsStr\n\nUser Query: $queryText";
          }
        }
      } catch (e, st) {
        Sentry.captureException(e, stackTrace: st);
        // If upload fails, just fail the message
        state = state.copyWith(
          isLoading: false,
          error: "Failed to process attachments: $e",
        );
        return;
      }
    }

    Map<String, dynamic>? toolSettings;
    try {
      final prefs = await SharedPreferences.getInstance();
      final toolSettingsJson = prefs.getString('tool_settings');
      if (toolSettingsJson != null) {
        toolSettings = jsonDecode(toolSettingsJson) as Map<String, dynamic>;
      }
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
    }

    int retries = 0;
    const int maxRetries = 1;
    bool success = false;
    String currentQuery = queryText;
    _generationCancelled = false;

    while (!success && retries <= maxRetries && !_generationCancelled) {
      try {
        // Code Mode sends carry the Phase 1 scope; plain chat keeps
        // the exact legacy invocation shape.
        final effectiveModel = isAcpActive
            ? (model != null && model.isNotEmpty && model != 'Select a model'
                ? model
                : 'antigravity-acp')
            : model;
        final rawScope = codeScope?['source_scope'];
        final hasScopedDocs = rawScope is Map &&
            (((rawScope['doc_ids'] as List?)?.isNotEmpty ?? false) ||
                ((rawScope['source_ids'] as List?)?.isNotEmpty ?? false));
        final shouldCalculateGrounding =
            isAcpActive ? false : (state.showTelemetry || hasScopedDocs);
        final stream = codeScope == null
            ? _repository.streamChat(
                currentQuery,
                threadId: state.threadId,
                isTemporary: state.isTemporary,
                model: effectiveModel,
                calculateGrounding: shouldCalculateGrounding,
                toolSettings: toolSettings,
                thinkingLevel: thinkingLevel,
                agentRuntime: isAcpActive ? 'antigravity_acp' : null,
                attachVeraxiMcp: acpState?.attachVeraxiMcp ?? true,
              )
            : _repository.streamChat(
                currentQuery,
                threadId: state.threadId,
                isTemporary: state.isTemporary,
                model: effectiveModel,
                calculateGrounding: shouldCalculateGrounding,
                toolSettings: toolSettings,
                codeScope: codeScope,
                thinkingLevel: thinkingLevel,
                agentRuntime: isAcpActive ? 'antigravity_acp' : null,
                attachVeraxiMcp: acpState?.attachVeraxiMcp ?? true,
              );
        await _consumeChatStream(stream);
        if (_generationCancelled) {
          break;
        }
        final responseMetrics = state.messages.isNotEmpty
            ? Map<String, dynamic>.from(state.messages.last.metrics ?? {})
            : null;
        responseMetrics?['response_at'] =
            DateTime.now().toUtc().toIso8601String();
        _updateLastMessage(
          isStreaming: false,
          metrics: responseMetrics,
        );
        state = state.copyWith(isLoading: false);
        success = true;
      } catch (e, st) {
        if (_generationCancelled) {
          break;
        }
        final errorStr = e.toString();

        bool isNetworkError = errorStr.contains("SocketException") ||
            errorStr.contains("ClientException") ||
            errorStr.contains("Failed host lookup") ||
            errorStr.contains("Connection refused") ||
            errorStr.contains("XMLHttpRequest error");

        if (isNetworkError && retries < maxRetries) {
          retries++;
          final partialResponse =
              state.messages.isNotEmpty ? state.messages.last.content : "";
          if (partialResponse.isNotEmpty && partialResponse != "Thinking...") {
            currentQuery =
                "System: The previous response was interrupted by a network drop. Please continue generating your response EXACTLY where you left off. Do not repeat what was already said. Here is what you generated so far:\n\n$partialResponse";
          }
          await Future.delayed(const Duration(seconds: 1));
          continue;
        }

        Sentry.captureException(e, stackTrace: st);
        String uiError = "Error: Unable to complete request.";
        if (isNetworkError) {
          uiError =
              "Network connection lost. Please check your internet connection and try again.";
        } else if (errorStr.contains("No AI model selected")) {
          uiError =
              "No AI model selected. Please select a model from the top left menu.";
        } else if (errorStr.contains("402") &&
            errorStr.contains("Payment Required")) {
          uiError =
              "Payment Required: Free tier users must configure Bring Your Own Database (BYOD) in Control Panel (Gear Icon) -> Infrastructure.";
        } else if (errorStr.contains("Guest users must provide") ||
            errorStr.contains("API key")) {
          uiError =
              "Please add your API key in Settings -> API Keys to use this feature.";
        } else if (errorStr.contains("Internal server error:")) {
          // Extract the actual error details for debugging
          // Format: "Internal server error: ExceptionType: error message"
          final match = RegExp(r"Internal server error: ([^:]+): (.+)")
              .firstMatch(errorStr);
          if (match != null) {
            uiError = "Error: ${match.group(2)}";
          } else {
            uiError = errorStr;
          }
        } else if (errorStr.contains("timeout") ||
            errorStr.contains("Timeout")) {
          uiError = "Request timed out. Please try again.";
        }

        String finalContent = uiError;
        if (state.messages.isNotEmpty) {
          final currentContent = state.messages.last.content;
          if (currentContent.isNotEmpty &&
              !currentContent.endsWith(uiError) &&
              !currentContent.endsWith("[$uiError]")) {
            finalContent = "$currentContent\n\n[$uiError]";
          }
        }

        _updateLastMessage(
            content: finalContent,
            isStreaming: false,
            isError: true,
            activity: _markRunningActivityAsErrored());
        state = state.copyWith(isLoading: false);
        break;
      }
    }
  }

  void _applyThreadTitle(String title) {
    final threadId = state.threadId;
    if (threadId == null) return;

    final nowEpoch = DateTime.now().millisecondsSinceEpoch / 1000.0;
    final updatedThreads = state.pastThreads.map((thread) {
      if (thread['thread_id'] == threadId) {
        return {...thread, 'title': title, 'updated_at': nowEpoch};
      }
      return thread;
    }).toList();

    final threadExists =
        updatedThreads.any((thread) => thread['thread_id'] == threadId);
    state = state.copyWith(
      pastThreads: threadExists
          ? updatedThreads
          : [
              {
                'thread_id': threadId,
                'title': title,
                'updated_at': nowEpoch,
              },
              ...state.pastThreads,
            ],
    );
  }

  void clearError() {
    state = state.copyWith(clearError: true);
  }

  Future<void> submitFeedback(String messageId, int value) async {
    try {
      await _repository.submitFeedback(messageId, value);
      // Update local state
      final msgs = state.messages
          .map((m) => m.id == messageId ? m.copyWith(feedback: value) : m)
          .toList();
      state = state.copyWith(messages: msgs, clearError: true);
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(error: 'Failed to submit feedback: $e');
    }
  }

  Future<void> editMessage(String messageId, String content) async {
    if (state.threadId == null) return;
    try {
      await _repository.editMessage(messageId, content, state.threadId!);
      // Update local state
      final msgs = state.messages
          .map((m) => m.id == messageId ? m.copyWith(content: content) : m)
          .toList();
      state = state.copyWith(messages: msgs, clearError: true);
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(error: 'Failed to edit message: $e');
    }
  }

  Future<void> regenerateResponse() async {
    if (state.threadId == null) return;
    try {
      await _repository.regenerateResponse(state.threadId!);
      state = state.copyWith(clearError: true);
      // Mock refresh - in reality we should drop the last message and call streamChat again
      selectThread(state.threadId!);
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(error: 'Failed to regenerate response: $e');
    }
  }

  /// Compaction preview: asks the server to summarize the older
  /// turns. Applies nothing — the user reviews/edits the summary in
  /// the compaction sheet first.
  Future<Map<String, dynamic>> previewCompaction(
      {String? model,
      int keepRecentTurns = 4,
      String? focus,
      String? threadId}) async {
    final targetId = threadId ?? state.threadId;
    if (targetId == null) {
      throw Exception('No active conversation to compact.');
    }
    return _repository.previewCompaction(targetId,
        model: model, keepRecentTurns: keepRecentTurns, focus: focus);
  }

  /// Applies a user-accepted summary, then reloads the thread so the
  /// compaction divider and trimmed history render.
  Future<void> applyCompaction(
      {required String summary,
      int keepRecentTurns = 4,
      String? model,
      String? threadId}) async {
    final targetId = threadId ?? state.threadId;
    if (targetId == null) {
      throw Exception('No active conversation to compact.');
    }
    await _repository.applyCompaction(targetId,
        summary: summary, keepRecentTurns: keepRecentTurns, model: model);
    if (state.threadId == targetId) {
      await selectThread(targetId);
    }
  }

  /// Stage 0: clears old tool-result bodies server-side (no LLM
  /// call), then reloads the thread.
  /// Undo the latest compaction (server: checkpoint rollback;
  /// local: on-device backup). Reloads the thread afterwards.
  Future<void> restoreCompaction() async {
    final threadId = state.threadId;
    if (threadId == null) {
      throw Exception('No active conversation.');
    }
    await _repository.restoreCompaction(threadId);
    if (state.threadId == threadId) {
      await selectThread(threadId);
    }
  }

  Future<Map<String, dynamic>> clearOldToolResults(
      {int keepRecentTurns = 4, String? model, String? threadId}) async {
    final targetId = threadId ?? state.threadId;
    if (targetId == null) {
      throw Exception('No active conversation.');
    }
    final result = await _repository.clearOldToolResults(targetId,
        keepRecentTurns: keepRecentTurns, model: model);
    if (state.threadId == targetId) {
      await selectThread(targetId);
    }
    return result;
  }

  Future<void> saveToMemory(String content, {String? model}) async {
    try {
      await _memoryRepository.saveToMemory(content, model: model);
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(error: 'Failed to save memory: $e');
    }
  }

  Future<void> renameThread(String threadId, String newTitle) async {
    try {
      await _repository.renameThread(threadId, newTitle);
      await loadThreads();
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(error: 'Failed to rename chat: $e');
    }
  }

  Future<void> togglePinThread(String threadId) async {
    try {
      await _repository.togglePinThread(threadId);
      await loadThreads();
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(error: 'Failed to pin/unpin chat: $e');
    }
  }

  Future<void> toggleArchiveThread(String threadId) async {
    try {
      await _repository.toggleArchiveThread(threadId);
      await loadThreads();
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(error: 'Failed to archive/unarchive chat: $e');
    }
  }

  Future<void> deleteThread(String threadId) async {
    try {
      await _repository.deleteThread(threadId);
      if (state.threadId == threadId) {
        startNewChat();
      }
      await loadThreads();
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(error: 'Failed to delete chat: $e');
    }
  }

  Future<void> deleteAllChats() async {
    try {
      await _repository.deleteAllThreads();
      startNewChat();
      await loadThreads();
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(error: 'Failed to delete all chats: $e');
    }
  }

  Future<String?> duplicateThread(String threadId) async {
    try {
      final newId = await _repository.duplicateThread(threadId);
      await loadThreads();
      return newId;
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(error: 'Failed to duplicate chat: $e');
      return null;
    }
  }

  Future<String?> shareThread(String threadId) async {
    try {
      final shareId = await _repository.shareThread(threadId);
      return shareId;
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(error: 'Failed to share chat: $e');
      return null;
    }
  }

  Future<void> _consumeChatStream(Stream<Map<String, dynamic>> stream) async {
    final completer = Completer<void>();
    _activeStreamCompleter = completer;
    _activeStreamSubscription = stream.listen(
      (event) {
        if (!_generationCancelled) {
          _handleStreamEvent(event);
        }
      },
      onError: (Object error, StackTrace stackTrace) {
        if (!completer.isCompleted) {
          completer.completeError(error, stackTrace);
        }
      },
      onDone: () {
        if (!completer.isCompleted) {
          completer.complete();
        }
      },
      cancelOnError: true,
    );
    try {
      await completer.future;
    } finally {
      await _activeStreamSubscription?.cancel();
      _activeStreamSubscription = null;
      _activeStreamCompleter = null;
    }
  }

  /// Cancels the active streaming response and clears the loading state.
  void stopGeneration() {
    if (!state.isLoading) return;
    _generationCancelled = true;
    WebViewSearchEngine.instance.cancelActive();
    unawaited(_activeStreamSubscription?.cancel());
    if (_activeStreamCompleter != null &&
        !_activeStreamCompleter!.isCompleted) {
      _activeStreamCompleter!.complete();
    }
    if (state.messages.isNotEmpty) {
      final last = state.messages.last;
      final activity = last.activity
          .map((step) => step.status == ActivityStepStatus.running
              ? step.copyWith(status: ActivityStepStatus.complete)
              : step)
          .toList();
      _updateLastMessage(
        content: last.content == 'Thinking...' ? '' : null,
        isStreaming: false,
        activeTool: null,
        activity: activity,
      );
    }
    state = state.copyWith(isLoading: false);
    _currentRequestStartTime = null;
  }
}
