// ignore_for_file: invalid_use_of_protected_member

part of 'code_artifact_panel.dart';

extension _CodeArtifactPanelStatePart on _CodeArtifactPanelState {
  Widget _buildPreviewBody(CodeArtifact artifact) {
    if (artifact.previewKind == CodePreviewKind.slides) {
      final deck = parseSlideDeckFromJson(artifact.code);
      if (deck != null) {
        return SlideDeckPreview(
          deck: deck,
          onAddSlide: () {
            final updated = appendSlideToDeckJson(artifact.code);
            if (updated != null) _appendVersion(updated);
          },
          onAskVeraxi: widget.onQuickAction == null
              ? null
              : (request) => widget.onQuickAction!(
                    'Edit this slide deck ("${deck.title}"): $request\n\n'
                    'Current deck JSON:\n```json\n${artifact.code}\n```\n'
                    'Reply by calling create_office_artifact with '
                    'format="pptx" and the full updated slides spec.',
                  ),
        );
      }
    }
    if (artifact.previewKind == CodePreviewKind.markdown) {
      // Markdown previews natively — no frame needed.
      final theme = Theme.of(context);
      return Container(
        color: const Color(0xFF141416),
        child: SelectionEdgeAutoScroll(
          builder: (context, controller) => SingleChildScrollView(
            controller: controller,
            padding: const EdgeInsets.all(20),
            child: MarkdownBody(
              data: artifact.code,
              styleSheet: MarkdownStyleSheet(
                p: theme.textTheme.bodyMedium?.copyWith(
                  color: const Color(0xFFE2E8F0),
                  height: 1.6,
                ),
                h1: theme.textTheme.headlineSmall?.copyWith(
                    color: Colors.white, fontWeight: FontWeight.w700),
                h2: theme.textTheme.titleLarge?.copyWith(
                    color: Colors.white, fontWeight: FontWeight.w700),
                h3: theme.textTheme.titleMedium?.copyWith(
                    color: Colors.white, fontWeight: FontWeight.w600),
                h4: theme.textTheme.titleSmall?.copyWith(
                    color: Colors.white, fontWeight: FontWeight.w600),
                h5: theme.textTheme.bodyLarge?.copyWith(
                    color: Colors.white, fontWeight: FontWeight.w600),
                h6: theme.textTheme.bodyMedium?.copyWith(
                    color: const Color(0xFFE2E8F0),
                    fontWeight: FontWeight.w600),
                a: const TextStyle(
                  color: Color(0xFF93C5FD),
                  decoration: TextDecoration.underline,
                ),
                blockquote: const TextStyle(color: Color(0xFFA1A1AA)),
                img: theme.textTheme.bodyMedium
                    ?.copyWith(color: const Color(0xFFE2E8F0)),
                checkbox: theme.textTheme.bodyMedium
                    ?.copyWith(color: const Color(0xFF93C5FD)),
                code: GoogleFonts.firaCode(
                  backgroundColor: Colors.transparent,
                  color: const Color(0xFFE2E8F0),
                  fontSize: 13,
                ),
                codeblockDecoration: BoxDecoration(
                  color: const Color(0xFF0F0F0F),
                  borderRadius: BorderRadius.circular(8),
                ),
                listBullet: const TextStyle(color: Color(0xFFE2E8F0)),
                tableHead: theme.textTheme.bodyMedium?.copyWith(
                  color: Colors.white,
                  fontWeight: FontWeight.w600,
                ),
                tableBody: theme.textTheme.bodyMedium?.copyWith(
                  color: const Color(0xFFE2E8F0),
                  height: 1.4,
                ),
                tableBorder: TableBorder.all(
                  color: const Color(0xFF3F3F3F),
                  width: 1,
                ),
                tableCellsPadding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
              ),
            ),
          ),
        ),
      );
    }
    // HTML / SVG / Mermaid / React run in the sandboxed frame.
    // React previews get their sibling files for virtual bundling;
    // every preview gets a storage bridge scoped to this artifact,
    // so window.veraxiStorage works in draft mode.
    final siblingFiles = artifact.previewKind == CodePreviewKind.react
        ? ref.watch(openArtifactSiblingFilesProvider)
        : const <String, String>{};
    final storageScope = artifactStorageScopeId(
      threadId: widget.open.threadId,
      messageIndex: widget.open.messageIndex,
      artifactIndex: widget.open.artifactIndex,
    );
    final storageBridge = storageScope == null
        ? null
        : ref.watch(artifactStorageBridgeProvider(storageScope));
    // The AI bridge is app-shared (its in-flight/per-minute guard
    // spans previews), so window.veraxi.complete works in the panel
    // preview; inline message previews stay unwired and answer
    // "AI is not available in this preview", like storage.
    final aiBridge = ref.watch(artifactAiBridgeProvider);
    return Container(
      color: const Color(0xFF141416),
      child: buildArtifactPreviewContent(
        kind: artifact.previewKind.name,
        code: artifact.code,
        siblingFiles: siblingFiles,
        storageHandler: storageBridge?.handle,
        aiHandler: aiBridge.handle,
      ),
    );
  }

