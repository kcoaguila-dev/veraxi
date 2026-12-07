import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:veraxi_app/core/providers/indexed_sources_provider.dart';
import 'package:veraxi_app/core/providers/workspace_mode_provider.dart';
import 'package:veraxi_app/core/theme_extension.dart';

/// Counts only additional sources beyond the already-active workspace repo
/// so the pill badge never shows a ghost count for the implicit project repo.
int countExtraSelectedSources(
  CodeSelectedSources selected,
  String? activeRepoKey,
) {
  final extraRepos = activeRepoKey == null
      ? selected.repoKeys.length
      : selected.repoKeys.where((k) => k != activeRepoKey).length;
  return extraRepos + selected.docIds.length;
}

/// Formats the composer pill label for [extraCount] additional sources.
String formatSourcesPillLabel(int extraCount) {
  if (extraCount == 0) return 'All sources';
  if (extraCount == 1) return '1 source';
  return '$extraCount sources';
}

/// Keeps only Knowledge Hub documents (`category == 'doc'`) and excludes any
/// entry matching [activeRepoKey] so repos and feeds never leak into Docs.
List<IndexedSourceSummary> filterKnowledgeHubDocs(
  List<IndexedSourceSummary> sources,
  String? activeRepoKey,
) {
  return sources
      .where((doc) => doc.category == 'doc' && doc.id != activeRepoKey)
      .toList();
}

/// The `N sources` pill rendered in the Code composer, with its
/// 320px anchored popover for choosing the thread's source scope.
///
/// Repos come from [indexedReposProvider] (GET /api/v1/code/repos,
/// populated by the workbench) and Knowledge Hub documents from
/// [indexedKnowledgeSourcesProvider] (GET /api/admin/sources, synced
/// into `core/` by the Knowledge Hub view model — features never
/// import another feature's view models directly). Every toggle
/// writes straight to [codeSelectedSourcesProvider], which the next
/// send stamps as `source_scope`.
class CodeSourcesPill extends ConsumerStatefulWidget {
  final bool compact;

  const CodeSourcesPill({super.key, this.compact = false});

  @override
  ConsumerState<CodeSourcesPill> createState() => _CodeSourcesPillState();
}

class _CodeSourcesPillState extends ConsumerState<CodeSourcesPill> {
  final OverlayPortalController _overlayController = OverlayPortalController();
  final LayerLink _link = LayerLink();

