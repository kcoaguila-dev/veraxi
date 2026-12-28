// ignore_for_file: invalid_use_of_protected_member

part of 'chat_input.dart';

extension _ChatInputStateBody on _ChatInputState {
  Widget _buildChatInput(BuildContext context) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // Deep (High-Accuracy / agentic debate) pre-flight estimate:
        // renders only while High-Accuracy is on and an estimate has
        // loaded; see docs/design/deep_cost_preflight.svg.
        if (_highAccuracyEnabled) DeepCostPreflight(model: widget.model),
        if (widget.errorText != null)
          Container(
            margin: EdgeInsets.only(bottom: 8.0, left: 16.0, right: 16.0),
            padding: EdgeInsets.symmetric(horizontal: 16.0, vertical: 12.0),
            decoration: BoxDecoration(
              color: Colors.red.withValues(alpha: 0.1),
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: Colors.red.withValues(alpha: 0.3)),
            ),
            child: Row(
              children: [
                Icon(Icons.error_outline, color: Colors.red, size: 20),
                SizedBox(width: 8),
                Expanded(
                  child: Text(
                    widget.errorText!,
                    style: TextStyle(color: Colors.red, fontSize: 14),
                  ),
                ),
                if (widget.onDismissError != null)
                  IconButton(
                    icon: Icon(Icons.close, color: Colors.red, size: 20),
                    onPressed: widget.onDismissError,
                    padding: EdgeInsets.zero,
                    constraints: const BoxConstraints(),
                  ),
              ],
            ),
          ),
        AnimatedContainer(
          duration: const Duration(milliseconds: 150),
          width: double.infinity,
          decoration: widget.embedded
              ? null
              : BoxDecoration(
                  color: Theme.of(context)
                      .extension<AppThemeExtension>()!
                      .surfaceHighlight,
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(
                    color: _isFocused
                        ? Theme.of(context)
                            .extension<AppThemeExtension>()!
                            .iconColor
                            .withValues(alpha: 0.45)
                        : Theme.of(context)
                            .extension<AppThemeExtension>()!
                            .borderColorStrong,
                    width: 0.9,
                  ),
                ),
          padding: const EdgeInsets.symmetric(
            horizontal: 14.0,
            vertical: 6.0,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_attachedFiles.isNotEmpty || _pastedSnippets.isNotEmpty)
                Padding(
                  padding:
                      EdgeInsets.only(bottom: 8.0, left: 12.0, right: 12.0),
                  child: Wrap(
                    spacing: 8.0,
                    runSpacing: 4.0,
                    children: [
                      ..._attachedFiles.asMap().entries.map((entry) {
                        final idx = entry.key;
                        final file = entry.value;
                        return Chip(
                          label: Text(
                            file.name,
                            style: TextStyle(color: Colors.white, fontSize: 12),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                          ),
                          backgroundColor: Theme.of(context)
                              .extension<AppThemeExtension>()!
                              .borderColorStrong,
                          deleteIconColor: Theme.of(context)
                              .extension<AppThemeExtension>()!
                              .iconColor,
                          onDeleted: () => _removeAttachment(idx),
                          padding: EdgeInsets.zero,
                          materialTapTargetSize:
                              MaterialTapTargetSize.shrinkWrap,
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(8),
                            side: BorderSide.none,
                          ),
                        );
                      }),
                      ..._pastedSnippets.asMap().entries.map((entry) {
                        final idx = entry.key;
                        final snippet = entry.value;
                        final ext =
                            Theme.of(context).extension<AppThemeExtension>()!;
                        return Container(
                          padding: const EdgeInsets.symmetric(
                              horizontal: 10, vertical: 5),
                          decoration: BoxDecoration(
                            color: ext.borderColorStrong,
                            borderRadius: BorderRadius.circular(8),
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(
                                snippet.name,
                                style: const TextStyle(
                                    color: Colors.white, fontSize: 12),
                              ),
                              const SizedBox(width: 8),
                              GestureDetector(
                                onTap: () => _expandSnippet(idx),
                                child: const Text(
                                  'Expand',
                                  style: TextStyle(
                                    color: Color(0xFF60A5FA),
                                    fontSize: 11,
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                              ),
                              const SizedBox(width: 6),
                              GestureDetector(
                                onTap: () => _removeSnippet(idx),
                                child: Icon(
                                  Icons.close,
                                  size: 14,
                                  color: ext.iconColor,
                                ),
                              ),
                            ],
                          ),
                        );
                      }),
                    ],
                  ),
                ),
              Stack(
                children: [
                  Actions(
                    actions: <Type, Action<Intent>>{
                      PasteTextIntent: CallbackAction<PasteTextIntent>(
                        onInvoke: (_) {
                          _handleClipboardPaste();
                          return null;
                        },
                      ),
                    },
                    child: TextField(
                      controller: _effectiveController,
                      focusNode: _focusNode,
                      minLines: 1,
                      maxLines: _isExpanded ? 20 : 8,
                      contentInsertionConfiguration:
                          ContentInsertionConfiguration(
                        allowedMimeTypes: const [
                          'image/png',
                          'image/jpeg',
                          'image/webp',
                          'image/gif',
                        ],
                        onContentInserted: _handleInsertedContent,
                      ),
                      contextMenuBuilder: (context, editableTextState) {
                        final items = editableTextState.contextMenuButtonItems
                            .map((item) {
                          if (item.type == ContextMenuButtonType.paste) {
                            return ContextMenuButtonItem(
                              label: item.label,
                              type: item.type,
                              onPressed: () {
                                ContextMenuController.removeAny();
                                _handleClipboardPaste();
                              },
                            );
                          }
                          return item;
                        }).toList();
                        return AdaptiveTextSelectionToolbar.buttonItems(
                          anchors: editableTextState.contextMenuAnchors,
                          buttonItems: items,
                        );
                      },
                      style: TextStyle(color: Colors.white, fontSize: 16),
                      cursorColor: Colors.white,
                      decoration: InputDecoration(
                        hintText: widget.hintText ??
                            (widget.projectName != null
                                ? 'New chat in ${widget.projectName}'
                                : 'Message Veraxi...'),
                        hintStyle: TextStyle(
                            color: Theme.of(context)
                                .extension<AppThemeExtension>()!
                                .textTertiary,
                            fontSize: 16),
                        border: InputBorder.none,
                        focusedBorder: InputBorder.none,
                        enabledBorder: InputBorder.none,
                        errorBorder: InputBorder.none,
                        disabledBorder: InputBorder.none,
                        filled: false,
                        isDense: true,
                        contentPadding: EdgeInsets.only(
                            left: 4, right: 32, top: 8, bottom: 8),
                      ),
                      onSubmitted: (_) => _handleSend(),
                      onChanged: widget.onChanged,
                      enabled: !widget.isLoading,
                      textInputAction: _isExpanded
                          ? TextInputAction.newline
                          : TextInputAction.send,
                    ),
                  ),
                  if (_showExpandIcon)
                    Positioned(
                      top: 0,
                      right: 0,
                      child: IconButton(
                        icon: Icon(
                            _isExpanded
                                ? Icons.close_fullscreen
                                : Icons.open_in_full,
                            size: 16,
                            color: Theme.of(context)
                                .extension<AppThemeExtension>()!
                                .textTertiary),
                        onPressed: () {
                          setState(() {
                            _isExpanded = !_isExpanded;
                            // Ensure icon stays visible if expanded, or updates appropriately when collapsed
                            _showExpandIcon = _shouldShowExpand;
                          });
                        },
                        splashColor: Colors.transparent,
                        highlightColor: Colors.transparent,
                        hoverColor: Colors.transparent,
                      ),
                    ),
                ],
              ),
              // Bottom Row: Actions (Attachment, Tune/Tools | Mic, Send Arrow)
              Row(
                children: [
                  _buildAddContextMenu(),
                  if (widget.showToolsMenu) ...[
                    MenuAnchor(
                      style: MenuStyle(
                        backgroundColor: WidgetStatePropertyAll(
                            Theme.of(context)
                                .extension<AppThemeExtension>()!
                                .sidebarBackground),
                        shape: WidgetStatePropertyAll(RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(12),
                          side: BorderSide(
                              color: Theme.of(context)
                                  .extension<AppThemeExtension>()!
                                  .borderColor),
                        )),
                        padding: const WidgetStatePropertyAll(
                            EdgeInsets.symmetric(vertical: 8)),
                      ),
                      builder: (context, controller, child) {
                        return IconButton(
                          icon: Icon(Icons.tune,
                              color: Theme.of(context)
                                  .extension<AppThemeExtension>()!
                                  .iconColor,
                              size: 20),
                          tooltip: 'Tools',
                          onPressed: () {
                            if (controller.isOpen) {
                              controller.close();
                            } else {
                              controller.open();
                            }
                          },
                        );
                      },
                      menuChildren: [
                        _buildToolItem('file_search', 'File Search',
                            Icons.grid_view_outlined,
                            subtitle: 'Vector + Graph',
                            isActive: _fileSearchActive,
                            isPinned: _fileSearchPinned),
                        _buildWebSearchItem(
                            isActive: _webSearchActive,
                            isPinned: _webSearchPinned),
                        _buildSkillsItem(
                            isActive: _skillsActive, isPinned: _skillsPinned),
                        _buildToolItem('run_code', 'Run Code', Icons.terminal,
                            isActive: _runCodeActive, isPinned: _runCodePinned),
                        _buildToolItem(
                            'artifacts', 'Artifacts >', Icons.auto_awesome,
                            isActive: _artifactsActive,
                            isPinned: _artifactsPinned),
                        _buildToolItem('study_mode', 'Study / Quiz Me',
                            Icons.school_outlined,
                            subtitle: 'Socratic active recall & quiz',
                            isActive: _studyModeActive,
                            isPinned: _studyModePinned),
                        const ToolsMenuSandbox(),
                        const ToolsMenuIntegrations(),
                      ],
                    ),
                    const SizedBox(width: 4),
                  ],
                  Expanded(
                    child: SingleChildScrollView(
                      scrollDirection: Axis.horizontal,
                      child: Row(
                        children: [
                          if (widget.leadingFooterSlot != null) ...[
                            widget.leadingFooterSlot!,
                            const SizedBox(width: 8),
                          ],
                          if (_fileSearchActive)
                            _buildActiveToolChip(
                                'File Search',
                                Icons.grid_view_outlined,
                                () => _toggleActive('file_search', true),
                                badge: 'Vector + Graph'),
                          if (_skillsActive)
                            _buildActiveToolChip(
                                'Skills',
                                Icons.extension_outlined,
                                () => _toggleActive('skills', true)),
                          if (_runCodeActive)
                            _buildActiveToolChip('Run Code', Icons.terminal,
                                () => _toggleActive('run_code', true)),
                          if (_artifactsActive)
                            _buildActiveToolChip(
                                'Artifacts',
                                Icons.auto_awesome,
                                () => _toggleActive('artifacts', true)),
                          if (_studyModeActive)
                            _buildActiveToolChip(
                                'Study Mode',
                                Icons.school_outlined,
                                () => _toggleActive('study_mode', true)),
                        ],
                      ),
                    ),
                  ),
                  if (widget.trailingSlot != null) ...[
                    const SizedBox(width: 6),
                    widget.trailingSlot!,
                    const SizedBox(width: 4),
                  ],
                  if (widget.usageSummary != null) ...[
                    TokenUsageRing(
                      usage: widget.usageSummary!,
                      indicatorStyle: widget.tokenUsageStyle,
                      onIndicatorStyleChanged: widget.onTokenUsageStyleChanged,
                      autoCompactMode: widget.autoCompactMode,
                      onAutoCompactModeChanged: widget.onAutoCompactModeChanged,
                      onCompactPressed: widget.onCompactPressed,
                    ),
                    SizedBox(width: 4),
                  ],
                  IconButton(
                    key: const Key('chat-input-mic-button'),
                    padding: EdgeInsets.zero,
                    constraints:
                        const BoxConstraints(minWidth: 32, minHeight: 32),
                    icon: AnimatedSwitcher(
                      duration: const Duration(milliseconds: 160),
                      child: _isListening
                          ? Container(
                              key: const ValueKey('mic-stop'),
                              width: 28,
                              height: 28,
                              decoration: BoxDecoration(
                                color: const Color(0xFFE53935)
                                    .withValues(alpha: 0.16),
                                shape: BoxShape.circle,
                              ),
                              alignment: Alignment.center,
                              child: const Icon(
                                Icons.stop_rounded,
                                color: Color(0xFFE53935),
                                size: 18,
                              ),
                            )
                          : Icon(
                              Icons.mic_none_outlined,
                              key: const ValueKey('mic-idle'),
                              color: Theme.of(context)
                                  .extension<AppThemeExtension>()!
                                  .iconColor,
                              size: 20,
                            ),
                    ),
                    onPressed: widget.isLoading ? null : _toggleListening,
                    tooltip: _isListening ? 'Stop voice input' : 'Voice input',
                  ),
                  const SizedBox(width: 4),
                  GestureDetector(
                    key: widget.isLoading
                        ? const Key('chat-input-stop-button')
                        : null,
                    onTap: widget.isLoading
                        ? widget.onStop
                        : (_hasText ? _handleSend : null),
                    child: Tooltip(
                      message:
                          widget.isLoading ? 'Stop generating' : 'Send message',
                      child: Container(
                        width: 32,
                        height: 32,
                        decoration: BoxDecoration(
                          color: (widget.isLoading || _hasText)
                              ? Colors.white
                              : const Color(0xFF424242),
                          shape: BoxShape.circle,
                        ),
                        child: Center(
                          child: widget.isLoading
                              ? Icon(
                                  Icons.stop_rounded,
                                  color: Colors.black,
                                  size: 16,
                                )
                              : Icon(
                                  Icons.arrow_upward,
                                  color: _hasText
                                      ? Colors.black
                                      : Theme.of(context)
                                          .extension<AppThemeExtension>()!
                                          .iconColor,
                                  size: 20,
                                ),
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(width: 2),
                ],
              ),
            ],
          ),
        ),
      ],
    );
  }
}
