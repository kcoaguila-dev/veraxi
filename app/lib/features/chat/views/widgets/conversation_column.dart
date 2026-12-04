import 'package:material_ui/material_ui.dart';

/// Outer max width of the centered conversation column (matches message rows).
const double kConversationMaxWidth = 800.0;

/// Horizontal gutter inside [kConversationMaxWidth], leaving 768 px for content.
const double kConversationGutter = 16.0;

/// Centers [child] in the canonical 768 px conversation content column
/// (`ConstrainedBox(maxWidth: 800)` -> `Padding(horizontal: 16)`), keeping
/// Chat and Code composers aligned with message rows across all viewports.
class ConversationColumn extends StatelessWidget {
  const ConversationColumn({
    super.key,
    required this.child,
  });

  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: kConversationMaxWidth),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: kConversationGutter),
          child: child,
        ),
      ),
    );
  }
}
