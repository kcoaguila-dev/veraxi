import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';
import 'package:veraxi_app/core/models/model_catalog_entry.dart';
import 'package:veraxi_app/core/models/model_thinking_capability.dart';
import 'package:veraxi_app/core/providers/model_catalog_provider.dart';
import 'package:veraxi_app/core/providers/thinking_level_provider.dart';
import 'package:veraxi_app/core/theme_extension.dart';
import 'package:veraxi_app/core/widgets/provider_icon.dart';

/// Opens a Claude-style Material bottom sheet for picking an AI model and
/// adjusting Thinking effort on phone viewports.
Future<void> showMobileModelPickerSheet({
  required BuildContext context,
  required String selectedModel,
  required List<String> pinnedModels,
  required ValueChanged<String> onModelSelected,
}) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    backgroundColor: Colors.transparent,
    builder: (ctx) => _MobileModelPickerSheet(
      selectedModel: selectedModel,
      pinnedModels: pinnedModels,
      onModelSelected: onModelSelected,
    ),
  );
}

class _MobileModelPickerSheet extends ConsumerStatefulWidget {
  final String selectedModel;
  final List<String> pinnedModels;
  final ValueChanged<String> onModelSelected;

  const _MobileModelPickerSheet({
    required this.selectedModel,
    required this.pinnedModels,
    required this.onModelSelected,
  });

  @override
  ConsumerState<_MobileModelPickerSheet> createState() =>
      _MobileModelPickerSheetState();
}

