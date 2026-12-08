import 'package:flutter/gestures.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';
import 'package:veraxi_app/core/theme_extension.dart';
import 'package:veraxi_app/features/chat/view_models/web_search_settings_view_model.dart';

class WebSearchDialog extends ConsumerStatefulWidget {
  const WebSearchDialog({super.key});

  @override
  ConsumerState<WebSearchDialog> createState() => _WebSearchDialogState();
}

class _WebSearchDialogState extends ConsumerState<WebSearchDialog> {
  final TextEditingController _searxngUrlController = TextEditingController();
  final TextEditingController _firecrawlUrlController = TextEditingController();
  final Map<String, TextEditingController> _keyControllers = {
    'tavily': TextEditingController(),
    'exa': TextEditingController(),
    'brave': TextEditingController(),
    'serper': TextEditingController(),
    'searxng': TextEditingController(),
    'jina': TextEditingController(),
    'firecrawl': TextEditingController(),
  };

  String _selectedProvider = 'auto';
  String _selectedScraper = 'auto';
  double _scraperMaxPages = 3;
  bool _initializedFromState = false;

  @override
  void initState() {
    super.initState();
    Future.microtask(() async {
      await ref.read(webSearchSettingsProvider.notifier).load();
      if (mounted) {
        _syncFromState(ref.read(webSearchSettingsProvider));
      }
    });
  }

  void _syncFromState(WebSearchSettingsState s) {
    if (!mounted) return;
    setState(() {
      _selectedProvider = s.provider;
      _selectedScraper = s.scraper;
      _scraperMaxPages = s.scraperMaxPages.toDouble().clamp(1, 10);
      _searxngUrlController.text = s.searxngUrl;
      _firecrawlUrlController.text = s.firecrawlUrl;
      for (final entry in _keyControllers.entries) {
        entry.value.text = s.keyFor(entry.key);
      }
      _initializedFromState = true;
    });
  }

  Future<void> _saveSettings() async {
    final keys = <String, String>{
      for (final entry in _keyControllers.entries) entry.key: entry.value.text,
    };
    await ref.read(webSearchSettingsProvider.notifier).save(
          provider: _selectedProvider,
          scraper: _selectedScraper,
          scraperMaxPages: _scraperMaxPages.round(),
          searxngUrl: _searxngUrlController.text,
          firecrawlUrl: _firecrawlUrlController.text,
          apiKeys: keys,
        );
    if (mounted) Navigator.of(context).pop();
  }

  Future<void> _resetDefaults() async {
    setState(() {
      _selectedProvider = 'auto';
      _selectedScraper = 'auto';
      _scraperMaxPages = 3;
      _searxngUrlController.clear();
      _firecrawlUrlController.clear();
    });
  }

  @override
  void dispose() {
    _searxngUrlController.dispose();
    _firecrawlUrlController.dispose();
    for (final c in _keyControllers.values) {
      c.dispose();
    }
    super.dispose();
  }

  WebSearchProviderOption get _currentProviderOption =>
      kWebSearchProviders.firstWhere(
        (p) => p.id == _selectedProvider,
        orElse: () => kWebSearchProviders.first,
      );

  WebScraperOption get _currentScraperOption => kWebScrapers.firstWhere(
        (s) => s.id == _selectedScraper,
        orElse: () => kWebScrapers.first,
      );

