import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:veraxi_app/core/models/model_thinking_capability.dart';
import 'package:veraxi_app/core/providers/model_catalog_provider.dart';
import 'package:veraxi_app/core/providers/thinking_level_provider.dart';
import 'package:veraxi_app/core/theme_extension.dart';

/// Model-aware thinking level selector shared across Chat and Code composers.
///
/// Smoothly animates out when a non-reasoning model is selected, and adapts
/// between multi-tier effort menus (`Off`..`Max`) and 2-state toggles
/// (`Off` / `On`) based on [ModelThinkingCapability].
class ThinkingLevelSelector extends ConsumerStatefulWidget {
  final String selectedModel;
  final ValueChanged<String>? onChanged;
  final bool openUpward;
  final Color? backgroundColor;
  final Color? borderColor;

  const ThinkingLevelSelector({
    super.key,
    required this.selectedModel,
    this.onChanged,
    this.openUpward = false,
    this.backgroundColor,
    this.borderColor,
  });

  @override
  ConsumerState<ThinkingLevelSelector> createState() =>
      _ThinkingLevelSelectorState();
}

class _ThinkingLevelSelectorState extends ConsumerState<ThinkingLevelSelector> {
  final LayerLink _layerLink = LayerLink();
  OverlayEntry? _overlayEntry;

  @override
  void dispose() {
    _removeOverlay();
    super.dispose();
  }

  void _removeOverlay() {
    _overlayEntry?.remove();
    _overlayEntry = null;
  }

  static String _displayLabel(String level) {
    if (level.isEmpty) return level;
    if (level == 'xhigh') return 'Extra High';
    return level[0].toUpperCase() + level.substring(1);
  }

  static String _subtitleFor(String level) {
    switch (level) {
      case 'off':
        return 'Fastest · Direct answer';
      case 'minimal':
        return 'Light check';
      case 'low':
        return 'Quick reasoning';
      case 'medium':
        return 'Balanced';
      case 'high':
        return 'Deep analysis';
      case 'xhigh':
        return 'Maximum depth';
      case 'max':
        return 'Exhaustive';
      case 'on':
        return 'Step-by-step';
      default:
        return '';
    }
  }

  @override
  Widget build(BuildContext context) {
    final capsAsync = ref.watch(modelCapabilitiesProvider);
    final caps =
        capsAsync.valueOrNull ?? const <String, ModelThinkingCapability>{};
    final catalogProviders = ref.watch(modelCatalogProvider).providers;
    final capability = resolveModelCapability(
      widget.selectedModel,
      caps,
      catalogProviders: catalogProviders,
    );
    final savedByModel = ref.watch(thinkingLevelByModelProvider);
    final effective = resolveEffectiveThinkingLevel(
      modelName: widget.selectedModel,
      savedByModel: savedByModel,
      capabilities: caps,
      catalogProviders: catalogProviders,
    );

    return AnimatedSize(
      duration: const Duration(milliseconds: 180),
      curve: Curves.easeOutCubic,
      child: AnimatedSwitcher(
        duration: const Duration(milliseconds: 180),
        child: (!capability.supportsReasoning || effective == null)
            ? const SizedBox.shrink(key: ValueKey('thinking-hidden'))
            : _buildTrigger(
                context,
                capability,
                effective,
              ),
      ),
    );
  }