  @override
  void initState() {
    super.initState();
    // Pre-fetch Knowledge Hub sources on composer mount so opening the
    // popover renders all available sources immediately without delay.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      ensureIndexedKnowledgeSourcesLoaded(ref);
    });
  }

  @override
  Widget build(BuildContext context) {
    return CompositedTransformTarget(
      link: _link,
      child: OverlayPortal(
        controller: _overlayController,
        overlayChildBuilder: (context) {
          return Positioned(
            width: 320,
            child: CompositedTransformFollower(
              link: _link,
              targetAnchor: Alignment.topRight,
              followerAnchor: Alignment.bottomRight,
              offset: const Offset(0, -8),
              child: _CodeSourcesPopover(
                onClose: () => _overlayController.hide(),
              ),
            ),
          );
        },
        child: Consumer(
          builder: (context, ref, _) {
            final selected = ref.watch(codeSelectedSourcesProvider);
            final workspaceMode = ref.watch(workspaceModeProvider);
            final activeRepoKey = workspaceMode == WorkspaceMode.code
                ? ref.watch(selectedIndexedRepoProvider)
                : null;
            final count = countExtraSelectedSources(selected, activeRepoKey);
            final ext = Theme.of(context).extension<AppThemeExtension>()!;
            return InkWell(
              onTap: () {
                if (MediaQuery.sizeOf(context).width < 800) {
                  showModalBottomSheet<void>(
                    context: context,
                    isScrollControlled: true,
                    backgroundColor: Colors.transparent,
                    builder: (sheetCtx) => SafeArea(
                      top: false,
                      child: Padding(
                        padding: EdgeInsets.only(
                          left: 12,
                          right: 12,
                          bottom: MediaQuery.viewInsetsOf(sheetCtx).bottom + 12,
                        ),
                        child: _CodeSourcesPopover(
                          onClose: () => Navigator.of(sheetCtx).pop(),
                        ),
                      ),
                    ),
                  );
                  return;
                }
                if (_overlayController.isShowing) {
                  _overlayController.hide();
                } else {
                  _overlayController.show();
                }
              },
              borderRadius: BorderRadius.circular(12),
              child: Container(
                padding: EdgeInsets.symmetric(
                  horizontal: widget.compact ? 7 : 8,
                  vertical: 4,
                ),
                decoration: BoxDecoration(
                  color: ext.cardBackground,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: ext.borderColorStrong),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    const Icon(
                      Icons.library_books_outlined,
                      size: 13,
                      color: Color(0xFFA1A1AA),
                    ),
                    if (!widget.compact) ...[
                      const SizedBox(width: 5),
                      Text(
                        formatSourcesPillLabel(count),
                        style: const TextStyle(
                          color: Color(0xFFD4D4D8),
                          fontSize: 11.5,
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                    ] else ...[
                      const SizedBox(width: 4),
                      Text(
                        count > 0 ? '$count' : 'All',
                        style: TextStyle(
                          color: count > 0
                              ? const Color(0xFF60A5FA)
                              : const Color(0xFFD4D4D8),
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            );
          },
        ),
      ),
    );
  }
}

class _CodeSourcesPopover extends ConsumerStatefulWidget {
  final VoidCallback onClose;

  const _CodeSourcesPopover({required this.onClose});

  @override
  ConsumerState<_CodeSourcesPopover> createState() =>
      _CodeSourcesPopoverState();
}

class _CodeSourcesPopoverState extends ConsumerState<_CodeSourcesPopover> {
  String _filter = '';
  String? _deletingDocId;
  bool _dialogOpen = false;

  @override
  void initState() {
    super.initState();
    // Make sure the Knowledge Hub documents list is loaded even when
    // the hub screen has not been visited yet this session.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      ensureIndexedKnowledgeSourcesLoaded(ref);
    });
  }

  bool _matches(String label) =>
      _filter.isEmpty || label.toLowerCase().contains(_filter.toLowerCase());

  void _selectVisible(
    StateController<CodeSelectedSources> notifier,
    CodeSelectedSources current,
    Set<String> visibleRepoKeys,
    Set<String> visibleDocIds,
  ) {
    notifier.state = CodeSelectedSources(
      repoKeys: {...current.repoKeys, ...visibleRepoKeys},
      docIds: {...current.docIds, ...visibleDocIds},
    );
  }

  void _deselectVisible(
    StateController<CodeSelectedSources> notifier,
    CodeSelectedSources current,
    Set<String> visibleRepoKeys,
    Set<String> visibleDocIds,
    String? activeRepoKey,
  ) {
    final nextRepos = {...current.repoKeys}
      ..removeWhere((k) => visibleRepoKeys.contains(k) && k != activeRepoKey);
    final nextDocs = {...current.docIds}..removeAll(visibleDocIds);
    notifier.state = CodeSelectedSources(repoKeys: nextRepos, docIds: nextDocs);
  }

  Future<void> _confirmAndDeleteDoc(
    BuildContext context,
    IndexedSourceSummary doc,
    AppThemeExtension ext,
  ) async {
    _dialogOpen = true;
    bool? confirmed;
    try {
      confirmed = await showDialog<bool>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          backgroundColor: ext.cardBackground,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(14),
            side: BorderSide(color: ext.borderColorStrong),
          ),
          title: const Text(
            'Delete source?',
            style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600),
          ),
          content: Text(
            'Permanently remove "${doc.name}" from Knowledge Hub (Neo4j + Qdrant)?',
            style: TextStyle(color: ext.textTertiary, fontSize: 13),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              style: FilledButton.styleFrom(
                backgroundColor: const Color(0xFFEF4444),
              ),
              onPressed: () => Navigator.of(dialogContext).pop(true),
              child: const Text('Delete'),
            ),
          ],
        ),
      );
    } finally {
      _dialogOpen = false;
    }
    if (confirmed != true || !mounted) return;

    setState(() => _deletingDocId = doc.id);
    try {
      await deleteIndexedKnowledgeSource(
        ref,
        sourceId: doc.id,
        category: doc.category,
      );
    } catch (e) {
      if (!context.mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Failed to delete source: $e')),
      );
    } finally {
      if (mounted) {
        setState(() => _deletingDocId = null);
      }
    }
  }

  String _activeRepoDisplayName(
    List<IndexedRepoItem> repos,
    String activeRepoKey,
  ) {
    for (final repo in repos) {
      if (repo.repoKey == activeRepoKey) return repo.displayName;
    }
    return activeRepoKey;
  }

  @override
  Widget build(BuildContext context) {
    final repos = ref.watch(indexedReposProvider);
    final workspaceMode = ref.watch(workspaceModeProvider);
    final activeRepoKey = workspaceMode == WorkspaceMode.code
        ? ref.watch(selectedIndexedRepoProvider)
        : null;
    final docs = ref.watch(indexedKnowledgeSourcesProvider);
    final isLoadingDocs = ref.watch(indexedKnowledgeSourcesLoadingProvider);
    final selected = ref.watch(codeSelectedSourcesProvider);
    final notifier = ref.read(codeSelectedSourcesProvider.notifier);

    // Exclude the repo already selected in the composer's top bar to avoid
    // showing it redundantly as an extra source, and keep only doc-category
    // entries in Knowledge Hub Docs.
    final otherRepos =
        repos.where((repo) => repo.repoKey != activeRepoKey).toList();
    final docSources = filterKnowledgeHubDocs(docs, activeRepoKey);
    final visibleRepos =
        otherRepos.where((repo) => _matches(repo.displayName)).toList();
    final visibleDocs = docSources.where((doc) => _matches(doc.name)).toList();
    final visibleKeys = <String>{for (final repo in visibleRepos) repo.repoKey};
    final visibleDocIds = <String>{for (final doc in visibleDocs) doc.id};
    final hasVisible = visibleKeys.isNotEmpty || visibleDocIds.isNotEmpty;
    final allVisibleSelected = hasVisible &&
        selected.repoKeys.containsAll(visibleKeys) &&
        selected.docIds.containsAll(visibleDocIds);

    return TapRegion(
      onTapOutside: (_) {
        if (_dialogOpen || _deletingDocId != null) return;
        widget.onClose();
      },
      child: TweenAnimationBuilder<double>(
        tween: Tween(begin: 0.0, end: 1.0),
        duration: const Duration(milliseconds: 110),
        curve: Curves.easeOutCubic,
        builder: (context, t, child) => Opacity(
          opacity: t,
          child: Transform.scale(
            scale: 0.97 + (0.03 * t),
            alignment: Alignment.bottomRight,
            child: child,
          ),
        ),
        child: Material(
          color: Colors.transparent,
          elevation: 0,
          child: Builder(
            builder: (context) {
              final ext = Theme.of(context).extension<AppThemeExtension>()!;
              final onSurface = Theme.of(context).colorScheme.onSurface;
              return Container(
                width: 320,
                constraints: const BoxConstraints(maxHeight: 380),
                decoration: BoxDecoration(
                  color: ext.cardBackground,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: ext.borderColorStrong),
                  boxShadow: [
                    BoxShadow(
                      color: Colors.black.withValues(alpha: 0.45),
                      blurRadius: 16,
                      offset: const Offset(0, 6),
                    ),
                  ],
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Padding(
                      padding: const EdgeInsets.fromLTRB(12, 10, 8, 6),
                      child: Row(
                        children: [
                          Expanded(
                            child: TextField(
                              style:
                                  TextStyle(color: onSurface, fontSize: 12.5),
                              cursorColor: onSurface,
                              decoration: InputDecoration(
                                hintText: 'Search sources',
                                hintStyle: TextStyle(
                                    color: ext.textTertiary, fontSize: 12.5),
                                isDense: true,
                                border: InputBorder.none,
                                contentPadding:
                                    const EdgeInsets.symmetric(vertical: 6),
                              ),
                              onChanged: (value) =>
                                  setState(() => _filter = value),
                            ),
                          ),
                          if (hasVisible)
                            TextButton(
                              onPressed: () {
                                if (allVisibleSelected) {
                                  _deselectVisible(
                                    notifier,
                                    selected,
                                    visibleKeys,
                                    visibleDocIds,
                                    activeRepoKey,
                                  );
                                } else {
                                  _selectVisible(
                                    notifier,
                                    selected,
                                    visibleKeys,
                                    visibleDocIds,
                                  );
                                }
                              },
                              child: Text(
                                allVisibleSelected
                                    ? 'Deselect all'
                                    : 'Select all',
                                style: const TextStyle(
                                  color: Color(0xFF4F8EF7),
                                  fontSize: 11.5,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                            ),
                        ],
                      ),
                    ),
                    if (isLoadingDocs && visibleDocs.isEmpty)
                      const LinearProgressIndicator(minHeight: 1.5),
                    Divider(height: 1, color: ext.borderColor),
                    Flexible(
                      child: SingleChildScrollView(
                        padding: const EdgeInsets.symmetric(vertical: 6),
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            if (activeRepoKey != null && _filter.isEmpty)
                              _ActiveWorkspaceBanner(
                                label: _activeRepoDisplayName(
                                    repos, activeRepoKey),
                              ),
                            if (visibleRepos.isNotEmpty)
                              _SourcesSectionLabel(
                                activeRepoKey != null
                                    ? 'Reference Repos'
                                    : 'Indexed Repos',
                              ),
                            for (final repo in visibleRepos)
                              _SourceCheckboxRow(
                                icon: Icons.folder_outlined,
                                label: repo.displayName,
                                subtitle: repo.subtitle,
                                checked:
                                    selected.repoKeys.contains(repo.repoKey),
                                onChanged: () => notifier.state =
                                    selected.toggleRepoKey(repo.repoKey),
                              ),
                            if (visibleDocs.isNotEmpty)
                              const _SourcesSectionLabel('Knowledge Hub Docs'),
                            for (final doc in visibleDocs)
                              _SourceCheckboxRow(
                                icon: doc.type == 'URL'
                                    ? Icons.language_outlined
                                    : Icons.description_outlined,
                                label: doc.name,
                                subtitle: doc.subtitle,
                                checked: selected.docIds.contains(doc.id),
                                isDeleting: _deletingDocId == doc.id,
                                onChanged: () => notifier.state =
                                    selected.toggleDocId(doc.id),
                                onDelete: _deletingDocId == null
                                    ? () =>
                                        _confirmAndDeleteDoc(context, doc, ext)
                                    : null,
                              ),
                            if (visibleRepos.isEmpty && visibleDocs.isEmpty)
                              Padding(
                                padding: const EdgeInsets.all(12),
                                child: Text(
                                  isLoadingDocs
                                      ? 'Loading sources...'
                                      : 'No sources match.',
                                  style: TextStyle(
                                      color: ext.textTertiary, fontSize: 12),
                                ),
                              ),
                          ],
                        ),
                      ),
                    ),
                    Divider(height: 1, color: ext.borderColor),
                    InkWell(
                      onTap: () {
                        widget.onClose();
                        context.go('/knowledge-hub');
                      },
                      child: const Padding(
                        padding:
                            EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                        child: Text(
                          '+ Add sources in Knowledge Hub ->',
                          style: TextStyle(
                            color: Color(0xFF4F8EF7),
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              );
            },
          ),
        ),
      ),
    );
  }
}

class _SourcesSectionLabel extends StatelessWidget {
  final String label;

  const _SourcesSectionLabel(this.label);

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 6, 12, 2),
      child: Text(
        label,
        style: const TextStyle(
          color: Color(0xFF6E6E6E),
          fontSize: 10.5,
          fontWeight: FontWeight.w700,
          letterSpacing: 0.6,
        ),
      ),
    );
  }
}