  @override
  Widget build(BuildContext context) {
    final settingsState = ref.watch(webSearchSettingsProvider);
    if (!_initializedFromState && !settingsState.isLoading) {
      WidgetsBinding.instance
          .addPostFrameCallback((_) => _syncFromState(settingsState));
    }

    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    final secondary = Theme.of(context).colorScheme.secondary;
    final screenWidth = MediaQuery.of(context).size.width;
    final horizontalInset = screenWidth < 520 ? 16.0 : 24.0;

    return Dialog(
      backgroundColor: Colors.transparent,
      insetPadding:
          EdgeInsets.symmetric(horizontal: horizontalInset, vertical: 24),
      child: Container(
        width: 480,
        constraints: const BoxConstraints(maxWidth: 480, maxHeight: 720),
        decoration: BoxDecoration(
          color: ext.sidebarBackground,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: ext.borderColor),
          boxShadow: [
            BoxShadow(
              color: Colors.black.withValues(alpha: 0.5),
              blurRadius: 16,
              offset: const Offset(0, 8),
            ),
          ],
        ),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(14),
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(22),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Center(
                  child: Text(
                    'Web Search',
                    style: TextStyle(
                      color: Colors.white,
                      fontSize: 16,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                const SizedBox(height: 4),
                const Center(
                  child: Text(
                    'Works zero-config or with your own API key',
                    style: TextStyle(color: Color(0xFF8C8C8C), fontSize: 11),
                  ),
                ),
                const SizedBox(height: 20),

                // ── Search Provider ───────────────────────────────────────
                const _SectionLabel(label: 'Search Provider'),
                const SizedBox(height: 8),
                _ProviderDropdown(
                  selectedId: _selectedProvider,
                  onSelected: (v) => setState(() => _selectedProvider = v),
                ),
                const SizedBox(height: 10),
                _buildProviderFields(secondary),

                const SizedBox(height: 22),
                Divider(color: ext.borderColor),
                const SizedBox(height: 16),

                // ── Page Content Scraper ──────────────────────────────────
                const _SectionLabel(label: 'Page Content Scraper'),
                const SizedBox(height: 4),
                const Text(
                  'Fetches full article text for grounded citations.',
                  style: TextStyle(color: Color(0xFF7A7A7A), fontSize: 11),
                ),
                const SizedBox(height: 10),
                _ScraperDropdown(
                  selectedId: _selectedScraper,
                  onSelected: (v) => setState(() => _selectedScraper = v),
                ),
                const SizedBox(height: 10),
                _buildScraperFields(),

                if (_selectedScraper != 'none') ...[
                  const SizedBox(height: 14),
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      const Text(
                        'Max pages to fetch',
                        style:
                            TextStyle(color: Color(0xFFAAAAAA), fontSize: 12),
                      ),
                      Text(
                        '${_scraperMaxPages.round()}',
                        style: const TextStyle(
                          color: Colors.white,
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ],
                  ),
                  SliderTheme(
                    data: SliderTheme.of(context).copyWith(
                      activeTrackColor: secondary,
                      inactiveTrackColor: ext.surfaceHighlight,
                      thumbColor: secondary,
                      overlayColor: const Color(0x2210A37F),
                      trackHeight: 2,
                      thumbShape:
                          const RoundSliderThumbShape(enabledThumbRadius: 6),
                    ),
                    child: Slider(
                      value: _scraperMaxPages,
                      min: 1,
                      max: 10,
                      divisions: 9,
                      onChanged: (v) => setState(() => _scraperMaxPages = v),
                    ),
                  ),
                  const Text(
                    'More pages = richer citations (~1–3s per page).',
                    style: TextStyle(color: Color(0xFF666666), fontSize: 10),
                  ),
                ],

                const SizedBox(height: 16),
                _SecurityNoticeChip(accent: secondary),
                const SizedBox(height: 20),

                // ── Actions ───────────────────────────────────────────────
                Row(
                  children: [
                    TextButton(
                      onPressed: _resetDefaults,
                      style: TextButton.styleFrom(
                        backgroundColor: ext.surfaceHighlight,
                        foregroundColor: const Color(0xFFBBBBBB),
                        padding: const EdgeInsets.symmetric(
                            horizontal: 14, vertical: 10),
                        shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(8)),
                      ),
                      child: const Text('Reset',
                          style: TextStyle(
                              fontSize: 13, fontWeight: FontWeight.w500)),
                    ),
                    const Spacer(),
                    TextButton(
                      onPressed: () => Navigator.of(context).pop(),
                      style: TextButton.styleFrom(
                        backgroundColor: ext.surfaceHighlight,
                        foregroundColor: Colors.white,
                        padding: const EdgeInsets.symmetric(
                            horizontal: 16, vertical: 10),
                        shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(8)),
                      ),
                      child: const Text('Cancel',
                          style: TextStyle(
                              fontSize: 13, fontWeight: FontWeight.w500)),
                    ),
                    const SizedBox(width: 10),
                    TextButton(
                      onPressed: _saveSettings,
                      style: TextButton.styleFrom(
                        backgroundColor: secondary,
                        foregroundColor: Colors.white,
                        padding: const EdgeInsets.symmetric(
                            horizontal: 18, vertical: 10),
                        shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(8)),
                      ),
                      child: const Text('Save',
                          style: TextStyle(
                              fontSize: 13, fontWeight: FontWeight.w600)),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildProviderFields(Color accent) {
    final option = _currentProviderOption;

    if (option.id == 'auto' ||
        option.id == 'duckduckgo' ||
        option.id == 'wikipedia') {
      return _InfoChip(
        icon: Icons.auto_awesome_outlined,
        text: option.description,
      );
    }

    if (option.id == 'searxng') {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _InputField(
            controller: _searxngUrlController,
            hintText: 'SearXNG Instance URL (e.g. https://search.example/search)',
          ),
          const SizedBox(height: 8),
          _ApiKeyField(
            controller: _keyControllers['searxng']!,
            hintText: 'API Key (optional)',
          ),
          const SizedBox(height: 6),
          _InfoChip(
            icon: Icons.dns_outlined,
            text: option.description,
          ),
        ],
      );
    }

    final controller = _keyControllers[option.id]!;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _ApiKeyField(
          controller: controller,
          hintText: 'Enter ${option.label} Key',
        ),
        const SizedBox(height: 6),
        Row(
          children: [
            if (option.signupUrl != null)
              Expanded(
                child: RichText(
                  text: _linkSpan(
                    'Get your ${option.label} key (${option.badge})',
                    url: option.signupUrl,
                  ),
                ),
              ),
            ValueListenableBuilder<TextEditingValue>(
              valueListenable: controller,
              builder: (_, value, __) {
                if (value.text.isEmpty) return const SizedBox.shrink();
                return GestureDetector(
                  onTap: controller.clear,
                  child: Text(
                    'Clear key',
                    style: TextStyle(
                      color: accent,
                      fontSize: 11,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                );
              },
            ),
          ],
        ),
      ],
    );
  }

  Widget _buildScraperFields() {
    final option = _currentScraperOption;

    if (option.id == 'jina') {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _ApiKeyField(
            controller: _keyControllers['jina']!,
            hintText: 'Jina API Key (optional — increases rate limit)',
          ),
          const SizedBox(height: 6),
          RichText(
            text: _linkSpan('Get a free Jina API key', url: option.signupUrl),
          ),
          const SizedBox(height: 6),
          _InfoChip(
            icon: Icons.javascript_rounded,
            text: option.description,
          ),
        ],
      );
    }

    if (option.id == 'firecrawl') {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _InputField(
            controller: _firecrawlUrlController,
            hintText: 'Firecrawl URL (leave blank for api.firecrawl.dev)',
          ),
          const SizedBox(height: 8),
          _ApiKeyField(
            controller: _keyControllers['firecrawl']!,
            hintText: 'Firecrawl API Key',
          ),
          const SizedBox(height: 6),
          RichText(
            text: _linkSpan('Get your Firecrawl API key', url: option.signupUrl),
          ),
        ],
      );
    }

