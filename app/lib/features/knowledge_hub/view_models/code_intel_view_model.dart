import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:veraxi_app/core/services/file_picker_service.dart';
import 'package:veraxi_app/features/knowledge_hub/data/code_intel_repository.dart';

// Re-export the models so views can import them from the ViewModel
// layer without violating the views → view_models → data contract.
export 'package:veraxi_app/features/knowledge_hub/data/code_intel_repository.dart'
    show
        AlertIngestResult,
        AttackSyncResult,
        CodeIndexFreshness,
        CodeOverview,
        CodeSymbolMatch,
        DiffAuditResult,
        ImpactedSymbol,
        ReconIngestResult,
        SarifIngestResult,
        SarifTaintFlow,
        TopConnectedSymbol,
        VulnCallSite,
        VulnFinding,
        VulnReport;

/// Attached diff hunk chip for the Code Thread bottom-center composer.
class AttachedDiffHunk {
  final String file;
  final int line;
  final String hunkText;

  const AttachedDiffHunk({
    required this.file,
    required this.line,
    required this.hunkText,
  });

  String get label => '$file:$line';
}

/// Quick-filter values for the Vuln Intel findings list, following the
/// prioritization stack rivals converge on (exploited and reachable
/// first, severity second): All / KEV Only / High EPSS / Reachable.
abstract final class VulnQuickFilter {
  static const String all = 'ALL';
  static const String kevOnly = 'KEV_ONLY';
  static const String highEpss = 'HIGH_EPSS';
  static const String reachable = 'REACHABLE';

  /// EPSS threshold for the High EPSS quick filter.
  static const double highEpssThreshold = 0.5;
}

/// State for the Repo X-Ray & Vuln Intel workbench.
class CodeIntelState {
  final bool indexing;
  final String? indexStatus;
  final String? indexError;
  final CodeOverview? overview;
  final bool loadingOverview;
  final List<CodeSymbolMatch> symbolMatches;
  final String? symbolSearched;
  final List<ImpactedSymbol> impacted;
  final String? impactSymbol;
  final bool syncingVuln;
  final String? syncStatus;
  final bool scanningVuln;
  final VulnReport? vulnReport;
  final String? vulnError;
  final String severityFilter;
  final bool kevOnly;
  final bool matchedOnly;

  /// Whether the next vuln scan asks the backend to attach code-graph
  /// reachability (reachable files/symbols) to each finding.
  final bool includeReachability;

  /// Parsed SBOM (CycloneDX/SPDX) uploaded by the user. When set, the
  /// next scan uses it as the dependency source instead of a repo path.
  final Map<String, dynamic>? sbomJson;
  final String? sbomFileName;

  /// One of [VulnQuickFilter]'s values.
  final String vulnQuickFilter;

  /// Hide unreachable findings by default (84% noise cut).
  final bool hideUnreachable;

  /// Show only direct dependencies (`dependencyScope == 'direct'`).
  final bool directOnly;

  /// Currently selected finding ID (`cveId::package`) for Master-Detail inspector.
  final String? selectedFindingId;

  /// Timestamp of the last NVD/KEV feed sync for the header health pill.
  final DateTime? lastFeedSyncAt;

  /// Diff hunk attached to the single bottom-center Code Thread composer.
  final AttachedDiffHunk? attachedDiffHunk;

  /// Findings suppressed in this session via POST /api/v1/vuln/ignore.
  final Set<String> suppressedFindingIds;

  /// Diff audit state for `[🛡 Audit Diff]` and `/security-review`.
  final bool diffAuditBusy;
  final DiffAuditResult? diffAuditResult;

  // Security Feed (SAST / Recon / ATT&CK / SOC) per-source state.
  final bool sarifBusy;
  final String? sarifStatus;
  final String? sarifError;
  final List<SarifTaintFlow> sarifTaintFlows;
  final bool reconBusy;
  final String? reconStatus;
  final String? reconError;
  final bool attackBusy;
  final String? attackStatus;
  final String? attackError;
  final bool alertsBusy;
  final String? alertsStatus;
  final String? alertsError;

