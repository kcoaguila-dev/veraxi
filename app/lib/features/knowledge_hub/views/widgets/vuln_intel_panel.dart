import 'dart:convert';

import 'package:file_picker/file_picker.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:veraxi_app/core/theme/obsidian_tokens.dart';
import 'package:veraxi_app/core/theme_extension.dart';
import 'package:veraxi_app/core/widgets/veraxi_switch.dart';
import 'package:veraxi_app/features/knowledge_hub/view_models/code_intel_view_model.dart';
import 'package:veraxi_app/features/knowledge_hub/views/widgets/security_feed_panel.dart';
import 'package:veraxi_app/features/knowledge_hub/views/widgets/security_launchpad.dart';
import 'package:veraxi_app/features/knowledge_hub/views/widgets/vuln_inspector_pane.dart';
import 'package:veraxi_app/features/knowledge_hub/views/widgets/vuln_workbench_table.dart';
part 'vuln_intel_panel_filters.dart';

/// Severity badge colors. Unknown/absent severity renders no badge.
Color? severityColor(String? severity) {
  switch ((severity ?? '').toUpperCase()) {
    case 'CRITICAL':
      return const Color(0xFFDC2626);
    case 'HIGH':
      return const Color(0xFFEA580C);
    case 'MEDIUM':
      return const Color(0xFFF59E0B);
    case 'LOW':
      return const Color(0xFF71717A);
    default:
      return null;
  }
}

/// Calibrated EPSS risk tier badge colors (`>= 0.70` high, `0.30–0.69`
/// moderate, `< 0.30` low).
({Color bg, Color text, Color border}) epssBadgeColors(double score) {
  if (score >= 0.70) {
    return (
      bg: const Color(0xFF4C1D95),
      text: const Color(0xFFEDE9FE),
      border: const Color(0xFF7C3AED),
    );
  }
  if (score >= 0.30) {
    return (
      bg: const Color(0xFF27273A),
      text: const Color(0xFFC4B5FD),
      border: const Color(0xFF3F3F5C),
    );
  }
  return (
    bg: const Color(0xFF232328),
    text: const Color(0xFFA1A1AA),
    border: const Color(0xFF32323A),
  );
}

ButtonStyle workbenchSecondaryButtonStyle() {
  return ElevatedButton.styleFrom(
    backgroundColor: const Color(0xFF27272B),
    foregroundColor: const Color(0xFFE4E4E7),
    disabledBackgroundColor: const Color(0xFF1F1F23),
    disabledForegroundColor: const Color(0xFF71717A),
    elevation: 0,
    shadowColor: Colors.transparent,
    padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
    minimumSize: const Size(0, 30),
    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
    textStyle: const TextStyle(fontSize: 12, fontWeight: FontWeight.w500),
    shape: RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(7),
      side: const BorderSide(color: Color(0xFF3A3A40), width: 0.8),
    ),
  ).copyWith(
    overlayColor: WidgetStateProperty.resolveWith((states) {
      if (states.contains(WidgetState.hovered)) {
        return const Color(0x14FFFFFF);
      }
      if (states.contains(WidgetState.pressed)) {
        return const Color(0x20FFFFFF);
      }
      return null;
    }),
  );
}

ButtonStyle workbenchPrimaryButtonStyle() {
  return ElevatedButton.styleFrom(
    backgroundColor: const Color(0xFF1D4ED8),
    foregroundColor: Colors.white,
    disabledBackgroundColor: const Color(0xFF202229),
    disabledForegroundColor: const Color(0xFF71717A),
    elevation: 0,
    shadowColor: Colors.transparent,
    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
    minimumSize: const Size(0, 30),
    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
    textStyle: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
    shape: RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(7),
    ),
  ).copyWith(
    side: WidgetStateProperty.resolveWith((states) {
      if (states.contains(WidgetState.disabled)) {
        return const BorderSide(color: Color(0xFF2E2F36), width: 0.8);
      }
      return BorderSide.none;
    }),
    overlayColor: WidgetStateProperty.resolveWith((states) {
      if (states.contains(WidgetState.hovered)) {
        return const Color(0x1AFFFFFF);
      }
      if (states.contains(WidgetState.pressed)) {
        return const Color(0x28FFFFFF);
      }
      return null;
    }),
  );
}