class _MobileModelPickerSheetState
    extends ConsumerState<_MobileModelPickerSheet> {
  bool _showAllModels = false;
  String _selectedProvider = 'all';
  String _searchQuery = '';
  final TextEditingController _searchController = TextEditingController();

  @override
  void dispose() {
    _searchController.dispose();
    super.dispose();
  }

  static String _formatLevel(String level) {
    if (level == 'xhigh') return 'Extra High';
    if (level.isEmpty) return level;
    return level[0].toUpperCase() + level.substring(1);
  }

  static String _describeModel(String id, String provider) {
    final lower = id.toLowerCase();
    if (provider == 'local') return 'On-device private inference';
    if (lower.contains('opus') ||
        lower.contains('argon') ||
        lower.contains('pro') ||
        lower.contains('r1') ||
        lower.contains('o3') ||
        lower.contains('o1') ||
        lower.contains('gpt-5')) {
      return 'For your toughest challenges & deep reasoning';
    }
    if (lower.contains('carbon')) {
      return 'Deep reasoning & complex multi-hop tasks';
    }
    if (lower.contains('haiku') ||
        lower.contains('hydrogen') ||
        lower.contains('flash') ||
        lower.contains('mini') ||
        lower.contains('nano') ||
        lower.contains('fast')) {
      return 'Fastest for quick answers & everyday chat';
    }
    if (lower.contains('neon')) {
      return 'Balanced for coding, research & daily work';
    }
    return 'Balanced for complex work and coding';
  }

  List<({String id, String display, String provider})> _collectQuickModels(
    ModelCatalogState catalog,
  ) {
    final seen = <String>{};
    final result = <({String id, String display, String provider})>[];

    void addEntry(String id, String display, String provider) {
      if (id.isEmpty || id == 'Select a model' || seen.contains(id)) return;
      seen.add(id);
      result.add((id: id, display: display, provider: provider));
    }

    String providerFor(String modelId) {
      for (final entry in catalog.providers.entries) {
        if (entry.value.models.any((m) => m.id == modelId)) {
          return entry.key;
        }
      }
      return 'google';
    }

    String displayNameFor(String modelId) {
      for (final entry in catalog.providers.entries) {
        for (final m in entry.value.models) {
          if (m.id == modelId && m.displayName.isNotEmpty) {
            return m.displayName;
          }
        }
      }
      return modelId;
    }

    final activeProvider = (widget.selectedModel.isNotEmpty &&
            widget.selectedModel != 'Select a model')
        ? providerFor(widget.selectedModel)
        : null;

    if (widget.selectedModel.isNotEmpty &&
        widget.selectedModel != 'Select a model') {
      addEntry(
        widget.selectedModel,
        displayNameFor(widget.selectedModel),
        activeProvider!,
      );
    }

    for (final pinned in widget.pinnedModels) {
      if (result.length >= 4) break;
      addEntry(pinned, displayNameFor(pinned), providerFor(pinned));
    }

    // Prefer models from the currently selected provider (e.g. Google Gemini)
    // before falling back to other configured providers.
    if (activeProvider != null && result.length < 4) {
      final sameProviderModels =
          catalog.providers[activeProvider]?.models ?? const [];
      for (final model in sameProviderModels) {
        if (result.length >= 4) break;
        if (model.isLegacy || model.isDeprecated) continue;
        addEntry(
          model.id,
          model.displayName.isNotEmpty ? model.displayName : model.id,
          activeProvider,
        );
      }
    }

    for (final entry in catalog.providers.entries) {
      for (final model in entry.value.models) {
        if (result.length >= 4) break;
        if (model.isLegacy || model.isDeprecated) continue;
        addEntry(
          model.id,
          model.displayName.isNotEmpty ? model.displayName : model.id,
          entry.key,
        );
      }
      if (result.length >= 4) break;
    }

    return result;
  }

  @override
  Widget build(BuildContext context) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    final catalog = ref.watch(modelCatalogProvider);
    final caps = ref.watch(modelCapabilitiesProvider).valueOrNull ??
        const <String, ModelThinkingCapability>{};
    final thinkingLevels = ref.watch(thinkingLevelByModelProvider);

    final capability = resolveModelCapability(
      widget.selectedModel,
      caps,
      catalogProviders: catalog.providers,
    );
    final activeLevel =
        (thinkingLevels[widget.selectedModel] ?? capability.defaultLevel ?? '')
            .toLowerCase();

    return Container(
      constraints: BoxConstraints(
        maxHeight: MediaQuery.sizeOf(context).height * 0.82,
      ),
      decoration: BoxDecoration(
        color: const Color(0xFF1A1A1A),
        borderRadius: const BorderRadius.vertical(top: Radius.circular(24)),
        border: Border(top: BorderSide(color: ext.borderColorStrong)),
      ),
      child: SafeArea(
        top: false,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox(height: 10),
            Container(
              width: 36,
              height: 4,
              decoration: BoxDecoration(
                color: const Color(0xFF3E3E3E),
                borderRadius: BorderRadius.circular(2),
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 8, 12, 10),
              child: Row(
                children: [
                  IconButton(
                    icon: Icon(
                      _showAllModels ? Icons.arrow_back : Icons.close,
                      color: const Color(0xFFD4D4D8),
                      size: 20,
                    ),
                    onPressed: () {
                      if (_showAllModels) {
                        setState(() => _showAllModels = false);
                      } else {
                        Navigator.of(context).pop();
                      }
                    },
                  ),
                  Expanded(
                    child: Text(
                      _showAllModels ? 'All models' : 'Select model',
                      textAlign: TextAlign.center,
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 16,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                  const SizedBox(width: 48),
                ],
              ),
            ),
            if (!_showAllModels)
              Flexible(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      _buildQuickPickCard(context, ext, catalog),
                      if (capability.supportsReasoning &&
                          capability.levels.isNotEmpty) ...[
                        const SizedBox(height: 12),
                        _buildEffortCard(ext, capability, activeLevel),
                      ],
                      const SizedBox(height: 10),
                      _buildMoreModelsTile(ext),
                    ],
                  ),
                ),
              )
            else
              Flexible(
                child: _buildAllModelsView(context, ext, catalog),
              ),
          ],
        ),
      ),
    );
  }

  Widget _buildQuickPickCard(
    BuildContext context,
    AppThemeExtension ext,
    ModelCatalogState catalog,
  ) {
    final quickModels = _collectQuickModels(catalog);
    return Container(
      decoration: BoxDecoration(
        color: const Color(0xFF222222),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: ext.borderColor),
      ),
      child: Column(
        children: [
          for (int i = 0; i < quickModels.length; i++) ...[
            if (i > 0) Divider(height: 1, color: ext.borderColor),
            _ModelOptionRow(
              id: quickModels[i].id,
              display: quickModels[i].display,
              subtitle: _describeModel(
                quickModels[i].id,
                quickModels[i].provider,
              ),
              provider: quickModels[i].provider,
              isSelected: quickModels[i].id == widget.selectedModel,
              onTap: () {
                widget.onModelSelected(quickModels[i].id);
                Navigator.of(context).pop();
              },
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildEffortCard(
    AppThemeExtension ext,
    ModelThinkingCapability capability,
    String activeLevel,
  ) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFF222222),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: ext.borderColor),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              const Text(
                'Thinking effort',
                style: TextStyle(
                  color: Colors.white,
                  fontSize: 14,
                  fontWeight: FontWeight.w500,
                ),
              ),
              Text(
                _formatLevel(activeLevel),
                style: const TextStyle(
                  color: Color(0xFF9E9E9E),
                  fontSize: 13,
                  fontWeight: FontWeight.w500,
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final level in capability.levels)
                ChoiceChip(
                  label: Text(_formatLevel(level)),
                  selected: level.toLowerCase() == activeLevel,
                  onSelected: (_) {
                    ref
                        .read(thinkingLevelByModelProvider.notifier)
                        .setLevelForModel(widget.selectedModel, level);
                  },
                  selectedColor: const Color(0xFF333333),
                  backgroundColor: const Color(0xFF1A1A1A),
                  side: BorderSide(
                    color: level.toLowerCase() == activeLevel
                        ? const Color(0xFF60A5FA)
                        : ext.borderColor,
                  ),
                  labelStyle: TextStyle(
                    color: level.toLowerCase() == activeLevel
                        ? Colors.white
                        : const Color(0xFFB4B4B4),
                    fontSize: 12,
                    fontWeight: FontWeight.w500,
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildMoreModelsTile(AppThemeExtension ext) {
    return Material(
      color: const Color(0xFF222222),
      borderRadius: BorderRadius.circular(16),
      child: InkWell(
        onTap: () => setState(() => _showAllModels = true),
        borderRadius: BorderRadius.circular(16),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: ext.borderColor),
          ),
          child: const Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Text(
                'More models & providers',
                style: TextStyle(
                  color: Colors.white,
                  fontSize: 14,
                  fontWeight: FontWeight.w500,
                ),
              ),
              Icon(Icons.chevron_right, color: Color(0xFF9E9E9E), size: 20),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildAllModelsView(
    BuildContext context,
    AppThemeExtension ext,
    ModelCatalogState catalog,
  ) {
    final providers = catalog.providers.keys.toList()..sort();
    final q = _searchQuery.trim().toLowerCase();
    final items = <({String id, String display, String provider})>[];

    for (final p in providers) {
      if (_selectedProvider != 'all' && p != _selectedProvider) continue;
      final list = catalog.providers[p]?.models ?? const <CatalogModelEntry>[];
      for (final m in list) {
        if (q.isEmpty && (m.isLegacy || m.isDeprecated)) continue;
        if (q.isNotEmpty &&
            !m.id.toLowerCase().contains(q) &&
            !m.displayName.toLowerCase().contains(q)) {
          continue;
        }
        items.add((
          id: m.id,
          display: m.displayName.isNotEmpty ? m.displayName : m.id,
          provider: p,
        ));
      }
    }

    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16),
          child: TextField(
            controller: _searchController,
            onChanged: (v) => setState(() => _searchQuery = v),
            style: const TextStyle(color: Colors.white, fontSize: 14),
            decoration: InputDecoration(
              hintText: 'Search models...',
              hintStyle: const TextStyle(color: Color(0xFF737373)),
              prefixIcon:
                  const Icon(Icons.search, color: Color(0xFF737373), size: 18),
              filled: true,
              fillColor: const Color(0xFF242424),
              contentPadding: const EdgeInsets.symmetric(vertical: 10),
              border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(12),
                borderSide: BorderSide(color: ext.borderColor),
              ),
              enabledBorder: OutlineInputBorder(
                borderRadius: BorderRadius.circular(12),
                borderSide: BorderSide(color: ext.borderColor),
              ),
            ),
          ),
        ),
        const SizedBox(height: 10),
        SizedBox(
          height: 36,
          child: ListView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.symmetric(horizontal: 16),
            children: [
              _ProviderChip(
                label: 'All',
                selected: _selectedProvider == 'all',
                onTap: () => setState(() => _selectedProvider = 'all'),
              ),
              for (final p in providers) ...[
                const SizedBox(width: 8),
                _ProviderChip(
                  label: p,
                  selected: _selectedProvider == p,
                  onTap: () => setState(() => _selectedProvider = p),
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 10),
        Expanded(
          child: ListView.separated(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
            itemCount: items.length,
            separatorBuilder: (_, __) =>
                Divider(height: 1, color: ext.borderColor),
            itemBuilder: (ctx, idx) {
              final item = items[idx];
              return _ModelOptionRow(
                id: item.id,
                display: item.display,
                subtitle: item.provider,
                provider: item.provider,
                isSelected: item.id == widget.selectedModel,
                onTap: () {
                  widget.onModelSelected(item.id);
                  Navigator.of(context).pop();
                },
              );
            },
          ),
        ),
      ],
    );
  }
}

class _ModelOptionRow extends StatelessWidget {
  final String id;
  final String display;
  final String subtitle;
  final String provider;
  final bool isSelected;
  final VoidCallback onTap;

  const _ModelOptionRow({
    required this.id,
    required this.display,
    required this.subtitle,
    required this.provider,
    required this.isSelected,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 13),
        child: Row(
          children: [
            buildProviderIcon(provider),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    display,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 14.5,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    subtitle,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      color: Color(0xFF9E9E9E),
                      fontSize: 12,
                    ),
                  ),
                ],
              ),
            ),
            if (isSelected)
              const Icon(Icons.check_rounded,
                  color: Color(0xFF60A5FA), size: 20),
          ],
        ),
      ),
    );
  }
}

class _ProviderChip extends StatelessWidget {
  final String label;
  final bool selected;
  final VoidCallback onTap;

  const _ProviderChip({
    required this.label,
    required this.selected,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(16),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
        decoration: BoxDecoration(
          color: selected ? const Color(0xFF2F2F2F) : const Color(0xFF222222),
          borderRadius: BorderRadius.circular(16),
          border: Border.all(
            color: selected ? const Color(0xFF60A5FA) : const Color(0xFF333333),
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            color: selected ? Colors.white : const Color(0xFFB4B4B4),
            fontSize: 12,
            fontWeight: FontWeight.w500,
          ),
        ),
      ),
    );
  }
}
