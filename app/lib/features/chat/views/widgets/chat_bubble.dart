import 'package:material_ui/material_ui.dart';
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'dart:convert';
import 'package:veraxi_app/core/theme/obsidian_tokens.dart';
import 'package:veraxi_app/features/chat/view_models/chat_view_model.dart';
import 'package:flutter_animate/flutter_animate.dart';
import 'package:veraxi_app/features/chat/views/widgets/graph_artifact.dart';
import 'package:sentry_flutter/sentry_flutter.dart';

class ChatBubble extends StatelessWidget {
  final ChatMessage message;

  const ChatBubble({super.key, required this.message});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Align(
      alignment: message.isUser ? Alignment.centerRight : Alignment.centerLeft,
      child: Container(
        constraints: BoxConstraints(
          maxWidth: MediaQuery.of(context).size.width * 0.75,
        ),
        margin: EdgeInsets.symmetric(vertical: 8.0, horizontal: 16.0),
        padding: EdgeInsets.all(16.0),
        decoration: BoxDecoration(
          color: message.isUser
              ? theme.colorScheme.primary
              : theme.colorScheme.surfaceContainerHighest,
          borderRadius: BorderRadius.circular(16).copyWith(
            bottomRight: message.isUser
                ? const Radius.circular(0)
                : const Radius.circular(16),
            bottomLeft: !message.isUser
                ? const Radius.circular(0)
                : const Radius.circular(16),
          ),
          border: message.isUser
              ? null
              : Border.all(color: theme.colorScheme.outlineVariant, width: 1),
        ),
        child: message.isUser
            ? Text(
                message.text,
                style: TextStyle(color: Colors.white, fontSize: 16),
              )
            : _buildBotMessage(context, message.text),
      ).animate().fade(duration: 300.ms).slideY(begin: 0.1, duration: 300.ms),
    );
  }

  Widget _buildBotMessage(BuildContext context, String text) {
    final theme = Theme.of(context);
    try {
      final decoded = jsonDecode(text);
      if (decoded is Map<String, dynamic> && decoded['type'] == 'graph') {
        final elements = jsonEncode(decoded['elements'] ?? []);
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(Icons.auto_graph,
                    color: theme.colorScheme.primary, size: 18),
                SizedBox(width: 8),
                Text('Graph Visualization Artifact',
                    style: TextStyle(
                        color: theme.colorScheme.primary,
                        fontWeight: FontWeight.bold)),
              ],
            ),
            SizedBox(height: 12),
            GraphArtifact(jsonElements: elements),
          ],
        );
      }
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      // Not a valid graph JSON, fall back to markdown
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        MarkdownBody(
          data: text,
          styleSheet: MarkdownStyleSheet(
            p: TextStyle(color: theme.colorScheme.onSurface, fontSize: 16),
            blockquote: TextStyle(
              color: theme.brightness == Brightness.dark
                  ? const Color(0xFFD4D4D8)
                  : theme.colorScheme.onSurfaceVariant,
              fontSize: 15,
              height: 1.5,
            ),
            blockquotePadding: const EdgeInsets.symmetric(
              horizontal: 14,
              vertical: 10,
            ),
            blockquoteDecoration: BoxDecoration(
              color: theme.brightness == Brightness.dark
                  ? const Color(0xFF1A1D24)
                  : theme.colorScheme.surfaceContainerHighest,
              borderRadius: BorderRadius.circular(8),
              border: Border(
                left: BorderSide(
                  color: theme.brightness == Brightness.dark
                      ? const Color(0xFF3B82F6)
                      : theme.colorScheme.primary,
                  width: 3,
                ),
              ),
            ),
            code: TextStyle(
              backgroundColor: theme.brightness == Brightness.dark
                  ? ObsidianTokens.codeSpanBg
                  : theme.colorScheme.surfaceContainerHighest,
              color: theme.brightness == Brightness.dark
                  ? ObsidianTokens.codeSpanText
                  : theme.colorScheme.onSurface,
              fontFamily: 'monospace',
            ),
            codeblockDecoration: BoxDecoration(
              color: theme.colorScheme.surface,
              borderRadius: BorderRadius.circular(8),
            ),
          ),
        ),
      ],
    );
  }
}