/// Compact header health pill showing NVD/KEV/EPSS sync freshness or
/// `No repo · Upload-only mode` when no repository is indexed.
class FeedHealthPill extends ConsumerWidget {
  final TextEditingController repoPathController;

  const FeedHealthPill({super.key, required this.repoPathController});

  String _formatRelativeSync(DateTime syncedAt) {
    final diff = DateTime.now().difference(syncedAt);
    if (diff.inMinutes < 1) return 'just now';
    if (diff.inMinutes < 60) return '${diff.inMinutes}m ago';
    if (diff.inHours < 24) return '${diff.inHours}h ago';
    return '${diff.inDays}d ago';
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(codeIntelViewModelProvider);
    final hasRepo = repoPathController.text.trim().isNotEmpty ||
        (state.overview?.totalNodes ?? 0) > 0;
    final syncedAt = state.lastFeedSyncAt ?? state.vulnReport?.feedSyncedAt;
    final String label;
    final Color dotColor;
    if (syncedAt != null) {
      label = 'NVD ${_formatRelativeSync(syncedAt)} · KEV live · EPSS';
      dotColor = const Color(0xFF34D399);
    } else if (!hasRepo) {
      label = 'No repo · Upload-only mode';
      dotColor = const Color(0xFFF59E0B);
    } else {
      label = 'NVD ready · KEV live · EPSS';
      dotColor = const Color(0xFF60A5FA);
    }

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: ObsidianTokens.card,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: ObsidianTokens.hairline),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Container(
            width: 6,
            height: 6,
            decoration: BoxDecoration(color: dotColor, shape: BoxShape.circle),
          ),
          const SizedBox(width: 6),
          Flexible(
            child: Text(
              label,
              overflow: TextOverflow.ellipsis,
              maxLines: 1,
              style: const TextStyle(
                color: Color(0xFFA1A1AA),
                fontSize: 11,
                fontWeight: FontWeight.w500,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Shared action toolbar (`Sync NVD & KEV`, `Upload SBOM`, `Run Vulnerability
/// Scan`) used in the Code Mode header bar on wide desktop and inline inside
/// [VulnIntelPanel] on narrower viewports.
class VulnIntelToolbarActions extends ConsumerWidget {
  final TextEditingController repoPathController;
  final bool workbenchMode;
  final bool compact;

  const VulnIntelToolbarActions({
    super.key,
    required this.repoPathController,
    this.workbenchMode = true,
    this.compact = true,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(codeIntelViewModelProvider);
    final viewModel = ref.read(codeIntelViewModelProvider.notifier);
    final report = state.vulnReport;

    return ValueListenableBuilder<TextEditingValue>(
      valueListenable: repoPathController,
      builder: (context, repoValue, _) {
        final hasScanTarget =
            repoValue.text.trim().isNotEmpty || state.sbomJson != null;
        final scanDisabled = state.scanningVuln ||
            (workbenchMode && !hasScanTarget && report == null);

        final uploadButton = ElevatedButton.icon(
          style: workbenchMode ? workbenchSecondaryButtonStyle() : null,
          onPressed: state.scanningVuln
              ? null
              : () async {
                  final picked = await FilePicker.pickFiles(
                    type: FileType.custom,
                    allowedExtensions: ['json'],
                  );
                  if (picked.isEmpty) return;
                  final file = picked.first;
                  final bytes = await file.readAsBytes();
                  viewModel.setSbomFromText(
                    utf8.decode(bytes, allowMalformed: true),
                    fileName: file.name,
                  );
                },
          icon: const Icon(Icons.upload_file_outlined, size: 15),
          label: Text(
            compact ? 'Upload SBOM' : 'Upload SBOM (CycloneDX/SPDX)',
          ),
        );

        return Wrap(
          spacing: compact ? 8 : 12,
          runSpacing: 8,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            ElevatedButton.icon(
              style: workbenchMode ? workbenchSecondaryButtonStyle() : null,
              onPressed: state.syncingVuln ? null : viewModel.syncVulnIntel,
              icon: const Icon(Icons.sync, size: 15),
              label: Text(state.syncingVuln ? 'Syncing…' : 'Sync NVD & KEV'),
            ),
            if (compact)
              Tooltip(
                message: 'Upload SBOM (CycloneDX/SPDX)',
                child: uploadButton,
              )
            else
              uploadButton,
            ElevatedButton.icon(
              style: workbenchMode ? workbenchPrimaryButtonStyle() : null,
              onPressed: scanDisabled
                  ? null
                  : () => viewModel.runVulnScan(repoPathController.text),
              icon: const Icon(Icons.shield_outlined, size: 15),
              label: Text(
                state.scanningVuln ? 'Scanning…' : 'Run Vulnerability Scan',
              ),
            ),
          ],
        );
      },
    );
  }
}

/// Vuln Intel panel: sync NVD & CISA KEV, scan a repo's dependencies,
/// and filter findings by severity / KEV / match status.
///
/// Design contract: docs/design/vuln_intel_panel.svg. 'matched'
/// findings (version provably in range) and 'unknown' findings
/// (version/range unparseable) are visually distinct — unknown is
/// outlined amber and never presented as confirmed vulnerable.
class VulnIntelPanel extends ConsumerStatefulWidget {
  final TextEditingController repoPathController;
  final bool workbenchMode;
  final bool hideToolbarActions;
  final String? selectedCveId;
  final ValueChanged<VulnFinding>? onAskFinding;
  final ValueChanged<VulnFinding>? onInspectPath;
  final void Function(VulnFinding finding, VulnCallSite? site)?
      onInspectCallSite;
  final VoidCallback? onOpenRepoXray;

  const VulnIntelPanel({
    super.key,
    required this.repoPathController,
    this.workbenchMode = false,
    this.hideToolbarActions = false,
    this.selectedCveId,
    this.onAskFinding,
    this.onInspectPath,
    this.onInspectCallSite,
    this.onOpenRepoXray,
  });

  @override
  ConsumerState<VulnIntelPanel> createState() => _VulnIntelPanelState();
}

class _VulnIntelPanelState extends ConsumerState<VulnIntelPanel> {
  SecuritySection _section = SecuritySection.cves;
  String _securityQuery = '';

  // Convenience accessors preserving the pre-Phase-6 field names in
  // the build/helpers below.
  TextEditingController get repoPathController => widget.repoPathController;
  bool get workbenchMode => widget.workbenchMode;
  bool get hideToolbarActions => widget.hideToolbarActions;
  String? get selectedCveId => widget.selectedCveId;
  ValueChanged<VulnFinding>? get onAskFinding => widget.onAskFinding;
  ValueChanged<VulnFinding>? get onInspectPath => widget.onInspectPath;
  void Function(VulnFinding, VulnCallSite?)? get onInspectCallSite =>
      widget.onInspectCallSite;
  VoidCallback? get onOpenRepoXray => widget.onOpenRepoXray;

  @override
  Widget build(BuildContext context) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    final state = ref.watch(codeIntelViewModelProvider);
    final viewModel = ref.read(codeIntelViewModelProvider.notifier);
    final report = state.vulnReport;

    final showToolbarRow =
        (!workbenchMode || _section == SecuritySection.cves) &&
            (!hideToolbarActions ||
                state.syncStatus != null ||
                state.sbomFileName != null ||
                !workbenchMode ||
                report == null);

    final content = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (workbenchMode &&
            _section == SecuritySection.cves &&
            report != null) ...[
          _buildPostureStrip(report, state, viewModel),
          const SizedBox(height: 12),
        ],
        if (workbenchMode) ...[
          SecuritySectionTabs(
            selected: _section,
            onChanged: (section) => setState(() => _section = section),
          ),
          const SizedBox(height: 14),
          if (_section != SecuritySection.cves)
            SecurityFeedPanel(
              embedded: true,
              initialTab: securityFeedTabForSection(_section) ?? 0,
              onConnectRepo: onOpenRepoXray,
            ),
        ],
        if (!workbenchMode) ...[
          const Text('Vulnerability Intel',
              style: TextStyle(
                  color: Colors.white,
                  fontSize: 16,
                  fontWeight: FontWeight.w600)),
          const SizedBox(height: 12),
        ],
        if (showToolbarRow)
          ValueListenableBuilder<TextEditingValue>(
            valueListenable: repoPathController,
            builder: (context, repoValue, _) {
              final hasScanTarget =
                  repoValue.text.trim().isNotEmpty || state.sbomJson != null;
              return Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Wrap(
                    spacing: 12,
                    runSpacing: 8,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      if (!hideToolbarActions)
                        VulnIntelToolbarActions(
                          repoPathController: repoPathController,
                          workbenchMode: workbenchMode,
                          compact: workbenchMode,
                        ),
                      if (!workbenchMode || report == null)
                        _buildReachabilityToggle(state, viewModel),
                      if (state.syncStatus != null)
                        Text(
                          state.syncStatus!,
                          style: TextStyle(color: ext.iconColor, fontSize: 13),
                        ),
                      if (state.sbomFileName != null)
                        Chip(
                          label: Text('SBOM: ${state.sbomFileName}'),
                          deleteIcon: const Icon(Icons.close, size: 14),
                          onDeleted: viewModel.clearSbom,
                        ),
                    ],
                  ),
                  if (workbenchMode &&
                      !hasScanTarget &&
                      report == null &&
                      hideToolbarActions) ...[
                    const SizedBox(height: 8),
                    _buildEmptyScanHint(ext),
                  ],
                ],
              );
            },
          ),
        if (workbenchMode &&
            _section == SecuritySection.cves &&
            report == null) ...[
          const SizedBox(height: 16),
          SecurityLaunchpad(
            repoPathController: repoPathController,
            onSelectSection: (section) => setState(() => _section = section),
          ),
        ],
        if (state.vulnError != null &&
            (!workbenchMode || _section == SecuritySection.cves)) ...[
          const SizedBox(height: 8),
          Text(state.vulnError!,
              style: const TextStyle(color: Color(0xFFF59E0B), fontSize: 13)),
        ],
        if (report != null &&
            (!workbenchMode || _section == SecuritySection.cves)) ...[
          const SizedBox(height: 12),
          if (!workbenchMode) ...[
            Text(
              '${report.dependenciesChecked} dependencies checked · '
              '${report.matchedCount} matched · ${report.unknownCount} unknown · '
              '${report.kevCount} in CISA KEV',
              style: TextStyle(color: ext.iconColor, fontSize: 13),
            ),
            const SizedBox(height: 12),
            _buildLegacyFilterPills(state, viewModel),
          ] else ...[
            LayoutBuilder(
              builder: (context, constraints) {
                final queryBar = SecurityQueryBar(
                  initialValue: _securityQuery,
                  resultCount: filterFindingsByQuery(
                          _effectiveFindings(state), _securityQuery)
                      .length,
                  onChanged: (value) => setState(() => _securityQuery = value),
                );
                final chips =
                    _buildWorkbenchFilterPills(report, state, viewModel);
                if (constraints.maxWidth >= 900) {
                  return Row(
                    crossAxisAlignment: CrossAxisAlignment.center,
                    children: [
                      Expanded(child: queryBar),
                      const SizedBox(width: 12),
                      chips,
                    ],
                  );
                }
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    queryBar,
                    const SizedBox(height: 10),
                    chips,
                  ],
                );
              },
            ),
          ],
          const SizedBox(height: 12),
          LayoutBuilder(builder: (context, constraints) {
            final findings = workbenchMode
                ? filterFindingsByQuery(
                    _effectiveFindings(state), _securityQuery)
                : _effectiveFindings(state);
            final useDesktopTable =
                workbenchMode && constraints.maxWidth >= 640;
            final showSplitInspector =
                workbenchMode && constraints.maxWidth >= 1000;
            final activeFinding = _resolveSelectedFinding(state, findings);

            final tableWidget = VulnWorkbenchTable(
              key: ValueKey(
                '${state.severityFilter}-${state.vulnQuickFilter}-${state.matchedOnly}-${state.hideUnreachable}-${state.directOnly}-${findings.length}-$_securityQuery-table',
              ),
              findings: findings,
              selectedCveId: selectedCveId,
              selectedFindingId: activeFinding?.findingId,
              onSelectFinding: (finding) {
                viewModel.selectFinding(finding.findingId);
                if (!showSplitInspector) {
                  _showMobileInspectorSheet(context, finding, viewModel);
                }
              },
              onAskFinding: onAskFinding,
              onInspectPath: onInspectPath,
              hiddenUnreachableCount:
                  state.hideUnreachable ? state.hiddenUnreachableCount : 0,
              totalFindingsCount: report.findings.length,
              onShowAll: state.hideUnreachable
                  ? () => viewModel.setHideUnreachable(false)
                  : null,
            );

            return AnimatedSwitcher(
              duration: const Duration(milliseconds: 260),
              child: useDesktopTable
                  ? (showSplitInspector && activeFinding != null
                      ? Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Expanded(flex: 3, child: tableWidget),
                            const SizedBox(width: 14),
                            SizedBox(
                              width: 380,
                              child: VulnInspectorPane(
                                finding: activeFinding,
                                onInspectCallSite: (f, site) {
                                  if (onInspectCallSite != null) {
                                    onInspectCallSite!(f, site);
                                  } else {
                                    onInspectPath?.call(f);
                                  }
                                },
                                onAskFixInCodeThread: onAskFinding,
                                onIgnoreFinding: (f, reason) =>
                                    viewModel.ignoreFinding(f, reason: reason),
                              ),
                            ),
                          ],
                        )
                      : tableWidget)
                  : Column(
                      key: ValueKey(
                        '${state.severityFilter}-${state.vulnQuickFilter}-${state.matchedOnly}-${findings.length}-$_securityQuery-$workbenchMode-stacked',
                      ),
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        if (findings.isEmpty)
                          Text('No findings match the current filters.',
                              style:
                                  TextStyle(color: ext.iconColor, fontSize: 12))
                        else
                          ...findings
                              .map((finding) => _findingTile(context, finding)),
                      ],
                    ),
            );
          }),
        ],
      ],
    );

    if (workbenchMode) {
      return SizedBox(
        width: double.infinity,
        child: content,
      );
    }

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(24),
      decoration: BoxDecoration(
        color: ext.surfaceHighlight,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: ext.borderColorStrong),
      ),
      child: content,
    );
  }

  Widget _buildEmptyScanHint(AppThemeExtension ext) {
    return Wrap(
      spacing: 6,
      runSpacing: 4,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        Icon(Icons.info_outline, size: 14, color: ext.iconColor),
        Text(
          'Select an indexed repo or upload an SBOM to scan',
          style: TextStyle(color: ext.iconColor, fontSize: 12),
        ),
        if (onOpenRepoXray != null)
          TextButton(
            style: TextButton.styleFrom(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
              minimumSize: Size.zero,
              tapTargetSize: MaterialTapTargetSize.shrinkWrap,
            ),
            onPressed: onOpenRepoXray,
            child: const Text(
              'Open Repo X-Ray',
              style: TextStyle(fontSize: 12, color: Color(0xFF34D399)),
            ),
          ),
      ],
    );
  }

  List<VulnFinding> _effectiveFindings(CodeIntelState state) {
    final base = workbenchMode
        ? state.workbenchFilteredFindings
        : state.filteredFindings;
    if (!workbenchMode || state.vulnQuickFilter != VulnQuickFilter.highEpss) {
      return base;
    }
    return base.where((f) => (f.epssScore ?? 0) >= 0.7).toList();
  }

  VulnFinding? _resolveSelectedFinding(
    CodeIntelState state,
    List<VulnFinding> findings,
  ) {
    if (findings.isEmpty) return null;
    if (state.selectedFindingId != null) {
      for (final f in findings) {
        if (f.findingId == state.selectedFindingId) return f;
      }
    }
    if (selectedCveId != null) {
      for (final f in findings) {
        if (f.cveId == selectedCveId) return f;
      }
    }
    return findings.first;
  }

  void _showMobileInspectorSheet(
    BuildContext context,
    VulnFinding finding,
    CodeIntelViewModel viewModel,
  ) {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: ObsidianTokens.card,
      builder: (sheetCtx) => SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(12),
          child: VulnInspectorPane(
            finding: finding,
            onClose: () => Navigator.of(sheetCtx).pop(),
            onInspectCallSite: (f, site) {
              Navigator.of(sheetCtx).pop();
              if (onInspectCallSite != null) {
                onInspectCallSite!(f, site);
              } else {
                onInspectPath?.call(f);
              }
            },
            onAskFixInCodeThread: (f) {
              Navigator.of(sheetCtx).pop();
              onAskFinding?.call(f);
            },
            onIgnoreFinding: (f, reason) {
              Navigator.of(sheetCtx).pop();
              viewModel.ignoreFinding(f, reason: reason);
            },
          ),
        ),
      ),
    );
  }
}
