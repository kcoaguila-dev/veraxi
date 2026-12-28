part of 'slide_deck_preview.dart';

class _DeckControlPill extends StatelessWidget {
  final int slideIndex;
  final int totalSlides;
  final VoidCallback? onPrev;
  final VoidCallback? onNext;
  final VoidCallback onPresent;
  final VoidCallback? onToggleNotes;
  final bool showNotes;
  final VoidCallback? onAddSlide;
  final double zoom;
  final VoidCallback onZoomIn;
  final VoidCallback onZoomOut;
  final VoidCallback onZoomFit;

  const _DeckControlPill({
    required this.slideIndex,
    required this.totalSlides,
    required this.onPrev,
    required this.onNext,
    required this.onPresent,
    required this.onToggleNotes,
    required this.showNotes,
    required this.zoom,
    required this.onZoomIn,
    required this.onZoomOut,
    required this.onZoomFit,
    this.onAddSlide,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      decoration: BoxDecoration(
        color: const Color(0xFF1E1E22),
        borderRadius: BorderRadius.circular(24),
        border: Border.all(color: const Color(0xFF323238)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          IconButton(
            tooltip: 'Previous slide',
            onPressed: onPrev,
            icon: const Icon(Icons.chevron_left, size: 18),
            visualDensity: VisualDensity.compact,
            color: const Color(0xFFE2E8F0),
            disabledColor: const Color(0xFF52525B),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 8),
            child: Text(
              '${slideIndex + 1} / $totalSlides',
              style: const TextStyle(
                color: Color(0xFFE2E8F0),
                fontSize: 12,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
          IconButton(
            tooltip: 'Next slide',
            onPressed: onNext,
            icon: const Icon(Icons.chevron_right, size: 18),
            visualDensity: VisualDensity.compact,
            color: const Color(0xFFE2E8F0),
            disabledColor: const Color(0xFF52525B),
          ),
          const SizedBox(width: 4),
          Container(width: 1, height: 16, color: const Color(0xFF323238)),
          const SizedBox(width: 4),
          if (onAddSlide != null)
            IconButton(
              tooltip: 'Add slide',
              onPressed: onAddSlide,
              icon: const Icon(Icons.add, size: 17),
              visualDensity: VisualDensity.compact,
              color: const Color(0xFFE2E8F0),
            ),
          if (onToggleNotes != null)
            IconButton(
              tooltip: showNotes ? 'Hide speaker notes' : 'Show speaker notes',
              onPressed: onToggleNotes,
              icon: Icon(
                Icons.sticky_note_2_outlined,
                size: 16,
                color: showNotes
                    ? const Color(0xFFD98A2B)
                    : const Color(0xFFA1A1AA),
              ),
              visualDensity: VisualDensity.compact,
            ),
          IconButton(
            tooltip: 'Present fullscreen',
            onPressed: onPresent,
            icon: const Icon(Icons.play_arrow_rounded, size: 19),
            visualDensity: VisualDensity.compact,
            color: const Color(0xFFE2E8F0),
          ),
          const SizedBox(width: 4),
          Container(width: 1, height: 16, color: const Color(0xFF323238)),
          const SizedBox(width: 4),
          IconButton(
            tooltip: 'Zoom out',
            onPressed: onZoomOut,
            icon: const Icon(Icons.remove, size: 16),
            visualDensity: VisualDensity.compact,
            color: const Color(0xFFE2E8F0),
          ),
          InkWell(
            onTap: onZoomFit,
            borderRadius: BorderRadius.circular(6),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 6),
              child: Text(
                '${(zoom * 100).round()}%',
                style: const TextStyle(
                  color: Color(0xFFE2E8F0),
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
          ),
          IconButton(
            tooltip: 'Zoom in',
            onPressed: onZoomIn,
            icon: const Icon(Icons.add, size: 16),
            visualDensity: VisualDensity.compact,
            color: const Color(0xFFE2E8F0),
          ),
        ],
      ),
    );
  }
}

/// Bottom floating quick-action bar: a compact prompt field that
/// sends a free-text edit request for the deck to the chat
/// (Claude's `Ask Claude` bar, here `Ask Veraxi`).
class _AskVeraxiBar extends StatelessWidget {
  final TextEditingController controller;
  final VoidCallback onSubmit;

  const _AskVeraxiBar({required this.controller, required this.onSubmit});

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
        decoration: BoxDecoration(
          color: const Color(0xFF1E1E22),
          borderRadius: BorderRadius.circular(24),
          border: Border.all(color: const Color(0xFF323238)),
        ),
        child: Row(
          children: [
            const Icon(Icons.auto_awesome_outlined,
                size: 16, color: Color(0xFFD98A2B)),
            const SizedBox(width: 8),
            Expanded(
              child: TextField(
                controller: controller,
                onSubmitted: (_) => onSubmit(),
                style: const TextStyle(color: Color(0xFFE2E8F0), fontSize: 13),
                decoration: const InputDecoration(
                  hintText: 'Ask Veraxi to edit this deck…',
                  hintStyle: TextStyle(color: Color(0xFF71717A), fontSize: 13),
                  border: InputBorder.none,
                  isDense: true,
                ),
              ),
            ),
            IconButton(
              tooltip: 'Ask Veraxi',
              onPressed: onSubmit,
              icon: const Icon(Icons.arrow_upward, size: 16),
              visualDensity: VisualDensity.compact,
              color: const Color(0xFFE2E8F0),
            ),
          ],
        ),
      ),
    );
  }
}

