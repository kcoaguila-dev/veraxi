// ignore_for_file: invalid_use_of_protected_member

part of 'chat_screen.dart';

extension _ChatScreenStatePart on _ChatScreenState {
  Widget _buildThreadMoreMenu(
    BuildContext context,
    AppThemeExtension ext,
    ChatViewModel viewModel,
    ChatState state,
  ) {
    final threadId = state.threadId!;

    Map<String, dynamic>? findCurrentThread() {
      final pastThreads = ref.read(chatHistoryProvider).pastThreads;
      return pastThreads.cast<Map<String, dynamic>?>().firstWhere(
            (t) => t?['id']?.toString() == threadId,
            orElse: () => null,
          );
    }

    return PopupMenuButton<String>(
      tooltip: 'Conversation options',
      color: ext.sidebarBackground,
      elevation: 10,
      offset: const Offset(0, 8),
      position: PopupMenuPosition.under,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(color: ext.borderColorStrong),
      ),
      icon: const Icon(
        Icons.more_vert,
        color: Color(0xFF878787),
        size: 20,
      ),
      onSelected: (value) async {
        switch (value) {
          case 'share':
            final shareId = await viewModel.shareThread(threadId);
            if (!context.mounted || shareId == null) return;
            final url = '${Uri.base.origin}/#/share/$shareId';
            await Clipboard.setData(ClipboardData(text: url));
            if (!context.mounted) return;
            ScaffoldMessenger.of(context).showSnackBar(
              const SnackBar(content: Text('Share link copied to clipboard')),
            );
          case 'pin':
            await viewModel.togglePinThread(threadId);
          case 'rename':
            final title =
                findCurrentThread()?['title']?.toString() ?? 'Conversation';
            final controller = TextEditingController(text: title);
            final newTitle = await showDialog<String>(
              context: context,
              builder: (dialogContext) => AlertDialog(
                backgroundColor: ext.cardBackground,
                title: const Text('Rename chat',
                    style: TextStyle(color: Colors.white, fontSize: 16)),
                content: TextField(
                  controller: controller,
                  autofocus: true,
                  style: const TextStyle(color: Colors.white),
                  decoration: const InputDecoration(
                    hintText: 'Conversation title',
                  ),
                  onSubmitted: (v) => Navigator.of(dialogContext).pop(v.trim()),
                ),
                actions: [
                  TextButton(
                    onPressed: () => Navigator.of(dialogContext).pop(),
                    child: const Text('Cancel'),
                  ),
                  FilledButton(
                    onPressed: () =>
                        Navigator.of(dialogContext).pop(controller.text.trim()),
                    child: const Text('Save'),
                  ),
                ],
              ),
            );
            controller.dispose();
            if (newTitle != null && newTitle.isNotEmpty) {
              await viewModel.renameThread(threadId, newTitle);
            }
          case 'duplicate':
            await viewModel.duplicateThread(threadId);
          case 'archive':
            await viewModel.toggleArchiveThread(threadId);
          case 'delete':
            await viewModel.deleteThread(threadId);
        }
      },
      itemBuilder: (menuContext) {
        final currentThread = findCurrentThread();
        final isPinned = currentThread?['is_pinned'] == true;
        final isArchived = currentThread?['is_archived'] == true;
        return [
          _buildThreadMenuItem('share', Icons.share_outlined, 'Share', ext),
          _buildThreadMenuItem(
            'pin',
            isPinned ? Icons.push_pin : Icons.push_pin_outlined,
            isPinned ? 'Unpin' : 'Pin',
            ext,
          ),
          _buildThreadMenuItem('rename', Icons.edit_outlined, 'Rename', ext),
          _buildThreadMenuItem(
              'duplicate', Icons.copy_outlined, 'Duplicate', ext),
          _buildThreadMenuItem(
            'archive',
            isArchived ? Icons.unarchive_outlined : Icons.archive_outlined,
            isArchived ? 'Unarchive' : 'Archive',
            ext,
          ),
          const PopupMenuDivider(height: 8),
          _buildThreadMenuItem(
            'delete',
            Icons.delete_outline,
            'Delete',
            ext,
            isDestructive: true,
          ),
        ];
      },
    );
  }

  PopupMenuItem<String> _buildThreadMenuItem(
    String value,
    IconData icon,
    String label,
    AppThemeExtension ext, {
    bool isDestructive = false,
  }) {
    final color = isDestructive ? const Color(0xFFEF4444) : Colors.white;
    return PopupMenuItem<String>(
      value: value,
      height: 36,
      child: Row(
        children: [
          Icon(
            icon,
            size: 16,
            color: isDestructive ? const Color(0xFFEF4444) : ext.iconColor,
          ),
          const SizedBox(width: 10),
          Text(
            label,
            style: TextStyle(color: color, fontSize: 13),
          ),
        ],
      ),
    );
  }

  Widget _buildComposerFooterControls(
    BuildContext context, {
    bool compact = false,
  }) {
    if (compact) return const SizedBox.shrink();
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        _buildModelSelectorTrigger(context, topBar: false),
        const SizedBox(width: 6),
        ThinkingLevelSelector(
          selectedModel: _selectedModel,
          openUpward: true,
        ),
      ],
    );
  }

  Widget _buildModelSelectorTrigger(
    BuildContext context, {
    required bool topBar,
  }) {
    final theme = Theme.of(context);
    final ext = theme.extension<AppThemeExtension>()!;
    final allProviderModels = ref.watch(providerModelsProvider);
    final catalog = ref.watch(modelCatalogProvider);
    String? currentProvider;
    String displayLabel = _selectedModel;
    if (_selectedModel != 'Select a model') {
      for (final entry in allProviderModels.entries) {
        if (entry.value.contains(_selectedModel)) {
          currentProvider = entry.key;
          break;
        }
      }
      if (topBar) {
        for (final p in catalog.providers.values) {
          for (final m in p.models) {
            if (m.id == _selectedModel && m.displayName.isNotEmpty) {
              displayLabel = m.displayName;
              break;
            }
          }
        }
      }
    }
    final badge = topBar
        ? compactThinkingBadgeLabel(ref, _selectedModel, fullLabel: true)
        : null;
    return ModelSelectorMenu(
      selectedModel: _selectedModel,
      pinnedModels: _pinnedModels.toList(),
      openUpward: !topBar,
      onModelSelected: (model) async {
        final previousModel = _selectedModel;
        setState(() {
          _selectedModel = model;
        });
        ref.read(modelSelectionProvider.notifier).selectModel(model);
        _maybeWarnMidThreadModelSwitch(previousModel, model);
        final prefs = await SharedPreferences.getInstance();
        await prefs.setString('selected_model', model);
      },
      onModelPinned: (model) {
        setState(() => _pinnedModels.add(model));
      },
      onModelUnpinned: (model) {
        setState(() => _pinnedModels.remove(model));
      },
      child: Padding(
        padding: EdgeInsets.symmetric(
          horizontal: topBar ? 8 : 4,
          vertical: topBar ? 6 : 4,
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (_selectedModel != 'Select a model') ...[
              currentProvider != null
                  ? buildProviderIcon(currentProvider)
                  : Icon(Icons.psychology_outlined,
                      size: topBar ? 16 : 14, color: ext.iconColor),
              const SizedBox(width: 6),
            ],
            Flexible(
              child: ConstrainedBox(
                constraints: BoxConstraints(maxWidth: topBar ? 210 : 130),
                child: Text(
                  displayLabel,
                  style: TextStyle(
                    color: theme.colorScheme.onSurface
                        .withValues(alpha: topBar ? 0.95 : 0.9),
                    fontSize: topBar ? 14 : 12,
                    fontWeight: FontWeight.w500,
                  ),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ),
            if (badge != null) ...[
              const SizedBox(width: 5),
              Text(
                badge,
                style: TextStyle(
                  color: ext.textTertiary,
                  fontSize: 13,
                  fontWeight: FontWeight.w400,
                ),
              ),
            ],
            const SizedBox(width: 3),
            Icon(
              Icons.keyboard_arrow_down,
              size: topBar ? 16 : 14,
              color: ext.iconColor,
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildEmptyState(ThemeData theme, AppThemeExtension ext,
      ChatState state, ChatViewModel viewModel,
      {bool sandboxEnabled = false}) {
    final isMobile = MediaQuery.sizeOf(context).width < 800;
    final composer = LayoutBuilder(
      builder: (context, constraints) {
        final isCompact = constraints.maxWidth < 430;
        return ChatInput(
          model: _selectedModel == 'Select a model' ? null : _selectedModel,
          projectName: state.activeProjectName,
          isLoading: state.isLoading,
          onStop: viewModel.stopGeneration,
          showToolsMenu: false,
          leadingFooterSlot: _buildComposerFooterControls(
            context,
            compact: isCompact,
          ),
          trailingSlot: CodeSourcesPill(compact: isCompact),
          onSend: (text, {attachments}) => _sendChatMessage(
            viewModel,
            text,
            attachments: attachments,
          ),
          errorText: state.error,
          onDismissError: () => viewModel.clearError(),
        );
      },
    )
        .animate()
        .fade(duration: 800.ms, delay: 100.ms)
        .slideY(begin: 0.1, end: 0);

    final greeting = Text(
      'Good afternoon, ${resolveDisplayName()}',
      textAlign: TextAlign.center,
      style: theme.textTheme.headlineMedium?.copyWith(
        color: Colors.white,
        fontWeight: FontWeight.w600,
      ),
    ).animate().fade(duration: 800.ms).slideY(begin: 0.1, end: 0);

    final chips = HybridStarterChipsRow(
      isLoading: state.isLoading,
      onSelectPrompt: (prompt) => _sendChatMessage(viewModel, prompt),
    );

    if (isMobile) {
      return ConversationColumn(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Expanded(
              child: Center(
                child: Padding(
                  padding: const EdgeInsets.only(top: 32),
                  child: greeting,
                ),
              ),
            ),
            chips,
            const SizedBox(height: 14),
            const AcpPermissionBanner(),
            composer,
            if (sandboxEnabled) ...[
              const SizedBox(height: 10),
              const SandboxDrawer(),
            ],
            const SizedBox(height: 8),
          ],
        ),
      );
    }

    return Center(
      child: SingleChildScrollView(
        child: ConversationColumn(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              greeting,
              const SizedBox(height: 32),
              const AcpPermissionBanner(),
              composer,
              const SizedBox(height: 16),
              chips,
              if (sandboxEnabled) ...[
                const SizedBox(height: 16),
                const SandboxDrawer(),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
