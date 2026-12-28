// ignore_for_file: invalid_use_of_protected_member

part of 'code_review_drawer.dart';

extension _CodeReviewDrawerStatePart on _CodeReviewDrawerState {
  Widget _buildFileCard(CodeReviewDiffFile file, CodeReviewLoadState state) {
    final busy = state.busyPaths.contains(file.path);
    return Container(
      key: _keyFor(file.path),
      margin: const EdgeInsets.only(bottom: 14),
      decoration: BoxDecoration(
        color: ObsidianTokens.card,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: ObsidianTokens.hairline),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            child: Row(
              children: [
                LanguageFileIcon(fileName: file.fileName, size: 16),
                const SizedBox(width: 8),
                Text(
                  file.fileName,
                  style: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w500,
                    fontFamily: 'monospace',
                    color: Color(0xFFE4E4E7),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    file.path,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 11,
                      fontFamily: 'monospace',
                      color: Color(0xFF71717A),
                    ),
                  ),
                ),
                Text(
                  '+${file.additions}',
                  style: const TextStyle(
                    fontSize: 11,
                    fontFamily: 'monospace',
                    color: Color(0xFF34D399),
                  ),
                ),
                const SizedBox(width: 4),
                Text(
                  '-${file.deletions}',
                  style: const TextStyle(
                    fontSize: 11,
                    fontFamily: 'monospace',
                    color: Color(0xFFF87171),
                  ),
                ),
                const SizedBox(width: 10),
                TextButton(
                  key: Key('code-review-revert-${file.path}'),
                  onPressed: busy
                      ? null
                      : () => ref
                          .read(codeReviewProvider.notifier)
                          .revertFile(file.path),
                  child: const Text(
                    'Revert',
                    style: TextStyle(fontSize: 11, color: Color(0xFFA1A1AA)),
                  ),
                ),
                TextButton(
                  key: Key('code-review-accept-${file.path}'),
                  onPressed: busy
                      ? null
                      : () => ref
                          .read(codeReviewProvider.notifier)
                          .acceptFile(file.path),
                  child: const Text(
                    'Accept',
                    style: TextStyle(
                      fontSize: 11,
                      fontWeight: FontWeight.w500,
                      color: Color(0xFF34D399),
                    ),
                  ),
                ),
              ],
            ),
          ),
          const Divider(height: 1, color: ObsidianTokens.hairline),
          for (final hunk in file.hunks) _buildHunk(file, hunk),
        ],
      ),
    );
  }

  Widget _buildHunk(CodeReviewDiffFile file, CodeReviewHunk hunk) {
    final rows = diffRowsForHunk(hunk);
    final hunkText = hunk.lines.join('\n');
    final attachment = DiffHunkAttachment(
      file: file.path,
      line: hunk.newStart,
      hunkText: hunkText,
    );
    final isAttached = ref.watch(attachedDiffHunkProvider) == attachment;
    final busy = ref.watch(codeReviewProvider).busyPaths.contains(file.path);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          color: const Color(0xFF0E1014),
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
          child: Row(
            children: [
              Text(
                '@@ -${hunk.oldStart} +${hunk.newStart} @@',
                style: const TextStyle(
                  fontSize: 10.5,
                  fontFamily: 'monospace',
                  color: Color(0xFF71717A),
                ),
              ),
              const Spacer(),
              TextButton(
                style: TextButton.styleFrom(
                  padding: const EdgeInsets.symmetric(horizontal: 6),
                  minimumSize: const Size(0, 24),
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                ),
                onPressed: busy
                    ? null
                    : () => ref
                        .read(codeReviewProvider.notifier)
                        .acceptHunk(file.path, hunk.lines),
                child: const Text(
                  '✓ Accept',
                  style: TextStyle(fontSize: 11, color: Color(0xFF34D399)),
                ),
              ),
              TextButton(
                style: TextButton.styleFrom(
                  padding: const EdgeInsets.symmetric(horizontal: 6),
                  minimumSize: const Size(0, 24),
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                ),
                onPressed: busy
                    ? null
                    : () => ref
                        .read(codeReviewProvider.notifier)
                        .rejectHunk(file.path, hunk.lines),
                child: const Text(
                  '✕ Reject',
                  style: TextStyle(fontSize: 11, color: Color(0xFFF87171)),
                ),
              ),
              TextButton(
                style: TextButton.styleFrom(
                  padding: const EdgeInsets.symmetric(horizontal: 6),
                  minimumSize: const Size(0, 24),
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                ),
                onPressed: () {
                  ref.read(attachedDiffHunkProvider.notifier).state =
                      isAttached ? null : attachment;
                },
                child: Text(
                  isAttached ? '✎ Attached to chat' : '✎ Ask AI',
                  style: TextStyle(
                    fontSize: 11,
                    color: isAttached
                        ? const Color(0xFF60A5FA)
                        : const Color(0xFFD4D4D8),
                    fontWeight: isAttached ? FontWeight.w600 : FontWeight.w400,
                  ),
                ),
              ),
            ],
          ),
        ),
        for (final row in rows) _buildDiffRow(file, row),
      ],
    );
  }

  Widget _buildDiffRow(CodeReviewDiffFile file, _DiffRow row) {
    final focused = widget.review.focusedPath == file.path &&
        row.lineNumber != null &&
        widget.review.focusedStartLine != null &&
        row.lineNumber! >= widget.review.focusedStartLine! &&
        row.lineNumber! <=
            (widget.review.focusedEndLine ?? widget.review.focusedStartLine!);
    final Color? background = switch (row.kind) {
      _DiffRowKind.addition => ObsidianTokens.diffAddBg,
      _DiffRowKind.deletion => ObsidianTokens.diffRemoveBg,
      _DiffRowKind.header => const Color(0xFF13151A),
      _ => null,
    };
    final textColor = switch (row.kind) {
      _DiffRowKind.addition => const Color(0xFF86EFAC),
      _DiffRowKind.deletion => const Color(0xFFFCA5A5),
      _DiffRowKind.header => const Color(0xFF71717A),
      _ => const Color(0xFFA1A1AA),
    };
    return Container(
      decoration: BoxDecoration(
        color: background,
        border: focused
            ? const Border(left: BorderSide(color: Color(0xFF4F8EF7), width: 2))
            : null,
      ),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 2),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 36,
            child: Text(
              row.lineNumber?.toString() ?? '',
              textAlign: TextAlign.right,
              style: TextStyle(
                fontSize: 11.5,
                fontFamily: 'monospace',
                color:
                    focused ? const Color(0xFF4F8EF7) : const Color(0xFF52525B),
              ),
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              row.text,
              style: TextStyle(
                fontSize: 11.5,
                fontFamily: 'monospace',
                color: textColor,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildAgentEditsRail(List<CodeReviewDiffFile> diffFiles) {
    final items = diffFiles.isNotEmpty
        ? [
            for (final f in diffFiles)
              (path: f.path, additions: f.additions, deletions: f.deletions)
          ]
        : [
            for (final f in widget.review.files)
              (path: f.path, additions: f.additions, deletions: f.deletions)
          ];
    return Container(
      width: 180,
      decoration: const BoxDecoration(
        border: Border(left: BorderSide(color: ObsidianTokens.hairline)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Padding(
            padding: EdgeInsets.fromLTRB(14, 14, 14, 8),
            child: Text(
              'Agent Edits',
              style: TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w600,
                color: Color(0xFF71717A),
              ),
            ),
          ),
          Expanded(
            child: ListView(
              children: [
                for (final item in items)
                  InkWell(
                    key: Key('code-review-rail-${item.path}'),
                    onTap: () => _scrollToFile(item.path),
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 10, vertical: 7),
                      decoration: BoxDecoration(
                        color: widget.review.focusedPath == item.path
                            ? ObsidianTokens.bubble
                            : null,
                        borderRadius: BorderRadius.circular(6),
                      ),
                      child: Row(
                        children: [
                          LanguageFileIcon(
                            fileName: item.path.split('/').last,
                            size: 14,
                          ),
                          const SizedBox(width: 7),
                          Expanded(
                            child: Text(
                              item.path.split('/').last,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                fontSize: 11.5,
                                fontFamily: 'monospace',
                                color: Color(0xFFD4D4D8),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  // ---- Read-only body ------------------------------------------------------

  Widget _buildReadOnlyBody() {
    final path = _readOnlyPath;
    if (path == null) {
      return const Center(
        child: Text(
          'No file selected for review.',
          style: TextStyle(fontSize: 12.5, color: Color(0xFFA1A1AA)),
        ),
      );
    }
    final target = CodeCitationTarget(
      path: path,
      startLine: widget.review.focusedStartLine ?? 1,
      endLine: widget.review.focusedEndLine,
    );
    final asyncContent = ref.watch(codeFileProvider(target));
    return asyncContent.when(
      data: (content) {
        final showPreview = _isReadOnlyMarkdown && _showMarkdownPreview;
        return AnimatedSwitcher(
          duration: const Duration(milliseconds: 150),
          child: showPreview
              ? _buildMarkdownPreview(
                  key: ValueKey('md-preview-$path'),
                  markdown: content.lines.join('\n'),
                  markdownFilePath: path,
                )
              : CodeLinesView(
                  key: ValueKey('code-raw-$path'),
                  lines: content.lines,
                  startLine: content.startLine,
                  highlightStartLine: widget.review.focusedStartLine,
                  highlightEndLine: widget.review.focusedEndLine,
                  autoScrollToHighlight: widget.review.focusedStartLine != null,
                ),
        );
      },
      loading: () => const Center(child: CircularProgressIndicator()),
      error: (_, __) => const Center(
        child: Padding(
          padding: EdgeInsets.all(24),
          child: Text(
            "This file isn't available on the server.",
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 13, color: Color(0xFFA1A1AA)),
          ),
        ),
      ),
    );
  }

  Widget _buildMarkdownPreview({
    required Key key,
    required String markdown,
    required String markdownFilePath,
  }) {
    final theme = Theme.of(context);
    return Container(
      key: key,
      color: ObsidianTokens.shell,
      child: SelectionEdgeAutoScroll(
        builder: (context, controller) => SingleChildScrollView(
          controller: controller,
          padding: const EdgeInsets.all(20),
          child: MarkdownBody(
            data: markdown,
            selectable: false,
            onTapLink: (_, href, __) => _openMarkdownLink(href),
            imageBuilder: (uri, _, alt) => _buildMarkdownImage(
              uri,
              alt: alt,
              markdownFilePath: markdownFilePath,
            ),
            styleSheet: MarkdownStyleSheet(
              p: theme.textTheme.bodyMedium?.copyWith(
                color: const Color(0xFFE2E8F0),
                height: 1.6,
              ),
              h1: theme.textTheme.headlineSmall?.copyWith(
                color: Colors.white,
                fontWeight: FontWeight.w700,
              ),
              h2: theme.textTheme.titleLarge?.copyWith(
                color: Colors.white,
                fontWeight: FontWeight.w700,
              ),
              h3: theme.textTheme.titleMedium?.copyWith(
                color: Colors.white,
                fontWeight: FontWeight.w600,
              ),
              h4: theme.textTheme.titleSmall?.copyWith(
                color: Colors.white,
                fontWeight: FontWeight.w600,
              ),
              h5: theme.textTheme.bodyLarge?.copyWith(
                color: Colors.white,
                fontWeight: FontWeight.w600,
              ),
              h6: theme.textTheme.bodyMedium?.copyWith(
                color: const Color(0xFFE2E8F0),
                fontWeight: FontWeight.w600,
              ),
              a: const TextStyle(
                color: Color(0xFF93C5FD),
                decoration: TextDecoration.underline,
              ),
              blockquote: const TextStyle(color: Color(0xFFA1A1AA)),
              img: theme.textTheme.bodyMedium?.copyWith(
                color: const Color(0xFFE2E8F0),
              ),
              checkbox: theme.textTheme.bodyMedium?.copyWith(
                color: const Color(0xFF93C5FD),
              ),
              blockquoteDecoration: BoxDecoration(
                color: ObsidianTokens.card,
                borderRadius: BorderRadius.circular(6),
                border: const Border(
                  left: BorderSide(color: Color(0xFF3B82F6), width: 3),
                ),
              ),
              code: GoogleFonts.firaCode(
                backgroundColor: ObsidianTokens.bubble,
                color: const Color(0xFFE2E8F0),
                fontSize: 12.5,
              ),
              codeblockDecoration: BoxDecoration(
                color: ObsidianTokens.card,
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: ObsidianTokens.hairline),
              ),
              horizontalRuleDecoration: const BoxDecoration(
                border: Border(
                  top: BorderSide(color: ObsidianTokens.hairline),
                ),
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
                color: ObsidianTokens.hairline,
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

  Widget _buildMarkdownImage(
    Uri uri, {
    required String markdownFilePath,
    String? alt,
  }) {
    final repoKey = _resolveActiveGitHubRepoSlug();
    final resolved = resolveMarkdownImageUri(
      uri,
      markdownFilePath: markdownFilePath,
      repoKey: repoKey,
    );
    if (resolved == null) {
      return _buildBrokenImagePlaceholder(alt);
    }
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(8),
        child: Image.network(
          resolved.toString(),
          fit: BoxFit.contain,
          errorBuilder: (_, __, ___) => _buildBrokenImagePlaceholder(alt),
        ),
      ),
    );
  }

  String? _resolveActiveGitHubRepoSlug() {
    final selected = ref.watch(selectedIndexedRepoProvider);
    if (selected != null && selected.isNotEmpty) return selected;
    final repos = ref.watch(indexedReposProvider);
    if (repos.length == 1) return repos.first.repoKey;
    return null;
  }

  Widget _buildBrokenImagePlaceholder(String? alt) {
    final label = (alt != null && alt.trim().isNotEmpty)
        ? alt.trim()
        : 'Image unavailable';
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: ObsidianTokens.card,
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: ObsidianTokens.hairline),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          const Icon(
            Icons.broken_image_outlined,
            size: 14,
            color: Color(0xFF71717A),
          ),
          const SizedBox(width: 6),
          Flexible(
            child: Text(
              label,
              style: const TextStyle(fontSize: 11.5, color: Color(0xFFA1A1AA)),
            ),
          ),
        ],
      ),
    );
  }

  Future<void> _openMarkdownLink(String? href) async {
    if (href == null || href.isEmpty) return;
    final uri = Uri.tryParse(href);
    if (uri == null || (uri.scheme != 'http' && uri.scheme != 'https')) return;
    try {
      await launchUrl(uri, mode: LaunchMode.externalApplication);
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
    }
  }

  // ---- Commit --------------------------------------------------------------

  Future<void> _openCommitDialog() async {
    // The dialog owns its TextEditingController (see
    // _CommitMessageDialog): disposing a locally created controller
    // as soon as `showDialog` resolves races the dialog's exit
    // animation, which rebuilds the TextField and throws
    // `A TextEditingController was used after being disposed`.
    final message = await showDialog<String>(
      context: context,
      builder: (_) => const _CommitMessageDialog(),
    );
    if (message == null || message.trim().isEmpty || !mounted) return;
    final ok = await ref.read(codeReviewProvider.notifier).commit(message);
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(ok ? 'Committed' : 'Commit failed'),
        duration: const Duration(seconds: 2),
      ),
    );
  }
}

/// Commit-message dialog that owns its [TextEditingController]:
/// created in `initState`, disposed in `dispose`, so the controller
/// outlives the dialog's exit animation.
class _CommitMessageDialog extends StatefulWidget {
  const _CommitMessageDialog();

  @override
  State<_CommitMessageDialog> createState() => _CommitMessageDialogState();
}

class _CommitMessageDialogState extends State<_CommitMessageDialog> {
  late final TextEditingController _controller;

  @override
  void initState() {
    super.initState();
    _controller = TextEditingController();
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      backgroundColor: ObsidianTokens.card,
      title: const Text(
        'Commit changes',
        style: TextStyle(fontSize: 15, color: Color(0xFFF4F4F5)),
      ),
      content: TextField(
        key: const Key('code-review-commit-message-field'),
        controller: _controller,
        autofocus: true,
        maxLines: 3,
        style: const TextStyle(fontSize: 13, color: Color(0xFFE4E4E7)),
        decoration: const InputDecoration(
          hintText: 'Commit message',
          hintStyle: TextStyle(color: Color(0xFF71717A)),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('Cancel'),
        ),
        ElevatedButton(
          key: const Key('code-review-commit-confirm'),
          onPressed: () => Navigator.of(context).pop(_controller.text),
          child: const Text('Commit'),
        ),
      ],
    );
  }
}