  /// The bar offering a quick action's reply as an incoming
  /// version: diff it against the current version, accept it as a
  /// new version, or reject it.
  Widget _buildIncomingBar(Color borderColor) {
    final label = _incomingActionLabel;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
      decoration: BoxDecoration(
        color: const Color(0xFF14532D).withValues(alpha: 0.25),
        border: Border(bottom: BorderSide(color: borderColor)),
      ),
      child: Row(
        children: [
          const Icon(Icons.update, size: 16, color: Color(0xFFBBF7D0)),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              label != null ? 'New version from $label' : 'New version',
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                color: Color(0xFFECECEC),
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
          TextButton(
            onPressed: () =>
                setState(() => _showIncomingDiff = !_showIncomingDiff),
            child: Text(
              'Diff',
              style: TextStyle(
                fontSize: 12.5,
                fontWeight:
                    _showIncomingDiff ? FontWeight.w700 : FontWeight.w400,
              ),
            ),
          ),
          TextButton(
            onPressed: _rejectIncoming,
            child: const Text('Reject', style: TextStyle(fontSize: 12.5)),
          ),
          TextButton(
            onPressed: _acceptIncoming,
            child: const Text(
              'Accept',
              style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700),
            ),
          ),
        ],
      ),
    );
  }

  /// Inline notice for a patch reply that did not apply cleanly,
  /// with a one-click retry as a full rewrite.
  Widget _buildPatchFailureBar(Color borderColor) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
      decoration: BoxDecoration(
        color: const Color(0xFF7F1D1D).withValues(alpha: 0.25),
        border: Border(bottom: BorderSide(color: borderColor)),
      ),
      child: Row(
        children: [
          const Icon(Icons.error_outline, size: 16, color: Color(0xFFFCA5A5)),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              'Patch did not apply: $_patchFailureNotice',
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                color: Color(0xFFECECEC),
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
          TextButton(
            onPressed: () => setState(() {
              _patchFailureNotice = null;
              _failedPatchAction = null;
            }),
            child: const Text('Dismiss', style: TextStyle(fontSize: 12.5)),
          ),
          TextButton(
            onPressed: _retryPatchAsFullRewrite,
            child: const Text(
              'Retry as full rewrite',
              style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildCodeBody(CodeArtifact artifact) {
    if (_showIncomingDiff && !_editing && _incomingArtifact != null) {
      return _buildDiffBody(_currentCode, _incomingArtifact!.code);
    }
    if (_showDiff && !_editing && _versionIndex > 0) {
      return _buildDiffBody(
        _versions[_versionIndex - 1],
        _versions[_versionIndex],
      );
    }
    return Container(
      color: const Color(0xFF0F0F0F),
      child: CodeEditor(
        controller: _editorController,
        readOnly: !_editing,
        showCursorWhenReadOnly: false,
        wordWrap: false,
        padding: const EdgeInsets.fromLTRB(4, 16, 24, 16),
        style: CodeEditorStyle(
          fontSize: 13,
          fontHeight: 1.5,
          fontFamily: 'Fira Code',
          backgroundColor: const Color(0xFF0F0F0F),
          textColor: const Color(0xFFABB2BF),
          codeTheme: artifactEditorTheme(artifact.language),
        ),
        indicatorBuilder: (context, controller, chunkController, notifier) {
          return Row(
            children: [
              DefaultCodeLineNumber(
                controller: controller,
                notifier: notifier,
                textStyle: GoogleFonts.firaCode(
                  fontSize: 13,
                  height: 1.5,
                  color: const Color(0xFF5A5A5A),
                ),
                focusedTextStyle: GoogleFonts.firaCode(
                  fontSize: 13,
                  height: 1.5,
                  color: const Color(0xFFB4B4B4),
                ),
              ),
              DefaultCodeChunkIndicator(
                width: 16,
                controller: chunkController,
                notifier: notifier,
              ),
            ],
          );
        },
      ),
    );
  }

  /// Line diff between two versions of the artifact.
  Widget _buildDiffBody(String oldCode, String newCode) {
    final entries = computeLineDiff(oldCode, newCode);
    return Container(
      color: const Color(0xFF0F0F0F),
      child: ListView.builder(
        padding: const EdgeInsets.symmetric(vertical: 12),
        itemCount: entries.length,
        itemBuilder: (context, i) {
          final entry = entries[i];
          final (bg, fg, marker) = switch (entry.kind) {
            LineDiffKind.added => (
                const Color(0xFF14532D).withValues(alpha: 0.35),
                const Color(0xFFBBF7D0),
                '+',
              ),
            LineDiffKind.removed => (
                const Color(0xFF7F1D1D).withValues(alpha: 0.35),
                const Color(0xFFFCA5A5),
                '−',
              ),
            LineDiffKind.unchanged => (
                Colors.transparent,
                const Color(0xFF878787),
                ' ',
              ),
          };
          return Container(
            color: bg,
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 1),
            child: Text(
              '$marker ${entry.text}',
              style: GoogleFonts.firaCode(
                fontSize: 12.5,
                height: 1.5,
                color: fg,
              ),
            ),
          );
        },
      ),
    );
  }

  Widget _buildOutputStrip() {
    final result = _sandboxResult!;
    final failed = result.exitCode != 0;
    return Container(
      constraints: const BoxConstraints(maxHeight: 180),
      padding: const EdgeInsets.all(12),
      decoration: const BoxDecoration(
        color: Color(0xFF09090B),
        border: Border(top: BorderSide(color: Color(0xFF2A2A2A))),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            children: [
              Icon(
                failed ? Icons.error_outline : Icons.check_circle_outline,
                size: 14,
                color:
                    failed ? const Color(0xFFEF4444) : const Color(0xFF22C55E),
              ),
              const SizedBox(width: 6),
              Text(
                failed
                    ? 'Sandbox Error (Exit ${result.exitCode})'
                    : 'Sandbox Output',
                style: TextStyle(
                  color: failed
                      ? const Color(0xFFEF4444)
                      : const Color(0xFF22C55E),
                  fontSize: 11,
                  fontWeight: FontWeight.bold,
                ),
              ),
              const Spacer(),
              InkWell(
                onTap: () => setState(() => _sandboxResult = null),
                child: const Icon(Icons.close, size: 14, color: Colors.white54),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Flexible(
            child: SingleChildScrollView(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (result.stdout.isNotEmpty)
                    SelectableText(
                      result.stdout,
                      style: GoogleFonts.firaCode(
                        fontSize: 12,
                        color: const Color(0xFFE2E8F0),
                      ),
                    ),
                  if (result.stderr.isNotEmpty)
                    SelectableText(
                      result.stderr,
                      style: GoogleFonts.firaCode(
                        fontSize: 12,
                        color: const Color(0xFFFCA5A5),
                      ),
                    ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Preview | Code segmented toggle shown for renderable artifacts,
/// mirroring the tabs in Claude's artifact pane.
class _PreviewToggle extends StatelessWidget {
  final bool showPreview;
  final ValueChanged<bool> onChanged;

  const _PreviewToggle({
    required this.showPreview,
    required this.onChanged,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: const Color(0xFF141416),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: const Color(0xFF3F3F3F)),
      ),
      padding: const EdgeInsets.all(2),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          _segment('Preview', Icons.visibility_outlined, showPreview, true),
          _segment('Code', Icons.code, !showPreview, false),
        ],
      ),
    );
  }

  Widget _segment(String label, IconData icon, bool selected, bool value) {
    return Material(
      color: selected ? const Color(0xFF3F3F3F) : Colors.transparent,
      borderRadius: BorderRadius.circular(6),
      child: InkWell(
        onTap: () => onChanged(value),
        borderRadius: BorderRadius.circular(6),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 5),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(icon,
                  size: 13,
                  color: selected ? Colors.white : const Color(0xFF878787)),
              const SizedBox(width: 5),
              Text(
                label,
                style: TextStyle(
                  fontSize: 12,
                  color: selected ? Colors.white : const Color(0xFF878787),
                  fontWeight: selected ? FontWeight.w600 : FontWeight.w400,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _HeaderAction extends StatelessWidget {
  final IconData? icon;
  final String label;
  final VoidCallback onTap;

  /// Renders the chip in its "active" state (e.g. Diff toggled on).
  final bool selected;

  /// Renders just the icon (the label becomes the tooltip) for
  /// width-constrained spots in the header.
  final bool iconOnly;

  const _HeaderAction({
    required this.icon,
    required this.label,
    required this.onTap,
    this.selected = false,
    this.iconOnly = false,
  });

  @override
  Widget build(BuildContext context) {
    final chip = Material(
      color: selected ? const Color(0xFF3F3F3F) : const Color(0xFF2F2F2F),
      borderRadius: BorderRadius.circular(8),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(8),
        child: Container(
          padding: EdgeInsets.symmetric(
            horizontal: iconOnly ? 8 : 10,
            vertical: 6,
          ),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: const Color(0xFF3F3F3F)),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (icon != null) ...[
                Icon(icon, size: 14, color: const Color(0xFFECECEC)),
                if (!iconOnly) const SizedBox(width: 5),
              ] else ...[
                const SizedBox(
                  width: 14,
                  height: 14,
                  child: CircularProgressIndicator(
                    strokeWidth: 2,
                    color: Color(0xFFECECEC),
                  ),
                ),
                const SizedBox(width: 5),
              ],
              if (!iconOnly)
                Text(
                  label,
                  style: const TextStyle(
                    color: Color(0xFFECECEC),
                    fontSize: 12,
                  ),
                ),
            ],
          ),
        ),
      ),
    );
    return iconOnly ? Tooltip(message: label, child: chip) : chip;
  }
}
