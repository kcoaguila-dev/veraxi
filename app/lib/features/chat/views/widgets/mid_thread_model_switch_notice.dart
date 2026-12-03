import 'package:material_ui/material_ui.dart';
import 'package:veraxi_app/features/chat/view_models/token_usage.dart';

/// Shows a non-intrusive floating SnackBar when switching models mid-thread on
/// a large active conversation, warning that the provider prompt cache will
/// cold-start on the next turn and offering a quick Compact action.
void maybeWarnMidThreadModelSwitch({
  required BuildContext context,
  required bool mounted,
  required String previousModel,
  required String nextModel,
  required TokenUsageSummary? usageSummary,
  VoidCallback? onCompact,
}) {
  if (!mounted ||
      previousModel == nextModel ||
      previousModel == 'Select a model' ||
      nextModel == 'Select a model') {
    return;
  }
  if (usageSummary == null) return;
  final isLargeThread = (usageSummary.contextTokens ?? 0) >= 20000 ||
      (usageSummary.contextFraction ?? 0) >= 0.5;
  if (!isLargeThread) return;
  ScaffoldMessenger.of(context).showSnackBar(
    SnackBar(
      content: const Text(
        'Switched model mid-thread — prompt cache will cold-start on the next turn.',
      ),
      behavior: SnackBarBehavior.floating,
      duration: const Duration(seconds: 7),
      action: onCompact == null
          ? null
          : SnackBarAction(
              label: 'Compact',
              onPressed: onCompact,
            ),
    ),
  );
}
