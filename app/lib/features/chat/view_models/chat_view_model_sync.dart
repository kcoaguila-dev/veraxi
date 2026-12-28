// ignore_for_file: invalid_use_of_protected_member, invalid_use_of_visible_for_testing_member

part of 'chat_view_model.dart';

extension ChatViewModelSync on ChatViewModel {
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
}