  Widget _buildTrigger(
    BuildContext context,
    ModelThinkingCapability capability,
    String effective,
  ) {
    final theme = Theme.of(context);
    final bg = widget.backgroundColor ?? Colors.transparent;
    final border = widget.borderColor;

    return CompositedTransformTarget(
      link: _layerLink,
      child: Tooltip(
        message: 'Thinking level',
        child: InkWell(
          key: ValueKey('thinking-${widget.selectedModel}-$effective'),
          borderRadius: BorderRadius.circular(7),
          onTap: () => _toggleOverlay(capability, effective),
          child: AnimatedContainer(
            duration: const Duration(milliseconds: 150),
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 5),
            decoration: BoxDecoration(
              color: bg,
              borderRadius: BorderRadius.circular(7),
              border: border != null ? Border.all(color: border) : null,
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  'Thinking: ${_displayLabel(effective)}',
                  style: TextStyle(
                    color: theme.colorScheme.onSurface.withValues(alpha: 0.9),
                    fontSize: 12,
                    fontWeight: FontWeight.w500,
                  ),
                ),
                const SizedBox(width: 3),
                Icon(
                  Icons.keyboard_arrow_down,
                  size: 14,
                  color: theme.colorScheme.onSurface.withValues(alpha: 0.6),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  void _toggleOverlay(ModelThinkingCapability capability, String effective) {
    if (_overlayEntry != null) {
      _removeOverlay();
      return;
    }
    final overlay = Overlay.of(context);
    final theme = Theme.of(context);
    final ext = theme.extension<AppThemeExtension>();
    final menuBg = ext?.sidebarBackground ?? const Color(0xFF1C1C1F);
    final menuBorder = ext?.borderColorStrong ?? const Color(0xFF34343A);

    _overlayEntry = OverlayEntry(
      builder: (overlayContext) => Stack(
        children: [
          Positioned.fill(
            child: GestureDetector(
              behavior: HitTestBehavior.translucent,
              onTap: _removeOverlay,
            ),
          ),
          Positioned(
            width: 212,
            child: CompositedTransformFollower(
              link: _layerLink,
              showWhenUnlinked: false,
              targetAnchor:
                  widget.openUpward ? Alignment.topLeft : Alignment.bottomLeft,
              followerAnchor:
                  widget.openUpward ? Alignment.bottomLeft : Alignment.topLeft,
              offset:
                  widget.openUpward ? const Offset(0, -8) : const Offset(0, 6),
              child: Material(
                color: menuBg,
                elevation: 10,
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(14),
                  side: BorderSide(color: menuBorder),
                ),
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 6),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Padding(
                        padding: const EdgeInsets.fromLTRB(14, 4, 14, 4),
                        child: Text(
                          'THINKING LEVEL',
                          style: TextStyle(
                            color: ext?.textTertiary ?? const Color(0xFF80808A),
                            fontSize: 10.5,
                            fontWeight: FontWeight.w600,
                            letterSpacing: 0.7,
                          ),
                        ),
                      ),
                      for (final level in capability.levels)
                        _buildLevelMenuItem(
                          level: level,
                          isSelected: level == effective,
                          theme: theme,
                          ext: ext,
                        ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
    overlay.insert(_overlayEntry!);
  }

  Widget _buildLevelMenuItem({
    required String level,
    required bool isSelected,
    required ThemeData theme,
    required AppThemeExtension? ext,
  }) {
    return InkWell(
      onTap: () async {
        _removeOverlay();
        await ref
            .read(thinkingLevelByModelProvider.notifier)
            .setLevelForModel(widget.selectedModel, level);
        widget.onChanged?.call(level);
      },
      child: Container(
        margin: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
        decoration: BoxDecoration(
          color: isSelected
              ? (ext?.surfaceHighlight ?? const Color(0xFF2A2A30))
              : Colors.transparent,
          borderRadius: BorderRadius.circular(8),
        ),
        child: Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    _displayLabel(level),
                    style: TextStyle(
                      color: theme.colorScheme.onSurface,
                      fontSize: 13,
                      fontWeight:
                          isSelected ? FontWeight.w600 : FontWeight.w500,
                    ),
                  ),
                  Text(
                    _subtitleFor(level),
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      color: ext?.textTertiary ?? const Color(0xFF8C8C96),
                      fontSize: 11,
                    ),
                  ),
                ],
              ),
            ),
            if (isSelected)
              const Icon(
                Icons.check,
                size: 15,
                color: Color(0xFF60A5FA),
              ),
          ],
        ),
      ),
    );
  }
}

/// Returns a thinking-level badge (e.g. `Medium` when [fullLabel] is true,
/// or `Med` when compact) for phone model pills, or `null` when [modelName]
/// does not support reasoning.
String? compactThinkingBadgeLabel(
  WidgetRef ref,
  String modelName, {
  bool fullLabel = false,
}) {
  final caps = ref.watch(modelCapabilitiesProvider).valueOrNull ??
      const <String, ModelThinkingCapability>{};
  final catalogProviders = ref.watch(modelCatalogProvider).providers;
  final capability = resolveModelCapability(
    modelName,
    caps,
    catalogProviders: catalogProviders,
  );
  if (!capability.supportsReasoning || capability.levels.isEmpty) {
    return null;
  }
  final levels = ref.watch(thinkingLevelByModelProvider);
  final raw =
      (levels[modelName] ?? capability.defaultLevel ?? '').toLowerCase();
  if (raw.isEmpty) return null;
  if (fullLabel) {
    if (raw == 'xhigh') return 'Extra High';
    return raw[0].toUpperCase() + raw.substring(1);
  }
  switch (raw) {
    case 'medium':
      return 'Med';
    case 'xhigh':
      return 'XHigh';
    case 'minimal':
      return 'Min';
    default:
      return raw[0].toUpperCase() + raw.substring(1);
  }
}