  const CodeIntelState({
    this.indexing = false,
    this.indexStatus,
    this.indexError,
    this.overview,
    this.loadingOverview = false,
    this.symbolMatches = const [],
    this.symbolSearched,
    this.impacted = const [],
    this.impactSymbol,
    this.syncingVuln = false,
    this.syncStatus,
    this.scanningVuln = false,
    this.vulnReport,
    this.vulnError,
    this.severityFilter = 'ALL',
    this.kevOnly = false,
    this.matchedOnly = false,
    this.includeReachability = false,
    this.sbomJson,
    this.sbomFileName,
    this.vulnQuickFilter = VulnQuickFilter.all,
    this.hideUnreachable = true,
    this.directOnly = false,
    this.selectedFindingId,
    this.lastFeedSyncAt,
    this.attachedDiffHunk,
    this.suppressedFindingIds = const {},
    this.diffAuditBusy = false,
    this.diffAuditResult,
    this.sarifBusy = false,
    this.sarifStatus,
    this.sarifError,
    this.sarifTaintFlows = const [],
    this.reconBusy = false,
    this.reconStatus,
    this.reconError,
    this.attackBusy = false,
    this.attackStatus,
    this.attackError,
    this.alertsBusy = false,
    this.alertsStatus,
    this.alertsError,
  });

  bool get _reachabilityAvailable {
    final report = vulnReport;
    if (report == null) return false;
    return includeReachability || report.findings.any((f) => f.isReachable);
  }

  /// Count of unreachable findings hidden when [hideUnreachable] is active.
  int get hiddenUnreachableCount {
    final report = vulnReport;
    if (report == null || !_reachabilityAvailable) return 0;
    return report.findings
        .where(
          (f) => !suppressedFindingIds.contains(f.findingId) && !f.isReachable,
        )
        .length;
  }

  /// Currently selected finding for the Master-Detail inspector.
  VulnFinding? get selectedFinding {
    final list = filteredFindings;
    if (list.isEmpty) return null;
    if (selectedFindingId != null) {
      for (final f in list) {
        if (f.findingId == selectedFindingId) return f;
      }
    }
    return list.first;
  }

  /// Findings after client-side severity/KEV/status filters (non-workbench).
  List<VulnFinding> get filteredFindings {
    final report = vulnReport;
    if (report == null) return const [];
    return report.findings.where((finding) {
      if (suppressedFindingIds.contains(finding.findingId)) return false;
      if (severityFilter != 'ALL' &&
          (finding.severity ?? '').toUpperCase() != severityFilter) {
        return false;
      }
      if (kevOnly && !finding.kev) return false;
      if (matchedOnly && !finding.isMatched) return false;
      switch (vulnQuickFilter) {
        case VulnQuickFilter.kevOnly:
          if (!finding.kev) return false;
        case VulnQuickFilter.highEpss:
          if ((finding.epssScore ?? 0) < VulnQuickFilter.highEpssThreshold) {
            return false;
          }
        case VulnQuickFilter.reachable:
          if (!finding.isReachable) return false;
      }
      return true;
    }).toList();
  }

  /// Findings for the Security Workbench Master-Detail queue, additionally
  /// applying [hideUnreachable] (default true) and [directOnly].
  List<VulnFinding> get workbenchFilteredFindings {
    final hideNonReachable = hideUnreachable && _reachabilityAvailable;
    return filteredFindings.where((finding) {
      if (hideNonReachable && !finding.isReachable) return false;
      if (directOnly && finding.dependencyScope != 'direct') return false;
      return true;
    }).toList();
  }

