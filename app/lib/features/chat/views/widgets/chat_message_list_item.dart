import 'dart:async';
import 'dart:convert';

import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:veraxi_app/features/chat/view_models/audio_player_service.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_svg/flutter_svg.dart';
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:veraxi_app/core/models/model_provider_mapper.dart';
import 'package:veraxi_app/core/theme/obsidian_tokens.dart';
import 'package:veraxi_app/core/theme_extension.dart';
import 'package:veraxi_app/features/chat/view_models/chat_view_model.dart';
import 'package:veraxi_app/features/chat/views/widgets/chat_message_metrics.dart';
import 'package:veraxi_app/features/chat/views/widgets/compaction_divider.dart';
import 'package:veraxi_app/features/chat/views/widgets/tool_event_card.dart';
import 'package:veraxi_app/features/chat/views/widgets/chat_activity_disclosure.dart';
import 'package:veraxi_app/features/chat/views/widgets/markdown_citation_builder.dart';
import 'package:veraxi_app/features/chat/views/widgets/markdown_code_builder.dart';
import 'package:veraxi_app/features/chat/views/widgets/code_artifact_card.dart';
import 'package:veraxi_app/features/chat/views/widgets/files_changed_card.dart';
import 'package:veraxi_app/features/chat/view_models/tool_confirmation_view_model.dart';
import 'package:veraxi_app/features/chat/views/widgets/tool_confirmation_card.dart';
import 'package:veraxi_app/features/chat/view_models/code_artifact_provider.dart';
import 'package:veraxi_app/core/providers/active_sources_provider.dart';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:intl/intl.dart';
import 'package:markdown/markdown.dart' as md;
import 'package:google_fonts/google_fonts.dart';
import 'package:flutter/services.dart';
import 'package:veraxi_app/features/chat/views/widgets/sources_button.dart';
import 'package:veraxi_app/features/chat/views/widgets/global_audio_player.dart';
part 'chat_message_list_item_parts.dart';

class ChatMessageListItem extends ConsumerWidget {
  final ChatMessage msg;
  final ThemeData theme;
  final AppThemeExtension ext;
  final bool showTelemetry;
  final ValueChanged<String>? onFollowUpTap;

