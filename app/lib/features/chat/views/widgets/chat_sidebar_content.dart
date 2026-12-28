// ignore_for_file: invalid_use_of_protected_member

part of 'chat_sidebar.dart';

extension _ChatSidebarStateExtraPart on _ChatSidebarState {
  void _goSafe(BuildContext context, String location) {
    final router = GoRouter.maybeOf(context);
    if (router != null) {
      router.go(location);
    }
  }

  Widget _buildSidebarContentActual(BuildContext context) {
    final workspaceMode = ref.watch(workspaceModeProvider);
    final isCodeRail = workspaceMode == WorkspaceMode.code;
    final activeChatProvider =
        isCodeRail ? codeChatViewModelProvider : chatViewModelProvider;
    final (threadId, pastThreads, isLoadingThreads) = ref.watch(
      activeChatProvider.select(
        (s) => (s.threadId, s.pastThreads, s.isLoadingThreads),
      ),
    );
    final state = ChatState(
      threadId: threadId,
      pastThreads: pastThreads,
      isLoadingThreads: isLoadingThreads,
    );
    final viewModel = ref.read(activeChatProvider.notifier);
    final modelSelection = ref.watch(modelSelectionProvider);
    final kevCount = ref.watch(activeKevCountProvider);
    final ingestionQueue = ref.watch(ingestionQueueProvider);
    final isSidebarOpen = widget.isSidebarOpen;
    return AnimatedContainer(
      duration: const Duration(milliseconds: 250),
      curve: Curves.easeInOut,
      width: isSidebarOpen ? (widget.isMobile ? double.infinity : 260) : 64,
      color:
          Theme.of(context).extension<AppThemeExtension>()!.sidebarBackground,
      child: ClipRect(
        child: Stack(
          children: [
            Positioned(
              top: 0,
              bottom: 0,
              left: 0,
              width: 64,
              child: AnimatedOpacity(
                opacity: isSidebarOpen ? 0.0 : 1.0,
                duration: const Duration(milliseconds: 150),
                child: IgnorePointer(
                  ignoring: isSidebarOpen,
                  child: _buildNarrowUI(context, viewModel),
                ),
              ),
            ),
            Positioned(
              top: 0,
              bottom: 0,
              left: 0,
              right: widget.isMobile ? 0 : null,
              width: widget.isMobile ? null : 260,
              child: AnimatedOpacity(
                opacity: isSidebarOpen ? 1.0 : 0.0,
                duration: const Duration(milliseconds: 250),
                child: IgnorePointer(
                  ignoring: !isSidebarOpen,
                  child: Container(
                    width: widget.isMobile ? double.infinity : 260,
                    padding: EdgeInsets.only(
                        top: widget.isMobile ? 48 : 20,
                        bottom: 20,
                        left: 20,
                        right: 20),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        SizedBox(
                          height: 32,
                          width: double.infinity,
                          child: widget.isMobile
                              ? Row(
                                  mainAxisAlignment:
                                      MainAxisAlignment.spaceBetween,
                                  crossAxisAlignment: CrossAxisAlignment.center,
                                  children: [
                                    const Text(
                                      'Veraxi',
                                      style: TextStyle(
                                        color: Colors.white,
                                        fontSize: 18,
                                        fontWeight: FontWeight.w600,
                                      ),
                                    ),
                                    Tooltip(
                                      message: 'Close menu',
                                      child: Material(
                                        color: Colors.transparent,
                                        child: InkWell(
                                          borderRadius:
                                              BorderRadius.circular(8),
                                          onTap: () =>
                                              Navigator.of(context).pop(),
                                          child: const SizedBox(
                                            width: 32,
                                            height: 32,
                                            child: Center(
                                              child: Icon(
                                                Icons.close,
                                                color: Color(0xFFB4B4B4),
                                                size: 20,
                                              ),
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  ],
                                )
                              : Row(
                                  mainAxisAlignment: MainAxisAlignment.start,
                                  crossAxisAlignment: CrossAxisAlignment.center,
                                  children: [
                                    Tooltip(
                                      message: ref.watch(sidebarStateProvider)
                                          ? 'Close sidebar'
                                          : 'Open sidebar',
                                      child: Material(
                                        color: Colors.transparent,
                                        child: InkWell(
                                          borderRadius:
                                              BorderRadius.circular(6),
                                          onTap: () {
                                            final notifier = ref.read(
                                                sidebarStateProvider.notifier);
                                            notifier.state = !notifier.state;
                                          },
                                          child: SizedBox(
                                            width: 24,
                                            height: 24,
                                            child: Center(
                                              child: _buildSidebarToggleIcon(),
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                    const SizedBox(width: 10),
                                    const Text(
                                      'Veraxi',
                                      style: TextStyle(
                                        color: Colors.white,
                                        fontSize: 18,
                                        fontWeight: FontWeight.w600,
                                      ),
                                    ),
                                  ],
                                ),
                        ),
                        if (!widget.isMobile) ...[
                          const SizedBox(height: 14),
                          _buildModeSwitcher(context, workspaceMode, kevCount),
                        ],
                        const SizedBox(height: 14),
                        if (isCodeRail) ...[
                          _buildCodeNavRow(
                            icon: Icons.library_books_outlined,
                            label: 'Knowledge Hub',
                            selected: widget.isKnowledgeHubRoute,
                            onTap: () => _goSafe(context, '/knowledge-hub'),
                          ),
                          const SizedBox(height: 4),
                          _buildCodeNavRow(
                            icon: Icons.shield_outlined,
                            label: 'Security',
                            selected: !widget.isKnowledgeHubRoute &&
                                ref.watch(codeSubViewProvider) ==
                                    CodeSubView.vulnIntel,
                            onTap: () {
                              ref.read(codeSubViewProvider.notifier).state =
                                  CodeSubView.vulnIntel;
                              _goSafe(context, '/chat');
                            },
                          ),
                          if (widget.isKnowledgeHubRoute &&
                              ingestionQueue.isNotEmpty) ...[
                            const SizedBox(height: 12),
                            _buildIngestionQueueSidebarSection(ingestionQueue),
                          ],
                          const SizedBox(height: 10),
                          Divider(
                              color: Theme.of(context)
                                  .extension<AppThemeExtension>()!
                                  .borderColor,
                              height: 1),
                          const SizedBox(height: 12),
                        ],
                        if (workspaceMode == WorkspaceMode.chat &&
                            !widget.isKnowledgeHubRoute)
                          PinnedModelsWidget(
                            pinnedModels: modelSelection.pinnedModels.toList(),
                            selectedModel: modelSelection.selectedModel,
                            onModelSelected: (model, provider) {
                              ref
                                  .read(modelSelectionProvider.notifier)
                                  .selectModel(model, provider: provider);
                            },
                            onModelUnpinned: (model) {
                              ref
                                  .read(modelSelectionProvider.notifier)
                                  .unpinModel(model);
                            },
                          ),
                        if (!isCodeRail)
                          Material(
                            color: Colors.transparent,
                            child: InkWell(
                              borderRadius: BorderRadius.circular(8),
                              onTap: () {
                                ref.read(workspaceModeProvider.notifier).state =
                                    WorkspaceMode.chat;
                                viewModel.openAllProjectsDashboard();
                                _goSafe(context, '/chat');
                              },
                              child: Padding(
                                padding: const EdgeInsets.symmetric(
                                    horizontal: 8, vertical: 8),
                                child: Row(
                                  children: [
                                    Icon(Icons.folder_outlined,
                                        color: Theme.of(context)
                                            .extension<AppThemeExtension>()!
                                            .iconColor,
                                        size: 18),
                                    const SizedBox(width: 12),
                                    const Expanded(
                                      child: Text(
                                        'Projects',
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          color: Color(0xFFE0E0E0),
                                          fontSize: 14,
                                          fontWeight: FontWeight.w500,
                                        ),
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          ),
                        if (workspaceMode == WorkspaceMode.chat &&
                            !widget.isKnowledgeHubRoute) ...[
                          const SizedBox(height: 4),
                          Material(
                            color: Colors.transparent,
                            child: InkWell(
                              borderRadius: BorderRadius.circular(8),
                              onTap: () {
                                ref
                                    .read(codeSelectedSourcesProvider.notifier)
                                    .state = const CodeSelectedSources();
                                viewModel.startNewChat();
                                _goSafe(context, '/chat');
                                if (widget.isMobile) {
                                  Navigator.of(context).pop();
                                }
                              },
                              child: Padding(
                                padding: const EdgeInsets.symmetric(
                                    horizontal: 8, vertical: 8),
                                child: Row(
                                  children: [
                                    Icon(Icons.edit_square,
                                        color: Theme.of(context)
                                            .extension<AppThemeExtension>()!
                                            .iconColor,
                                        size: 18),
                                    const SizedBox(width: 12),
                                    const Expanded(
                                      child: Text(
                                        'New chat',
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          color: Color(0xFFE0E0E0),
                                          fontSize: 14,
                                          fontWeight: FontWeight.w500,
                                        ),
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          ),
                        ],
                        const SizedBox(height: 4),
                        if (!isCodeRail)
                          Material(
                            color: Colors.transparent,
                            child: InkWell(
                              borderRadius: BorderRadius.circular(8),
                              onTap: () {
                                _goSafe(context, '/knowledge-hub');
                              },
                              child: Container(
                                decoration: BoxDecoration(
                                  color: widget.isKnowledgeHubRoute
                                      ? const Color(0xFF26262A)
                                      : Colors.transparent,
                                  borderRadius: BorderRadius.circular(8),
                                ),
                                padding: const EdgeInsets.symmetric(
                                    horizontal: 8, vertical: 8),
                                child: Row(
                                  children: [
                                    Icon(Icons.library_books_outlined,
                                        color: widget.isKnowledgeHubRoute
                                            ? Colors.white
                                            : Theme.of(context)
                                                .extension<AppThemeExtension>()!
                                                .iconColor,
                                        size: 18),
                                    const SizedBox(width: 12),
                                    Expanded(
                                      child: Text(
                                        'Knowledge Hub',
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          color: widget.isKnowledgeHubRoute
                                              ? Colors.white
                                              : const Color(0xFFE0E0E0),
                                          fontSize: 14,
                                          fontWeight: widget.isKnowledgeHubRoute
                                              ? FontWeight.w600
                                              : FontWeight.w500,
                                        ),
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          ),
                        const SizedBox(height: 12),
                        if (isCodeRail) ...[
                          Expanded(
                            child: _buildCodeSidebarSection(
                                context, state, viewModel),
                          ),
                        ] else ...[
                          if (widget.isKnowledgeHubRoute &&
                              ingestionQueue.isNotEmpty)
                            _buildIngestionQueueSidebarSection(ingestionQueue),
                          InkWell(
                            onTap: () => setState(
                                () => _chatsExpanded = !_chatsExpanded),
                            child: Row(
                              children: [
                                Text('Chats',
                                    style: TextStyle(
                                        color: Theme.of(context)
                                            .extension<AppThemeExtension>()!
                                            .textTertiary,
                                        fontSize: 12,
                                        fontWeight: FontWeight.w600)),
                                const SizedBox(width: 4),
                                Icon(
                                    _chatsExpanded
                                        ? Icons.keyboard_arrow_down
                                        : Icons.keyboard_arrow_right,
                                    color: Theme.of(context)
                                        .extension<AppThemeExtension>()!
                                        .textTertiary,
                                    size: 16),
                              ],
                            ),
                          ),
                          const SizedBox(height: 6),
                          Expanded(
                            child: !_chatsExpanded
                                ? const SizedBox.shrink()
                                : Builder(
                                    builder: (context) {
                                      if (state.isLoadingThreads) {
                                        return Center(
                                          child: Padding(
                                            padding: EdgeInsets.only(top: 24.0),
                                            child: CupertinoActivityIndicator(
                                                radius: 10),
                                          ),
                                        );
                                      }

                                      final timelineChats = state.pastThreads
                                          .where((t) =>
                                              t['is_archived'] != true &&
                                              t['workspace_mode'] != 'code')
                                          .toList();
                                      if (timelineChats.isEmpty) {
                                        return Padding(
                                          padding: const EdgeInsets.only(
                                              left: 8.0, top: 4.0),
                                          child: Text(
                                            'No conversations yet',
                                            style: TextStyle(
                                              color: Theme.of(context)
                                                  .extension<
                                                      AppThemeExtension>()!
                                                  .textTertiary,
                                              fontSize: 12,
                                            ),
                                          ),
                                        );
                                      }

                                      final orderedChats = [
                                        ...timelineChats.where(
                                            (t) => t['is_pinned'] == true),
                                        ...timelineChats.where(
                                            (t) => t['is_pinned'] != true),
                                      ];
                                      return ListView.builder(
                                        padding: EdgeInsets.zero,
                                        itemCount: orderedChats.length,
                                        itemBuilder: (context, index) =>
                                            _buildThreadRow(
                                          context,
                                          orderedChats[index],
                                          state,
                                          viewModel,
                                        ),
                                      );
                                    },
                                  ),
                          ),
                        ],
                        const SizedBox(height: 16),
                        Row(
                          children: [
                            ProfileMenuButton(
                              onDeleteAllChats: () =>
                                  viewModel.deleteAllChats(),
                            ),
                            SizedBox(width: 12),
                            Expanded(
                              child: Text(
                                resolveDisplayName(),
                                style: TextStyle(
                                  color: Colors.white,
                                  fontSize: 14,
                                  fontWeight: FontWeight.w500,
                                ),
                                overflow: TextOverflow.ellipsis,
                              ),
                            ),
                          ],
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _RepoGroupRow extends StatefulWidget {
  final IndexedRepoItem repo;
  final List<Map<String, dynamic>> threads;
  final bool selected;
  final bool initiallyExpanded;
  final String? selectedThreadId;
  final VoidCallback onSelectRepo;
  final VoidCallback onNewThread;
  final ValueChanged<String>? onMenuAction;
  final ValueChanged<String> onSelectThread;

  const _RepoGroupRow({
    super.key,
    required this.repo,
    required this.threads,
    required this.selected,
    this.initiallyExpanded = false,
    required this.selectedThreadId,
    required this.onSelectRepo,
    required this.onNewThread,
    this.onMenuAction,
    required this.onSelectThread,
  });

  @override
  State<_RepoGroupRow> createState() => _RepoGroupRowState();
}

class _RepoGroupRowState extends State<_RepoGroupRow> {
  late bool _expanded;
  bool _showAll = false;
  bool _hovered = false;

  @override
  void initState() {
    super.initState();
    _expanded = widget.initiallyExpanded;
  }

  Widget _buildThreadRow(Map<String, dynamic> thread) {
    final threadId = thread['thread_id'] as String? ?? '';
    final isSelected = widget.selectedThreadId == threadId;
    final timeLabel = compactThreadAge(thread);
    final activityTime = parseThreadActivityTime(thread);
    final row = InkWell(
      borderRadius: BorderRadius.circular(6),
      onTap: () => widget.onSelectThread(threadId),
      child: Container(
        height: 30,
        padding: const EdgeInsets.symmetric(horizontal: 10),
        decoration: BoxDecoration(
          color: isSelected ? const Color(0xFF1C1F26) : Colors.transparent,
          borderRadius: BorderRadius.circular(6),
        ),
        child: Row(
          children: [
            Expanded(
              child: Text(
                resolveSidebarThreadTitle(thread),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  color: isSelected
                      ? const Color(0xFFF4F4F5)
                      : const Color(0xFFD4D4D8),
                  fontSize: 12.5,
                  fontWeight: isSelected ? FontWeight.w500 : FontWeight.w400,
                ),
              ),
            ),
            if (timeLabel.isNotEmpty) ...[
              const SizedBox(width: 8),
              Text(
                timeLabel,
                style:
                    const TextStyle(color: Color(0xFF71717A), fontSize: 10.5),
              ),
            ],
          ],
        ),
      ),
    );
    if (activityTime == null) return row;
    return Tooltip(
      message: formatAbsoluteThreadTime(activityTime),
      waitDuration: const Duration(milliseconds: 500),
      child: row,
    );
  }

  @override
  Widget build(BuildContext context) {
    final visibleThreads =
        _showAll ? widget.threads : widget.threads.take(5).toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        MouseRegion(
          onEnter: (_) => setState(() => _hovered = true),
          onExit: (_) => setState(() => _hovered = false),
          child: InkWell(
            borderRadius: BorderRadius.circular(6),
            onTap: () {
              widget.onSelectRepo();
              setState(() => _expanded = !_expanded);
            },
            child: Container(
              height: 24,
              padding: const EdgeInsets.symmetric(horizontal: 6),
              decoration: BoxDecoration(
                color: _hovered || widget.selected
                    ? const Color(0xFF16181D)
                    : Colors.transparent,
                borderRadius: BorderRadius.circular(6),
              ),
              child: Row(
                children: [
                  Icon(
                    Icons.folder_outlined,
                    size: 13,
                    color: widget.selected
                        ? const Color(0xFFE4E4E7)
                        : const Color(0xFFA1A1AA),
                  ),
                  const SizedBox(width: 7),
                  Expanded(
                    child: Text(
                      widget.repo.displayName,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        color: widget.selected
                            ? const Color(0xFFE4E4E7)
                            : const Color(0xFFA1A1AA),
                        fontSize: 12,
                        fontWeight: FontWeight.w500,
                      ),
                    ),
                  ),
                  if (_hovered || widget.selected) ...[
                    if (widget.onMenuAction != null)
                      SizedBox(
                        width: 20,
                        height: 20,
                        child: PopupMenuButton<String>(
                          icon: const Icon(
                            Icons.more_vert,
                            size: 14,
                            color: Color(0xFFA1A1AA),
                          ),
                          color: Theme.of(context)
                              .extension<AppThemeExtension>()!
                              .cardBackground,
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(8),
                          ),
                          padding: EdgeInsets.zero,
                          itemBuilder: (_) => const [
                            PopupMenuItem<String>(
                              value: 'Re-index',
                              child: Text('Re-index',
                                  style: TextStyle(
                                      color: Color(0xFFE4E4E7), fontSize: 13)),
                            ),
                            PopupMenuItem<String>(
                              value: 'Open in Knowledge Hub',
                              child: Text('Open in Knowledge Hub',
                                  style: TextStyle(
                                      color: Color(0xFFE4E4E7), fontSize: 13)),
                            ),
                            PopupMenuItem<String>(
                              value: 'Remove',
                              child: Text('Remove',
                                  style: TextStyle(
                                      color: Colors.red, fontSize: 13)),
                            ),
                          ],
                          onSelected: widget.onMenuAction!,
                        ),
                      ),
                    Tooltip(
                      message: 'New Code thread in this repo',
                      child: InkWell(
                        borderRadius: BorderRadius.circular(4),
                        onTap: widget.onNewThread,
                        child: const Padding(
                          padding: EdgeInsets.all(2),
                          child: Icon(
                            Icons.add,
                            size: 14,
                            color: Color(0xFFE4E4E7),
                          ),
                        ),
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
        if (_expanded) ...[
          for (final thread in visibleThreads)
            Padding(
              padding: const EdgeInsets.only(left: 6),
              child: _buildThreadRow(thread),
            ),
          if (widget.threads.length > 5 && !_showAll)
            InkWell(
              borderRadius: BorderRadius.circular(6),
              onTap: () => setState(() => _showAll = true),
              child: Padding(
                padding:
                    const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
                child: Text(
                  'See all (${widget.threads.length})',
                  style:
                      const TextStyle(color: Color(0xFF71717A), fontSize: 11.5),
                ),
              ),
            ),
        ],
      ],
    );
  }
}
