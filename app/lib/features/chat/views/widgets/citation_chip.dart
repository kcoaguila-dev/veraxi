import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:url_launcher/url_launcher_string.dart';
import 'package:veraxi_app/core/providers/workspace_mode_provider.dart';
import 'package:veraxi_app/core/theme_extension.dart';
import 'package:veraxi_app/core/widgets/language_file_icon.dart';
import 'package:veraxi_app/features/chat/view_models/chat_view_model.dart';
import 'package:veraxi_app/features/chat/view_models/code_file_view_model.dart';
import 'package:veraxi_app/features/chat/views/widgets/code_citation_hover_card.dart';
import 'package:veraxi_app/features/chat/views/widgets/code_citation_viewer.dart';
import 'package:veraxi_app/features/chat/views/widgets/sources_sidebar.dart';
part 'citation_chip_hover_card.dart';
part 'citation_source_resolver.dart';

class CitationEntry {
  final String text;
  final String url;

  const CitationEntry({
    required this.text,
    this.url = '',
  });
}

class _ResolvedSource {
  final String rawText;
  final String rawUrl;
  final Map<String, dynamic>? sourceData;
  final String effectiveUrl;

  const _ResolvedSource({
    required this.rawText,
    required this.rawUrl,
    required this.sourceData,
    required this.effectiveUrl,
  });
}

/// Inline citation pill supporting grouped multi-source citations and hover
/// preview cards with source pagination.
class CitationChip extends StatefulWidget {
  final String text;
  final String url;
  final List<CitationEntry>? citations;
  final String claimText;
  final ChatMessage message;
  final VoidCallback? onInspectSources;

  const CitationChip({
    super.key,
    required this.text,
    required this.url,
    this.citations,
    this.claimText = '',
    required this.message,
    this.onInspectSources,
  });

  @override
  State<CitationChip> createState() => _CitationChipState();
}

class _CitationChipState extends State<CitationChip> {
  final OverlayPortalController _overlayController = OverlayPortalController();
  final LayerLink _link = LayerLink();

  List<_ResolvedSource> _sources = const [];
  int _currentIndex = 0;

  bool _isHoveringChip = false;
  bool _isHoveringCard = false;
  Timer? _hideTimer;
  Timer? _showTimer;

  @override
  void initState() {
    super.initState();
    _resolveAllSources();
  }

