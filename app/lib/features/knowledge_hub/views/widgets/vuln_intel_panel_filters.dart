// ignore_for_file: invalid_use_of_protected_member

part of 'vuln_intel_panel.dart';

extension _VulnIntelPanelStateExtraPart on _VulnIntelPanelState {
  Widget _buildPostureStrip(
    VulnReport report,
    CodeIntelState state,
    CodeIntelViewModel viewModel,
  ) {
    final reachableCount = report.findings.where((f) => f.isReachable).length;
    final hiddenCount = state.hiddenUnreachableCount;
    final actionableCount = state.filteredFindings.length;
    return Container(
      width: double.infinity,
      constraints: const BoxConstraints(minHeight: 36),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
      decoration: BoxDecoration(
        color: ObsidianTokens.card,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: ObsidianTokens.hairline),
      ),
      child: Wrap(
        spacing: 12,
        runSpacing: 6,
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(
            '$actionableCount Actionable · $reachableCount Reachable in Neo4j · $hiddenCount Unreachable suppressed',
            style: const TextStyle(
              color: Color(0xFFE4E4E7),
              fontSize: 12,
              fontWeight: FontWeight.w500,
            ),
          ),
          Wrap(
            spacing: 10,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              InkWell(
                borderRadius: BorderRadius.circular(12),
                onTap: () =>
                    viewModel.setHideUnreachable(!state.hideUnreachable),
                child: Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                  decoration: BoxDecoration(
                    color: state.hideUnreachable
                        ? const Color(0xFF064E3B)
                        : const Color(0xFF181A20),
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(
                      color: state.hideUnreachable
                          ? const Color(0xFF10B981)
                          : ObsidianTokens.borderStrong,
                    ),
                  ),
                  child: Text(
                    '${state.hideUnreachable ? '✓ ' : ''}Hide Unreachable ($hiddenCount)',
                    style: TextStyle(
                      color: state.hideUnreachable
                          ? const Color(0xFF6EE7B7)
                          : const Color(0xFFA1A1AA),
                      fontSize: 11,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ),
              InkWell(
                borderRadius: BorderRadius.circular(12),
                onTap: () => viewModel.setDirectOnly(!state.directOnly),
                child: Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                  decoration: BoxDecoration(
                    color: state.directOnly
                        ? const Color(0xFF172554)
                        : const Color(0xFF181A20),
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(
                      color: state.directOnly
                          ? const Color(0xFF1D4ED8)
                          : ObsidianTokens.borderStrong,
                    ),
                  ),
                  child: Text(
                    'Direct only',
                    style: TextStyle(
                      color: state.directOnly
                          ? const Color(0xFF93C5FD)
                          : const Color(0xFFA1A1AA),
                      fontSize: 11,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ),
              _buildReachabilityToggle(state, viewModel),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildReachabilityToggle(
    CodeIntelState state,
    CodeIntelViewModel viewModel,
  ) {
    if (!workbenchMode) {
      return Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Switch(
            value: state.includeReachability,
            onChanged: viewModel.setIncludeReachability,
          ),
          const Text('Include reachability',
              style: TextStyle(color: Colors.white, fontSize: 13)),
        ],
      );
    }
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        const Text(
          'Include reachability',
          style: TextStyle(
            color: Color(0xFFD4D4D8),
            fontSize: 12,
            fontWeight: FontWeight.w500,
          ),
        ),
        const SizedBox(width: 8),
        VeraxiSwitch(
          value: state.includeReachability,
          onChanged: viewModel.setIncludeReachability,
          semanticLabel: 'Include reachability',
        ),
      ],
    );
  }

  Widget _buildWorkbenchFilterPills(
    VulnReport report,
    CodeIntelState state,
    CodeIntelViewModel viewModel,
  ) {
    final reachableCount = report.findings.where((f) => f.isReachable).length;
    final highEpssCount =
        report.findings.where((f) => (f.epssScore ?? 0) >= 0.7).length;

    Widget pill({
      required String label,
      required String value,
      bool isKevPill = false,
    }) {
      final selected = state.vulnQuickFilter == value;
      final bg = isKevPill
          ? (selected ? const Color(0xFF522325) : const Color(0xFF3B1D1E))
          : (selected ? const Color(0xFF2A2A2F) : const Color(0xFF18181B));
      final border = isKevPill
          ? const Color(0xFF7F1D1D)
          : (selected ? const Color(0xFF52525B) : const Color(0xFF2F2F35));
      final textColor = isKevPill
          ? const Color(0xFFFCA5A5)
          : (selected ? Colors.white : const Color(0xFFA1A1AA));

      return InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: () => viewModel.setVulnQuickFilter(value),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
          decoration: BoxDecoration(
            color: bg,
            borderRadius: BorderRadius.circular(14),
            border: Border.all(color: border),
          ),
          child: Text(
            label,
            style: TextStyle(
              color: textColor,
              fontSize: 12,
              fontWeight: FontWeight.w500,
            ),
          ),
        ),
      );
    }

    return Wrap(
      spacing: 8,
      runSpacing: 8,
      children: [
        pill(
          label: 'All Findings (${report.findings.length})',
          value: VulnQuickFilter.all,
        ),
        pill(
          label: 'CISA KEV (${report.kevCount})',
          value: VulnQuickFilter.kevOnly,
          isKevPill: true,
        ),
        pill(
          label: 'Reachable ($reachableCount)',
          value: VulnQuickFilter.reachable,
        ),
        pill(
          label: 'EPSS ≥ 0.7 ($highEpssCount)',
          value: VulnQuickFilter.highEpss,
        ),
      ],
    );
  }

  Widget _buildLegacyFilterPills(
    CodeIntelState state,
    CodeIntelViewModel viewModel,
  ) {
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        const Text('Filter:',
            style: TextStyle(color: Colors.white, fontSize: 12)),
        for (final quick in const [
          (VulnQuickFilter.all, 'All'),
          (VulnQuickFilter.kevOnly, 'KEV Only'),
          (VulnQuickFilter.highEpss, 'High EPSS ≥ 0.5'),
          (VulnQuickFilter.reachable, 'Reachable in Code'),
        ])
          ChoiceChip(
            label: Text(quick.$2),
            selected: state.vulnQuickFilter == quick.$1,
            onSelected: (_) => viewModel.setVulnQuickFilter(quick.$1),
          ),
        for (final severity in const [
          'ALL',
          'CRITICAL',
          'HIGH',
          'MEDIUM',
          'LOW',
        ])
          ChoiceChip(
            label: Text(severity),
            selected: state.severityFilter == severity,
            onSelected: (_) => viewModel.setSeverityFilter(severity),
          ),
        FilterChip(
          label: const Text('Matched only'),
          selected: state.matchedOnly,
          onSelected: viewModel.setMatchedOnly,
        ),
      ],
    );
  }

  Widget _findingTile(BuildContext context, VulnFinding finding) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    final color = severityColor(finding.severity);
    final matched = finding.isMatched;
    final isSelected = selectedCveId != null && selectedCveId == finding.cveId;
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: isSelected ? const Color(0xFF23252B) : ext.cardBackground,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: isSelected
              ? const Color(0xFF3F3F46)
              : (matched ? ext.borderColor : const Color(0xFFF59E0B)),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    if (color != null && finding.severity != null)
                      Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 8, vertical: 3),
                        decoration: BoxDecoration(
                          color: color,
                          borderRadius: BorderRadius.circular(11),
                        ),
                        child: Text(
                          finding.severity!.toUpperCase(),
                          style: const TextStyle(
                              color: Colors.white,
                              fontSize: 11,
                              fontWeight: FontWeight.w700),
                        ),
                      ),
                    if (finding.kev)
                      Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 8, vertical: 3),
                        decoration: BoxDecoration(
                          color: const Color(0xFF8B7CF6),
                          borderRadius: BorderRadius.circular(11),
                        ),
                        child: const Text('KEV',
                            style: TextStyle(
                                color: Colors.white,
                                fontSize: 11,
                                fontWeight: FontWeight.w700)),
                      ),
                    if (finding.epssScore != null)
                      Builder(builder: (context) {
                        final epss = epssBadgeColors(finding.epssScore!);
                        return Container(
                          padding: const EdgeInsets.symmetric(
                              horizontal: 8, vertical: 3),
                          decoration: BoxDecoration(
                            color: epss.bg,
                            borderRadius: BorderRadius.circular(11),
                            border: Border.all(color: epss.border, width: 0.8),
                          ),
                          child: Text(
                            'EPSS ${(finding.epssScore! * 100).toStringAsFixed(1)}%',
                            style: TextStyle(
                              color: epss.text,
                              fontSize: 11,
                              fontWeight: FontWeight.w700,
                              fontFeatures: const [
                                FontFeature.tabularFigures()
                              ],
                            ),
                          ),
                        );
                      }),
                    if (finding.isReachable)
                      Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 8, vertical: 3),
                        decoration: BoxDecoration(
                          color: const Color(0xFF164E63),
                          borderRadius: BorderRadius.circular(11),
                        ),
                        child: Text(
                          'Reachable in Code · ${finding.reachableFileCount} '
                          '${finding.reachableFileCount == 1 ? 'file' : 'files'}',
                          style: const TextStyle(
                              color: Color(0xFFA5F3FC),
                              fontSize: 11,
                              fontWeight: FontWeight.w700),
                        ),
                      ),
                  ],
                ),
              ),
              if (onAskFinding != null || onInspectPath != null) ...[
                const SizedBox(width: 8),
                _buildFindingActionButtons(finding, isSelected),
              ],
            ],
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 10,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                '${finding.package}${finding.version != null ? ' ${finding.version}' : ''} — ${finding.cveId}',
                style: const TextStyle(
                    color: Colors.white,
                    fontSize: 13,
                    fontWeight: FontWeight.w600),
              ),
              Text(
                matched ? 'Matched' : 'Unknown — version/range unparseable',
                style: TextStyle(
                  color: matched
                      ? const Color(0xFF22C55E)
                      : const Color(0xFFF59E0B),
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ],
          ),
          if (finding.cweIds.isNotEmpty) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: finding.cweIds
                  .map((cwe) => Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 8, vertical: 2),
                        decoration: BoxDecoration(
                          color: ext.borderColorStrong,
                          borderRadius: BorderRadius.circular(6),
                        ),
                        child: Text(cwe,
                            style: const TextStyle(
                                color: Colors.white, fontSize: 10)),
                      ))
                  .toList(),
            ),
          ],
          if (finding.sourceFile != null) ...[
            const SizedBox(height: 6),
            Text(finding.sourceFile!,
                style: TextStyle(color: ext.textTertiary, fontSize: 11)),
          ],
          if (finding.reachableInCode.isNotEmpty) ...[
            const SizedBox(height: 6),
            Material(
              type: MaterialType.transparency,
              child: ExpansionTile(
                tilePadding: EdgeInsets.zero,
                title: const Text('Reachable from',
                    style: TextStyle(color: Colors.white, fontSize: 12)),
                children: finding.reachableInCode
                    .map((hit) => ListTile(
                          dense: true,
                          contentPadding: EdgeInsets.zero,
                          title: Text(
                            hit.path ?? hit.qualifiedName,
                            style: const TextStyle(
                                color: Colors.white, fontSize: 12),
                          ),
                          subtitle: Text(
                            hit.qualifiedName,
                            style: TextStyle(
                                color: ext.textTertiary, fontSize: 11),
                          ),
                        ))
                    .toList(),
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildFindingActionButtons(VulnFinding finding, bool isSelected) {
    final showPath = onInspectPath != null &&
        (finding.isReachable || finding.reachableInCode.isNotEmpty);
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        if (onAskFinding != null)
          InkWell(
            borderRadius: BorderRadius.circular(6),
            onTap: () => onAskFinding!(finding),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              decoration: BoxDecoration(
                color: isSelected
                    ? const Color(0xFF10B981)
                    : const Color(0xFF27272A),
                borderRadius: BorderRadius.circular(6),
                border: isSelected
                    ? null
                    : Border.all(color: const Color(0xFF3F3F46), width: 0.8),
              ),
              child: Text(
                'Ask',
                style: TextStyle(
                  color: isSelected
                      ? const Color(0xFF0B0F0E)
                      : const Color(0xFFD4D4D8),
                  fontSize: 11.5,
                  fontWeight: isSelected ? FontWeight.w600 : FontWeight.w500,
                ),
              ),
            ),
          ),
        if (onAskFinding != null && showPath) const SizedBox(width: 6),
        if (showPath)
          InkWell(
            borderRadius: BorderRadius.circular(6),
            onTap: () => onInspectPath!(finding),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              decoration: BoxDecoration(
                color: const Color(0xFF2A2A2E),
                borderRadius: BorderRadius.circular(6),
                border: Border.all(color: const Color(0xFF3F3F46), width: 0.8),
              ),
              child: const Text(
                'Path',
                style: TextStyle(
                  color: Color(0xFFD4D4D8),
                  fontSize: 11.5,
                  fontWeight: FontWeight.w500,
                ),
              ),
            ),
          ),
      ],
    );
  }
}
