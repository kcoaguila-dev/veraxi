// ignore_for_file: invalid_use_of_protected_member
part of 'chat_sidebar.dart';

extension _ChatSidebarCodeSection on _ChatSidebarState {
  Widget _buildModeSwitcher(
    BuildContext context,
    WorkspaceMode mode,
    int kevCount,
  ) {
    final isChat = mode == WorkspaceMode.chat;
    final isCode = mode == WorkspaceMode.code;

    return Container(
      height: 34,
      padding: const EdgeInsets.all(3),
      decoration: BoxDecoration(
        color: const Color(0xFF111113),
        borderRadius: BorderRadius.circular(9),
        border: Border.all(color: const Color(0xFF2B2B2E)),
      ),
      child: Row(
        children: [
          Expanded(
            child: _modeSegment(
              label: 'Chat',
              icon: Icons.chat_bubble_outline,
              active: isChat,
              showDot: false,
              onTap: () {
                ref.read(workspaceModeProvider.notifier).state =
                    WorkspaceMode.chat;
                if (widget.isKnowledgeHubRoute) {
                  _goSafe(context, '/chat');
                }
              },
            ),
          ),
          Expanded(
            child: _modeSegment(
              label: 'Code',
              icon: Icons.code,
              active: isCode,
              showDot: kevCount > 0 && !isCode,
              onTap: () {
                ref.read(workspaceModeProvider.notifier).state =
                    WorkspaceMode.code;
                ref.read(codeSubViewProvider.notifier).state =
                    CodeSubView.codeChat;
                if (widget.isKnowledgeHubRoute) {
                  _goSafe(context, '/chat');
                }
              },
            ),
          ),
        ],
      ),
    );
  }