class _SlidePresentationDialog extends StatefulWidget {
  final SlideDeck deck;
  final int initialIndex;
  final ValueChanged<int> onIndexChanged;

  const _SlidePresentationDialog({
    required this.deck,
    required this.initialIndex,
    required this.onIndexChanged,
  });

  @override
  State<_SlidePresentationDialog> createState() =>
      _SlidePresentationDialogState();
}

class _SlidePresentationDialogState extends State<_SlidePresentationDialog> {
  late int _index = widget.initialIndex;

  void _step(int delta) {
    final next = _index + delta;
    if (next < 0 || next >= widget.deck.slides.length) return;
    setState(() => _index = next);
    widget.onIndexChanged(next);
  }

  @override
  Widget build(BuildContext context) {
    final slides = widget.deck.slides;
    return Dialog.fullscreen(
      backgroundColor: const Color(0xFF0A0A0C),
      child: CallbackShortcuts(
        bindings: {
          const SingleActivator(LogicalKeyboardKey.arrowRight): () => _step(1),
          const SingleActivator(LogicalKeyboardKey.arrowLeft): () => _step(-1),
          const SingleActivator(LogicalKeyboardKey.escape): () =>
              Navigator.of(context).pop(),
        },
        child: Focus(
          autofocus: true,
          child: Stack(
            children: [
              Center(
                child: Padding(
                  padding: const EdgeInsets.all(36),
                  child: AspectRatio(
                    aspectRatio: 16 / 9,
                    child: AnimatedSwitcher(
                      duration: const Duration(milliseconds: 220),
                      child: _SlideCanvas(
                        key: ValueKey('present-$_index'),
                        slide: slides[_index],
                        slideIndex: _index,
                      ),
                    ),
                  ),
                ),
              ),
              Positioned(
                top: 16,
                right: 20,
                child: IconButton(
                  tooltip: 'Exit presentation',
                  onPressed: () => Navigator.of(context).pop(),
                  icon: const Icon(Icons.close, color: Colors.white70),
                ),
              ),
              Positioned(
                bottom: 20,
                left: 0,
                right: 0,
                child: Center(
                  child: Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
                    decoration: BoxDecoration(
                      color: const Color(0xFF1C1C20),
                      borderRadius: BorderRadius.circular(24),
                      border: Border.all(color: const Color(0xFF323238)),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        IconButton(
                          onPressed: _index > 0 ? () => _step(-1) : null,
                          icon: const Icon(Icons.chevron_left),
                          color: Colors.white,
                          disabledColor: Colors.white24,
                        ),
                        Text(
                          '${_index + 1} / ${slides.length}',
                          style: const TextStyle(
                            color: Colors.white,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        IconButton(
                          onPressed: _index < slides.length - 1
                              ? () => _step(1)
                              : null,
                          icon: const Icon(Icons.chevron_right),
                          color: Colors.white,
                          disabledColor: Colors.white24,
                        ),
                      ],
                    ),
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

class _SlidePalette {
  final Color background;
  final Color foreground;
  final Color muted;
  final Color accent;
  final Color border;

  const _SlidePalette({
    required this.background,
    required this.foreground,
    required this.muted,
    required this.accent,
    required this.border,
  });

  factory _SlidePalette.resolve(SlideItem slide, int index) {
    final theme = slide.theme?.trim().toLowerCase();
    final isDark = theme == 'dark' || (theme != 'light' && index == 0);
    final accent = _parseHexColor(slide.accentColor) ?? const Color(0xFFD98A2B);

    if (isDark) {
      return _SlidePalette(
        background: const Color(0xFF0F1D3A),
        foreground: const Color(0xFFF5F7FA),
        muted: const Color(0xFFCBD5E1),
        accent: accent,
        border: const Color(0xFF263859),
      );
    }
    return _SlidePalette(
      background: const Color(0xFFF5F5F0),
      foreground: const Color(0xFF0F1D3A),
      muted: const Color(0xFF475569),
      accent: accent,
      border: const Color(0xFFD6D3CD),
    );
  }

  static Color? _parseHexColor(String? raw) {
    if (raw == null) return null;
    final cleaned = raw.trim().replaceFirst('#', '');
    if (cleaned.length != 6) return null;
    final value = int.tryParse(cleaned, radix: 16);
    if (value == null) return null;
    return Color(0xFF000000 | value);
  }
}