  const ChatMessageListItem({
    super.key,
    required this.msg,
    required this.theme,
    required this.ext,
    required this.showTelemetry,
    this.onFollowUpTap,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (CompactionDivider.isCompactionMessage(msg)) {
      return CompactionDivider(message: msg);
    }
    return _buildChatMessageActual(msg, theme, ext,
        showTelemetry: showTelemetry, context: context, ref: ref);
  }

  Widget _buildUserMessage(
      ChatMessage msg, ThemeData theme, AppThemeExtension ext) {
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 800),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 16),
          child: Align(
            alignment: Alignment.centerRight,
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 560),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Container(
                    padding: const EdgeInsets.symmetric(
                        horizontal: 16, vertical: 12),
                    decoration: BoxDecoration(
                      color: ext.surfaceHighlight,
                      borderRadius: BorderRadius.circular(18),
                      border: Border.all(color: ext.borderColor),
                    ),
                    child: Text(
                      msg.content,
                      style: theme.textTheme.bodyLarge?.copyWith(height: 1.5),
                    ),
                  ),
                  Padding(
                    padding: const EdgeInsets.only(top: 8, right: 4),
                    child: Tooltip(
                      message: 'Copy message',
                      child: InkWell(
                        borderRadius: BorderRadius.circular(6),
                        onTap: () =>
                            Clipboard.setData(ClipboardData(text: msg.content)),
                        child: Padding(
                          padding: const EdgeInsets.all(4),
                          child: Icon(
                            Icons.copy_outlined,
                            size: 16,
                            color: theme.colorScheme.onSurface
                                .withValues(alpha: 0.5),
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  // We change the signature to pass context since it was previously available in the State.
  Widget _buildChatMessageActual(
      ChatMessage msg, ThemeData theme, AppThemeExtension ext,
      {bool showTelemetry = false,
      required BuildContext context,
      required WidgetRef ref}) {
    final isUser = msg.role == 'user';
    if (isUser) {
      return _buildUserMessage(msg, theme, ext);
    }

    final responseAt = _responseAt(msg);
    final name = (msg.modelName != null && msg.modelName!.isNotEmpty)
        ? msg.modelName!
        : 'AI Assistant';
    final avatar = Container(
      width: 28,
      height: 28,
      alignment: Alignment.center,
      decoration: const BoxDecoration(color: Colors.transparent),
      child: msg.modelName != null && msg.modelName!.isNotEmpty
          ? _providerDotFor(msg.modelName!, size: 16)
          : Icon(Icons.auto_awesome, color: ext.primaryGradientStart, size: 20),
    );

    // Claude-style artifact cards: fenced code blocks are pulled out of
    // the prose and their cards are collected at the end of the message,
    // instead of interrupting the text where the block was written.
    final artifacts = extractCodeArtifacts(msg.content);
    final openArtifact = ref.watch(openCodeArtifactProvider);
    final coverageNotice = evaluateRetrievalCoverage(msg);

    return Center(
        child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 800),
            child: Padding(
              padding: EdgeInsets.symmetric(horizontal: 16, vertical: 16),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  avatar,
                  SizedBox(width: 16),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(name,
                            style: theme.textTheme.titleSmall?.copyWith(
                                fontWeight: FontWeight.w600,
                                color: Colors.white)),
                        SizedBox(height: 8),
                        if (msg.isError)
                          Container(
                            margin: EdgeInsets.only(top: 8),
                            padding: EdgeInsets.all(12),
                            decoration: BoxDecoration(
                              color: const Color(
                                  0xFF3F1515), // Dark red background
                              borderRadius: BorderRadius.circular(8),
                              border: Border.all(
                                  color: const Color(0xFFB91C1C)), // Red border
                            ),
                            child: Row(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Icon(Icons.refresh,
                                    color: Color(0xFFFCA5A5), size: 18),
                                SizedBox(width: 8),
                                Expanded(
                                  child: Text(
                                    msg.content,
                                    style: TextStyle(
                                        color: Color(0xFFFCA5A5),
                                        fontSize: 14), // Light red text
                                  ),
                                ),
                              ],
                            ),
                          )
                        else
                          Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              // 1. Single quiet streaming indicator (suppressed once
                              // ChatActivityDisclosure is active to avoid duplicate loaders).
                              if (msg.isStreaming &&
                                  msg.activity.isEmpty &&
                                  (msg.reasoning?.isEmpty ?? true) &&
                                  (msg.content.isEmpty ||
                                      msg.activeTool != null))
                                Padding(
                                  padding: const EdgeInsets.only(bottom: 10),
                                  child: Row(
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      SizedBox(
                                        width: 12,
                                        height: 12,
                                        child: CircularProgressIndicator(
                                          strokeWidth: 1.5,
                                          color: ext.primaryGradientStart
                                              .withValues(alpha: 0.85),
                                        ),
                                      ),
                                      const SizedBox(width: 8),
                                      Flexible(
                                        child: Text(
                                          msg.activeTool ?? 'Thinking...',
                                          style: theme.textTheme.bodySmall
                                              ?.copyWith(
                                            color: Colors.white
                                                .withValues(alpha: 0.65),
                                            fontWeight: FontWeight.w500,
                                            fontSize: 12,
                                          ),
                                          overflow: TextOverflow.ellipsis,
                                        ),
                                      ),
                                    ],
                                  ),
                                ),

                              if (msg.activity.isNotEmpty ||
                                  (msg.reasoning?.isNotEmpty ?? false))
                                ChatActivityDisclosure(
                                  activity: msg.activity,
                                  isStreaming: msg.isStreaming,
                                  reasoning: msg.reasoning,
                                  reasoningDurationSeconds:
                                      msg.reasoningDurationSeconds,
                                )
                              else if (msg.toolEvents.isNotEmpty)
                                Padding(
                                  padding: const EdgeInsets.only(bottom: 16.0),
                                  child: Column(
                                    crossAxisAlignment:
                                        CrossAxisAlignment.stretch,
                                    children: msg.toolEvents
                                        .map((te) => ToolEventCard(event: te))
                                        .toList(),
                                  ),
                                ),

                              if (coverageNotice != null)
                                _RetrievalCoverageBanner(
                                    notice: coverageNotice),

                              if (msg.content.isNotEmpty)
                                MarkdownBody(
                                  // With artifacts present the prose is
                                  // rendered without the fenced blocks;
                                  // their cards follow the body instead.
                                  // Anything the extractor leaves behind
                                  // (a still-streaming unclosed fence, an
                                  // indented block) keeps the legacy
                                  // inline rendering via the builder.
                                  data: sanitizeMarkdownLineBreaks(
                                    artifacts.isEmpty
                                        ? msg.content
                                        : stripCodeArtifacts(msg.content),
                                  ),
                                  extensionSet: md.ExtensionSet(
                                    md.ExtensionSet.gitHubFlavored
                                        .blockSyntaxes,
                                    [
                                      CitationSyntax(),
                                      ...md.ExtensionSet.gitHubFlavored
                                          .inlineSyntaxes,
                                    ],
                                  ),
                                  builders: {
                                    'code': CodeElementBuilder(context),
                                    'a': CitationElementBuilder(
                                      message: msg,
                                      onInspectSources: () {
                                        ref
                                                .read(activeSourcesProvider
                                                    .notifier)
                                                .state =
                                            SourcesButton.extractSources(msg);
                                        Scaffold.maybeOf(context)
                                            ?.openEndDrawer();
                                      },
                                    ),
                                    'cite': CitationElementBuilder(
                                      message: msg,
                                      onInspectSources: () {
                                        ref
                                                .read(activeSourcesProvider
                                                    .notifier)
                                                .state =
                                            SourcesButton.extractSources(msg);
                                        Scaffold.maybeOf(context)
                                            ?.openEndDrawer();
                                      },
                                    ),
                                  },
                                  styleSheet: MarkdownStyleSheet(
                                    p: theme.textTheme.bodyLarge
                                        ?.copyWith(height: 1.5),
                                    // Headings must carry an explicit
                                    // light foreground: the theme's
                                    // title styles resolve dark on this
                                    // dark surface (dark-on-dark bug),
                                    // matching code_artifact_panel.dart.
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
                                    listBullet:
                                        theme.textTheme.bodyLarge?.copyWith(
                                      color: theme.brightness == Brightness.dark
                                          ? const Color(0xFFE2E8F0)
                                          : theme.colorScheme.onSurface,
                                    ),
                                    blockquote:
                                        theme.textTheme.bodyLarge?.copyWith(
                                      color: theme.brightness == Brightness.dark
                                          ? const Color(0xFFD4D4D8)
                                          : theme.colorScheme.onSurfaceVariant,
                                      height: 1.5,
                                    ),
                                    blockquotePadding:
                                        const EdgeInsets.symmetric(
                                      horizontal: 14,
                                      vertical: 10,
                                    ),
                                    blockquoteDecoration: BoxDecoration(
                                      color: theme.brightness == Brightness.dark
                                          ? const Color(0xFF1A1D24)
                                          : theme.colorScheme
                                              .surfaceContainerHighest,
                                      borderRadius: BorderRadius.circular(8),
                                      border: Border(
                                        left: BorderSide(
                                          color: theme.brightness ==
                                                  Brightness.dark
                                              ? const Color(0xFF3B82F6)
                                              : theme.colorScheme.primary,
                                          width: 3,
                                        ),
                                      ),
                                    ),
                                    img: theme.textTheme.bodyMedium?.copyWith(
                                      color: theme.brightness == Brightness.dark
                                          ? const Color(0xFFE2E8F0)
                                          : theme.colorScheme.onSurface,
                                    ),
                                    checkbox:
                                        theme.textTheme.bodyMedium?.copyWith(
                                      color: theme.colorScheme.primary,
                                    ),
                                    tableHead:
                                        theme.textTheme.bodyMedium?.copyWith(
                                      color: Colors.white,
                                      fontWeight: FontWeight.w600,
                                    ),
                                    tableBody:
                                        theme.textTheme.bodyMedium?.copyWith(
                                      color: const Color(0xFFE2E8F0),
                                      height: 1.4,
                                    ),
                                    tableColumnWidth:
                                        MediaQuery.sizeOf(context).width < 600
                                            ? const FixedColumnWidth(170)
                                            : const FlexColumnWidth(),
                                    tableScrollbarThumbVisibility:
                                        MediaQuery.sizeOf(context).width < 600,
                                    tablePadding:
                                        MediaQuery.sizeOf(context).width < 600
                                            ? const EdgeInsets.only(bottom: 10)
                                            : EdgeInsets.zero,
                                    tableBorder: TableBorder.all(
                                      color: const Color(0xFF3F3F3F),
                                      width: 1,
                                      borderRadius: BorderRadius.circular(10),
                                    ),
                                    tableCellsPadding:
                                        const EdgeInsets.symmetric(
                                      horizontal: 12,
                                      vertical: 8,
                                    ),
                                    horizontalRuleDecoration:
                                        const BoxDecoration(
                                      border: Border(
                                        top: BorderSide(
                                          color: Color(0xFF3F3F3F),
                                          width: 1,
                                        ),
                                      ),
                                    ),
                                    // Inline code spans: borderless,
                                    // subtle Obsidian chip in dark
                                    // theme; light theme uses surface
                                    // container so contrast stays high.
                                    code: GoogleFonts.firaCode(
                                        backgroundColor:
                                            theme.brightness == Brightness.dark
                                                ? ObsidianTokens.codeSpanBg
                                                : theme.colorScheme
                                                    .surfaceContainerHighest,
                                        color:
                                            theme.brightness == Brightness.dark
                                                ? ObsidianTokens.codeSpanText
                                                : theme.colorScheme.onSurface),
                                    codeblockPadding: EdgeInsets.zero,
                                    codeblockDecoration:
                                        BoxDecoration(), // Handled by builder
                                  ),
                                ),
                              // Write-action confirmation card: when
                              // the backend gate refused a mutating
                              // external tool call, its
                              // tool_confirmation_required payload in
                              // this message renders an Approve/Reject
                              // card (POST /api/chat/confirm-tool).
                              if (!msg.isStreaming &&
                                  extractToolConfirmation(msg.content) != null)
                                ToolConfirmationCard(
                                  request:
                                      extractToolConfirmation(msg.content)!,
                                ),
                              // Artifact cards, collected at the end of
                              // the message like Claude's created-file
                              // cards, in document order.
                              for (var i = 0; i < artifacts.length; i++)
                                CodeArtifactCard(
                                  artifact: artifacts[i],
                                  isOpen:
                                      openArtifact?.artifact == artifacts[i],
                                  onTap: () {
                                    // Record where this artifact lives
                                    // (thread, message position, block
                                    // position) so the panel can follow
                                    // its live content while the message
                                    // is still streaming.
                                    final chatState =
                                        ref.read(chatViewModelProvider);
                                    final messageIndex =
                                        chatState.messages.indexOf(msg);
                                    ref
                                        .read(openCodeArtifactProvider.notifier)
                                        .state = OpenCodeArtifact(
                                      artifact: artifacts[i],
                                      threadId: chatState.threadId,
                                      messageIndex: messageIndex >= 0
                                          ? messageIndex
                                          : null,
                                      artifactIndex: i,
                                    );
                                  },
                                ),
                              // Phase 5: FilesChangedCard sits
                              // directly above the action row for
                              // turns carrying a files_changed
                              // summary (Code Mode sandbox turns).
                              if (!msg.isError &&
                                  msg.filesChanged != null &&
                                  !msg.filesChanged!.isEmpty)
                                FilesChangedCard(summary: msg.filesChanged!),
                              if (!msg.isStreaming &&
                                  !msg.isError &&
                                  msg.content.isNotEmpty)
                                Padding(
                                  padding: EdgeInsets.only(top: 16),
                                  child: Wrap(
                                    spacing: 14,
                                    runSpacing: 10,
                                    crossAxisAlignment:
                                        WrapCrossAlignment.center,
                                    children: [
                                      Tooltip(
                                        message: 'Read aloud',
                                        child: InkWell(
                                          borderRadius:
                                              BorderRadius.circular(4),
                                          onTap: () {
                                            final msgId = msg.id ??
                                                msg.hashCode.toString();
                                            ref
                                                .read(audioPlayerServiceProvider
                                                    .notifier)
                                                .playMessage(
                                                    msgId, msg.content);
                                          },
                                          child: Icon(Icons.volume_up_outlined,
                                              size: 16,
                                              color: theme.colorScheme.onSurface
                                                  .withValues(alpha: 0.5)),
                                        ),
                                      ),
                                      _CopyMessageButton(
                                        text: msg.content,
                                        color: theme.colorScheme.onSurface
                                            .withValues(alpha: 0.5),
                                      ),
                                      InkWell(
                                        onTap: () {
                                          // In a real app, open an edit dialog here
                                        },
                                        child: Icon(Icons.edit_outlined,
                                            size: 16,
                                            color: theme.colorScheme.onSurface
                                                .withValues(alpha: 0.5)),
                                      ),
                                      InkWell(
                                        onTap: () {
                                          if (msg.id != null) {
                                            ref
                                                .read(chatViewModelProvider
                                                    .notifier)
                                                .submitFeedback(msg.id!,
                                                    msg.feedback == 1 ? 0 : 1);
                                          }
                                        },
                                        child: Icon(
                                            msg.feedback == 1
                                                ? Icons.thumb_up
                                                : Icons.thumb_up_outlined,
                                            size: 16,
                                            color: msg.feedback == 1
                                                ? theme.colorScheme.primary
                                                : theme.colorScheme.onSurface
                                                    .withValues(alpha: 0.5)),
                                      ),
                                      InkWell(
                                        onTap: () {
                                          if (msg.id != null) {
                                            ref
                                                .read(chatViewModelProvider
                                                    .notifier)
                                                .submitFeedback(
                                                    msg.id!,
                                                    msg.feedback == -1
                                                        ? 0
                                                        : -1);
                                          }
                                        },
                                        child: Icon(
                                            msg.feedback == -1
                                                ? Icons.thumb_down
                                                : Icons.thumb_down_outlined,
                                            size: 16,
                                            color: msg.feedback == -1
                                                ? theme.colorScheme.error
                                                : theme.colorScheme.onSurface
                                                    .withValues(alpha: 0.5)),
                                      ),
                                      InkWell(
                                        onTap: () => ref
                                            .read(
                                                chatViewModelProvider.notifier)
                                            .regenerateResponse(),
                                        child: Icon(Icons.refresh_outlined,
                                            size: 16,
                                            color: theme.colorScheme.onSurface
                                                .withValues(alpha: 0.5)),
                                      ),
                                      Tooltip(
                                        message: 'Save to Memory',
                                        child: InkWell(
                                          onTap: () {
                                            ref
                                                .read(chatViewModelProvider
                                                    .notifier)
                                                .saveToMemory(msg.content,
                                                    model: msg.modelName ??
                                                        'gpt-4o');
                                            ScaffoldMessenger.of(context)
                                                .showSnackBar(
                                              const SnackBar(
                                                content: Text('Saved to Memory',
                                                    style: TextStyle(
                                                        color: Colors.white)),
                                                backgroundColor:
                                                    Color(0xFF4CAF50),
                                                behavior:
                                                    SnackBarBehavior.floating,
                                                duration: Duration(seconds: 2),
                                              ),
                                            );
                                          },
                                          child: Icon(Icons.psychology_outlined,
                                              size: 18,
                                              color: theme.colorScheme.onSurface
                                                  .withValues(alpha: 0.5)),
                                        ),
                                      ),
                                      if (responseAt != null)
                                        _RelativeTimeLabel(
                                          timestamp: responseAt,
                                          color: theme.colorScheme.onSurface
                                              .withValues(alpha: 0.55),
                                        ),
                                      if (msg.toolEvents.any(
                                          SourcesButton.isSourceEvent)) ...[
                                        SourcesButton(
                                          message: msg,
                                          onSourceClicked: () {
                                            ref
                                                    .read(activeSourcesProvider
                                                        .notifier)
                                                    .state =
                                                SourcesButton
                                                    .extractSourcesForSidebar(
                                                        msg);
                                            Scaffold.of(context)
                                                .openEndDrawer();
                                          },
                                        ),
                                        if (_groundednessScore(msg.metrics) !=
                                            null)
                                          _GroundednessBadge(
                                            score: _groundednessScore(
                                                msg.metrics)!,
                                          ),
                                      ],
                                    ],
                                  ),
                                ),
                              if (!msg.isStreaming &&
                                  onFollowUpTap != null &&
                                  _followUpQuestions(msg.metrics).isNotEmpty)
                                _FollowUpChipsRow(
                                  questions: _followUpQuestions(msg.metrics),
                                  onTap: onFollowUpTap!,
                                ),
                              if (ref
                                      .watch(audioPlayerServiceProvider)
                                      .playingMessageId ==
                                  (msg.id ?? msg.hashCode.toString()))
                                GlobalAudioPlayer(
                                    messageId:
                                        msg.id ?? msg.hashCode.toString()),
                              if (showTelemetry &&
                                  msg.metrics != null &&
                                  msg.metrics!.isNotEmpty)
                                ChatMessageMetrics(metrics: msg.metrics!),
                            ],
                          ),
                      ],
                    ),
                  ),
                ],
              ),
            )));
  }

  // Removed hardcoded _allProviderModels

  double? _groundednessScore(Map<String, dynamic>? metrics) {
    if (metrics == null) return null;
    final raw = metrics['context_adherence'] ?? metrics['grounding_score'];
    if (raw is num) return raw.toDouble().clamp(0.0, 1.0);
    return null;
  }

  List<String> _followUpQuestions(Map<String, dynamic>? metrics) {
    final raw = metrics?['follow_up_questions'];
    if (raw is! List) return const [];
    return raw
        .map((item) => item?.toString().trim() ?? '')
        .where((q) => q.isNotEmpty)
        .take(4)
        .toList();
  }

  DateTime? _responseAt(ChatMessage msg) {
    final value = msg.metrics?['response_at'];
    if (value is num) {
      return DateTime.fromMillisecondsSinceEpoch(
        (value * 1000).round(),
        isUtc: true,
      );
    }
    if (value is String) return DateTime.tryParse(value);
    return null;
  }

  Widget _providerDotFor(String model, {double size = 14}) {
    // Resolve via the shared mapper so provider-prefixed ids such as
    // `openai/gpt-oss-20b` (served by Groq) get the right icon.
    final provider = model.endsWith('.gguf')
        ? 'local'
        : (model.toLowerCase().startsWith('mistral') ||
                model.toLowerCase().startsWith('mixtral'))
            ? 'mistral'
            : ModelProviderMapper.resolve(model);

    final String? assetPath = switch (provider) {
      'local' => 'assets/icons/local.svg',
      'google' => 'assets/icons/google.svg',
      'openai' => 'assets/icons/openai.svg',
      'anthropic' => 'assets/icons/anthropic.svg',
      'deepseek' => 'assets/icons/deepseek.svg',
      'groq' => 'assets/icons/groq.svg',
      'mistral' => 'assets/icons/mistral.svg',
      'kimi' => 'assets/icons/kimi.svg',
      _ => null,
    };
    if (assetPath == null) return SizedBox(width: size);

    final Color iconColor = switch (provider) {
      'anthropic' => const Color(0xFFd97757),
      'groq' => const Color(0xFFf55036),
      'mistral' => const Color(0xFFFF9800),
      _ => Colors.white,
    };

    return SizedBox(
      width: size,
      height: size,
      child: Center(
        child: SvgPicture.asset(
          assetPath,
          width: size,
          height: size,
          colorFilter: ColorFilter.mode(iconColor, BlendMode.srcIn),
        ),
      ),
    );
  }
}