  @override
  void didUpdateWidget(covariant CitationChip oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.text != widget.text ||
        oldWidget.url != widget.url ||
        oldWidget.claimText != widget.claimText ||
        !_sameCitations(oldWidget.citations, widget.citations) ||
        oldWidget.message != widget.message) {
      _resolveAllSources();
    }
  }

  @override
  void dispose() {
    _cancelHideTimer();
    _showTimer?.cancel();
    super.dispose();
  }

  /// The line-anchored code target a resolved source points at, or
  /// null for ordinary web/document citations.
  CodeCitationTarget? _codeTargetFor(_ResolvedSource source) =>
      CodeCitationTarget.tryParse(source.effectiveUrl);

  CodeCitationTarget? get _primaryCodeTarget =>
      _sources.isEmpty ? null : _codeTargetFor(_sources.first);

  ProviderContainer? _ambientContainer() {
    try {
      return ProviderScope.containerOf(context, listen: false);
    } catch (_) {
      return null;
    }
  }

  /// Opens a code citation. In Code Mode the citation focuses the
  /// review session (Phase 5 review pane consumes
  /// [activeReviewSessionProvider]); in Chat Mode it keeps the
  /// Phase 1 (#195) in-app citation viewer.
  void _openCodeTarget(CodeCitationTarget target) {
    final container = _ambientContainer();
    if (container != null &&
        container.read(workspaceModeProvider) == WorkspaceMode.code) {
      container.read(activeReviewSessionProvider.notifier).state =
          CodeReviewState(
        // A citation carries no live sandbox session: the empty
        // session id is what makes the Phase 5 review pane render
        // read-only (no accept/revert/commit) for this open.
        sessionId: '',
        turnId: widget.message.id ?? '',
        focusedPath: target.path,
        focusedStartLine: target.startLine,
        focusedEndLine: target.effectiveEndLine,
      );
      _overlayController.hide();
      return;
    }
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => CodeCitationViewer(target: target),
      ),
    );
  }

  bool _sameCitations(List<CitationEntry>? a, List<CitationEntry>? b) {
    if (identical(a, b)) return true;
    if (a == null || b == null || a.length != b.length) return false;
    for (var i = 0; i < a.length; i++) {
      if (a[i].text != b[i].text || a[i].url != b[i].url) return false;
    }
    return true;
  }

  void _cancelHideTimer() {
    _hideTimer?.cancel();
    _hideTimer = null;
  }

  void _checkHide() {
    _cancelHideTimer();
    _hideTimer = Timer(const Duration(milliseconds: 100), () {
      if (mounted && !_isHoveringChip && !_isHoveringCard) {
        _overlayController.hide();
      }
    });
  }

  void _openUrl(String url) {
    if (url.isEmpty) return;
    if (url.startsWith('file://')) {
      // Line-anchored code citations open in the in-app viewer at
      // the cited lines (or focus the review session in Code Mode);
      // every other file citation (documents with #page= anchors,
      // plain file:// paths) keeps the historical external launch.
      final target = CodeCitationTarget.tryParse(url);
      if (target != null) {
        _openCodeTarget(target);
        return;
      }
      launchUrlString(fileCitationLaunchUrl(url));
      return;
    }
    if (url.startsWith('http://') || url.startsWith('https://')) {
      launchUrlString(url);
    }
  }

  void _resolveAllSources() {
    final items = _extractAllSourceItems();
    final expanded = _expandCitationEntries(items);
    final resolved = <_ResolvedSource>[];
    final seenKeys = <String>{};

    for (final entry in expanded) {
      final source = _resolveSingleEntry(entry, items);
      final dedupKey = source.effectiveUrl.isNotEmpty
          ? source.effectiveUrl.toLowerCase()
          : source.rawText.toLowerCase().trim();
      if (dedupKey.isNotEmpty && !seenKeys.add(dedupKey)) {
        continue;
      }
      resolved.add(source);
    }

    if (resolved.isEmpty) {
      resolved.add(
        _resolveSingleEntry(
          CitationEntry(text: widget.text, url: widget.url),
          items,
        ),
      );
    }

    _sources = resolved;
    if (_currentIndex >= _sources.length) {
      _currentIndex = _sources.length - 1;
    }
    if (_currentIndex < 0) {
      _currentIndex = 0;
    }
  }

  List<CitationEntry> _expandCitationEntries(List<Map<String, dynamic>> items) {
    final base = (widget.citations != null && widget.citations!.isNotEmpty)
        ? widget.citations!
        : [CitationEntry(text: widget.text, url: widget.url)];

    final expanded = <CitationEntry>[];
    for (final entry in base) {
      if (entry.url.isNotEmpty) {
        expanded.add(entry);
      } else {
        expanded.addAll(_tryExpandInlineList(entry.text, items));
      }
    }
    return expanded;
  }

  List<CitationEntry> _tryExpandInlineList(
    String rawText,
    List<Map<String, dynamic>> items,
  ) {
    if (!rawText.contains(',') && !rawText.contains(';')) {
      return [CitationEntry(text: rawText)];
    }
    if (_pageRefSuffixRegex.hasMatch(rawText)) {
      return [CitationEntry(text: rawText)];
    }

    final parts = rawText
        .split(RegExp(r'\s*[,;]\s*'))
        .map((p) => p.trim())
        .where((p) => p.isNotEmpty)
        .toList();
    if (parts.length < 2) {
      return [CitationEntry(text: rawText)];
    }

    final allNumeric = parts.every((p) => int.tryParse(p) != null);
    if (allNumeric) {
      return parts.map((p) => CitationEntry(text: p)).toList();
    }

    final allResolvable = parts.every((p) =>
        int.tryParse(p) != null ||
        _bareDomainRegex.hasMatch(p) ||
        _matchSourceItem(p, '', items) != null);
    if (allResolvable) {
      return parts.map((p) => CitationEntry(text: p)).toList();
    }

    return [CitationEntry(text: rawText)];
  }

  _ResolvedSource _resolveSingleEntry(
    CitationEntry entry,
    List<Map<String, dynamic>> items,
  ) {
    final matched = _matchSourceItem(entry.text, entry.url, items);
    var effectiveUrl = entry.url;
    if (effectiveUrl.isEmpty && matched != null) {
      effectiveUrl = _extractItemUrl(matched);
    }
    if (effectiveUrl.isEmpty && _bareDomainRegex.hasMatch(entry.text.trim())) {
      effectiveUrl = 'https://${entry.text.trim()}';
    }
    return _ResolvedSource(
      rawText: entry.text,
      rawUrl: entry.url,
      sourceData: matched,
      effectiveUrl: effectiveUrl,
    );
  }

  static bool _isSourceEvent(ToolEvent event) {
    if (event.result == null) return false;
    final n = event.name.toLowerCase();
    return n.contains('web_search') ||
        n.contains('merge_rank') ||
        n.contains('search_vectors') ||
        n.contains('query_graph') ||
        n.contains('build_lazy_dossier') ||
        n.contains('ephemeral_web_rag') ||
        n.contains('agentic_debate') ||
        n.contains('dynamic_web_graph') ||
        n.contains('code_symbol') ||
        n.contains('code_impact') ||
        n.contains('code_overview');
  }

  List<Map<String, dynamic>> _extractAllSourceItems() {
    final items = <Map<String, dynamic>>[];
    for (final event in widget.message.toolEvents) {
      if (!_isSourceEvent(event)) continue;
      items.addAll(_parseEventItems(event.result));
    }
    return items;
  }

  List<Map<String, dynamic>> _parseEventItems(dynamic result) {
    dynamic decoded = result;
    if (result is String) {
      final trimmed = result.trimLeft();
      if (!trimmed.startsWith('[') && !trimmed.startsWith('{')) {
        return const [];
      }
      try {
        decoded = jsonDecode(trimmed);
      } catch (e, st) {
        Sentry.captureException(e, stackTrace: st);
        return const [];
      }
    }

    List<dynamic> rawList = const [];
    if (decoded is List) {
      rawList = decoded;
    } else if (decoded is Map) {
      if (decoded['chunks'] is List) {
        rawList = decoded['chunks'] as List;
      } else if (decoded['sources'] is List) {
        rawList = decoded['sources'] as List;
      }
    }

    return rawList
        .whereType<Map>()
        .map((item) => Map<String, dynamic>.from(item))
        .toList();
  }

  Map<String, dynamic>? _matchSourceItem(
    String rawText,
    String rawUrl,
    List<Map<String, dynamic>> items,
  ) {
    if (items.isEmpty) return null;

    if (rawUrl.isNotEmpty) {
      final byUrl = _findFirstMatch(items, (item) {
        final itemUrl = _extractItemUrl(item);
        return itemUrl.isNotEmpty && _urlsMatch(rawUrl, itemUrl);
      });
      if (byUrl != null) return byUrl;
    }

    final search = rawText.trim();
    if (search.isEmpty) return null;

    final numIndex = int.tryParse(search) ?? _extractResultIndex(search);
    if (numIndex != null && numIndex > 0 && numIndex <= items.length) {
      return items[numIndex - 1];
    }

    final lowerSearch = search.toLowerCase();
    return _findFirstMatch(items, (item) {
          return _containsRawSubstring(
            lowerSearch,
            _extractItemTitle(item),
            _extractItemUrl(item),
          );
        }) ??
        _findFirstMatch(items, (item) {
          return _matchesNormalizedPhrase(
            search,
            _extractItemTitle(item),
            _extractItemUrl(item),
          );
        }) ??
        _findBestTokenMatch(search, items);
  }

  Map<String, dynamic>? _findFirstMatch(
    List<Map<String, dynamic>> items,
    bool Function(Map<String, dynamic> item) predicate,
  ) {
    for (final item in items) {
      if (predicate(item)) return item;
    }
    return null;
  }

  Map<String, dynamic>? _findBestTokenMatch(
    String search,
    List<Map<String, dynamic>> items,
  ) {
    final tokens = extractCitationTokens(search);
    if (tokens.isEmpty) return null;

    final byTitleAndUrl = _findFirstMatch(items, (item) {
      return _allTokensPresent(
        tokens,
        '${_extractItemTitle(item)} ${_extractItemUrl(item)}',
      );
    });
    if (byTitleAndUrl != null) return byTitleAndUrl;

    final bySnippet = _findFirstMatch(items, (item) {
      return _allTokensPresent(
        tokens,
        '${_extractItemTitle(item)} ${_extractItemUrl(item)} ${_extractItemSnippet(item)}',
      );
    });
    if (bySnippet != null) return bySnippet;

    return _findFirstMatch(items, (item) {
      return _hasMatchingHostDomain(tokens, _extractItemUrl(item));
    });
  }

  String _extractItemUrl(Map item) {
    final directUrl = item['url']?.toString().trim() ?? '';
    if (_isSupportedUrl(directUrl)) return directUrl;

    if (item['payload'] is Map) {
      final payload = item['payload'] as Map;
      for (final key in ['url', 'link', 'source']) {
        final candidate = payload[key]?.toString().trim() ?? '';
        if (_isSupportedUrl(candidate)) return candidate;
      }
    }

    if (item['sources'] is List) {
      for (final s in item['sources'] as List) {
        final candidate = s.toString().trim();
        if (candidate.startsWith('http://') ||
            candidate.startsWith('https://')) {
          return candidate;
        }
      }
    }

    final link = item['link']?.toString().trim() ?? '';
    if (_isSupportedUrl(link)) return link;
    return '';
  }

  bool _isSupportedUrl(String value) {
    return value.startsWith('http://') ||
        value.startsWith('https://') ||
        value.startsWith('file://');
  }

  String _extractItemTitle(Map item) {
    final direct = item['title']?.toString() ?? '';
    if (direct.isNotEmpty) return direct;

    if (item['payload'] is Map) {
      final payload = item['payload'] as Map;
      final payloadTitle = payload['title']?.toString() ?? '';
      if (payloadTitle.isNotEmpty) return payloadTitle;
      final docName = payload['document_name']?.toString() ?? '';
      if (docName.isNotEmpty) return docName;
    }

    for (final key in ['document_name', 'entity', 'source']) {
      final val = item[key]?.toString() ?? '';
      if (val.isNotEmpty) return val;
    }
    return '';
  }

  String _extractItemFullText(Map item) {
    if (item['payload'] is Map) {
      final payload = item['payload'] as Map;
      for (final key in ['text', 'content']) {
        final val = payload[key]?.toString() ?? '';
        if (val.isNotEmpty) return val;
      }
    }
    for (final key in ['content', 'text']) {
      final val = item[key]?.toString() ?? '';
      if (val.isNotEmpty) return val;
    }
    return '';
  }

  String _extractItemFallbackSnippet(Map item) {
    if (item['payload'] is Map) {
      final payload = item['payload'] as Map;
      final val = payload['snippet']?.toString() ?? '';
      if (val.isNotEmpty) return val;
    }
    final direct = item['snippet']?.toString() ?? '';
    if (direct.isNotEmpty) return direct;
    return _extractItemFullText(item);
  }

  String _extractItemSnippet(Map item) {
    final full = _extractItemFullText(item);
    return full.isNotEmpty ? full : _extractItemFallbackSnippet(item);
  }

  static final RegExp _genericNumberedLabelRegex = RegExp(
    r'^(?:(?:result|source|citation|ref|doc)\s*#?\s*\d+|#\d+)$',
    caseSensitive: false,
  );

  bool _isGenericCitationLabel(String text) {
    final trimmed = text.trim();
    if (trimmed.isEmpty) return true;
    if (int.tryParse(trimmed) != null) return true;
    if (_genericNumberedLabelRegex.hasMatch(trimmed)) return true;
    if (trimmed.startsWith('http://') || trimmed.startsWith('https://')) {
      return true;
    }
    return false;
  }

  String _displayTextFor(_ResolvedSource source) {
    var text = source.rawText;
    if (_isGenericCitationLabel(text)) {
      if (source.effectiveUrl.startsWith('http')) {
        text = _domainLabelFor(source);
      } else {
        final title = _resolveTitleFor(source);
        if (title.isNotEmpty) {
          text = title.length > 20 ? '${title.substring(0, 18)}…' : title;
        }
      }
    }
    if (text.isNotEmpty && text == text.toLowerCase()) {
      text = text[0].toUpperCase() + text.substring(1);
    }
    return text;
  }

  String _domainLabelFor(_ResolvedSource source) {
    final url = source.effectiveUrl;
    if (!url.startsWith('http')) {
      if (source.sourceData != null) {
        final title = _resolveTitleFor(source);
        return title.isNotEmpty ? title : 'Knowledge Base';
      }
      return _displayTextFor(source);
    }
    try {
      final host = Uri.parse(url).host.replaceFirst('www.', '');
      final parts = host.split('.');
      return parts.length > 1 ? parts[parts.length - 2] : host;
    } catch (_) {
      return url;
    }
  }

  String _faviconUrlFor(_ResolvedSource source) {
    final url = source.effectiveUrl;
    if (!url.startsWith('http')) return '';
    try {
      final host = Uri.parse(url).host;
      if (host.isNotEmpty) return 'https://icon.horse/icon/$host';
    } catch (_) {}
    return '';
  }

  String _resolveTitleFor(_ResolvedSource source) {
    final data = source.sourceData;
    if (data != null) {
      return _extractItemTitle(data);
    }
    if (source.effectiveUrl.isNotEmpty) {
      return _displayTextFor(source);
    }
    return '';
  }

  String _resolveSnippetFor(_ResolvedSource source) {
    final data = source.sourceData;
    if (data == null) return '';
    final effectiveClaim = widget.claimText.trim().isNotEmpty
        ? widget.claimText.trim()
        : widget.message.content;
    return extractRelevantSourceExcerpt(
      claim: effectiveClaim,
      fullText: _extractItemFullText(data),
      fallbackSnippet: _extractItemFallbackSnippet(data),
    );
  }

  @override
  Widget build(BuildContext context) {
    final primarySource = _sources.first;
    final extraCount = _sources.length - 1;
    final faviconUrl = _faviconUrlFor(primarySource);
    final codeTarget = _primaryCodeTarget;

    return CompositedTransformTarget(
      link: _link,
      child: MouseRegion(
        onEnter: (_) {
          _cancelHideTimer();
          _isHoveringChip = true;
          final container = _ambientContainer();
          final isCodeMode = container != null &&
              container.read(workspaceModeProvider) == WorkspaceMode.code;
          if (_primaryCodeTarget != null && isCodeMode) {
            // Code citations in Code Mode use a 200ms hover-intent
            // delay so sweeping the pointer across a pill does not
            // flash the snippet card; the card itself keeps the
            // overlay alive via _isHoveringCard (see _checkHide).
            _showTimer?.cancel();
            _showTimer = Timer(const Duration(milliseconds: 200), () {
              if (mounted && _isHoveringChip) {
                _overlayController.show();
              }
            });
          } else {
            _overlayController.show();
          }
        },
        onExit: (_) {
          _showTimer?.cancel();
          _isHoveringChip = false;
          _checkHide();
        },
        child: OverlayPortal(
          controller: _overlayController,
          overlayChildBuilder: (context) {
            return Positioned(
              width: 320,
              child: CompositedTransformFollower(
                link: _link,
                targetAnchor: Alignment.topCenter,
                followerAnchor: Alignment.bottomCenter,
                offset: const Offset(0, -8),
                child: MouseRegion(
                  onEnter: (_) {
                    _cancelHideTimer();
                    _isHoveringCard = true;
                  },
                  onExit: (_) {
                    _isHoveringCard = false;
                    _checkHide();
                  },
                  child: _buildHoverCard(),
                ),
              ),
            );
          },
          child: InkWell(
            onTap: () => _openUrl(primarySource.effectiveUrl),
            borderRadius: BorderRadius.circular(12),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
              margin: const EdgeInsets.symmetric(horizontal: 2),
              decoration: BoxDecoration(
                color: const Color(0xFF272727),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: const Color(0xFF3D3D3D)),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (codeTarget != null) ...[
                    LanguageFileIcon(
                      fileName: codeTarget.path,
                      size: 12,
                    ),
                    const SizedBox(width: 4),
                  ] else if (faviconUrl.isNotEmpty) ...[
                    ClipOval(
                      child: Image.network(
                        faviconUrl,
                        width: 11,
                        height: 11,
                        errorBuilder: (_, __, ___) => const Icon(
                          Icons.language,
                          size: 11,
                          color: Colors.white54,
                        ),
                      ),
                    ),
                    const SizedBox(width: 4),
                  ],
                  Flexible(
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(maxWidth: 220),
                      child: Text(
                        // Compact code pill: just the file name (the
                        // +N suffix below still counts extra sources).
                        codeTarget != null
                            ? codeTarget.path.split('/').last
                            : _displayTextFor(primarySource),
                        style: const TextStyle(
                          fontSize: 11,
                          color: Color(0xFFCCCCCC),
                          fontWeight: FontWeight.w500,
                        ),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                  ),
                  if (extraCount > 0) ...[
                    const SizedBox(width: 4),
                    Text(
                      '+$extraCount',
                      style: const TextStyle(
                        fontSize: 11,
                        color: Color(0xFF9E9E9E),
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
