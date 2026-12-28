import 'package:flutter/services.dart';
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:material_ui/material_ui.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:url_launcher/url_launcher.dart';
import 'package:veraxi_app/core/providers/workspace_mode_provider.dart';
import 'package:veraxi_app/core/theme/obsidian_tokens.dart';
import 'package:veraxi_app/core/widgets/code_lines_view.dart';
import 'package:veraxi_app/core/widgets/language_file_icon.dart';
import 'package:veraxi_app/features/chat/view_models/code_file_view_model.dart';
import 'package:veraxi_app/features/chat/view_models/code_review_view_model.dart';
import 'package:veraxi_app/features/chat/views/widgets/selection_edge_auto_scroll.dart';
part 'code_review_drawer_diff.dart';

/// Kind of one rendered diff row.
enum _DiffRowKind { header, addition, deletion, context, meta }

/// One rendered diff row: its display line number (new-file number
/// for additions/context, old-file number for deletions) and text.
class _DiffRow {
  final _DiffRowKind kind;
  final int? lineNumber;
  final String text;

  const _DiffRow(this.kind, this.lineNumber, this.text);
}

/// Flattens one hunk's raw unified-diff lines into display rows,
/// tracking old/new line numbers from the hunk header starts.
List<_DiffRow> diffRowsForHunk(CodeReviewHunk hunk) {
  final rows = <_DiffRow>[];
  var oldLine = hunk.oldStart;
  var newLine = hunk.newStart;
  for (final line in hunk.lines) {
    if (line.startsWith('@@')) {
      rows.add(_DiffRow(_DiffRowKind.header, null, line));
    } else if (line.startsWith('+') && !line.startsWith('+++')) {
      rows.add(_DiffRow(_DiffRowKind.addition, newLine++, line));
    } else if (line.startsWith('-') && !line.startsWith('---')) {
      rows.add(_DiffRow(_DiffRowKind.deletion, oldLine++, line));
    } else if (line.startsWith(r'\')) {
      rows.add(_DiffRow(_DiffRowKind.meta, null, line));
    } else {
      rows.add(_DiffRow(_DiffRowKind.context, newLine, line));
      newLine++;
      oldLine++;
    }
  }
  return rows;
}

/// Resolves a Markdown image [uri] against [markdownFilePath] and an
/// optional GitHub [repoKey] (`owner/repo`).
///
/// Absolute `http`/`https` URIs pass through unchanged. Relative paths
/// are normalized against [markdownFilePath]'s directory (rejecting
/// any `..` traversal above the repository root) and mapped to
/// `https://raw.githubusercontent.com/<repoKey>/HEAD/<path>` when
/// [repoKey] is an `owner/repo` slug.
Uri? resolveMarkdownImageUri(
  Uri uri, {
  required String markdownFilePath,
  String? repoKey,
}) {
  if (uri.hasScheme) {
    return (uri.scheme == 'http' || uri.scheme == 'https') ? uri : null;
  }
  final rawPath = uri.path;
  if (rawPath.isEmpty) return null;

  final baseSegments = <String>[];
  if (!rawPath.startsWith('/')) {
    final fileSegments = markdownFilePath.split('/');
    if (fileSegments.length > 1) {
      baseSegments.addAll(
        fileSegments
            .sublist(0, fileSegments.length - 1)
            .where((s) => s.isNotEmpty),
      );
    }
  }

  for (final seg in rawPath.split('/')) {
    if (seg.isEmpty || seg == '.') continue;
    if (seg == '..') {
      if (baseSegments.isEmpty) return null;
      baseSegments.removeLast();
    } else {
      baseSegments.add(seg);
    }
  }

  if (baseSegments.isEmpty) return null;
  final slug = repoKey?.trim();
  if (slug == null ||
      !RegExp(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$').hasMatch(slug)) {
    return null;
  }
  return Uri.https(
    'raw.githubusercontent.com',
    '/$slug/HEAD/${baseSegments.join('/')}',
  );
}

/// Phase 5 Code review pane: the right split-pane (desktop) / modal
/// overlay (narrow) that reviews one turn's sandbox changes.
///
/// Live sandbox mode (review.sessionId non-empty): a "For Turn" bar
/// with a Commit action, stacked per-file diff cards with per-file
/// Revert/Accept, and a 180px Agent Edits rail that smooth-scrolls
/// the diff column. Read-only mode (no live sandbox session, e.g.
/// opened from a citation): the focused file is shown through
/// GET /api/v1/code/file and every git action is hidden — dead
/// buttons are never rendered (decision b).
///
/// Visual contract: docs/design/veraxi_code_review_pane.svg.
class CodeReviewDrawer extends ConsumerStatefulWidget {
  final CodeReviewState review;

  /// Total desktop split-pane container width when hosted side-by-side.
  /// When non-null, enables the draggable left-edge resize sash and
  /// header expand/restore button.
  final double? maxSplitWidth;

  const CodeReviewDrawer({
    super.key,
    required this.review,
    this.maxSplitWidth,
  });

  @override
  ConsumerState<CodeReviewDrawer> createState() => _CodeReviewDrawerState();
}

class _CodeReviewDrawerState extends ConsumerState<CodeReviewDrawer> {
  final ScrollController _scrollController = ScrollController();
  final Map<String, GlobalKey> _fileKeys = {};
  bool _loadStarted = false;
  bool _focusedScrollDone = false;
  bool _sashHovered = false;
  bool _sashDragging = false;
  bool _isAuditing = false;
  late bool _showMarkdownPreview = _defaultMarkdownPreview();

  bool get _isLive => widget.review.hasLiveSandbox;

  bool get _isReadOnlyMarkdown {
    final path = _readOnlyPath;
    if (path == null) return false;
    final lower = path.toLowerCase();
    return lower.endsWith('.md') ||
        lower.endsWith('.markdown') ||
        lower.endsWith('.mdx');
  }

  /// Open Markdown files in rendered Preview by default, unless a
  /// specific line > 1 was cited so Raw mode can scroll to & highlight it.
  bool _defaultMarkdownPreview() {
    final startLine = widget.review.focusedStartLine;
    return startLine == null || startLine <= 1;
  }

  @override
  void initState() {
    super.initState();
    HardwareKeyboard.instance.addHandler(_handleHardwareKey);
    WidgetsBinding.instance.addPostFrameCallback((_) => _maybeLoad());
  }

  @override
  void didUpdateWidget(covariant CodeReviewDrawer oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.review.sessionId != widget.review.sessionId ||
        oldWidget.review.turnId != widget.review.turnId) {
      _loadStarted = false;
      _focusedScrollDone = false;
      _fileKeys.clear();
      _showMarkdownPreview = _defaultMarkdownPreview();
      WidgetsBinding.instance.addPostFrameCallback((_) => _maybeLoad());
    } else if (oldWidget.review.focusedPath != widget.review.focusedPath ||
        oldWidget.review.focusedStartLine != widget.review.focusedStartLine) {
      _focusedScrollDone = false;
      _showMarkdownPreview = _defaultMarkdownPreview();
      WidgetsBinding.instance.addPostFrameCallback((_) => _scrollToFocused());
    }
  }

  @override
  void dispose() {
    HardwareKeyboard.instance.removeHandler(_handleHardwareKey);
    _scrollController.dispose();
    super.dispose();
  }

  bool _handleHardwareKey(KeyEvent event) {
    if (event is KeyDownEvent &&
        event.logicalKey == LogicalKeyboardKey.escape &&
        mounted) {
      final route = ModalRoute.of(context);
      if (route != null && !route.isCurrent) return false;
      _close();
      return true;
    }
    return false;
  }

  void _close() {
    ref.read(activeReviewSessionProvider.notifier).state = null;
  }

  void _maybeLoad() {
    if (!mounted || !_isLive || _loadStarted) return;
    _loadStarted = true;
    ref.read(codeReviewProvider.notifier).load(
          widget.review.sessionId,
          turnId: widget.review.turnId,
        );
  }

  GlobalKey _keyFor(String path) =>
      _fileKeys.putIfAbsent(path, () => GlobalKey());

  void _scrollToFile(String path) {
    final targetContext = _keyFor(path).currentContext;
    if (targetContext == null) return;
    Scrollable.ensureVisible(
      targetContext,
      duration: const Duration(milliseconds: 300),
      curve: Curves.easeInOut,
      alignment: 0.02,
    );
  }

  void _scrollToFocused() {
    if (_focusedScrollDone) return;
    final focused = widget.review.focusedPath;
    if (focused == null) return;
    _focusedScrollDone = true;
    _scrollToFile(focused);
  }

  @override
  Widget build(BuildContext context) {
    // Scroll to the focused (cited) file once its diff has loaded.
    ref.listen<CodeReviewLoadState>(codeReviewProvider, (prev, next) {
      if (prev?.diff == null && next.diff != null) {
        WidgetsBinding.instance.addPostFrameCallback((_) => _scrollToFocused());
      }
    });

    // Esc dismissal is handled by the HardwareKeyboard handler
    // registered in initState (a focus-scoped listener would miss
    // Esc whenever the diff column, not the drawer chrome, has focus).
    return Container(
      key: const Key('code-review-drawer'),
      decoration: BoxDecoration(
        color: ObsidianTokens.shell,
        border: widget.maxSplitWidth == null
            ? const Border(
                left: BorderSide(color: ObsidianTokens.hairline),
              )
            : null,
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (widget.maxSplitWidth != null) _buildResizeSash(),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                _buildTabBar(),
                if (_isLive) _buildForTurnBar() else _buildReadOnlyBar(),
                const Divider(height: 1, color: ObsidianTokens.hairline),
                Expanded(
                    child: _isLive ? _buildLiveBody() : _buildReadOnlyBody()),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildResizeSash() {
    final active = _sashHovered || _sashDragging;
    return MouseRegion(
      cursor: SystemMouseCursors.resizeColumn,
      onEnter: (_) => setState(() => _sashHovered = true),
      onExit: (_) => setState(() => _sashHovered = false),
      child: GestureDetector(
        key: const Key('code-review-resize-sash'),
        behavior: HitTestBehavior.translucent,
        onHorizontalDragStart: (_) => setState(() => _sashDragging = true),
        onHorizontalDragEnd: (_) => setState(() => _sashDragging = false),
        onHorizontalDragCancel: () => setState(() => _sashDragging = false),
        onHorizontalDragUpdate: _handleSashDrag,
        onDoubleTap: () {
          ref.read(reviewPaneWidthFractionProvider.notifier).state =
              kDefaultReviewPaneFraction;
        },
        child: SizedBox(
          width: 6,
          child: Align(
            alignment: Alignment.centerLeft,
            child: AnimatedContainer(
              duration: const Duration(milliseconds: 120),
              width: active ? 2 : 1,
              color: active ? const Color(0xFF3B82F6) : ObsidianTokens.hairline,
            ),
          ),
        ),
      ),
    );
  }

  void _handleSashDrag(DragUpdateDetails details) {
    final totalWidth = widget.maxSplitWidth;
    if (totalWidth == null || totalWidth <= 0) return;
    final currentFraction = ref.read(reviewPaneWidthFractionProvider);
    final currentWidth = computeReviewPaneWidth(totalWidth, currentFraction);
    final nextWidth = currentWidth - details.delta.dx;
    final minFraction = (380.0 / totalWidth).clamp(0.2, 0.5);
    final maxFraction =
        ((totalWidth - 380.0) / totalWidth).clamp(minFraction, 0.85);
    ref.read(reviewPaneWidthFractionProvider.notifier).state =
        (nextWidth / totalWidth).clamp(minFraction, maxFraction);
  }

  Widget _buildTabBar() {
    return SizedBox(
      height: 50,
      child: Row(
        children: [
          const SizedBox(width: 14),
          Expanded(
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(
                children: [
                  Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
                    decoration: BoxDecoration(
                      color: const Color(0xFF16181D),
                      borderRadius: BorderRadius.circular(7),
                      border: Border.all(color: const Color(0xFF252833)),
                    ),
                    child: const Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(
                          'Review',
                          style: TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w500,
                            color: Color(0xFFF4F4F5),
                          ),
                        ),
                        SizedBox(width: 6),
                        Icon(Icons.add, size: 14, color: Color(0xFF71717A)),
                      ],
                    ),
                  ),
                  if (_isLive ||
                      (ref.watch(codeReviewProvider).diff?.files.isNotEmpty ??
                          false)) ...[
                    const SizedBox(width: 8),
                    OutlinedButton(
                      key: const Key('code-review-audit-diff-button'),
                      style: OutlinedButton.styleFrom(
                        foregroundColor: const Color(0xFF93C5FD),
                        side: const BorderSide(color: Color(0xFF252833)),
                        padding: const EdgeInsets.symmetric(
                            horizontal: 10, vertical: 6),
                        minimumSize: const Size(0, 30),
                        tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(7),
                        ),
                      ),
                      onPressed: _isAuditing ? null : _triggerAuditDiff,
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          if (_isAuditing) ...[
                            const SizedBox(
                              width: 11,
                              height: 11,
                              child: CircularProgressIndicator(
                                strokeWidth: 1.6,
                                color: Color(0xFF93C5FD),
                              ),
                            ),
                            const SizedBox(width: 6),
                          ],
                          Text(
                            _isAuditing ? 'Auditing…' : 'Security Audit',
                            style: const TextStyle(
                                fontSize: 11.5, fontWeight: FontWeight.w500),
                          ),
                        ],
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ),
          if (_isLive) ...[
            _buildCommitSplitButton(),
            const SizedBox(width: 4),
          ],
          if (widget.maxSplitWidth != null) _buildExpandButton(),
          IconButton(
            key: const Key('code-review-close'),
            icon: const Icon(Icons.close, size: 18, color: Color(0xFF71717A)),
            tooltip: 'Close review',
            onPressed: _close,
          ),
          const SizedBox(width: 6),
        ],
      ),
    );
  }

  Widget _buildExpandButton() {
    final fraction = ref.watch(reviewPaneWidthFractionProvider);
    final isExpanded = fraction >= 0.72;
    return IconButton(
      key: const Key('code-review-expand-button'),
      icon: Icon(
        isExpanded ? Icons.close_fullscreen : Icons.open_in_full,
        size: 16,
        color: const Color(0xFF71717A),
      ),
      tooltip: isExpanded ? 'Restore panel width' : 'Expand panel',
      onPressed: () {
        ref.read(reviewPaneWidthFractionProvider.notifier).state = isExpanded
            ? kDefaultReviewPaneFraction
            : kExpandedReviewPaneFraction;
      },
    );
  }

  Widget _buildCommitSplitButton() {
    final isCommitting = ref.watch(codeReviewProvider).isCommitting;
    return Container(
      height: 28,
      decoration: BoxDecoration(
        color: isCommitting ? const Color(0xFF1E3A8A) : const Color(0xFF2563EB),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          InkWell(
            key: const Key('code-review-draft-pr-button'),
            onTap: isCommitting ? null : _openCommitDialog,
            borderRadius:
                const BorderRadius.horizontal(left: Radius.circular(8)),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
              child: Text(
                isCommitting ? 'Committing…' : 'Commit',
                style: const TextStyle(
                  color: Colors.white,
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
          ),
          Container(
            width: 1,
            height: 16,
            color: Colors.white.withValues(alpha: 0.22),
          ),
          PopupMenuButton<String>(
            tooltip: 'More review actions',
            color: const Color(0xFF1C1C1F),
            elevation: 10,
            offset: const Offset(0, 32),
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(12),
              side: const BorderSide(color: Color(0xFF34343A)),
            ),
            onSelected: (action) {
              switch (action) {
                case 'commit':
                  _openCommitDialog();
                case 'apply':
                  final files = ref.read(codeReviewProvider).diff?.files ??
                      const <CodeReviewDiffFile>[];
                  for (final f in files) {
                    ref.read(codeReviewProvider.notifier).acceptFile(f.path);
                  }
                case 'discard':
                  _close();
              }
            },
            itemBuilder: (_) => const [
              PopupMenuItem<String>(
                value: 'commit',
                height: 36,
                child: Row(
                  children: [
                    Icon(Icons.commit, size: 15, color: Color(0xFFE4E4E7)),
                    SizedBox(width: 8),
                    Text('Commit / Open Draft PR',
                        style: TextStyle(
                            color: Color(0xFFE4E4E7), fontSize: 12.5)),
                  ],
                ),
              ),
              PopupMenuItem<String>(
                key: Key('code-review-apply-locally-button'),
                value: 'apply',
                height: 36,
                child: Row(
                  children: [
                    Icon(Icons.download_done_outlined,
                        size: 15, color: Color(0xFFE4E4E7)),
                    SizedBox(width: 8),
                    Text('Apply Locally',
                        style: TextStyle(
                            color: Color(0xFFE4E4E7), fontSize: 12.5)),
                  ],
                ),
              ),
              PopupMenuDivider(height: 8),
              PopupMenuItem<String>(
                key: Key('code-review-discard-button'),
                value: 'discard',
                height: 36,
                child: Row(
                  children: [
                    Icon(Icons.delete_outline,
                        size: 15, color: Color(0xFFF87171)),
                    SizedBox(width: 8),
                    Text('Discard',
                        style: TextStyle(
                            color: Color(0xFFF87171), fontSize: 12.5)),
                  ],
                ),
              ),
            ],
            child: const Padding(
              padding: EdgeInsets.symmetric(horizontal: 6, vertical: 5),
              child: Icon(
                Icons.keyboard_arrow_down,
                size: 15,
                color: Colors.white,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Future<void> _triggerAuditDiff() async {
    if (_isAuditing) return;
    setState(() => _isAuditing = true);
    try {
      final files = ref
              .read(codeReviewProvider)
              .diff
              ?.files
              .map((f) => f.path)
              .toList() ??
          const <String>[];
      final repo = ref.read(selectedIndexedRepoProvider);
      final auditSummary = await ref
          .read(codeReviewProvider.notifier)
          .runSecurityDiffAudit(files: files, repo: repo);
      if (!mounted) return;
      ref.read(pendingSecurityThreadPromptProvider.notifier).state =
          auditSummary;
    } finally {
      if (mounted) {
        setState(() => _isAuditing = false);
      }
    }
  }

  Widget _buildForTurnBar() {
    final review = widget.review;
    final prompt = review.turnPrompt;
    final label = (prompt != null && prompt.trim().isNotEmpty)
        ? prompt.trim()
        : (review.turnId.isNotEmpty ? review.turnId : 'Current turn');
    final reviewState = ref.watch(codeReviewProvider);
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 10, 16, 10),
      child: Row(
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
            decoration: BoxDecoration(
              color: ObsidianTokens.bubble,
              borderRadius: BorderRadius.circular(5),
              border: Border.all(color: ObsidianTokens.borderStrong),
            ),
            child: const Text(
              'For Turn',
              style: TextStyle(fontSize: 11, color: Color(0xFFD4D4D8)),
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              label,
              overflow: TextOverflow.ellipsis,
              maxLines: 1,
              style: const TextStyle(fontSize: 11.5, color: Color(0xFFA1A1AA)),
            ),
          ),
          const SizedBox(width: 12),
          ElevatedButton(
            key: const Key('code-review-commit-button'),
            onPressed: reviewState.isCommitting ? null : _openCommitDialog,
            style: ElevatedButton.styleFrom(
              backgroundColor: const Color(0xFF1D4ED8),
              foregroundColor: Colors.white,
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(7),
              ),
            ),
            child: const Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text('Commit',
                    style:
                        TextStyle(fontSize: 11.5, fontWeight: FontWeight.w600)),
                SizedBox(width: 4),
                Icon(Icons.keyboard_arrow_down, size: 14),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildReadOnlyBar() {
    final path = _readOnlyPath;
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 10, 16, 10),
      child: Row(
        children: [
          Container(
            key: const Key('code-review-read-only-badge'),
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
            decoration: BoxDecoration(
              color: ObsidianTokens.bubble,
              borderRadius: BorderRadius.circular(5),
              border: Border.all(color: ObsidianTokens.borderStrong),
            ),
            child: const Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(Icons.lock_outline, size: 12, color: Color(0xFFA1A1AA)),
                SizedBox(width: 5),
                Text(
                  'Read-only',
                  style: TextStyle(fontSize: 11, color: Color(0xFFD4D4D8)),
                ),
              ],
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              path ?? 'No file selected',
              overflow: TextOverflow.ellipsis,
              maxLines: 1,
              style: const TextStyle(
                fontSize: 11.5,
                fontFamily: 'monospace',
                color: Color(0xFFA1A1AA),
              ),
            ),
          ),
          if (_isReadOnlyMarkdown) ...[
            const SizedBox(width: 10),
            _buildMarkdownModeToggle(),
          ],
        ],
      ),
    );
  }

  Widget _buildMarkdownModeToggle() {
    return Container(
      key: const Key('code-review-markdown-toggle'),
      padding: const EdgeInsets.all(2),
      decoration: BoxDecoration(
        color: ObsidianTokens.bubble,
        borderRadius: BorderRadius.circular(7),
        border: Border.all(color: ObsidianTokens.borderStrong),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          _buildToggleOption(
            key: const Key('code-review-markdown-preview-toggle'),
            label: 'Preview',
            icon: Icons.article_outlined,
            selected: _showMarkdownPreview,
            onTap: () {
              if (!_showMarkdownPreview) {
                setState(() => _showMarkdownPreview = true);
              }
            },
          ),
          _buildToggleOption(
            key: const Key('code-review-markdown-raw-toggle'),
            label: 'Raw',
            icon: Icons.code,
            selected: !_showMarkdownPreview,
            onTap: () {
              if (_showMarkdownPreview) {
                setState(() => _showMarkdownPreview = false);
              }
            },
          ),
        ],
      ),
    );
  }

  Widget _buildToggleOption({
    required Key key,
    required String label,
    required IconData icon,
    required bool selected,
    required VoidCallback onTap,
  }) {
    return InkWell(
      key: key,
      onTap: onTap,
      borderRadius: BorderRadius.circular(5),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 140),
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        decoration: BoxDecoration(
          color: selected ? const Color(0xFF27272A) : Colors.transparent,
          borderRadius: BorderRadius.circular(5),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              icon,
              size: 12,
              color:
                  selected ? const Color(0xFFF4F4F5) : const Color(0xFF71717A),
            ),
            const SizedBox(width: 4),
            Text(
              label,
              style: TextStyle(
                fontSize: 11,
                fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
                color: selected
                    ? const Color(0xFFF4F4F5)
                    : const Color(0xFFA1A1AA),
              ),
            ),
          ],
        ),
      ),
    );
  }

  String? get _readOnlyPath =>
      widget.review.focusedPath ??
      (widget.review.files.isNotEmpty ? widget.review.files.first.path : null);

  // ---- Live sandbox body -------------------------------------------------

  Widget _buildLiveBody() {
    final state = ref.watch(codeReviewProvider);
    if (state.isLoading && state.diff == null) {
      return const Center(child: CircularProgressIndicator());
    }
    if (state.error != null && state.diff == null) {
      return _buildErrorState(state.error!);
    }
    final diff = state.diff;
    final files = diff?.files ?? const <CodeReviewDiffFile>[];
    return Row(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Expanded(
          child: files.isEmpty
              ? const Center(
                  child: Text(
                    'No changes in this session.',
                    style: TextStyle(fontSize: 12.5, color: Color(0xFFA1A1AA)),
                  ),
                )
              : SingleChildScrollView(
                  controller: _scrollController,
                  padding: const EdgeInsets.all(14),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (state.error != null) _buildInlineError(state.error!),
                      for (final file in files) _buildFileCard(file, state),
                    ],
                  ),
                ),
        ),
        _buildAgentEditsRail(files),
      ],
    );
  }

  Widget _buildErrorState(String error) {
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(
            error,
            style: const TextStyle(fontSize: 12.5, color: Color(0xFFFCA5A5)),
          ),
          const SizedBox(height: 12),
          OutlinedButton(
            onPressed: () {
              _loadStarted = false;
              _maybeLoad();
            },
            child: const Text('Retry'),
          ),
        ],
      ),
    );
  }

  Widget _buildInlineError(String error) {
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: const Color(0xFF2A1215),
        borderRadius: BorderRadius.circular(6),
      ),
      child: Text(
        error,
        style: const TextStyle(fontSize: 11.5, color: Color(0xFFFCA5A5)),
      ),
    );
  }
}
