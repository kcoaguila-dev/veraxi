// ignore_for_file: invalid_use_of_protected_member

part of 'chat_screen.dart';

extension _ChatScreenStateScaffold on _ChatScreenState {
  Widget _buildChatScreenScaffold(BuildContext context) {
    final state = ref.watch(
      chatViewModelProvider.select(
        (s) => (
          hasMessages: s.messages.isNotEmpty,
          threadId: s.threadId,
          showProjectDashboard: s.showProjectDashboard,
          showAllProjectsDashboard: s.showAllProjectsDashboard,
          isTemporary: s.isTemporary,
          isLoadingHistory: s.isLoadingHistory,
          error: s.error,
          showTelemetry: s.showTelemetry,
          activeProjectName: s.activeProjectName,
        ),
      ),
    );
    final isSidebarOpen = ref.watch(sidebarStateProvider);
    final openArtifact = ref.watch(openCodeArtifactProvider);
    final sandboxEnabled = ref.watch(sandboxToggleViewModelProvider).enabled;
    final panelExpanded = ref.watch(artifactPanelExpandedProvider);
    final viewModel = ref.read(chatViewModelProvider.notifier);
    final theme = Theme.of(context);
    final ext = theme.extension<AppThemeExtension>()!;

    ref.listen<String?>(
      chatViewModelProvider.select((s) => s.threadId),
      (previous, next) {
        if (previous != next) {
          _autoCompactGate.reset();
          if (_isScrolledUp) {
            setState(() {
              _isScrolledUp = false;
            });
          }
          if (next == null ||
              (previous != null && previous != next) ||
              (_savedScrollThreadId != null && next != _savedScrollThreadId)) {
            _clearSavedScrollPosition();
          }
        }
      },
    );

    ref.listen<(bool, bool)>(
      chatViewModelProvider
          .select((s) => (s.isLoadingHistory, s.messages.isEmpty)),
      (previous, next) {
        final (isLoadingHistory, isEmpty) = next;
        if (isLoadingHistory) {
          _pendingHistoryScrollRestore = true;
          _historyScrollRestoreScheduled = false;
        } else if (isEmpty) {
          _pendingHistoryScrollRestore = false;
          _historyScrollRestoreScheduled = false;
        }
      },
    );

    // Auto-compact is evaluated only at a turn boundary: when a
    // response finishes generating, never mid-stream.
    ref.listen<bool>(
      chatViewModelProvider.select((s) => s.isLoading),
      (previous, next) {
        if (previous == true && next == false) {
          WidgetsBinding.instance.addPostFrameCallback((_) {
            _maybeAutoCompact(viewModel);
          });
        }
      },
    );

    ref.listen<List<ChatMessage>>(
      chatViewModelProvider.select((s) => s.messages),
      (previous, next) {
        if (next.isEmpty && _isScrolledUp) {
          setState(() {
            _isScrolledUp = false;
          });
        }
        // Feed sandbox tool events into the Terminal & Diff drawer.
        // ChatViewModel's SSE handler is private and message-bound, so
        // the drawer is fed from chat state here (its view model
        // de-duplicates by tool-event id); raw sandbox_stdout /
        // sandbox_stderr / approval_required SSE events can later be
        // bridged through SandboxDrawerViewModel.handleSandboxEvent.
        if (next.isNotEmpty) {
          ref
              .read(sandboxDrawerViewModelProvider.notifier)
              .ingestToolEvents(next.last.toolEvents);
        }
        // An open code panel belongs to the previous conversation; close
        // it when the chat is emptied (new chat / thread switch to empty).
        if (next.isEmpty && ref.read(openCodeArtifactProvider) != null) {
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted) {
              ref.read(openCodeArtifactProvider.notifier).state = null;
            }
          });
        }
        // Claude-style: a newly generated previewable artifact (slides,
        // HTML, SVG, Mermaid, …) opens the panel on its own, once per
        // artifact — a manual close is recorded in the suppressed set
        // by _closeArtifactPanel and never overridden.
        if (previous != null && ref.read(openCodeArtifactProvider) == null) {
          final candidate = findNewPreviewableArtifact(
            previous: previous,
            next: next,
            threadId: ref.read(chatViewModelProvider).threadId,
            suppressedKeys: _autoOpenSuppressedKeys,
          );
          if (candidate != null) {
            _autoOpenSuppressedKeys.add(autoOpenArtifactKey(candidate));
            WidgetsBinding.instance.addPostFrameCallback((_) {
              if (mounted && ref.read(openCodeArtifactProvider) == null) {
                ref.read(openCodeArtifactProvider.notifier).state = candidate;
              }
            });
          }
        }
        if (!_pendingHistoryScrollRestore &&
            !_isScrolledUp &&
            next.isNotEmpty &&
            _shouldAutoScrollOnMessagesChange(previous, next)) {
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted && !_isScrolledUp && !_pendingHistoryScrollRestore) {
              _scrollToBottom(animate: false);
            }
          });
        }
      },
    );

    if (_pendingHistoryScrollRestore &&
        !state.isLoadingHistory &&
        state.hasMessages) {
      _scheduleHistoryScrollRestore(state.threadId);
    }

    ref.listen(audioPlayerServiceProvider, (previous, next) {
      if (next.errorMessage != null) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(next.errorMessage!),
            backgroundColor: Colors.red.shade900,
            behavior: SnackBarBehavior.floating,
          ),
        );
        ref.read(audioPlayerServiceProvider.notifier).clearErrorMessage();
      }
    });

    ref.listen<ModelSelectionState>(modelSelectionProvider, (_, next) {
      if (next.selectedModel != _selectedModel &&
          next.selectedModel != 'Select a model') {
        setState(() => _selectedModel = next.selectedModel);
      }
    });

    final workspaceMode = ref.watch(workspaceModeProvider);
    final activeReview = ref.watch(activeReviewSessionProvider);

    return CallbackShortcuts(
      bindings: <ShortcutActivator, VoidCallback>{
        const SingleActivator(LogicalKeyboardKey.digit1, meta: true): () {
          ref.read(workspaceModeProvider.notifier).state = WorkspaceMode.chat;
        },
        const SingleActivator(LogicalKeyboardKey.digit1, control: true): () {
          ref.read(workspaceModeProvider.notifier).state = WorkspaceMode.chat;
        },
        const SingleActivator(LogicalKeyboardKey.digit2, meta: true): () {
          ref.read(workspaceModeProvider.notifier).state = WorkspaceMode.code;
        },
        const SingleActivator(LogicalKeyboardKey.digit2, control: true): () {
          ref.read(workspaceModeProvider.notifier).state = WorkspaceMode.code;
        },
      },
      child: Focus(
        autofocus: true,
        child: Scaffold(
          key: _scaffoldKey, // Add a key to access the scaffold
          onDrawerChanged: (isOpened) {
            if (isOpened) {
              final isCodeMode =
                  ref.read(workspaceModeProvider) == WorkspaceMode.code;
              ref
                  .read((isCodeMode
                          ? codeChatViewModelProvider
                          : chatViewModelProvider)
                      .notifier)
                  .syncThreadsIfChanged();
            }
          },
          backgroundColor: theme.scaffoldBackgroundColor,
          bottomNavigationBar: (MediaQuery.sizeOf(context).width < 800 &&
                  MediaQuery.viewInsetsOf(context).bottom == 0)
              ? MobileBottomNavCapsule(
                  activeTab: workspaceMode == WorkspaceMode.code
                      ? MobileWorkspaceTab.code
                      : state.showAllProjectsDashboard
                          ? MobileWorkspaceTab.projects
                          : MobileWorkspaceTab.chat,
                  onSelectTab: (tab) {
                    switch (tab) {
                      case MobileWorkspaceTab.chat:
                        ref.read(workspaceModeProvider.notifier).state =
                            WorkspaceMode.chat;
                        if (state.showAllProjectsDashboard ||
                            state.showProjectDashboard) {
                          viewModel.exitProject();
                        }
                      case MobileWorkspaceTab.projects:
                        ref.read(workspaceModeProvider.notifier).state =
                            WorkspaceMode.chat;
                        viewModel.openAllProjectsDashboard();
                      case MobileWorkspaceTab.code:
                        ref.read(workspaceModeProvider.notifier).state =
                            WorkspaceMode.code;
                      case MobileWorkspaceTab.knowledge:
                        context.go('/knowledge-hub');
                    }
                  },
                )
              : null,
          drawer: Builder(builder: (context) {
            return SizedBox(
              width: MediaQuery.sizeOf(context).width,
              child: Drawer(
                backgroundColor: const Color(0xFF171717),
                shape: const RoundedRectangleBorder(
                    borderRadius: BorderRadius.zero),
                child: const ChatSidebar(isSidebarOpen: true, isMobile: true),
              ),
            );
          }),
          endDrawer: Consumer(
            builder: (context, ref, child) {
              final sources = ref.watch(activeSourcesProvider);
              final showTelemetry = ref.watch(
                chatViewModelProvider.select((s) => s.showTelemetry),
              );
              return SourcesSidebar(
                sources: sources,
                showTelemetry: showTelemetry,
              );
            },
          ),
          body: LayoutBuilder(
            builder: (context, constraints) {
              final isMobile = constraints.maxWidth < 800;
              final workspace = LayoutBuilder(
                builder: (context, workspaceConstraints) {
                  final workspaceWidth = workspaceConstraints.maxWidth;
                  return Row(
                    children: [
                      Expanded(
                        child: IndexedStack(
                          index: workspaceMode == WorkspaceMode.chat ? 0 : 1,
                          children: [
                            Row(
                              children: [
                                Expanded(
                                  child: SafeArea(
                                    child: Stack(
                                      children: [
                                        // Main Content
                                        Column(
                                          children: [
                                            Expanded(
                                              child: state
                                                      .showAllProjectsDashboard
                                                  ? const AllProjectsDashboardView()
                                                  : state.showProjectDashboard
                                                      ? const ProjectDashboardView()
                                                      : state.isLoadingHistory
                                                          ? const Center(
                                                              child: SizedBox(
                                                                width: 24,
                                                                height: 24,
                                                                child:
                                                                    CircularProgressIndicator(
                                                                  strokeWidth:
                                                                      2.0,
                                                                  valueColor: AlwaysStoppedAnimation<
                                                                          Color>(
                                                                      Color(
                                                                          0xFF878787)),
                                                                ),
                                                              ),
                                                            )
                                                          : !state.hasMessages
                                                              ? _buildEmptyState(
                                                                  theme,
                                                                  ext,
                                                                  ref.read(
                                                                      chatViewModelProvider),
                                                                  viewModel,
                                                                  sandboxEnabled:
                                                                      sandboxEnabled)
                                                              : Opacity(
                                                                  opacity:
                                                                      _pendingHistoryScrollRestore
                                                                          ? 0.0
                                                                          : 1.0,
                                                                  child: NotificationListener<
                                                                      ScrollMetricsNotification>(
                                                                    onNotification:
                                                                        (notification) {
                                                                      _syncScrolledUp(
                                                                          notification
                                                                              .metrics);
                                                                      return false;
                                                                    },
                                                                    child:
                                                                        SelectionEdgeAutoScroll(
                                                                      controller:
                                                                          _scrollController,
                                                                      bottomEdgeInset:
                                                                          100.0,
                                                                      builder: (context,
                                                                              controller) =>
                                                                          Consumer(
                                                                        builder: (context,
                                                                            ref,
                                                                            _) {
                                                                          final messages =
                                                                              ref.watch(chatViewModelProvider.select((s) => s.messages));
                                                                          return ListView
                                                                              .builder(
                                                                            controller:
                                                                                controller,
                                                                            scrollCacheExtent:
                                                                                const ScrollCacheExtent.pixels(3000),
                                                                            padding: const EdgeInsets.only(
                                                                                left: 16,
                                                                                right: 16,
                                                                                top: 80,
                                                                                bottom: 140),
                                                                            itemCount:
                                                                                messages.length,
                                                                            itemBuilder:
                                                                                (context, index) {
                                                                              final msg = messages[index];
                                                                              return ChatMessageListItem(
                                                                                msg: msg,
                                                                                theme: theme,
                                                                                ext: ext,
                                                                                showTelemetry: state.showTelemetry,
                                                                                onFollowUpTap: (q) => _sendChatMessage(viewModel, q),
                                                                              );
                                                                            },
                                                                          );
                                                                        },
                                                                      ),
                                                                    ),
                                                                  ),
                                                                ),
                                            ),
                                          ],
                                        ),

                                        // Top Bar Background to prevent text overlap
                                        if (!state.showAllProjectsDashboard &&
                                            !state.showProjectDashboard) ...[
                                          Positioned(
                                            top: 0,
                                            left: 0,
                                            right: 0,
                                            height: 60,
                                            child: Container(
                                              decoration: BoxDecoration(
                                                gradient: LinearGradient(
                                                  begin: Alignment.topCenter,
                                                  end: Alignment.bottomCenter,
                                                  colors: [
                                                    theme
                                                        .scaffoldBackgroundColor,
                                                    theme
                                                        .scaffoldBackgroundColor
                                                        .withValues(alpha: 0.9),
                                                    theme
                                                        .scaffoldBackgroundColor
                                                        .withValues(alpha: 0.0),
                                                  ],
                                                  stops: const [0.6, 0.9, 1.0],
                                                ),
                                              ),
                                            ),
                                          ),

                                          // Top-right actions (both Desktop & Phone):
                                          // New chat / Temporary Chat on the left of the three-dots menu.
                                          Positioned(
                                            top: 12,
                                            right: 16,
                                            child: Row(
                                              mainAxisSize: MainAxisSize.min,
                                              children: [
                                                Tooltip(
                                                  message: state.hasMessages
                                                      ? 'New chat'
                                                      : state.isTemporary
                                                          ? 'Temporary Chat (Enabled)'
                                                          : 'Temporary Chat',
                                                  child: IconButton(
                                                    icon: Icon(
                                                      state.hasMessages
                                                          ? Icons.edit_square
                                                          : Icons.data_usage,
                                                      color: state.hasMessages
                                                          ? const Color(
                                                              0xFF878787)
                                                          : state.isTemporary
                                                              ? ext
                                                                  .primaryGradientStart
                                                              : const Color(
                                                                  0xFF878787),
                                                      size: 20,
                                                    ),
                                                    onPressed: state.hasMessages
                                                        ? viewModel.startNewChat
                                                        : viewModel
                                                            .toggleTemporaryChat,
                                                  ),
                                                ),
                                                if (state.threadId != null)
                                                  _buildThreadMoreMenu(
                                                    context,
                                                    ext,
                                                    viewModel,
                                                    ref.read(
                                                        chatViewModelProvider),
                                                  ),
                                              ],
                                            ),
                                          ),
                                        ],

                                        if (isMobile)
                                          Positioned(
                                            top: 10,
                                            left: 8,
                                            right: 64,
                                            child: Row(
                                              children: [
                                                IconButton(
                                                  icon: const Icon(
                                                    Icons.menu,
                                                    color: Color(0xFFB4B4B4),
                                                  ),
                                                  onPressed: () =>
                                                      Scaffold.of(context)
                                                          .openDrawer(),
                                                ),
                                                if (!state
                                                        .showAllProjectsDashboard &&
                                                    !state
                                                        .showProjectDashboard) ...[
                                                  const SizedBox(width: 4),
                                                  Flexible(
                                                    child:
                                                        _buildModelSelectorTrigger(
                                                      context,
                                                      topBar: true,
                                                    ),
                                                  ),
                                                ],
                                              ],
                                            ),
                                          ),

                                        // Gradient background at bottom behind input
                                        if (state.hasMessages)
                                          Positioned(
                                            bottom: 0,
                                            left: 0,
                                            right: 0,
                                            height: 140,
                                            child: Container(
                                              decoration: BoxDecoration(
                                                gradient: LinearGradient(
                                                  begin: Alignment.topCenter,
                                                  end: Alignment.bottomCenter,
                                                  colors: [
                                                    theme
                                                        .scaffoldBackgroundColor
                                                        .withValues(alpha: 0.0),
                                                    theme
                                                        .scaffoldBackgroundColor,
                                                  ],
                                                  stops: const [0.0, 0.3],
                                                ),
                                              ),
                                            ),
                                          ),

                                        // Floating scroll to bottom button
                                        if (_isScrolledUp && state.hasMessages)
                                          Positioned(
                                            bottom: 180,
                                            left: 0,
                                            right: 0,
                                            child: Center(
                                              child: GestureDetector(
                                                onTap: () {
                                                  _scrollToBottom();
                                                },
                                                child: Container(
                                                  width: 32,
                                                  height: 32,
                                                  decoration: BoxDecoration(
                                                    color:
                                                        const Color(0xFF2A2A2A),
                                                    shape: BoxShape.circle,
                                                    border: Border.all(
                                                        color: const Color(
                                                            0xFF3F3F3F)),
                                                    boxShadow: [
                                                      BoxShadow(
                                                        color: Colors.black
                                                            .withValues(
                                                                alpha: 0.2),
                                                        blurRadius: 4,
                                                        offset:
                                                            const Offset(0, 2),
                                                      )
                                                    ],
                                                  ),
                                                  child: const Icon(
                                                      Icons.arrow_downward,
                                                      color: Colors.white,
                                                      size: 16),
                                                ),
                                              ),
                                            ),
                                          ),

                                        // Floating Input Area at Bottom (only if messages exist)
                                        if (state.hasMessages)
                                          Positioned(
                                            bottom: isMobile ? 12 : 40,
                                            left: 0,
                                            right: 0,
                                            child: ConversationColumn(
                                              child: Consumer(
                                                builder: (context, ref, _) {
                                                  final usageSummary =
                                                      ref.watch(
                                                    chatViewModelProvider
                                                        .select(
                                                      (s) =>
                                                          summarizeTokenUsage(
                                                              s.messages),
                                                    ),
                                                  );
                                                  final isLoading = ref.watch(
                                                    chatViewModelProvider
                                                        .select(
                                                      (s) => s.isLoading,
                                                    ),
                                                  );
                                                  return Column(
                                                    mainAxisSize:
                                                        MainAxisSize.min,
                                                    crossAxisAlignment:
                                                        CrossAxisAlignment
                                                            .stretch,
                                                    children: [
                                                      if (sandboxEnabled) ...[
                                                        const SandboxDrawer(),
                                                        const SizedBox(
                                                            height: 8),
                                                      ],
                                                      if (viewModel
                                                                  .tokenUsageStyle ==
                                                              TokenUsageIndicatorStyle
                                                                  .bar &&
                                                          usageSummary !=
                                                              null) ...[
                                                        TokenUsageBar(
                                                          usage: usageSummary,
                                                          indicatorStyle: viewModel
                                                              .tokenUsageStyle,
                                                          onIndicatorStyleChanged:
                                                              viewModel
                                                                  .setTokenUsageStyle,
                                                          autoCompactMode:
                                                              viewModel
                                                                  .autoCompactMode,
                                                          onAutoCompactModeChanged:
                                                              viewModel
                                                                  .setAutoCompactMode,
                                                          onCompactPressed: () =>
                                                              _openCompaction(
                                                                  context,
                                                                  viewModel),
                                                        ),
                                                        const SizedBox(
                                                            height: 8),
                                                      ],
                                                      const AcpPermissionBanner(),
                                                      LayoutBuilder(
                                                        builder: (context,
                                                            constraints) {
                                                          final isCompact =
                                                              constraints
                                                                      .maxWidth <
                                                                  430;
                                                          return ChatInput(
                                                            usageSummary: viewModel
                                                                        .tokenUsageStyle ==
                                                                    TokenUsageIndicatorStyle
                                                                        .ring
                                                                ? usageSummary
                                                                : null,
                                                            tokenUsageStyle:
                                                                viewModel
                                                                    .tokenUsageStyle,
                                                            onTokenUsageStyleChanged:
                                                                viewModel
                                                                    .setTokenUsageStyle,
                                                            autoCompactMode:
                                                                viewModel
                                                                    .autoCompactMode,
                                                            onAutoCompactModeChanged:
                                                                viewModel
                                                                    .setAutoCompactMode,
                                                            onCompactPressed: () =>
                                                                _openCompaction(
                                                                    context,
                                                                    viewModel),
                                                            model: _selectedModel ==
                                                                    'Select a model'
                                                                ? null
                                                                : _selectedModel,
                                                            projectName: state
                                                                .activeProjectName,
                                                            isLoading: isLoading ||
                                                                _autoCompactBusy,
                                                            onStop: viewModel
                                                                .stopGeneration,
                                                            showToolsMenu:
                                                                false,
                                                            leadingFooterSlot:
                                                                _buildComposerFooterControls(
                                                              context,
                                                              compact:
                                                                  isCompact,
                                                            ),
                                                            trailingSlot:
                                                                CodeSourcesPill(
                                                              compact:
                                                                  isCompact,
                                                            ),
                                                            onSend: (text,
                                                                    {attachments}) =>
                                                                _sendChatMessage(
                                                              viewModel,
                                                              text,
                                                              attachments:
                                                                  attachments,
                                                            ),
                                                            errorText:
                                                                state.error,
                                                            onDismissError:
                                                                () => viewModel
                                                                    .clearError(),
                                                          );
                                                        },
                                                      ),
                                                    ],
                                                  );
                                                },
                                              ),
                                            ),
                                          ),

                                        // Footer Legal Text
                                        if (MediaQuery.of(context).size.width >
                                            600)
                                          Positioned(
                                            bottom: 16,
                                            left: 16,
                                            right: 16,
                                            child: Center(
                                              child: Text(
                                                'Veraxi v0.1.0 - Sovereign Intelligence. Privacy policy | Terms of service',
                                                textAlign: TextAlign.center,
                                                style: TextStyle(
                                                    color:
                                                        const Color(0xFF878787),
                                                    fontSize: 12),
                                              ),
                                            ),
                                          ),

                                        // Mobile: the code panel covers the chat full-screen
                                        // instead of splitting beside it.
                                        if (isMobile && openArtifact != null)
                                          Positioned.fill(
                                            child: CodeArtifactPanel(
                                              key: ValueKey(openArtifact),
                                              open: openArtifact,
                                              onClose: _closeArtifactPanel,
                                              onQuickAction: (prompt) =>
                                                  _sendChatMessage(
                                                viewModel,
                                                prompt,
                                              ),
                                            ),
                                          ),
                                        if (workspaceMode ==
                                                WorkspaceMode.chat &&
                                            activeReview != null &&
                                            constraints.maxWidth < 1200)
                                          Positioned.fill(
                                            child: GestureDetector(
                                              onTap: () => ref
                                                  .read(
                                                      activeReviewSessionProvider
                                                          .notifier)
                                                  .state = null,
                                              child: Container(
                                                color: Colors.black54,
                                                alignment:
                                                    Alignment.centerRight,
                                                child: GestureDetector(
                                                  onTap: () {},
                                                  child: SizedBox(
                                                    width: (constraints
                                                                .maxWidth *
                                                            0.92)
                                                        .clamp(320.0, 640.0),
                                                    child: CodeReviewDrawer(
                                                      key: ValueKey(
                                                          'review-sheet-${activeReview.sessionId}-${activeReview.turnId}'),
                                                      review: activeReview,
                                                    ),
                                                  ),
                                                ),
                                              ),
                                            ),
                                          ),
                                      ],
                                    ),
                                  ),
                                ),
                                // Desktop / web: code panel splits in on the right side,
                                // Claude-style, narrowing the chat column. The split is
                                // responsive — ~55% of the window, clamped so the slide
                                // viewer's thumbnail rail and 16:9 stage breathe — and
                                // the panel's expand toggle widens it further.
                                if (!isMobile && openArtifact != null)
                                  SizedBox(
                                    width: panelExpanded
                                        ? (constraints.maxWidth * 0.85)
                                            .clamp(520.0, 1400.0)
                                        : (constraints.maxWidth * 0.55)
                                            .clamp(520.0, 900.0),
                                    child: CodeArtifactPanel(
                                      key: ValueKey(openArtifact),
                                      open: openArtifact,
                                      onClose: _closeArtifactPanel,
                                      onQuickAction: (prompt) =>
                                          _sendChatMessage(
                                        viewModel,
                                        prompt,
                                      ),
                                    ),
                                  ),
                              ],
                            ),
                            SafeArea(
                              child: CodeWorkbenchView(
                                onOpenMobileSidebar: isMobile
                                    ? () =>
                                        _scaffoldKey.currentState?.openDrawer()
                                    : null,
                              ),
                            ),
                          ],
                        ),
                      ),
                      // Phase 5 review pane host (Chat Mode, wide
                      // layouts): a ~55% right split beside the chat /
                      // code IndexedStack. Code Mode hosts the drawer
                      // itself (split + narrow overlay) inside
                      // CodeWorkbenchView, so this host is gated to
                      // Chat Mode to avoid mounting it twice.
                      if (workspaceMode == WorkspaceMode.chat &&
                          activeReview != null &&
                          constraints.maxWidth >= 1200)
                        SizedBox(
                          width: computeReviewPaneWidth(
                            workspaceWidth,
                            ref.watch(reviewPaneWidthFractionProvider),
                          ),
                          child: CodeReviewDrawer(
                            key: ValueKey(
                                'review-${activeReview.sessionId}-${activeReview.turnId}'),
                            review: activeReview,
                            maxSplitWidth: workspaceWidth,
                          ),
                        ),
                    ],
                  );
                },
              );
              if (isMobile) return workspace;
              return DesktopSidebarShell(
                isSidebarOpen: isSidebarOpen,
                onOpenSidebar: () =>
                    ref.read(sidebarStateProvider.notifier).state = true,
                sidebar: const ChatSidebar(
                  isSidebarOpen: true,
                  isMobile: false,
                ),
                body: workspace,
              );
            },
          ),
        ),
      ),
    );
  }

  void _sendChatMessage(
    ChatViewModel viewModel,
    String text, {
    List<dynamic>? attachments,
  }) {
    final thinkingLevel = _effectiveThinkingLevel();
    final selectedSources = ref.read(codeSelectedSourcesProvider);
    final chatScope = buildChatSourceScope(
      sources: selectedSources,
      thinkingLevel: thinkingLevel,
    );
    viewModel.sendMessage(
      text,
      model: _selectedModel == 'Select a model' ? null : _selectedModel,
      attachments: attachments,
      codeScope: chatScope,
      thinkingLevel: thinkingLevel,
    );
  }

  String? _effectiveThinkingLevel() {
    final caps = ref.read(modelCapabilitiesProvider).valueOrNull ??
        const <String, ModelThinkingCapability>{};
    return resolveEffectiveThinkingLevel(
      modelName: _selectedModel,
      savedByModel: ref.read(thinkingLevelByModelProvider),
      capabilities: caps,
    );
  }
}