class _ActiveWorkspaceBanner extends StatelessWidget {
  final String label;

  const _ActiveWorkspaceBanner({required this.label});

  @override
  Widget build(BuildContext context) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    return Container(
      margin: const EdgeInsets.fromLTRB(10, 2, 10, 8),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: ext.surfaceHighlight,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: ext.borderColor),
      ),
      child: Row(
        children: [
          Icon(Icons.folder_outlined, size: 15, color: ext.iconColor),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  label,
                  style: const TextStyle(
                    color: Color(0xFFE4E4E7),
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                  ),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                Text(
                  'Active Workspace',
                  style: TextStyle(color: ext.textTertiary, fontSize: 10.5),
                ),
              ],
            ),
          ),
          const SizedBox(width: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
            decoration: BoxDecoration(
              color: const Color(0xFF1E293B),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: const Color(0xFF334155)),
            ),
            child: const Text(
              'Included',
              style: TextStyle(
                color: Color(0xFF93C5FD),
                fontSize: 10,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _SourceCheckboxRow extends StatelessWidget {
  final IconData icon;
  final String label;
  final String subtitle;
  final bool checked;
  final bool isDeleting;
  final VoidCallback onChanged;
  final VoidCallback? onDelete;

  const _SourceCheckboxRow({
    required this.icon,
    required this.label,
    required this.subtitle,
    required this.checked,
    this.isDeleting = false,
    required this.onChanged,
    this.onDelete,
  });

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onChanged,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
        child: Row(
          children: [
            Checkbox(
              value: checked,
              onChanged: (_) => onChanged(),
              visualDensity: VisualDensity.compact,
              materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
            ),
            const SizedBox(width: 4),
            Icon(icon, size: 14, color: const Color(0xFF71717A)),
            const SizedBox(width: 6),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    label,
                    style: const TextStyle(
                      color: Color(0xFFE4E4E7),
                      fontSize: 12.5,
                      fontWeight: FontWeight.w500,
                    ),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                  if (subtitle.isNotEmpty)
                    Text(
                      subtitle,
                      style: const TextStyle(
                        color: Color(0xFF6E6E6E),
                        fontSize: 11,
                      ),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                ],
              ),
            ),
            if (isDeleting)
              const Padding(
                padding: EdgeInsets.symmetric(horizontal: 6),
                child: SizedBox(
                  width: 14,
                  height: 14,
                  child: CircularProgressIndicator(strokeWidth: 1.5),
                ),
              )
            else if (onDelete != null)
              IconButton(
                tooltip: 'Delete source from Knowledge Hub',
                padding: EdgeInsets.zero,
                constraints: const BoxConstraints(minWidth: 26, minHeight: 26),
                icon: const Icon(
                  Icons.delete_outline,
                  size: 15,
                  color: Color(0xFF71717A),
                ),
                onPressed: onDelete,
              ),
          ],
        ),
      ),
    );
  }
}
