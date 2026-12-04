import 'package:material_ui/material_ui.dart';
import 'package:veraxi_app/features/chat/view_models/chat_state.dart';
import 'package:veraxi_app/features/chat/views/widgets/tool_event_card.dart';

class ChatActivityDisclosure extends StatefulWidget {
  const ChatActivityDisclosure({
    super.key,
    required this.activity,
    this.isStreaming = false,
    this.reasoning,
    this.reasoningDurationSeconds,
  });

  final List<ActivityStep> activity;
  final bool isStreaming;
  final String? reasoning;
  final double? reasoningDurationSeconds;

  @override
  State<ChatActivityDisclosure> createState() => _ChatActivityDisclosureState();
}

class _ChatActivityDisclosureState extends State<ChatActivityDisclosure> {
  bool _expanded = false;
  bool _headerHovered = false;

  @override
  Widget build(BuildContext context) {
    final hasError =
        widget.activity.any((step) => step.status == ActivityStepStatus.error);
    final isRunning = widget.activity
        .any((step) => step.status == ActivityStepStatus.running);
    final hasReasoning = widget.reasoning?.isNotEmpty ?? false;
    final searchedPages = _collectSearchedPages();
    final visibleSteps = _visibleExpandedSteps(hasReasoning);
    final summary = _summary(
      hasError: hasError,
      isRunning: isRunning,
      hasReasoning: hasReasoning,
    );

    return Semantics(
      container: true,
      label: 'Activity details',
      child: AnimatedSize(
        duration: const Duration(milliseconds: 220),
        curve: Curves.easeInOut,
        child: Container(
          margin: const EdgeInsets.only(bottom: 12),
          decoration: BoxDecoration(
            color: _expanded ? Colors.white.withValues(alpha: 0.02) : null,
            borderRadius: BorderRadius.circular(10),
            border: _expanded
                ? Border.all(
                    color: Colors.white.withValues(alpha: 0.07),
                    width: 1,
                  )
                : null,
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Align(
                alignment: Alignment.centerLeft,
                child: MouseRegion(
                  cursor: SystemMouseCursors.click,
                  onEnter: (_) => setState(() => _headerHovered = true),
                  onExit: (_) => setState(() => _headerHovered = false),
                  child: InkWell(
                    onTap: () => setState(() => _expanded = !_expanded),
                    hoverColor: Colors.transparent,
                    splashColor: Colors.transparent,
                    highlightColor: Colors.transparent,
                    focusColor: Colors.transparent,
                    borderRadius: BorderRadius.circular(8),
                    child: Padding(
                      padding: EdgeInsets.symmetric(
                        horizontal: _expanded ? 10 : 2,
                        vertical: _expanded ? 8 : 5,
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            _expanded
                                ? Icons.keyboard_arrow_down_rounded
                                : Icons.keyboard_arrow_right_rounded,
                            size: 17,
                            color: Colors.white.withValues(
                              alpha: _headerHovered || _expanded ? 0.85 : 0.54,
                            ),
                          ),
                          const SizedBox(width: 4),
                          Flexible(
                            child: Text(
                              summary,
                              style: TextStyle(
                                fontSize: 12,
                                fontWeight: _expanded
                                    ? FontWeight.w500
                                    : FontWeight.w400,
                                color: Colors.white.withValues(
                                  alpha: _headerHovered
                                      ? 0.92
                                      : _expanded
                                          ? 0.85
                                          : 0.60,
                                ),
                              ),
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                          if (searchedPages.isNotEmpty) ...[
                            const SizedBox(width: 10),
                            _StackedPageBadges(pages: searchedPages),
                          ],
                        ],
                      ),
                    ),
                  ),
                ),
              ),
              if (_expanded)
                Padding(
                  padding: const EdgeInsets.fromLTRB(12, 2, 14, 12),
                  child: Column(
                    children: [
                      if (hasReasoning)
                        _ReasoningView(
                          reasoning: widget.reasoning!,
                          durationSeconds: widget.reasoningDurationSeconds,
                          showTailLine: visibleSteps.isNotEmpty,
                          initiallyExpanded: visibleSteps.isEmpty,
                        ),
                      for (var i = 0; i < visibleSteps.length; i++)
                        _ActivityStepView(
                          step: visibleSteps[i],
                          showHeadLine: hasReasoning || i > 0,
                          showTailLine: i < visibleSteps.length - 1,
                        ),
                    ],
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }

  static bool _isInternalStageName(String name) =>
      name == 'Planning & Discovery' || name == 'Answer Synthesis';

  static String _humanizeToolName(String toolName) {
    final lower = toolName.toLowerCase();
    if (lower.contains('web_search')) return 'Searched the web';
    if (lower.contains('search_vectors') ||
        lower.contains('merge_rank') ||
        lower.contains('build_lazy_dossier')) {
      return 'Checked your corpus';
    }
    if (lower.contains('query_graph')) return 'Traversed knowledge graph';
    if (lower.contains('code_symbol') ||
        lower.contains('code_impact') ||
        lower.contains('code_overview')) {
      return 'Inspected code graph';
    }
    return 'Used ${toolName.replaceAll('_', ' ')}';
  }

  static String _humanizeStageName(String name) {
    if (name == 'Planning & Discovery') return 'Analyzed question';
    if (name == 'Answer Synthesis') return 'Drafted grounded answer';
    return name;
  }

  List<ActivityStep> _visibleExpandedSteps(bool hasReasoning) {
    final hasSubstantiveContext = hasReasoning ||
        widget.activity.any((s) => s.name != 'Answer Synthesis');
    if (!hasSubstantiveContext) return widget.activity;
    return widget.activity
        .where(
          (s) => !(s.name == 'Answer Synthesis' &&
              s.status == ActivityStepStatus.complete &&
              s.toolEvents.isEmpty),
        )
        .toList(growable: false);
  }

  List<SearchedPage> _collectSearchedPages() {
    final seen = <String>{};
    final pages = <SearchedPage>[];
    for (final step in widget.activity) {
      for (final event in step.toolEvents) {
        for (final page in extractSearchedPages(event.result)) {
          if (seen.add(page.url)) pages.add(page);
        }
      }
    }
    return pages;
  }

  List<String> _collectUniqueToolLabels() {
    final labels = <String>[];
    for (final step in widget.activity) {
      for (final event in step.toolEvents) {
        final label = _humanizeToolName(event.name);
        if (!labels.contains(label)) labels.add(label);
      }
    }
    return labels;
  }

  String _collectPlainLanguageSummary(List<String> toolLabels) {
    final parts = <String>[];
    if (widget.reasoningDurationSeconds != null) {
      parts.add(
          'Thought for ${widget.reasoningDurationSeconds!.toStringAsFixed(1)}s');
    }
    if (toolLabels.isNotEmpty) {
      parts.addAll(toolLabels);
      return parts.join(' · ');
    }
    for (final step in widget.activity) {
      final label = _humanizeStageName(step.name);
      if (!parts.contains(label)) parts.add(label);
    }
    return parts.join(' · ');
  }

  String _summary({
    required bool hasError,
    required bool isRunning,
    required bool hasReasoning,
  }) {
    if (isRunning && widget.isStreaming) return 'Working...';
    if (hasError) return 'Activity completed with an issue';
    if (widget.activity.isNotEmpty) {
      final toolLabels = _collectUniqueToolLabels();
      final hasInternalStage =
          widget.activity.any((step) => _isInternalStageName(step.name));
      if (!hasInternalStage && toolLabels.isEmpty) {
        return widget.activity.map((step) => step.name).join(', ');
      }
      return _collectPlainLanguageSummary(toolLabels);
    }
    if (hasReasoning && widget.reasoningDurationSeconds != null) {
      return 'Thought for ${widget.reasoningDurationSeconds!.toStringAsFixed(1)}s';
    }
    return hasReasoning ? 'Thought process' : 'Activity';
  }
}

class _ReasoningView extends StatefulWidget {
  const _ReasoningView({
    required this.reasoning,
    this.durationSeconds,
    this.showTailLine = false,
    this.initiallyExpanded = false,
  });

  final String reasoning;
  final double? durationSeconds;
  final bool showTailLine;
  final bool initiallyExpanded;

  @override
  State<_ReasoningView> createState() => _ReasoningViewState();
}

class _ReasoningViewState extends State<_ReasoningView> {
  late bool _expanded = widget.initiallyExpanded;
  bool _hovered = false;

  @override
  Widget build(BuildContext context) {
    final label = widget.durationSeconds != null
        ? 'Thought process · ${widget.durationSeconds!.toStringAsFixed(1)}s'
        : 'Thought process';

    return _TimelineRailRow(
      dotColor: const Color(0xFFA78BFA),
      showHeadLine: false,
      showTailLine: widget.showTailLine,
      child: Padding(
        padding: EdgeInsets.only(bottom: widget.showTailLine ? 10 : 2),
        child: AnimatedSize(
          duration: const Duration(milliseconds: 180),
          curve: Curves.easeInOut,
          alignment: Alignment.topLeft,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              MouseRegion(
                cursor: SystemMouseCursors.click,
                onEnter: (_) => setState(() => _hovered = true),
                onExit: (_) => setState(() => _hovered = false),
                child: InkWell(
                  onTap: () => setState(() => _expanded = !_expanded),
                  hoverColor: Colors.transparent,
                  splashColor: Colors.transparent,
                  highlightColor: Colors.transparent,
                  focusColor: Colors.transparent,
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        label,
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                          color: Colors.white.withValues(
                            alpha: _hovered || _expanded ? 0.88 : 0.65,
                          ),
                        ),
                      ),
                      const SizedBox(width: 4),
                      Icon(
                        _expanded
                            ? Icons.keyboard_arrow_down_rounded
                            : Icons.keyboard_arrow_right_rounded,
                        size: 15,
                        color: Colors.white.withValues(
                          alpha: _hovered || _expanded ? 0.78 : 0.45,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
              if (_expanded)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    widget.reasoning,
                    style: TextStyle(
                      fontSize: 12,
                      color: Colors.white.withValues(alpha: 0.65),
                      height: 1.45,
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _TimelineRailRow extends StatelessWidget {
  const _TimelineRailRow({
    required this.dotColor,
    required this.showHeadLine,
    required this.showTailLine,
    required this.child,
  });

  final Color dotColor;
  final bool showHeadLine;
  final bool showTailLine;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final lineColor = Colors.white.withValues(alpha: 0.10);
    return IntrinsicHeight(
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SizedBox(
            width: 16,
            child: Column(
              children: [
                SizedBox(
                  height: 5,
                  child: showHeadLine
                      ? Container(width: 1, color: lineColor)
                      : null,
                ),
                Container(
                  width: 8,
                  height: 8,
                  decoration: BoxDecoration(
                    color: dotColor,
                    shape: BoxShape.circle,
                  ),
                ),
                Expanded(
                  child: showTailLine
                      ? Container(width: 1, color: lineColor)
                      : const SizedBox.shrink(),
                ),
              ],
            ),
          ),
          const SizedBox(width: 10),
          Expanded(child: child),
        ],
      ),
    );
  }
}

class _ActivityStepView extends StatelessWidget {
  const _ActivityStepView({
    required this.step,
    this.showHeadLine = false,
    this.showTailLine = false,
  });

  final ActivityStep step;
  final bool showHeadLine;
  final bool showTailLine;

  static String _channelLabelForTool(String toolName) {
    final lower = toolName.toLowerCase();
    if (lower.contains('search_vectors') ||
        lower.contains('merge_rank') ||
        lower.contains('build_lazy_dossier')) {
      return 'Hybrid Vector';
    }
    if (lower.contains('query_graph')) return 'Knowledge Graph';
    if (lower.contains('code_symbol') ||
        lower.contains('code_impact') ||
        lower.contains('code_overview')) {
      return 'Code Graph';
    }
    if (lower.contains('web_search') || lower.contains('ephemeral_web_rag')) {
      return 'Web';
    }
    return toolName.replaceAll('_', ' ');
  }

  static String _displayStepTitle(ActivityStep step) {
    if (step.name == 'Planning & Discovery') {
      return step.toolEvents.isNotEmpty
          ? 'Retrieved evidence'
          : 'Analyzed question';
    }
    if (step.name == 'Answer Synthesis') {
      return 'Drafted grounded answer';
    }
    return step.name;
  }

  static String _displayStepDescription(ActivityStep step) {
    if (step.name == 'Planning & Discovery') {
      if (step.toolEvents.isNotEmpty) {
        final channels = <String>[];
        for (final event in step.toolEvents) {
          final label = _channelLabelForTool(event.name);
          if (!channels.contains(label)) channels.add(label);
        }
        return 'Checked ${channels.join(', ')}';
      }
      if (step.description.isEmpty ||
          step.description ==
              'Analyzing intent and selecting domain tools...') {
        return 'Selected retrieval channels';
      }
    }
    if (step.name == 'Answer Synthesis') {
      if (step.description.isEmpty ||
          step.description ==
              'Synthesizing answer grounded in retrieved knowledge...') {
        return 'Grounded in retrieved sources';
      }
    }
    return step.description;
  }

  @override
  Widget build(BuildContext context) {
    final isError = step.status == ActivityStepStatus.error;
    final isRunning = step.status == ActivityStepStatus.running;
    final statusColor = isError
        ? const Color(0xFFFB923C)
        : isRunning
            ? const Color(0xFF60A5FA)
            : const Color(0xFF34D399);
    final title = _displayStepTitle(step);
    final description = _displayStepDescription(step);

    return _TimelineRailRow(
      dotColor: statusColor,
      showHeadLine: showHeadLine,
      showTailLine: showTailLine,
      child: Padding(
        padding: EdgeInsets.only(bottom: showTailLine ? 12 : 2),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Wrap(
              spacing: 8,
              runSpacing: 2,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Text(
                  title,
                  style: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                    color: Colors.white70,
                  ),
                ),
                if (description.isNotEmpty)
                  Text(
                    description,
                    style: TextStyle(
                      fontSize: 11,
                      color: Colors.white.withValues(alpha: 0.48),
                    ),
                  ),
              ],
            ),
            if (step.summary != null && step.summary!.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 3),
                child: Text(
                  step.summary!,
                  style: const TextStyle(
                    fontSize: 11,
                    color: Colors.white60,
                  ),
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            if (step.toolEvents.isNotEmpty)
              Column(
                children: [
                  const SizedBox(height: 8),
                  for (final event in step.toolEvents)
                    ToolEventCard(event: event, embedded: true),
                ],
              ),
          ],
        ),
      ),
    );
  }
}

class _StackedPageBadges extends StatelessWidget {
  const _StackedPageBadges({required this.pages});

  final List<SearchedPage> pages;

  @override
  Widget build(BuildContext context) {
    final preview = pages.take(3).toList(growable: false);
    final stackWidth = 15.0 + (preview.length - 1) * 10.0;

    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        SizedBox(
          width: stackWidth,
          height: 15,
          child: Stack(
            children: [
              for (var i = 0; i < preview.length; i++)
                Positioned(
                  left: i * 10.0,
                  child: DomainMonogramBadge(
                    domain: preview[i].domain,
                    origin: preview[i].origin,
                    size: 15,
                    borderColor: const Color(0xFF18181B),
                  ),
                ),
            ],
          ),
        ),
        const SizedBox(width: 6),
        Text(
          '${pages.length} ${pages.length == 1 ? 'page' : 'pages'}',
          style: TextStyle(
            fontSize: 11,
            color: Colors.white.withValues(alpha: 0.48),
          ),
        ),
      ],
    );
  }
}