  CodeIntelState copyWith({
    bool? indexing,
    String? indexStatus,
    bool clearIndexStatus = false,
    String? indexError,
    bool clearIndexError = false,
    CodeOverview? overview,
    bool? loadingOverview,
    List<CodeSymbolMatch>? symbolMatches,
    String? symbolSearched,
    List<ImpactedSymbol>? impacted,
    String? impactSymbol,
    bool? syncingVuln,
    String? syncStatus,
    bool clearSyncStatus = false,
    bool? scanningVuln,
    VulnReport? vulnReport,
    String? vulnError,
    bool clearVulnError = false,
    String? severityFilter,
    bool? kevOnly,
    bool? matchedOnly,
    bool? includeReachability,
    Map<String, dynamic>? sbomJson,
    String? sbomFileName,
    bool clearSbom = false,
    String? vulnQuickFilter,
    bool? hideUnreachable,
    bool? directOnly,
    String? selectedFindingId,
    bool clearSelectedFinding = false,
    DateTime? lastFeedSyncAt,
    AttachedDiffHunk? attachedDiffHunk,
    bool clearAttachedDiffHunk = false,
    Set<String>? suppressedFindingIds,
    bool? diffAuditBusy,
    DiffAuditResult? diffAuditResult,
    bool? sarifBusy,
    String? sarifStatus,
    bool clearSarifStatus = false,
    String? sarifError,
    bool clearSarifError = false,
    List<SarifTaintFlow>? sarifTaintFlows,
    bool? reconBusy,
    String? reconStatus,
    bool clearReconStatus = false,
    String? reconError,
    bool clearReconError = false,
    bool? attackBusy,
    String? attackStatus,
    bool clearAttackStatus = false,
    String? attackError,
    bool clearAttackError = false,
    bool? alertsBusy,
    String? alertsStatus,
    bool clearAlertsStatus = false,
    String? alertsError,
    bool clearAlertsError = false,
  }) {
    return CodeIntelState(
      indexing: indexing ?? this.indexing,
      indexStatus: clearIndexStatus ? null : (indexStatus ?? this.indexStatus),
      indexError: clearIndexError ? null : (indexError ?? this.indexError),
      overview: overview ?? this.overview,
      loadingOverview: loadingOverview ?? this.loadingOverview,
      symbolMatches: symbolMatches ?? this.symbolMatches,
      symbolSearched: symbolSearched ?? this.symbolSearched,
      impacted: impacted ?? this.impacted,
      impactSymbol: impactSymbol ?? this.impactSymbol,
      syncingVuln: syncingVuln ?? this.syncingVuln,
      syncStatus: clearSyncStatus ? null : (syncStatus ?? this.syncStatus),
      scanningVuln: scanningVuln ?? this.scanningVuln,
      vulnReport: vulnReport ?? this.vulnReport,
      vulnError: clearVulnError ? null : (vulnError ?? this.vulnError),
      severityFilter: severityFilter ?? this.severityFilter,
      kevOnly: kevOnly ?? this.kevOnly,
      matchedOnly: matchedOnly ?? this.matchedOnly,
      includeReachability: includeReachability ?? this.includeReachability,
      sbomJson: clearSbom ? null : (sbomJson ?? this.sbomJson),
      sbomFileName: clearSbom ? null : (sbomFileName ?? this.sbomFileName),
      vulnQuickFilter: vulnQuickFilter ?? this.vulnQuickFilter,
      hideUnreachable: hideUnreachable ?? this.hideUnreachable,
      directOnly: directOnly ?? this.directOnly,
      selectedFindingId: clearSelectedFinding
          ? null
          : (selectedFindingId ?? this.selectedFindingId),
      lastFeedSyncAt: lastFeedSyncAt ?? this.lastFeedSyncAt,
      attachedDiffHunk: clearAttachedDiffHunk
          ? null
          : (attachedDiffHunk ?? this.attachedDiffHunk),
      suppressedFindingIds: suppressedFindingIds ?? this.suppressedFindingIds,
      diffAuditBusy: diffAuditBusy ?? this.diffAuditBusy,
      diffAuditResult: diffAuditResult ?? this.diffAuditResult,
      sarifBusy: sarifBusy ?? this.sarifBusy,
      sarifStatus: clearSarifStatus ? null : (sarifStatus ?? this.sarifStatus),
      sarifError: clearSarifError ? null : (sarifError ?? this.sarifError),
      sarifTaintFlows: sarifTaintFlows ?? this.sarifTaintFlows,
      reconBusy: reconBusy ?? this.reconBusy,
      reconStatus: clearReconStatus ? null : (reconStatus ?? this.reconStatus),
      reconError: clearReconError ? null : (reconError ?? this.reconError),
      attackBusy: attackBusy ?? this.attackBusy,
      attackStatus:
          clearAttackStatus ? null : (attackStatus ?? this.attackStatus),
      attackError: clearAttackError ? null : (attackError ?? this.attackError),
      alertsBusy: alertsBusy ?? this.alertsBusy,
      alertsStatus:
          clearAlertsStatus ? null : (alertsStatus ?? this.alertsStatus),
      alertsError: clearAlertsError ? null : (alertsError ?? this.alertsError),
    );
  }
}

