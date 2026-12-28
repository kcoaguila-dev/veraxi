import 'package:flutter/services.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter/scheduler.dart';
import 'package:veraxi_app/core/providers/workspace_mode_provider.dart';
import 'package:veraxi_app/core/sidebar_provider.dart';
import 'package:veraxi_app/features/knowledge_hub/views/widgets/code_workbench_view.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_animate/flutter_animate.dart';

import 'package:veraxi_app/features/chat/view_models/auto_compact.dart';
import 'package:veraxi_app/features/chat/view_models/chat_history_provider.dart';
import 'package:veraxi_app/features/chat/view_models/chat_view_model.dart';
import 'package:veraxi_app/features/chat/view_models/code_chat_view_model.dart';
import 'package:veraxi_app/features/chat/view_models/token_usage.dart';
import 'package:veraxi_app/features/chat/views/widgets/token_usage_ring.dart';
import 'package:veraxi_app/features/chat/views/widgets/compaction_sheet.dart';
import 'package:veraxi_app/features/chat/views/widgets/mid_thread_model_switch_notice.dart';
import 'package:veraxi_app/features/chat/views/widgets/acp_permission_banner.dart';
import 'package:veraxi_app/features/chat/views/widgets/chat_input.dart';
import 'package:veraxi_app/features/chat/views/widgets/code_sources_popover.dart';
import 'package:veraxi_app/features/chat/views/widgets/conversation_column.dart';
import 'package:veraxi_app/features/chat/views/widgets/chat_empty_state.dart';
import 'package:veraxi_app/features/chat/views/widgets/chat_sidebar.dart';
import 'package:veraxi_app/features/chat/views/widgets/chat_message_list_item.dart';
import 'package:veraxi_app/features/chat/views/widgets/project_dashboard_view.dart';
import 'package:veraxi_app/features/chat/views/widgets/all_projects_dashboard_view.dart';
import 'package:veraxi_app/core/models/model_thinking_capability.dart';
import 'package:veraxi_app/core/providers/model_catalog_provider.dart';
import 'package:veraxi_app/core/providers/model_selection_provider.dart';
import 'package:veraxi_app/core/providers/thinking_level_provider.dart';
import 'package:veraxi_app/core/widgets/desktop_sidebar_shell.dart';
import 'package:veraxi_app/core/widgets/mobile_bottom_nav_capsule.dart';
import 'package:veraxi_app/core/widgets/model_selector_menu.dart';
import 'package:veraxi_app/core/widgets/provider_icon.dart';
import 'package:veraxi_app/core/widgets/thinking_level_selector.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:veraxi_app/features/chat/view_models/audio_player_service.dart';

import 'package:veraxi_app/core/theme_extension.dart';
import 'package:veraxi_app/features/chat/views/widgets/sources_sidebar.dart';
import 'package:veraxi_app/core/widgets/profile_menu_button.dart';
import 'package:veraxi_app/features/chat/view_models/code_artifact_provider.dart';
import 'package:veraxi_app/features/chat/views/widgets/code_artifact_panel.dart';
import 'package:veraxi_app/features/chat/view_models/sandbox_drawer_view_model.dart';
import 'package:veraxi_app/features/chat/view_models/sandbox_toggle_view_model.dart';
import 'package:veraxi_app/core/providers/active_sources_provider.dart';
import 'package:veraxi_app/features/chat/views/widgets/sandbox_drawer.dart';
import 'package:veraxi_app/features/chat/views/widgets/selection_edge_auto_scroll.dart';
import 'package:veraxi_app/features/chat/views/widgets/code_review_drawer.dart';
part 'chat_screen_controls.dart';
part 'chat_screen_scaffold.dart';

class ChatScreen extends ConsumerStatefulWidget {
  const ChatScreen({super.key});

