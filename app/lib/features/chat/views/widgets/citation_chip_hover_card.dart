// ignore_for_file: invalid_use_of_protected_member

part of 'citation_chip.dart';

extension _CitationChipStatePart on _CitationChipState {
  Widget _buildHoverCard() {
    final ext = Theme.of(context).extension<AppThemeExtension>();
    final cardBg = ext?.cardBackground ?? const Color(0xFF1F1F1F);
    final activeSource = _sources[_currentIndex];
    final codeTarget = _codeTargetFor(activeSource);
    if (codeTarget != null) {
      final cardArgs = (
        target: codeTarget,
        index: _currentIndex,
        total: _sources.length,
        onPrev:
            _currentIndex > 0 ? () => setState(() => _currentIndex--) : null,
        onNext: _currentIndex < _sources.length - 1
            ? () => setState(() => _currentIndex++)
            : null,
        onOpenReview: () => _openCodeTarget(codeTarget),
      );
      final resolvedTitle = _resolveTitleFor(activeSource);
      final sourceTitle =
          resolvedTitle.isNotEmpty ? resolvedTitle : activeSource.rawText;
      final sourceSnippet = _resolveSnippetFor(activeSource);
      final container = _ambientContainer();
      if (container != null) {
        return UncontrolledProviderScope(
          container: container,
          child: LiveCodeCitationHoverCard(
            target: cardArgs.target,
            sourceTitle: sourceTitle,
            sourceSnippet: sourceSnippet,
            index: cardArgs.index,
            total: cardArgs.total,
            onPrev: cardArgs.onPrev,
            onNext: cardArgs.onNext,
            onOpenReview: cardArgs.onOpenReview,
          ),
        );
      }
      return CodeCitationHoverCard(
        target: cardArgs.target,
        sourceTitle: sourceTitle,
        sourceSnippet: sourceSnippet,
        index: cardArgs.index,
        total: cardArgs.total,
        onPrev: cardArgs.onPrev,
        onNext: cardArgs.onNext,
        onOpenReview: cardArgs.onOpenReview,
        asyncContent: null,
      );
    }

    return Material(
      color: Colors.transparent,
      elevation: 12,
      child: Container(
        width: 320,
        decoration: BoxDecoration(
          color: cardBg,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: const Color(0xFF2E2E2E)),
          boxShadow: [
            BoxShadow(
              color: Colors.black.withValues(alpha: 0.6),
              blurRadius: 20,
              offset: const Offset(0, 8),
            ),
          ],
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (_sources.length > 1) ...[
              _buildMultiSourceHeader(cardBg),
              const Divider(height: 1, color: Color(0xFF2E2E2E)),
            ],
            _buildActiveSourceBody(activeSource),
          ],
        ),
      ),
    );
  }

  Widget _buildMultiSourceHeader(Color cardBg) {
    final canPrev = _currentIndex > 0;
    final canNext = _currentIndex < _sources.length - 1;

    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      child: Row(
        children: [
          _buildNavButton(
            icon: Icons.chevron_left,
            enabled: canPrev,
            onTap: () {
              if (!canPrev) return;
              _cancelHideTimer();
              setState(() => _currentIndex--);
            },
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 4),
            child: Text(
              '${_currentIndex + 1}/${_sources.length}',
              style: const TextStyle(
                color: Color(0xFFA0A0A0),
                fontSize: 12,
                fontWeight: FontWeight.w500,
              ),
            ),
          ),
          _buildNavButton(
            icon: Icons.chevron_right,
            enabled: canNext,
            onTap: () {
              if (!canNext) return;
              _cancelHideTimer();
              setState(() => _currentIndex++);
            },
          ),
          const Spacer(),
          _buildOverlappingFavicons(cardBg),
          const SizedBox(width: 6),
          Text(
            '${_sources.length} sources',
            style: const TextStyle(
              color: Color(0xFFCCCCCC),
              fontSize: 11,
              fontWeight: FontWeight.w500,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildNavButton({
    required IconData icon,
    required bool enabled,
    required VoidCallback onTap,
  }) {
    return InkWell(
      onTap: enabled ? onTap : null,
      borderRadius: BorderRadius.circular(4),
      child: Padding(
        padding: const EdgeInsets.all(2),
        child: Icon(
          icon,
          size: 16,
          color: enabled ? const Color(0xFFCCCCCC) : const Color(0xFF555555),
        ),
      ),
    );
  }

  Widget _buildOverlappingFavicons(Color cardBg) {
    final preview = _sources.take(3).toList();
    return SizedBox(
      width: 15.0 + (preview.length - 1) * 9.0,
      height: 15,
      child: Stack(
        children: List.generate(preview.length, (index) {
          final renderIndex = preview.length - 1 - index;
          final favUrl = _faviconUrlFor(preview[renderIndex]);
          return Positioned(
            left: renderIndex * 9.0,
            child: Container(
              width: 15,
              height: 15,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: const Color(0xFF2E2E2E),
                border: Border.all(color: cardBg, width: 1.5),
              ),
              child: ClipOval(
                child: favUrl.isNotEmpty
                    ? Image.network(
                        favUrl,
                        width: 12,
                        height: 12,
                        errorBuilder: (_, __, ___) => const Icon(
                          Icons.language,
                          size: 9,
                          color: Colors.white54,
                        ),
                      )
                    : const Icon(
                        Icons.language,
                        size: 9,
                        color: Colors.white54,
                      ),
              ),
            ),
          );
        }),
      ),
    );
  }

  double? _extractFusedScore(_ResolvedSource source) {
    final data = source.sourceData;
    if (data == null) return null;
    final provenance = data['provenance'];
    final raw =
        provenance is Map ? provenance['fused_score'] : data['fused_score'];
    return raw is num ? raw.toDouble() : null;
  }

  List<String> _extractProvenanceLegs(_ResolvedSource source) {
    final provenance = source.sourceData?['provenance'];
    if (provenance is! Map || provenance['legs'] is! List) return const [];
    return [
      for (final leg in provenance['legs'] as List)
        if (leg is String) leg,
    ];
  }

  bool _hasGraphPath(_ResolvedSource source) {
    final provenance = source.sourceData?['provenance'];
    return provenance is Map &&
        provenance['graph_path'] is List &&
        (provenance['graph_path'] as List).length >= 2;
  }

  Widget _buildCompactBadge(String label, Color color) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.15),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: color),
      ),
      child: Text(
        label,
        style: const TextStyle(
          color: Colors.white,
          fontSize: 10,
          fontWeight: FontWeight.w500,
        ),
      ),
    );
  }

  Widget _buildActiveSourceBody(_ResolvedSource source) {
    final title = _resolveTitleFor(source);
    final snippet = _resolveSnippetFor(source);
    final domain = _domainLabelFor(source);
    final faviconUrl = _faviconUrlFor(source);
    final isInternalKb =
        source.sourceData != null && source.effectiveUrl.isEmpty;
    final fusedScore = _extractFusedScore(source);
    final legs = _extractProvenanceLegs(source);
    final hasProvenance = fusedScore != null || legs.isNotEmpty;
    final showFooter =
        source.sourceData != null || widget.onInspectSources != null;

    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        InkWell(
          onTap: () => _openUrl(source.effectiveUrl),
          borderRadius: showFooter
              ? (_sources.length > 1
                  ? BorderRadius.zero
                  : const BorderRadius.vertical(top: Radius.circular(12)))
              : (_sources.length > 1
                  ? const BorderRadius.vertical(bottom: Radius.circular(12))
                  : BorderRadius.circular(12)),
          child: Padding(
            padding: const EdgeInsets.all(12.0),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    if (faviconUrl.isNotEmpty) ...[
                      ClipRRect(
                        borderRadius: BorderRadius.circular(2),
                        child: Image.network(
                          faviconUrl,
                          width: 14,
                          height: 14,
                          errorBuilder: (_, __, ___) => const Icon(
                            Icons.language,
                            size: 14,
                            color: Colors.white54,
                          ),
                        ),
                      ),
                      const SizedBox(width: 6),
                    ] else if (isInternalKb) ...[
                      Icon(
                        Icons.auto_stories_outlined,
                        size: 14,
                        color: Colors.blueAccent.shade100,
                      ),
                      const SizedBox(width: 6),
                    ] else ...[
                      const Icon(
                        Icons.language,
                        size: 14,
                        color: Colors.white54,
                      ),
                      const SizedBox(width: 6),
                    ],
                    Expanded(
                      child: Text(
                        domain.isNotEmpty ? domain : _displayTextFor(source),
                        style: const TextStyle(
                          color: Color(0xFFA0A0A0),
                          fontSize: 11,
                          fontWeight: FontWeight.w500,
                        ),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                    if (legs.contains('graph')) ...[
                      const SizedBox(width: 6),
                      _buildCompactBadge('Graph', const Color(0xFFD98A2B)),
                    ],
                    if (fusedScore != null) ...[
                      const SizedBox(width: 6),
                      _buildCompactBadge(
                        matchTierForScore(fusedScore),
                        matchTierColor(fusedScore),
                      ),
                    ],
                  ],
                ),
                if (title.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  Text(
                    title,
                    style: const TextStyle(
                      color: Color(0xFFE8E8E8),
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                      height: 1.3,
                    ),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
                ],
                if (snippet.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  Container(
                    padding: const EdgeInsets.only(left: 8),
                    decoration: const BoxDecoration(
                      border: Border(
                        left: BorderSide(
                          color: Color(0xFF4F8EF7),
                          width: 2,
                        ),
                      ),
                    ),
                    child: Text(
                      snippet,
                      style: const TextStyle(
                        color: Color(0xFFB8B8B8),
                        fontSize: 12,
                        height: 1.4,
                      ),
                      maxLines: 4,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
        if (showFooter) ...[
          const Divider(height: 1, color: Color(0xFF2E2E2E)),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            child: Row(
              children: [
                if (hasProvenance)
                  Expanded(
                    child: Text(
                      _hasGraphPath(source)
                          ? 'Graph path available'
                          : 'Provenance & context',
                      style: const TextStyle(
                        color: Color(0xFF878787),
                        fontSize: 11,
                      ),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                  )
                else
                  const Spacer(),
                InkWell(
                  key: const Key('view-in-sources-button'),
                  borderRadius: BorderRadius.circular(6),
                  onTap: () {
                    _overlayController.hide();
                    widget.onInspectSources?.call();
                  },
                  child: const Padding(
                    padding: EdgeInsets.symmetric(horizontal: 4, vertical: 2),
                    child: Text(
                      'View in Sources →',
                      style: TextStyle(
                        color: Color(0xFF4F8EF7),
                        fontSize: 11,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ],
    );
  }
}
