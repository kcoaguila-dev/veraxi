import 'package:material_ui/material_ui.dart';
import 'package:veraxi_app/core/models/model_catalog_entry.dart';
import 'package:veraxi_app/core/theme_extension.dart';

class HoverableModelRow extends StatefulWidget {
  final String model;
  final CatalogModelEntry? entry;
  final bool isSelected;
  final bool isPinned;
  final VoidCallback onTap;
  final VoidCallback onPinToggle;
  final VoidCallback? onRemoveCustom;

  const HoverableModelRow({
    super.key,
    required this.model,
    this.entry,
    required this.isSelected,
    required this.isPinned,
    required this.onTap,
    required this.onPinToggle,
    this.onRemoveCustom,
  });

  @override
  State<HoverableModelRow> createState() => _HoverableModelRowState();
}

class _HoverableModelRowState extends State<HoverableModelRow> {
  bool _isHovered = false;

  @override
  Widget build(BuildContext context) {
    final entry = widget.entry;
    final primaryLabel = entry?.displayName ?? widget.model;
    final isCustom = entry?.isCustom == true;

    Widget rowContent = Container(
      height: 36,
      margin: const EdgeInsets.only(bottom: 2),
      decoration: BoxDecoration(
        color: _isHovered
            ? Theme.of(context).extension<AppThemeExtension>()!.surfaceHighlight
            : Colors.transparent,
        borderRadius: BorderRadius.circular(8),
      ),
      child: Stack(
        alignment: Alignment.centerLeft,
        children: [
          if (widget.isSelected)
            Positioned(
              left: 0,
              top: 8,
              bottom: 8,
              child: Container(
                width: 3,
                decoration: BoxDecoration(
                  color: Colors.white,
                  borderRadius: BorderRadius.circular(1.5),
                ),
              ),
            ),
          Row(
            children: [
              const SizedBox(width: 14),
              Expanded(
                child: Text(
                  primaryLabel,
                  style: TextStyle(
                    color: widget.isSelected || _isHovered
                        ? Colors.white
                        : const Color(0xFFD1D1D1),
                    fontSize: 13,
                    fontWeight:
                        widget.isSelected ? FontWeight.w600 : FontWeight.normal,
                  ),
                  overflow: TextOverflow.ellipsis,
                ),
              ),
              if (isCustom && widget.onRemoveCustom != null)
                GestureDetector(
                  onTap: widget.onRemoveCustom,
                  behavior: HitTestBehavior.opaque,
                  child: Padding(
                    padding: const EdgeInsets.only(left: 6),
                    child: Icon(
                      Icons.delete_outline,
                      size: 14,
                      color: _isHovered
                          ? Colors.redAccent
                          : Theme.of(context)
                              .extension<AppThemeExtension>()!
                              .textTertiary,
                    ),
                  ),
                ),
              GestureDetector(
                onTap: widget.onPinToggle,
                behavior: HitTestBehavior.opaque,
                child: Padding(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                  child: Icon(
                    widget.isPinned ? Icons.push_pin : Icons.push_pin_outlined,
                    size: 14,
                    color: widget.isPinned
                        ? Colors.white
                        : (_isHovered
                            ? Theme.of(context)
                                .extension<AppThemeExtension>()!
                                .textTertiary
                            : Colors.transparent),
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );

    if (entry != null && entry.displayName != entry.id && entry.id.isNotEmpty) {
      rowContent = Tooltip(
        message: entry.id,
        waitDuration: const Duration(milliseconds: 500),
        child: rowContent,
      );
    }

    return MouseRegion(
      onEnter: (_) => setState(() => _isHovered = true),
      onExit: (_) => setState(() => _isHovered = false),
      child: GestureDetector(
        onTap: widget.onTap,
        behavior: HitTestBehavior.opaque,
        child: rowContent,
      ),
    );
  }
}