    return _InfoChip(
      icon: Icons.article_outlined,
      text: option.description,
    );
  }

  TextSpan _linkSpan(String text, {String? url}) {
    return TextSpan(
      text: text,
      style: TextStyle(
        color: Theme.of(context).colorScheme.primary,
        decoration: TextDecoration.underline,
        fontSize: 11,
      ),
      recognizer: TapGestureRecognizer()
        ..onTap = () async {
          if (url != null) {
            final uri = Uri.parse(url);
            if (await canLaunchUrl(uri)) await launchUrl(uri);
          }
        },
    );
  }
}

class _SectionLabel extends StatelessWidget {
  final String label;
  const _SectionLabel({required this.label});

  @override
  Widget build(BuildContext context) {
    return Text(
      label,
      style: const TextStyle(
        color: Colors.white,
        fontSize: 13,
        fontWeight: FontWeight.w600,
      ),
    );
  }
}

class _ProviderDropdown extends StatelessWidget {
  final String selectedId;
  final ValueChanged<String> onSelected;

  const _ProviderDropdown({
    required this.selectedId,
    required this.onSelected,
  });

  @override
  Widget build(BuildContext context) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    final accent = Theme.of(context).colorScheme.secondary;
    final current = kWebSearchProviders.firstWhere(
      (p) => p.id == selectedId,
      orElse: () => kWebSearchProviders.first,
    );