final codeIntelViewModelProvider =
    StateNotifierProvider<CodeIntelViewModel, CodeIntelState>((ref) {
  final repository = ref.watch(codeIntelRepositoryProvider);
  final filePicker = ref.watch(filePickerServiceProvider);
  return CodeIntelViewModel(repository, filePicker: filePicker);
});

class CodeIntelViewModel extends StateNotifier<CodeIntelState> {
  final CodeIntelRepository _repository;
  final FilePickerService _filePicker;

  CodeIntelViewModel(
    this._repository, {
    FilePickerService filePicker = const PlatformFilePickerService(),
  })  : _filePicker = filePicker,
        super(const CodeIntelState());

  Future<void> indexRepo(String repoPath) async {
    final path = repoPath.trim();
    if (path.isEmpty) {
      state = state.copyWith(indexError: 'Enter a repository path first');
      return;
    }
    state = state.copyWith(
      indexing: true,
      clearIndexError: true,
      clearIndexStatus: true,
    );
    try {
      final result = await _repository.ingestRepo(path);
      state = state.copyWith(
        indexing: false,
        indexStatus:
            'Indexed ${result['nodes_written'] ?? 0} nodes, ${result['edges_written'] ?? 0} edges',
      );
      await loadOverview();
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(
        indexing: false,
        indexError:
            'Indexing failed — check the path is inside an allowed root',
      );
    }
  }

  Future<void> loadOverview() async {
    state = state.copyWith(loadingOverview: true);
    try {
      final overview = await _repository.fetchOverview();
      state = state.copyWith(overview: overview, loadingOverview: false);
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(loadingOverview: false);
    }
  }

  Future<void> searchSymbol(String name) async {
    final query = name.trim();
    if (query.isEmpty) return;
    try {
      final matches = await _repository.lookupSymbol(query);
      state = state.copyWith(symbolMatches: matches, symbolSearched: query);
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(symbolMatches: const [], symbolSearched: query);
    }
  }

  Future<void> analyzeImpact(String symbol) async {
    final query = symbol.trim();
    if (query.isEmpty) return;
    try {
      final impacted = await _repository.impactAnalysis(query);
      state = state.copyWith(impacted: impacted, impactSymbol: query);
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(impacted: const [], impactSymbol: query);
    }
  }

  Future<void> syncVulnIntel() async {
    state = state.copyWith(syncingVuln: true, clearSyncStatus: true);
    try {
      final result = await _repository.syncVulnIntel();
      final rawSynced = result['feed_synced_at'] as String?;
      final parsedSync =
          rawSynced != null ? DateTime.tryParse(rawSynced) : DateTime.now();
      state = state.copyWith(
        syncingVuln: false,
        syncStatus: 'Synced ${result['cves_written'] ?? 0} CVEs',
        lastFeedSyncAt: parsedSync ?? DateTime.now(),
      );
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(
        syncingVuln: false,
        syncStatus: 'Sync failed — NVD/KEV unreachable',
      );
    }
  }

  Future<void> runVulnScan(String repoPath) async {
    final path = repoPath.trim();
    state = state.copyWith(scanningVuln: true, clearVulnError: true);
    try {
      final sbom = state.sbomJson;
      final report = sbom != null
          ? await _repository.runVulnReport(
              sbomJson: sbom,
              includeReachability: state.includeReachability,
            )
          : await _repository.runVulnReport(
              repoPath: path.isEmpty ? null : path,
              includeReachability: state.includeReachability,
            );
      state = state.copyWith(
        scanningVuln: false,
        vulnReport: report,
        lastFeedSyncAt: report.feedSyncedAt ?? state.lastFeedSyncAt,
      );
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(
        scanningVuln: false,
        vulnError: 'Vulnerability scan failed',
      );
    }
  }

  void setSeverityFilter(String severity) {
    state = state.copyWith(severityFilter: severity);
  }

  void setKevOnly(bool value) {
    state = state.copyWith(kevOnly: value);
  }

  void setMatchedOnly(bool value) {
    state = state.copyWith(matchedOnly: value);
  }

