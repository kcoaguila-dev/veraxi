part of 'chat_message_list_item.dart';

class _GroundednessBadge extends StatelessWidget {
  final double score;

  const _GroundednessBadge({required this.score});

  @override
  Widget build(BuildContext context) {
    final pct = (score * 100).round();
    final isStrong = pct >= 70;
    final accent = isStrong ? const Color(0xFF34D399) : const Color(0xFFFBBF24);
    return Tooltip(
      message: 'Context groundedness score ($pct%)',
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3.5),
        decoration: BoxDecoration(
          color: accent.withValues(alpha: 0.1),
          borderRadius: BorderRadius.circular(100),
          border: Border.all(color: accent.withValues(alpha: 0.35)),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.verified_outlined, size: 12, color: accent),
            const SizedBox(width: 4),
            Text(
              'Grounded · $pct%',
              style: TextStyle(
                color: accent,
                fontSize: 11,
                fontWeight: FontWeight.w500,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _RelativeTimeLabel extends StatefulWidget {
  const _RelativeTimeLabel({
    required this.timestamp,
    required this.color,
  });

  final DateTime timestamp;
  final Color color;

  @override
  State<_RelativeTimeLabel> createState() => _RelativeTimeLabelState();
}

/// Formats [timestamp] as a low-noise relative label (`just now` for the first
/// minute, then `Xm ago`, `Xh ago`, `Xd ago`) and switches to a short date
/// Formats [timestamp] as a compact relative time (`just now`, `5m ago`,
/// `2h ago`, `11d ago`, `3mo ago`, `1y ago`).
String formatRelativeTimestamp(DateTime timestamp, {DateTime? now}) {
  final current = now ?? DateTime.now();
  final age = current.difference(timestamp);
  if (age.isNegative || age.inMinutes < 1) return 'just now';
  if (age.inHours < 1) return '${age.inMinutes}m ago';
  if (age.inDays < 1) return '${age.inHours}h ago';
  if (age.inDays < 30) return '${age.inDays}d ago';
  if (age.inDays < 365) return '${age.inDays ~/ 30}mo ago';
  return '${age.inDays ~/ 365}y ago';
}

/// Returns how long to wait before [formatRelativeTimestamp] will change, or
/// `null` once the label has settled onto months/years (`>= 30d`).
Duration? nextRelativeTimestampDelay(DateTime timestamp, {DateTime? now}) {
  final current = now ?? DateTime.now();
  final age = current.difference(timestamp);
  if (age.isNegative) return const Duration(minutes: 1);
  if (age.inMinutes < 1) return Duration(seconds: 60 - age.inSeconds);
  if (age.inHours < 1) return Duration(seconds: 60 - age.inSeconds % 60);
  if (age.inDays < 1) return Duration(seconds: 3600 - age.inSeconds % 3600);
  if (age.inDays < 30) return Duration(seconds: 86400 - age.inSeconds % 86400);
  return null;
}

class _RelativeTimeLabelState extends State<_RelativeTimeLabel> {
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _scheduleNextUpdate();
  }

  @override
  void didUpdateWidget(_RelativeTimeLabel oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.timestamp != widget.timestamp) _scheduleNextUpdate();
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  void _scheduleNextUpdate() {
    _timer?.cancel();
    final delay = nextRelativeTimestampDelay(widget.timestamp);
    if (delay == null) return;
    _timer = Timer(delay, () {
      if (!mounted) return;
      setState(() {});
      _scheduleNextUpdate();
    });
  }

  @override
  Widget build(BuildContext context) {
    final label = formatRelativeTimestamp(widget.timestamp);
    final exact =
        DateFormat.yMMMd().add_jm().format(widget.timestamp.toLocal());
    return Tooltip(
      message: exact,
      child: Text(
        label,
        style: TextStyle(fontSize: 11, color: widget.color),
      ),
    );
  }
}

class _CopyMessageButton extends StatefulWidget {
  final String text;
  final Color color;

  const _CopyMessageButton({
    required this.text,
    required this.color,
  });

  @override
  State<_CopyMessageButton> createState() => _CopyMessageButtonState();
}

class _CopyMessageButtonState extends State<_CopyMessageButton> {
  bool _copied = false;
  Timer? _resetTimer;

  @override
  void dispose() {
    _resetTimer?.cancel();
    super.dispose();
  }

  void _handleCopy() {
    Clipboard.setData(ClipboardData(text: widget.text));
    _resetTimer?.cancel();
    setState(() => _copied = true);
    _resetTimer = Timer(const Duration(seconds: 2), () {
      if (!mounted) return;
      setState(() => _copied = false);
    });
  }

  @override
  Widget build(BuildContext context) {
    return Tooltip(
      message: _copied ? 'Copied' : 'Copy',
      child: InkWell(
        onTap: _handleCopy,
        borderRadius: BorderRadius.circular(4),
        child: AnimatedSwitcher(
          duration: const Duration(milliseconds: 180),
          transitionBuilder: (child, animation) => ScaleTransition(
            scale: animation,
            child: child,
          ),
          child: _copied
              ? const Icon(
                  Icons.check,
                  key: ValueKey('copied'),
                  size: 16,
                  color: Color(0xFF10A37F),
                )
              : Icon(
                  Icons.copy_outlined,
                  key: const ValueKey('copy'),
                  size: 16,
                  color: widget.color,
                ),
        ),
      ),
    );
  }
}

/// Classification for retrieval coverage notices rendered above an assistant response.
enum RetrievalCoverageKind { noSolidEvidence, lowConfidence }

/// User-facing notice shown when retrieval returns empty or low-confidence hits.
class RetrievalCoverageNotice {
  final RetrievalCoverageKind kind;
  final String keyName;
  final String title;
  final String subtitle;

  const RetrievalCoverageNotice({
    required this.kind,
    required this.keyName,
    required this.title,
    required this.subtitle,
  });

  static const noSolidEvidence = RetrievalCoverageNotice(
    kind: RetrievalCoverageKind.noSolidEvidence,
    keyName: 'no-solid-evidence-banner',
    title: 'No solid evidence found in indexed sources',
    subtitle:
        'Retrieval returned 0 matching chunks — answer relies on model knowledge.',
  );

  static const lowConfidence = RetrievalCoverageNotice(
    kind: RetrievalCoverageKind.lowConfidence,
    keyName: 'low-evidence-banner',
    title: 'Low-confidence retrieval match — verify cited lines',
    subtitle:
        'All retrieved passages scored below the medium-match RRF threshold.',
  );
}

const Set<String> _retrievalToolNames = {
  'search_vectors',
  'query_graph',
  'merge_rank',
  'build_lazy_dossier',
  'web_search',
  'ephemeral_web_rag',
  'code_symbol',
  'code_impact',
  'code_overview',
};

List<ToolEvent> _collectMessageToolEvents(ChatMessage msg) {
  if (msg.toolEvents.isNotEmpty) return msg.toolEvents;
  return [
    for (final step in msg.activity) ...step.toolEvents,
  ];
}

bool _isRetrievalToolName(String rawName) {
  final normalized =
      rawName.startsWith('mcp_') ? rawName.substring(4) : rawName;
  return _retrievalToolNames.contains(normalized);
}

bool _isCompletedRetrievalEvent(ToolEvent event) {
  if (!event.isComplete || event.result == null) return false;
  if (!_isRetrievalToolName(event.name)) return false;
  final raw = event.result;
  if (raw is String) {
    final trimmed = raw.trimLeft();
    if (trimmed.isEmpty || trimmed.startsWith('Error:')) return false;
    return trimmed.startsWith('[') || trimmed.startsWith('{');
  }
  return raw is List || raw is Map;
}

dynamic _decodeResultPayload(dynamic rawResult) {
  if (rawResult is! String) return rawResult;
  try {
    return jsonDecode(rawResult.trimLeft());
  } on FormatException catch (e, st) {
    Sentry.captureException(e, stackTrace: st);
    return null;
  }
}

List<Map<String, dynamic>> _extractHitMapsFromPayload(dynamic payload) {
  if (payload is List) {
    return [
      for (final item in payload)
        if (item is Map) Map<String, dynamic>.from(item),
    ];
  }
  if (payload is! Map) return const <Map<String, dynamic>>[];
  const listKeys = ['chunks', 'matches', 'impacted', 'results', 'items'];
  for (final key in listKeys) {
    final value = payload[key];
    if (value is List) {
      return [
        for (final item in value)
          if (item is Map) Map<String, dynamic>.from(item),
      ];
    }
  }
  final totalNodes = payload['total_nodes'];
  if (totalNodes is num && totalNodes > 0) {
    return [Map<String, dynamic>.from(payload)];
  }
  return const <Map<String, dynamic>>[];
}

List<double> _extractFusedScores(List<Map<String, dynamic>> hits) {
  final scores = <double>[];
  for (final hit in hits) {
    final prov = hit['provenance'];
    if (prov is Map && prov['fused_score'] is num) {
      scores.add((prov['fused_score'] as num).toDouble());
    }
  }
  return scores;
}

/// Evaluates completed retrieval tool results on [msg] to surface empty or
/// low-confidence retrieval coverage notices.
RetrievalCoverageNotice? evaluateRetrievalCoverage(ChatMessage msg) {
  if (msg.role == 'user' ||
      msg.isStreaming ||
      msg.isError ||
      msg.content.isEmpty) {
    return null;
  }
  final events =
      _collectMessageToolEvents(msg).where(_isCompletedRetrievalEvent).toList();
  if (events.isEmpty) return null;

  var validEventsCount = 0;
  final hits = <Map<String, dynamic>>[];
  for (final event in events) {
    final payload = _decodeResultPayload(event.result);
    if (payload == null) continue;
    validEventsCount++;
    hits.addAll(_extractHitMapsFromPayload(payload));
  }
  if (validEventsCount == 0) return null;
  if (hits.isEmpty) return RetrievalCoverageNotice.noSolidEvidence;

  final scores = _extractFusedScores(hits);
  if (scores.length == hits.length && scores.every((s) => s < 0.015)) {
    return RetrievalCoverageNotice.lowConfidence;
  }
  return null;
}

class _RetrievalCoverageBanner extends StatelessWidget {
  final RetrievalCoverageNotice notice;

  const _RetrievalCoverageBanner({required this.notice});

  @override
  Widget build(BuildContext context) {
    return Container(
      key: Key(notice.keyName),
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: const Color(0xFFF59E0B).withValues(alpha: 0.08),
        borderRadius: BorderRadius.circular(8),
        border:
            Border.all(color: const Color(0xFFF59E0B).withValues(alpha: 0.30)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Padding(
            padding: EdgeInsets.only(top: 1),
            child: Icon(
              Icons.info_outline,
              size: 15,
              color: Color(0xFFFBBF24),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  notice.title,
                  style: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                    color: Color(0xFFFDE68A),
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  notice.subtitle,
                  style: const TextStyle(
                    fontSize: 11,
                    color: Color(0xFFD4D4D8),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _FollowUpChipsRow extends StatefulWidget {
  final List<String> questions;
  final ValueChanged<String> onTap;

  const _FollowUpChipsRow({
    required this.questions,
    required this.onTap,
  });

  @override
  State<_FollowUpChipsRow> createState() => _FollowUpChipsRowState();
}

class _FollowUpChipsRowState extends State<_FollowUpChipsRow> {
  int? _hoveredIndex;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final ext = theme.extension<AppThemeExtension>();
    final isDark = theme.brightness == Brightness.dark;
    final labelColor = theme.colorScheme.onSurface.withValues(alpha: 0.55);
    final baseBg = isDark
        ? const Color(0xFF1E232E)
        : theme.colorScheme.surfaceContainerHighest.withValues(alpha: 0.55);
    final hoverBg = isDark
        ? const Color(0xFF262D3D)
        : theme.colorScheme.secondary.withValues(alpha: 0.10);
    final borderColor =
        ext?.borderColor ?? theme.dividerColor.withValues(alpha: 0.3);

    return Padding(
      padding: const EdgeInsets.only(top: 12, bottom: 4),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            'EXPLORE FURTHER',
            style: TextStyle(
              fontSize: 11,
              fontWeight: FontWeight.w600,
              letterSpacing: 0.5,
              color: labelColor,
            ),
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (var i = 0; i < widget.questions.length; i++)
                MouseRegion(
                  cursor: SystemMouseCursors.click,
                  onEnter: (_) => setState(() => _hoveredIndex = i),
                  onExit: (_) => setState(() => _hoveredIndex = null),
                  child: GestureDetector(
                    onTap: () => widget.onTap(widget.questions[i]),
                    child: AnimatedContainer(
                      duration: const Duration(milliseconds: 140),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 12,
                        vertical: 8,
                      ),
                      decoration: BoxDecoration(
                        color: _hoveredIndex == i ? hoverBg : baseBg,
                        borderRadius: BorderRadius.circular(18),
                        border: Border.all(
                          color: _hoveredIndex == i
                              ? theme.colorScheme.secondary
                                  .withValues(alpha: 0.5)
                              : borderColor,
                        ),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            Icons.north_east_rounded,
                            size: 13,
                            color: theme.colorScheme.secondary,
                          ),
                          const SizedBox(width: 6),
                          Flexible(
                            child: Text(
                              widget.questions[i],
                              style: TextStyle(
                                fontSize: 12.5,
                                color: theme.colorScheme.onSurface
                                    .withValues(alpha: 0.9),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }
}

final RegExp _htmlBrTagRegex = RegExp(r'\s*<br\s*/?>\s*', caseSensitive: false);

/// Replaces raw HTML `<br>` tags emitted by LLMs so `flutter_markdown_plus`
/// does not render them literally. Inside markdown table rows (`| ... |`),
/// `<br>` becomes a single space to keep the row intact; outside fenced code
/// blocks and tables, it becomes a newline.
String sanitizeMarkdownLineBreaks(String markdown) {
  if (!markdown.contains('<br') && !markdown.contains('<BR')) return markdown;
  final lines = markdown.split('\n');
  var inFence = false;
  for (var i = 0; i < lines.length; i++) {
    final trimmed = lines[i].trimLeft();
    if (trimmed.startsWith('```') || trimmed.startsWith('~~~')) {
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    final replacement = trimmed.startsWith('|') ? '\u2028' : '\n';
    lines[i] = lines[i].replaceAll(_htmlBrTagRegex, replacement);
  }
  return lines.join('\n');
}