    return PopupMenuButton<String>(
      color: ext.surfaceHighlight,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      offset: const Offset(0, 42),
      onSelected: onSelected,
      itemBuilder: (_) => kWebSearchProviders
          .map(
            (p) => PopupMenuItem<String>(
              value: p.id,
              height: 42,
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      p.label,
                      style:
                          const TextStyle(color: Colors.white, fontSize: 13),
                    ),
                  ),
                  const SizedBox(width: 8),
                  _BadgePill(text: p.badge, accent: accent),
                ],
              ),
            ),
          )
          .toList(),
      child: Container(
        width: double.infinity,
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        decoration: BoxDecoration(
          color: ext.surfaceHighlight,
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: const Color(0xFF3A3A3A)),
        ),
        child: Row(
          children: [
            Expanded(
              child: Text(
                current.label,
                style: const TextStyle(color: Colors.white, fontSize: 13),
                overflow: TextOverflow.ellipsis,
              ),
            ),
            const SizedBox(width: 8),
            _BadgePill(text: current.badge, accent: accent),
            const SizedBox(width: 6),
            const Icon(Icons.keyboard_arrow_down,
                color: Colors.white54, size: 16),
          ],
        ),
      ),
    );
  }
}

class _ScraperDropdown extends StatelessWidget {
  final String selectedId;
  final ValueChanged<String> onSelected;

  const _ScraperDropdown({
    required this.selectedId,
    required this.onSelected,
  });

  @override
  Widget build(BuildContext context) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    final current = kWebScrapers.firstWhere(
      (s) => s.id == selectedId,
      orElse: () => kWebScrapers.first,
    );

    return PopupMenuButton<String>(
      color: ext.surfaceHighlight,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      offset: const Offset(0, 42),
      onSelected: onSelected,
      itemBuilder: (_) => kWebScrapers
          .map(
            (s) => PopupMenuItem<String>(
              value: s.id,
              height: 40,
              child: Text(
                s.label,
                style: const TextStyle(color: Colors.white, fontSize: 13),
              ),
            ),
          )
          .toList(),
      child: Container(
        width: double.infinity,
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        decoration: BoxDecoration(
          color: ext.surfaceHighlight,
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: const Color(0xFF3A3A3A)),
        ),
        child: Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Expanded(
              child: Text(
                current.label,
                style: const TextStyle(color: Colors.white, fontSize: 13),
                overflow: TextOverflow.ellipsis,
              ),
            ),
            const Icon(Icons.keyboard_arrow_down,
                color: Colors.white54, size: 16),
          ],
        ),
      ),
    );
  }
}

class _BadgePill extends StatelessWidget {
  final String text;
  final Color accent;

  const _BadgePill({required this.text, required this.accent});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: accent.withValues(alpha: 0.16),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Text(
        text,
        style: TextStyle(
          color: accent,
          fontSize: 10,
          fontWeight: FontWeight.w600,
        ),
      ),
    );
  }
}