  void setVulnQuickFilter(String filter) {
    state = state.copyWith(vulnQuickFilter: filter);
  }

  void setIncludeReachability(bool value) {
    state = state.copyWith(includeReachability: value);
  }

  void setHideUnreachable(bool value) {
    state = state.copyWith(hideUnreachable: value);
  }

  void setDirectOnly(bool value) {
    state = state.copyWith(directOnly: value);
  }

  void selectFinding(String? findingId) {
    if (findingId == null) {
      state = state.copyWith(clearSelectedFinding: true);
    } else {
      state = state.copyWith(selectedFindingId: findingId);
    }
  }

  void attachDiffHunk(AttachedDiffHunk? hunk) {
    if (hunk == null) {
      state = state.copyWith(clearAttachedDiffHunk: true);
    } else {
      state = state.copyWith(attachedDiffHunk: hunk);
    }
  }

  void clearAttachedDiffHunk() {
    state = state.copyWith(clearAttachedDiffHunk: true);
  }

  Future<void> ignoreFinding(
    VulnFinding finding, {
    required String reason,
    String? note,
  }) async {
    final nextSuppressed = {...state.suppressedFindingIds, finding.findingId};
    state = state.copyWith(
      suppressedFindingIds: nextSuppressed,
      clearSelectedFinding: state.selectedFindingId == finding.findingId,
    );
    try {
      await _repository.ignoreFinding(
        cveId: finding.cveId,
        package: finding.package,
        reason: reason,
        note: note,
      );
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
    }
  }

  Future<DiffAuditResult?> auditDiff({
    List<String> files = const [],
    String diff = '',
    String? repo,
  }) async {
    state = state.copyWith(diffAuditBusy: true);
    try {
      final result = await _repository.auditDiff(
        files: files,
        diff: diff,
        repo: repo,
      );
      state = state.copyWith(diffAuditBusy: false, diffAuditResult: result);
      return result;
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(diffAuditBusy: false);
      return null;
    }
  }

  /// Open a platform file picker for a CycloneDX/SPDX JSON SBOM and load it.
  Future<void> pickSbomFile() async {
    final picked = await _filePicker.pickTextFile(
      allowedExtensions: const ['json'],
    );
    if (picked == null) return;
    setSbomFromText(picked.text, fileName: picked.name);
  }

  /// Pick a security-feed artifact (SARIF/Recon/ATT&CK/SOC) via [FilePickerService].
  Future<String?> pickSecurityFeedText(List<String> extensions) async {
    final picked = await _filePicker.pickTextFile(
      allowedExtensions: extensions,
    );
    return picked?.text;
  }