  @override
  ConsumerState<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends ConsumerState<ChatScreen> {
  static const _scrollThreadIdKey = 'last_active_thread_scroll_thread_id';
  static const _scrollOffsetKey = 'last_active_thread_scroll_offset';
  static const _scrollAtBottomKey = 'last_active_thread_scroll_at_bottom';

  final GlobalKey<ScaffoldState> _scaffoldKey = GlobalKey<ScaffoldState>();

  final ScrollController _scrollController = ScrollController();

  String _selectedModel = 'Select a model';
  final Set<String> _pinnedModels = {};
  bool _isScrolledUp = false;
  bool _pendingHistoryScrollRestore = false;
  bool _historyScrollRestoreScheduled = false;
  String? _savedScrollThreadId;
  double? _savedScrollOffset;
  bool _savedScrollAtBottom = true;
  double? _lastPersistedPixels;
  bool? _lastPersistedAtBottom;

  /// Artifacts the panel has already auto-opened (or the user manually
  /// closed): auto-open fires at most once per artifact occurrence.
  final Set<String> _autoOpenSuppressedKeys = {};

  void _onScroll() {
    if (!_scrollController.hasClients || _pendingHistoryScrollRestore) return;
    final position = _scrollController.position;
    _syncScrolledUp(position);
    _persistScrollPosition(position);
  }

  void _persistScrollPosition(ScrollMetrics metrics) {
    if (_pendingHistoryScrollRestore) return;
    final threadId = ref.read(chatViewModelProvider).threadId;
    if (threadId == null || threadId.isEmpty) return;

    final atBottom = (metrics.maxScrollExtent - metrics.pixels) <= 24.0;
    _savedScrollThreadId = threadId;
    _savedScrollOffset = metrics.pixels;
    _savedScrollAtBottom = atBottom;

    final movedEnough = _lastPersistedPixels == null ||
        (metrics.pixels - _lastPersistedPixels!).abs() >= 16.0;
    if (!movedEnough && _lastPersistedAtBottom == atBottom) return;

    _lastPersistedPixels = metrics.pixels;
    _lastPersistedAtBottom = atBottom;
    SharedPreferences.getInstance().then((prefs) {
      prefs.setString(_scrollThreadIdKey, threadId);
      prefs.setDouble(_scrollOffsetKey, metrics.pixels);
      prefs.setBool(_scrollAtBottomKey, atBottom);
    });
  }

  void _clearSavedScrollPosition() {
    _savedScrollThreadId = null;
    _savedScrollOffset = null;
    _savedScrollAtBottom = true;
    _lastPersistedPixels = null;
    _lastPersistedAtBottom = null;
    SharedPreferences.getInstance().then((prefs) {
      prefs.remove(_scrollThreadIdKey);
      prefs.remove(_scrollOffsetKey);
      prefs.remove(_scrollAtBottomKey);
    });
  }

  bool _isMetricsScrolledUp(ScrollMetrics metrics) =>
      metrics.maxScrollExtent > 0 &&
      (metrics.maxScrollExtent - metrics.pixels) > 400;

  /// Per-thread Ask-mode gate (re-arms after a "Not now" only when
  /// the context grows meaningfully) + re-entry guard for Auto runs.
  final AutoCompactGate _autoCompactGate = AutoCompactGate();
  bool _autoCompactBusy = false;

  void _openCompaction(BuildContext context, ChatViewModel viewModel) {
    showCompactionSheet(
      context,
      onPreview: () => viewModel.previewCompaction(
          model: _selectedModel == 'Select a model' ? null : _selectedModel),
      onApply: (summary) => viewModel.applyCompaction(
          summary: summary,
          model: _selectedModel == 'Select a model' ? null : _selectedModel),
      onClearToolResults: () => viewModel.clearOldToolResults(
          model: _selectedModel == 'Select a model' ? null : _selectedModel),
    );
  }

  /// Turn-end auto-compact check: runs when a response finishes,
  /// never mid-generation. Ask mode prompts and opens the same
  /// review sheet as manual compaction; Auto mode runs the same
  /// fail-closed pipeline unattended (Stage 0 pruning first) and
  /// always leaves a notice. Failures change nothing.
  Future<void> _maybeAutoCompact(ChatViewModel viewModel) async {
    if (_autoCompactBusy || !mounted) return;
    final mode = viewModel.autoCompactMode;
    if (mode == AutoCompactMode.off) return;
    final state = ref.read(chatViewModelProvider);
    if (state.isLoading || state.threadId == null) return;
    final summary = summarizeTokenUsage(state.messages);
    if (summary == null || !_autoCompactGate.shouldFire(summary)) return;
    if (mode == AutoCompactMode.ask) {
      await _askAutoCompact(viewModel, summary);
    } else {
      await _runAutoCompact(viewModel, summary, state.threadId!);
    }
  }

  Future<void> _askAutoCompact(
      ChatViewModel viewModel, TokenUsageSummary summary) async {
    final fraction = summary.contextFraction;
    final title = fraction != null
        ? 'Context is ${(fraction * 100).round()}% full'
        : 'This conversation is getting long';
    final body = fraction != null
        ? 'Compacting summarizes earlier messages to free context. '
            'Nothing changes until you review and approve the summary.'
        : 'About ${formatTokenCountFull(summary.contextTokens ?? 0)} tokens '
            'so far (estimated). Compacting summarizes earlier messages '
            'to free context — nothing changes until you review and '
            'approve the summary.';
    final choice = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: Text(title),
        content: Text(body),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialogContext).pop('off'),
            child: const Text('Turn off'),
          ),
          TextButton(
            onPressed: () => Navigator.of(dialogContext).pop('skip'),
            child: const Text('Not now'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(dialogContext).pop('review'),
            child: const Text('Review & compact'),
          ),
        ],
      ),
    );
    if (!mounted) return;
    switch (choice) {
      case 'review':
        _openCompaction(context, viewModel);
      case 'off':
        await viewModel.setAutoCompactMode(AutoCompactMode.off);
        _showAutoCompactNotice(
            'Auto-compact is off. You can turn it back on from the token usage sheet.');
      default:
        // 'skip' or a dismissed dialog: don't ask again until the
        // context grows past the re-arm delta.
        _autoCompactGate.skip(summary);
    }
  }

  void _setAutoCompactBusy(bool busy) {
    if (!mounted) {
      _autoCompactBusy = busy;
      return;
    }
    setState(() {
      _autoCompactBusy = busy;
    });
  }

  bool _canContinueAutoCompact(String targetThreadId) {
    if (!mounted) return false;
    final current = ref.read(chatViewModelProvider);
    return current.threadId == targetThreadId && !current.isLoading;
  }

  TokenUsageSummary? _postStage0Summary(
      TokenUsageSummary prior, Map<String, dynamic>? stage0Result) {
    final postTokens = stage0Result?['tokens_after_estimate'];
    if (postTokens is int) {
      return TokenUsageSummary(
        contextTokens: postTokens,
        contextWindowTokens: prior.contextWindowTokens,
        lastPromptTokens: postTokens,
        lastCompletionTokens: prior.lastCompletionTokens,
        lastTotalTokens: prior.lastTotalTokens,
        lastEstimatedCostUsd: prior.lastEstimatedCostUsd,
        sessionPromptTokens: prior.sessionPromptTokens,
        sessionCompletionTokens: prior.sessionCompletionTokens,
        sessionTotalTokens: prior.sessionTotalTokens,
        sessionEstimatedCostUsd: prior.sessionEstimatedCostUsd,
        hasSessionCost: prior.hasSessionCost,
        responseCount: prior.responseCount,
        isEstimated: prior.isEstimated,
      );
    }
    return summarizeTokenUsage(ref.read(chatViewModelProvider).messages);
  }

  Future<Map<String, dynamic>?> _tryStage0Clear(
      ChatViewModel viewModel, String targetThreadId, String? model) async {
    try {
      return await viewModel.clearOldToolResults(
          threadId: targetThreadId, model: model);
    } catch (_) {
      // Stage 0 is best-effort; summarisation below is the gate.
      return null;
    }
  }

  Future<void> _runAutoCompact(ChatViewModel viewModel,
      TokenUsageSummary summary, String targetThreadId) async {
    _setAutoCompactBusy(true);
    final model = _selectedModel == 'Select a model' ? null : _selectedModel;
    var stage0Cleared = false;
    try {
      // Stage 0 first: clearing old tool results is deterministic
      // and may free enough on its own — summarise only if not.
      final stage0Result =
          await _tryStage0Clear(viewModel, targetThreadId, model);
      stage0Cleared = stage0Result != null;
      if (!_canContinueAutoCompact(targetThreadId)) return;
      final afterStage0 = _postStage0Summary(summary, stage0Result);
      if (afterStage0 != null && !autoCompactDue(afterStage0)) {
        _autoCompactGate.reset();
        _showAutoCompactNotice(
            'Freed context by clearing old tool results — no summary needed.');
        return;
      }
      final preview = await viewModel.previewCompaction(
          threadId: targetThreadId, model: model);
      if (!_canContinueAutoCompact(targetThreadId)) return;
      await viewModel.applyCompaction(
          threadId: targetThreadId,
          summary: preview['summary'] as String,
          model: model);
      _autoCompactGate.reset();
      final before = formatTokenCountFull(summary.contextTokens ?? 0);
      final afterTokens = preview['tokens_after_estimate'];
      final after =
          afterTokens is int ? formatTokenCountFull(afterTokens) : 'less';
      _showAutoCompactNotice(
          'Conversation compacted automatically (~$before → ~$after tokens). '
          'Tap the divider in the chat to read the summary.');
    } catch (_) {
      // Report Stage 0 accurately if tool results were cleared before failure.
      _showAutoCompactNotice(
        stage0Cleared
            ? 'Cleared old tool results to free context; full summary was skipped.'
            : 'Auto-compact could not run — your context is unchanged.',
      );
    } finally {
      _setAutoCompactBusy(false);
    }
  }

  void _showAutoCompactNotice(String message) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(message),
        behavior: SnackBarBehavior.floating,
        duration: const Duration(seconds: 6),
      ),
    );
  }

  void _maybeWarnMidThreadModelSwitch(String previousModel, String nextModel) {
    maybeWarnMidThreadModelSwitch(
      context: context,
      mounted: mounted,
      previousModel: previousModel,
      nextModel: nextModel,
      usageSummary:
          summarizeTokenUsage(ref.read(chatViewModelProvider).messages),
      onCompact: () {
        if (!mounted) return;
        _openCompaction(context, ref.read(chatViewModelProvider.notifier));
      },
    );
  }

  void _syncScrolledUp(ScrollMetrics metrics) {
    if (_pendingHistoryScrollRestore) return;
    final isUp = _isMetricsScrolledUp(metrics);
    if (isUp == _isScrolledUp) return;
    if (WidgetsBinding.instance.schedulerPhase ==
        SchedulerPhase.persistentCallbacks) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted ||
            !_scrollController.hasClients ||
            _pendingHistoryScrollRestore) {
          return;
        }
        final currentUp = _isMetricsScrolledUp(_scrollController.position);
        if (currentUp != _isScrolledUp) {
          setState(() {
            _isScrolledUp = currentUp;
          });
        }
      });
    } else {
      setState(() {
        _isScrolledUp = isUp;
      });
    }
  }

  @override
  void initState() {
    super.initState();
    _pendingHistoryScrollRestore =
        ref.read(chatViewModelProvider).isLoadingHistory;
    _scrollController.addListener(_onScroll);
    _loadSavedModel();
  }

  Future<void> _loadSavedModel() async {
    final prefs = await SharedPreferences.getInstance();
    if (mounted && _lastPersistedPixels == null) {
      _savedScrollThreadId = prefs.getString(_scrollThreadIdKey);
      _savedScrollOffset = prefs.getDouble(_scrollOffsetKey);
      _savedScrollAtBottom = prefs.getBool(_scrollAtBottomKey) ?? true;
    }
    final savedModel = prefs.getString('selected_model');
    if (savedModel != null &&
        savedModel.isNotEmpty &&
        savedModel != 'Select a model' &&
        mounted) {
      setState(() {
        _selectedModel = savedModel;
      });
    }
  }

  @override
  void dispose() {
    _scrollController.removeListener(_onScroll);
    _scrollController.dispose();
    super.dispose();
  }

  /// Closes the artifact panel, remembering the artifact so auto-open
  /// does not immediately reopen what the user just closed.
  void _closeArtifactPanel() {
    final open = ref.read(openCodeArtifactProvider);
    if (open != null) {
      _autoOpenSuppressedKeys.add(autoOpenArtifactKey(open));
    }
    ref.read(openCodeArtifactProvider.notifier).state = null;
    ref.read(artifactPanelExpandedProvider.notifier).state = false;
  }

  void _scrollToBottom({bool animate = true}) {
    if (!_scrollController.hasClients) return;
    final target = _scrollController.position.maxScrollExtent;
    if (animate) {
      _scrollController.animateTo(
        target,
        duration: const Duration(milliseconds: 250),
        curve: Curves.easeOut,
      );
    } else {
      _scrollController.jumpTo(target);
    }
  }

  bool _applyRestoredScrollJump(String? threadId) {
    final position = _scrollController.position;
    final maxExtent = position.maxScrollExtent;
    final hasSavedOffset = threadId != null &&
        threadId == _savedScrollThreadId &&
        !_savedScrollAtBottom &&
        _savedScrollOffset != null;
    final target =
        hasSavedOffset ? _savedScrollOffset!.clamp(0.0, maxExtent) : maxExtent;
    if ((position.pixels - target).abs() <= 0.5) return false;
    _scrollController.jumpTo(target);
    return true;
  }

  void _scheduleHistoryScrollRestore(String? threadId) {
    if (_historyScrollRestoreScheduled) return;
    _historyScrollRestoreScheduled = true;
    _settleHistoryScroll(threadId, remainingPasses: 4);
  }

  void _settleHistoryScroll(String? threadId, {required int remainingPasses}) {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (!_scrollController.hasClients) {
        setState(() {
          _pendingHistoryScrollRestore = false;
          _historyScrollRestoreScheduled = false;
        });
        return;
      }
      final moved = _applyRestoredScrollJump(threadId);
      if (moved && remainingPasses > 1) {
        SchedulerBinding.instance.ensureVisualUpdate();
        _settleHistoryScroll(threadId, remainingPasses: remainingPasses - 1);
        return;
      }
      setState(() {
        _isScrolledUp = _isMetricsScrolledUp(_scrollController.position);
        _pendingHistoryScrollRestore = false;
        _historyScrollRestoreScheduled = false;
      });
      _persistScrollPosition(_scrollController.position);
    });
  }

  bool _shouldAutoScrollOnMessagesChange(
      List<ChatMessage>? previous, List<ChatMessage> next) {
    if (previous == null || previous.isEmpty) {
      return next.last.isStreaming;
    }
    return next.last.isStreaming ||
        previous.last.isStreaming ||
        next.length > previous.length;
  }

  @override
  Widget build(BuildContext context) => _buildChatScreenScaffold(context);
}