  Widget _modeSegment({
    required String label,
    required IconData icon,
    required bool active,
    required bool showDot,
    required VoidCallback onTap,
  }) {
    return Material(
      color: Colors.transparent,
      child: InkWell(
        borderRadius: BorderRadius.circular(7),
        onTap: onTap,
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 160),
          curve: Curves.easeOut,
          decoration: BoxDecoration(
            color: active ? const Color(0xFF27272B) : Colors.transparent,
            borderRadius: BorderRadius.circular(7),
            border: active
                ? Border.all(color: const Color(0xFF3A3A40), width: 0.8)
                : null,
          ),
          child: Stack(
            alignment: Alignment.center,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Icon(
                    icon,
                    size: 14,
                    color: active ? Colors.white : const Color(0xFF9CA3AF),
                  ),
                  const SizedBox(width: 6),
                  Text(
                    label,
                    style: TextStyle(
                      color: active ? Colors.white : const Color(0xFFA1A1AA),
                      fontSize: 12.5,
                      fontWeight: active ? FontWeight.w600 : FontWeight.w500,
                    ),
                  ),
                ],
              ),
              if (showDot)
                Positioned(
                  right: 10,
                  child: Container(
                    width: 6,
                    height: 6,
                    decoration: const BoxDecoration(
                      color: Color(0xFFEF4444),
                      shape: BoxShape.circle,
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }

  /// Nav row used by the Code Mode rail, matching Chat Mode row thickness.
  Widget _buildCodeNavRow({
    required IconData icon,
    required String label,
    required VoidCallback onTap,
    bool selected = false,
  }) {
    return Material(
      color: Colors.transparent,
      child: InkWell(
        borderRadius: BorderRadius.circular(8),
        onTap: onTap,
        child: Container(
          decoration: BoxDecoration(
            color: selected ? const Color(0xFF26262A) : Colors.transparent,
            borderRadius: BorderRadius.circular(8),
          ),
          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
          child: Row(
            children: [
              Icon(
                icon,
                size: 18,
                color: selected
                    ? Colors.white
                    : Theme.of(context)
                        .extension<AppThemeExtension>()!
                        .iconColor,
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Text(
                  label,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    color: selected ? Colors.white : const Color(0xFFE0E0E0),
                    fontSize: 14,
                    fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  /// Code threads (from the shared thread list) scoped to [repoKey].
  List<Map<String, dynamic>> _codeThreadsForRepo(
    ChatState state,
    String repoKey,
  ) {
    return state.pastThreads
        .where((t) =>
            t['workspace_mode'] == 'code' &&
            t['repo_key'] == repoKey &&
            t['is_archived'] != true)
        .toList();
  }

  void _hydrateSelectedSourcesFromThread(Map<String, dynamic> threadData) {
    final raw = threadData['selected_sources'];
    if (raw is! Map) {
      ref.read(codeSelectedSourcesProvider.notifier).state =
          const CodeSelectedSources();
      return;
    }
    final repoKeys = <String>{
      if (raw['repo_keys'] is List)
        for (final r in raw['repo_keys'] as List)
          if (r != null && r.toString().isNotEmpty) r.toString(),
      if (raw['repo_key'] != null && raw['repo_key'].toString().isNotEmpty)
        raw['repo_key'].toString(),
    };
    final docIds = <String>{
      if (raw['doc_ids'] is List)
        for (final d in raw['doc_ids'] as List)
          if (d != null && d.toString().isNotEmpty) d.toString(),
      if (raw['source_ids'] is List)
        for (final d in raw['source_ids'] as List)
          if (d != null && d.toString().isNotEmpty) d.toString(),
      if (raw['source_id'] != null && raw['source_id'].toString().isNotEmpty)
        raw['source_id'].toString(),
    };
    ref.read(codeSelectedSourcesProvider.notifier).state =
        CodeSelectedSources(repoKeys: repoKeys, docIds: docIds);
  }

  /// Code threads without a matching indexed repo (Scratchpad threads).
  List<Map<String, dynamic>> _scratchpadCodeThreads(
    ChatState state,
    List<IndexedRepoItem> indexedRepos,
  ) {
    final indexedKeys = {for (final r in indexedRepos) r.repoKey};
    return state.pastThreads
        .where((t) =>
            t['workspace_mode'] == 'code' &&
            t['is_archived'] != true &&
            (t['repo_key'] == null || !indexedKeys.contains(t['repo_key'])))
        .toList();
  }

  void _startScratchpadCodeThread() {
    final viewModel = ref.read(codeChatViewModelProvider.notifier);
    ref.read(selectedIndexedRepoProvider.notifier).state = null;
    final sources = ref.read(codeSelectedSourcesProvider);
    ref.read(codeSelectedSourcesProvider.notifier).state =
        sources.copyWith(repoKeys: const {});
    ref.read(workspaceModeProvider.notifier).state = WorkspaceMode.code;
    ref.read(codeSubViewProvider.notifier).state = CodeSubView.codeChat;
    viewModel.startNewChat();
    _goSafe(context, '/chat');
  }

  void _startCodeThreadForRepo(IndexedRepoItem repo) {
    final viewModel = ref.read(codeChatViewModelProvider.notifier);
    ref.read(selectedIndexedRepoProvider.notifier).state = repo.repoKey;
    ref.read(codeSelectedSourcesProvider.notifier).state =
        CodeSelectedSources(repoKeys: {repo.repoKey});
    ref.read(workspaceModeProvider.notifier).state = WorkspaceMode.code;
    ref.read(codeSubViewProvider.notifier).state = CodeSubView.codeChat;
    viewModel.startNewChat();
    _goSafe(context, '/chat');
  }

  void _handleRepoMenuAction(String action, IndexedRepoItem repo) {
    if (action == 'Re-index') {
      // No repo-level re-index action is reachable from the chat
      // feature (import_lint forbids the knowledge_hub view model);
      // Repo X-Ray owns the live Re-index button, so route there with
      // this repo selected.
      ref.read(selectedIndexedRepoProvider.notifier).state = repo.repoKey;
      ref.read(codeSubViewProvider.notifier).state = CodeSubView.repoXray;
      _goSafe(context, '/chat');
    } else if (action == 'Open in Knowledge Hub') {
      ref.read(selectedIndexedRepoProvider.notifier).state = repo.repoKey;
      _goSafe(context, '/knowledge-hub');
    } else if (action == 'Remove') {
      // Local removal from the sidebar list only — there is no
      // un-index endpoint wired into this surface yet.
      ref.read(indexedReposProvider.notifier).state = ref
          .read(indexedReposProvider)
          .where((r) => r.repoKey != repo.repoKey)
          .toList();
      if (ref.read(selectedIndexedRepoProvider) == repo.repoKey) {
        ref.read(selectedIndexedRepoProvider.notifier).state = null;
      }
    }
  }

  Widget _buildCodeSidebarSection(
    BuildContext context,
    ChatState state,
    ChatViewModel viewModel,
  ) {
    final indexedRepos = ref.watch(indexedReposProvider);
    final selectedRepo = ref.watch(selectedIndexedRepoProvider);
    final scratchpadThreads = _scratchpadCodeThreads(state, indexedRepos);

    final visibleRepos = _codeProjectsFilterActive
        ? indexedRepos
            .where((r) => _codeThreadsForRepo(state, r.repoKey).isNotEmpty)
            .toList()
        : indexedRepos;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            const Text(
              'Projects',
              style: TextStyle(
                color: Color(0xFF71717A),
                fontSize: 11,
                fontWeight: FontWeight.w600,
                letterSpacing: 0.4,
              ),
            ),
            const Spacer(),
            Tooltip(
              message: _codeProjectsFilterActive
                  ? 'Show all repos'
                  : 'Show only repos with Code threads',
              child: InkWell(
                borderRadius: BorderRadius.circular(5),
                onTap: () => setState(() =>
                    _codeProjectsFilterActive = !_codeProjectsFilterActive),
                child: Padding(
                  padding: const EdgeInsets.all(3),
                  child: Icon(
                    Icons.filter_list,
                    size: 14,
                    color: _codeProjectsFilterActive
                        ? Colors.white
                        : const Color(0xFF71717A),
                  ),
                ),
              ),
            ),
            const SizedBox(width: 4),
            Tooltip(
              message: 'Add Repo',
              child: InkWell(
                borderRadius: BorderRadius.circular(5),
                onTap: () {
                  ref.read(codeSubViewProvider.notifier).state =
                      CodeSubView.repoXray;
                  _goSafe(context, '/chat');
                },
                child: const Padding(
                  padding: EdgeInsets.all(3),
                  child: Icon(
                    Icons.create_new_folder_outlined,
                    size: 14,
                    color: Color(0xFF71717A),
                  ),
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 8),
        Expanded(
          child: ListView(
            padding: EdgeInsets.zero,
            children: [
              if (visibleRepos.isEmpty)
                Align(
                  alignment: Alignment.topLeft,
                  child: Material(
                    color: Colors.transparent,
                    child: InkWell(
                      borderRadius: BorderRadius.circular(7),
                      onTap: () => showConnectRepoDialog(context),
                      child: const Padding(
                        padding:
                            EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              'No repos indexed yet',
                              style: TextStyle(
                                  color: Color(0xFF71717A), fontSize: 12),
                            ),
                            SizedBox(height: 2),
                            Text(
                              '+ Connect a repo →',
                              style: TextStyle(
                                  color: Color(0xFF34D399), fontSize: 11),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                )
              else
                for (final repo in visibleRepos) ...[
                  _RepoGroupRow(
                    key: ValueKey(repo.repoKey),
                    repo: repo,
                    threads: _codeThreadsForRepo(state, repo.repoKey),
                    selected: selectedRepo == repo.repoKey,
                    initiallyExpanded: selectedRepo == repo.repoKey ||
                        (visibleRepos.length == 1 && scratchpadThreads.isEmpty),
                    selectedThreadId: state.threadId,
                    onSelectRepo: () {
                      ref.read(selectedIndexedRepoProvider.notifier).state =
                          repo.repoKey;
                      ref.read(codeSubViewProvider.notifier).state =
                          CodeSubView.codeChat;
                      _goSafe(context, '/chat');
                    },
                    onNewThread: () => _startCodeThreadForRepo(repo),
                    onMenuAction: (action) =>
                        _handleRepoMenuAction(action, repo),
                    onSelectThread: (threadId) {
                      ref.read(selectedIndexedRepoProvider.notifier).state =
                          repo.repoKey;
                      ref.read(codeSubViewProvider.notifier).state =
                          CodeSubView.codeChat;
                      viewModel.selectThread(threadId);
                      _goSafe(context, '/chat');
                      if (widget.isMobile) {
                        Navigator.of(context).pop();
                      }
                    },
                  ),
                  const SizedBox(height: 6),
                ],
              const SizedBox(height: 12),
              _buildCodeConversationsSection(
                context: context,
                threads: scratchpadThreads,
                selectedThreadId: state.threadId,
                viewModel: viewModel,
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildCodeConversationsSection({
    required BuildContext context,
    required List<Map<String, dynamic>> threads,
    required String? selectedThreadId,
    required ChatViewModel viewModel,
  }) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 2, vertical: 2),
          child: Row(
            children: [
              const Expanded(
                child: Text(
                  'Conversations',
                  style: TextStyle(
                    color: Color(0xFF8E8E93),
                    fontSize: 11.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              IconButton(
                key: const Key('code-conversations-new-button'),
                tooltip: 'New conversation',
                icon: const Icon(Icons.add, size: 15),
                color: const Color(0xFF8E8E93),
                padding: EdgeInsets.zero,
                constraints: const BoxConstraints(minWidth: 24, minHeight: 24),
                onPressed: _startScratchpadCodeThread,
              ),
            ],
          ),
        ),
        const SizedBox(height: 2),
        if (threads.isEmpty)
          const Padding(
            padding: EdgeInsets.symmetric(horizontal: 6, vertical: 4),
            child: Text(
              'No conversations yet',
              style: TextStyle(color: Color(0xFF71717A), fontSize: 11.5),
            ),
          )
        else
          for (final thread in threads)
            _buildCodeConversationRow(
              context: context,
              thread: thread,
              isSelected: selectedThreadId != null &&
                  selectedThreadId == thread['thread_id'],
              onTap: () => _selectCodeConversation(context, thread, viewModel),
            ),
      ],
    );
  }

  void _selectCodeConversation(
    BuildContext context,
    Map<String, dynamic> thread,
    ChatViewModel viewModel,
  ) {
    final threadId = thread['thread_id'] as String?;
    if (threadId == null || threadId.isEmpty) return;
    ref.read(selectedIndexedRepoProvider.notifier).state = null;
    ref.read(codeSubViewProvider.notifier).state = CodeSubView.codeChat;
    viewModel.selectThread(threadId);
    _goSafe(context, '/chat');
    if (widget.isMobile) {
      Navigator.of(context).pop();
    }
  }

  Widget _buildCodeConversationRow({
    required BuildContext context,
    required Map<String, dynamic> thread,
    required bool isSelected,
    required VoidCallback onTap,
  }) {
    final title = (thread['title'] as String?)?.trim();
    final label = (title == null || title.isEmpty) ? 'New conversation' : title;
    final age = compactThreadAge(thread);
    final activityTime = parseThreadActivityTime(thread);
    final row = InkWell(
      borderRadius: BorderRadius.circular(6),
      onTap: onTap,
      child: Container(
        margin: const EdgeInsets.symmetric(vertical: 1),
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
        decoration: BoxDecoration(
          color: isSelected ? const Color(0xFF1C1F26) : Colors.transparent,
          borderRadius: BorderRadius.circular(6),
        ),
        child: Row(
          children: [
            Expanded(
              child: Text(
                label,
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
            if (age.isNotEmpty) ...[
              const SizedBox(width: 8),
              Text(
                age,
                style: const TextStyle(
                  color: Color(0xFF71717A),
                  fontSize: 10.5,
                ),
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

  Widget _buildIngestionQueueSidebarSection(List<IngestionQueueItem> queue) {
    final item = queue.first;
    final pct = (item.progress * 100).clamp(0, 100).round();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text(
          'INGESTION QUEUE',
          style: TextStyle(
            color: Color(0xFF8E8E93),
            fontSize: 11,
            fontWeight: FontWeight.w600,
            letterSpacing: 0.6,
          ),
        ),
        const SizedBox(height: 8),
        Container(
          padding: const EdgeInsets.all(10),
          decoration: BoxDecoration(
            color: const Color(0xFF1F1F23),
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: const Color(0xFF2E2E34)),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                item.source,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  color: Color(0xFFF4F4F5),
                  fontSize: 12,
                  fontWeight: FontWeight.w500,
                ),
              ),
              const SizedBox(height: 3),
              Text(
                pct > 0 ? '${item.stage} · $pct%' : item.stage,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  color: Color(0xFF34D399),
                  fontSize: 10.5,
                ),
              ),
              const SizedBox(height: 6),
              ClipRRect(
                borderRadius: BorderRadius.circular(2),
                child: LinearProgressIndicator(
                  value: item.progress > 0 ? item.progress : null,
                  minHeight: 4,
                  backgroundColor: const Color(0xFF2A2A2F),
                  valueColor:
                      const AlwaysStoppedAnimation<Color>(Color(0xFF10B981)),
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        const Divider(color: Color(0xFF262629), height: 1),
        const SizedBox(height: 12),
      ],
    );
  }
}