  /// Store an uploaded SBOM parsed from [text] (CycloneDX or SPDX JSON).
  /// Invalid JSON is reported through [CodeIntelState.vulnError] and
  /// leaves any previous SBOM untouched.
  void setSbomFromText(String text, {required String fileName}) {
    try {
      final decoded = jsonDecode(text);
      if (decoded is! Map) {
        throw const FormatException('SBOM root is not a JSON object');
      }
      state = state.copyWith(
        sbomJson: Map<String, dynamic>.from(decoded),
        sbomFileName: fileName,
        clearVulnError: true,
      );
    } on FormatException catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(
        vulnError: 'SBOM file is not valid JSON — scan source unchanged',
      );
    }
  }

  void clearSbom() {
    state = state.copyWith(clearSbom: true);
  }

  /// Ingest an uploaded SARIF 2.1.0 document given as raw file [text].
  /// Taint flows are extracted from the same payload for display,
  /// because the ingest endpoint returns counts only.
  Future<void> ingestSarifText(String text) async {
    final Map<String, dynamic> sarif;
    try {
      final decoded = jsonDecode(text);
      if (decoded is! Map) {
        throw const FormatException('SARIF root is not a JSON object');
      }
      sarif = Map<String, dynamic>.from(decoded);
    } on FormatException catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(sarifError: 'SARIF file is not valid JSON');
      return;
    }
    await ingestSarif(sarif);
  }

  Future<void> ingestSarif(Map<String, dynamic> sarif) async {
    state = state.copyWith(
      sarifBusy: true,
      clearSarifStatus: true,
      clearSarifError: true,
      sarifTaintFlows: extractSarifTaintFlows(sarif),
    );
    try {
      final result = await _repository.ingestSarif(sarif);
      state = state.copyWith(
        sarifBusy: false,
        sarifStatus: 'Ingested ${result.findingsWritten} findings · '
            '${result.fileLinks} file links · ${result.cweLinks} CWE links',
      );
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(
        sarifBusy: false,
        sarifError: 'SARIF ingest failed',
      );
    }
  }

  /// Ingest Nuclei output. Raw JSON/JSONL [text] is passed through to
  /// the backend parser unchanged.
  Future<void> ingestRecon(dynamic nucleiPayload) async {
    state = state.copyWith(
      reconBusy: true,
      clearReconStatus: true,
      clearReconError: true,
    );
    try {
      final result = await _repository.ingestRecon(nucleiPayload);
      state = state.copyWith(
        reconBusy: false,
        reconStatus: 'Ingested ${result.findingsWritten} findings · '
            '${result.hostLinks} hosts · ${result.cveLinks} CVE links',
      );
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(
        reconBusy: false,
        reconError: 'Recon ingest failed',
      );
    }
  }

  /// Sync MITRE ATT&CK intel; with no uploaded STIX bundle the backend
  /// fetches the current bundle itself.
  Future<void> syncAttackIntel({Map<String, dynamic>? stixJson}) async {
    state = state.copyWith(
      attackBusy: true,
      clearAttackStatus: true,
      clearAttackError: true,
    );
    try {
      final result = await _repository.syncAttackIntel(stixJson: stixJson);
      state = state.copyWith(
        attackBusy: false,
        attackStatus: 'Synced ${result.techniquesWritten} techniques · '
            '${result.tacticsWritten} tactics · '
            '${result.mitigationsWritten} mitigations',
      );
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(
        attackBusy: false,
        attackError: 'ATT&CK sync failed',
      );
    }
  }

  /// Sync ATT&CK from an uploaded STIX bundle given as raw file [text].
  Future<void> syncAttackIntelFromText(String text) async {
    final Map<String, dynamic> bundle;
    try {
      final decoded = jsonDecode(text);
      if (decoded is! Map) {
        throw const FormatException('STIX root is not a JSON object');
      }
      bundle = Map<String, dynamic>.from(decoded);
    } on FormatException catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(attackError: 'STIX file is not valid JSON');
      return;
    }
    await syncAttackIntel(stixJson: bundle);
  }

  /// Ingest SOC alerts / IOCs from an uploaded JSON file's [text]
  /// (a JSON object or list, both accepted by the backend parser).
  Future<void> ingestAlertsText(String text) async {
    final dynamic alerts;
    try {
      alerts = jsonDecode(text);
    } on FormatException catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(alertsError: 'Alerts file is not valid JSON');
      return;
    }
    await ingestAlerts(alerts);
  }

  Future<void> ingestAlerts(dynamic alerts) async {
    state = state.copyWith(
      alertsBusy: true,
      clearAlertsStatus: true,
      clearAlertsError: true,
    );
    try {
      final result = await _repository.ingestAlerts(alerts);
      state = state.copyWith(
        alertsBusy: false,
        alertsStatus: 'Ingested ${result.alertsWritten} alerts · '
            '${result.iocLinks} IOC links · '
            '${result.techniqueLinks} technique links',
      );
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(
        alertsBusy: false,
        alertsError: 'Alert ingest failed',
      );
    }
  }

  Future<List<Map<String, dynamic>>?> fetchIndexedRepos() async {
    try {
      return await _repository.fetchIndexedRepos();
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      return null;
    }
  }

  Future<Map<String, dynamic>?> fetchIndexedFile(
    String path, {
    String? repoKey,
  }) async {
    try {
      return await _repository.fetchIndexedFile(path, repoKey: repoKey);
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      return null;
    }
  }

  Stream<Map<String, dynamic>> streamSidecarAsk({
    required String question,
    VulnFinding? finding,
    String? repoKey,
    String? threadId,
    String? model,
  }) {
    return _repository.streamSidecarAsk(
      question: question,
      finding: finding,
      repoKey: repoKey,
      threadId: threadId,
      model: model,
    );
  }
}