class _SecurityNoticeChip extends StatelessWidget {
  final Color accent;
  const _SecurityNoticeChip({required this.accent});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
      decoration: BoxDecoration(
        color: accent.withValues(alpha: 0.08),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: accent.withValues(alpha: 0.25)),
      ),
      child: Row(
        children: [
          Icon(Icons.lock_outline, size: 14, color: accent),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              'API keys are encrypted in device Secure Storage.',
              style: TextStyle(color: accent, fontSize: 11),
            ),
          ),
        ],
      ),
    );
  }
}

class _InfoChip extends StatelessWidget {
  final IconData icon;
  final String text;
  const _InfoChip({required this.icon, required this.text});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: Theme.of(context).extension<AppThemeExtension>()!.cardBackground,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: const Color(0xFF2E2E2E)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, size: 14, color: const Color(0xFF8C8C8C)),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              text,
              style: const TextStyle(color: Color(0xFF9A9A9A), fontSize: 11),
            ),
          ),
        ],
      ),
    );
  }
}

class _InputField extends StatelessWidget {
  final TextEditingController controller;
  final String hintText;
  const _InputField({required this.controller, required this.hintText});

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: Theme.of(context).extension<AppThemeExtension>()!.cardBackground,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: const Color(0xFF3A3A3A)),
      ),
      child: TextField(
        controller: controller,
        style: const TextStyle(color: Colors.white, fontSize: 13),
        decoration: InputDecoration(
          hintText: hintText,
          hintStyle: const TextStyle(color: Color(0xFF6E6E6E), fontSize: 13),
          border: InputBorder.none,
          focusedBorder: InputBorder.none,
          enabledBorder: InputBorder.none,
          errorBorder: InputBorder.none,
          disabledBorder: InputBorder.none,
          filled: false,
          contentPadding:
              const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        ),
      ),
    );
  }
}

class _ApiKeyField extends StatefulWidget {
  final TextEditingController controller;
  final String hintText;
  const _ApiKeyField({required this.controller, required this.hintText});

  @override
  State<_ApiKeyField> createState() => _ApiKeyFieldState();
}

class _ApiKeyFieldState extends State<_ApiKeyField> {
  final FocusNode _focusNode = FocusNode();
  bool _isFocused = false;
  bool _obscureText = true;

  @override
  void initState() {
    super.initState();
    _focusNode
        .addListener(() => setState(() => _isFocused = _focusNode.hasFocus));
  }

  @override
  void dispose() {
    _focusNode.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: Theme.of(context).extension<AppThemeExtension>()!.cardBackground,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: const Color(0xFF3A3A3A)),
      ),
      child: TextField(
        controller: widget.controller,
        focusNode: _focusNode,
        obscureText: _obscureText,
        style: const TextStyle(color: Colors.white, fontSize: 13),
        decoration: InputDecoration(
          hintText: widget.hintText,
          hintStyle: const TextStyle(color: Color(0xFF6E6E6E), fontSize: 13),
          border: InputBorder.none,
          focusedBorder: InputBorder.none,
          enabledBorder: InputBorder.none,
          errorBorder: InputBorder.none,
          disabledBorder: InputBorder.none,
          filled: false,
          contentPadding:
              const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          suffixIcon: _isFocused
              ? Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    IconButton(
                      icon: Icon(
                        _obscureText
                            ? Icons.visibility_off_outlined
                            : Icons.visibility_outlined,
                        color: Theme.of(context)
                            .extension<AppThemeExtension>()!
                            .textTertiary,
                        size: 16,
                      ),
                      padding: EdgeInsets.zero,
                      constraints:
                          const BoxConstraints(minWidth: 28, minHeight: 28),
                      onPressed: () =>
                          setState(() => _obscureText = !_obscureText),
                    ),
                    const SizedBox(width: 4),
                  ],
                )
              : null,
        ),
      ),
    );
  }
}
