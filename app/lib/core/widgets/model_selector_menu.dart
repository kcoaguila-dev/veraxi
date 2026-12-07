import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:veraxi_app/core/models/model_catalog_entry.dart';
import 'package:veraxi_app/core/providers/model_catalog_provider.dart';
import 'package:veraxi_app/core/providers/model_selection_provider.dart';
import 'package:veraxi_app/core/widgets/models/hoverable_model_row.dart';
import 'package:veraxi_app/features/chat/view_models/acp_runtime_view_model.dart';
import 'package:veraxi_app/features/chat/view_models/chat_view_model.dart';
import 'package:veraxi_app/features/chat/views/widgets/api_key_dialog.dart';
import 'package:veraxi_app/core/theme_extension.dart';
import 'package:veraxi_app/core/widgets/mobile_model_picker_sheet.dart';
import 'package:veraxi_app/core/widgets/provider_icon.dart';

class ModelSelectorMenu extends ConsumerStatefulWidget {
  final String selectedModel;
  final ValueChanged<String> onModelSelected;
  final List<String> pinnedModels;
  final ValueChanged<String>? onModelPinned;
  final ValueChanged<String>? onModelUnpinned;
  final Widget child;
  final bool? openUpward;

  const ModelSelectorMenu({
    super.key,
    required this.selectedModel,
    required this.onModelSelected,
    this.pinnedModels = const [],
    this.onModelPinned,
    this.onModelUnpinned,
    required this.child,
    this.openUpward,
  });

  @override
  ConsumerState<ModelSelectorMenu> createState() => _ModelSelectorMenuState();
}

class _ModelSelectorMenuState extends ConsumerState<ModelSelectorMenu> {
  final LayerLink _layerLink = LayerLink();
  OverlayEntry? _overlayEntry;
  OverlayEntry? _subMenuOverlayEntry;

  bool _isOpen = false;
  String? _hoveredProvider;
  final GlobalKey _providerListKey = GlobalKey();

  final TextEditingController _searchController = TextEditingController();

  String _mainSearchQuery = '';
  final TextEditingController _mainSearchController = TextEditingController();

  @override
  void dispose() {
    _searchController.dispose();
    _mainSearchController.dispose();
    _closeMenu();
    super.dispose();
  }

  void _toggleMenu() {
    if (_isOpen) {
      _closeMenu();
    } else {
      _openMenu();
    }
  }

  void _openMenu() {
    if (MediaQuery.sizeOf(context).width < 800) {
      showMobileModelPickerSheet(
        context: context,
        selectedModel: widget.selectedModel,
        pinnedModels: widget.pinnedModels,
        onModelSelected: widget.onModelSelected,
      );
      return;
    }
    if (_isOpen) return;
    _overlayEntry = _createOverlayEntry();
    Overlay.of(context).insert(_overlayEntry!);
    setState(() {
      _isOpen = true;
      _searchController.clear();
      _mainSearchQuery = '';
      _mainSearchController.clear();
    });
  }

  void _closeMenu() {
    if (!_isOpen) return;
    _closeSubMenu();
    _overlayEntry?.remove();
    _overlayEntry?.dispose();
    _overlayEntry = null;
    setState(() {
      _isOpen = false;
      _hoveredProvider = null;
    });
  }

  void _closeSubMenu() {
    _subMenuOverlayEntry?.remove();
    _subMenuOverlayEntry?.dispose();
    _subMenuOverlayEntry = null;
  }

  void _openSubMenu(String provider, List<String> models,
      {bool isSubscription = false}) {
    _closeMenu(); // close main menu
    if (isSubscription) {
      ref.read(acpRuntimeProvider.notifier).refreshStatus();
    }

    showDialog(
      context: context,
      builder: (context) {
        String searchQuery = '';
        bool showLegacy = false;
        final TextEditingController searchController = TextEditingController();
        final TextEditingController customModelController =
            TextEditingController();

        return Dialog(
          backgroundColor: Colors.transparent,
          insetPadding: EdgeInsets.all(24),
          child: StatefulBuilder(
            builder: (context, setStateDialog) {
              return Consumer(
                builder: (context, dialogRef, _) {
                  final catalogState = dialogRef.watch(modelCatalogProvider);
                  final providerKey = provider.toLowerCase();
                  final isRefreshing =
                      catalogState.refreshingProviders.contains(providerKey);

                  final List<CatalogModelEntry> entries = isSubscription
                      ? models
                          .map((id) => CatalogModelEntry(
                                id: id,
                                provider: providerKey,
                                displayName: id,
                              ))
                          .toList()
                      : catalogState.modelsForProvider(providerKey);

                  final legacyCount =
                      entries.where((e) => e.isLegacy || e.isDeprecated).length;
                  final query = searchQuery.trim().toLowerCase();
                  final filteredEntries = entries.where((e) {
                    if (query.isNotEmpty) {
                      return e.id.toLowerCase().contains(query) ||
                          e.displayName.toLowerCase().contains(query);
                    }
                    return showLegacy || (!e.isLegacy && !e.isDeprecated);
                  }).toList();

                  return Container(
                    width: 320,
                    constraints: const BoxConstraints(maxHeight: 500),
                    decoration: BoxDecoration(
                      color: Theme.of(context)
                          .extension<AppThemeExtension>()!
                          .sidebarBackground,
                      borderRadius: BorderRadius.circular(16),
                      border: Border.all(
                          color: Theme.of(context)
                              .extension<AppThemeExtension>()!
                              .borderColorStrong),
                      boxShadow: [
                        BoxShadow(
                          color: Colors.black.withValues(alpha: 0.5),
                          blurRadius: 16,
                          offset: const Offset(0, 8),
                        ),
                      ],
                    ),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        // Header
                        Padding(
                          padding: EdgeInsets.fromLTRB(16, 16, 12, 8),
                          child: Row(
                            children: [
                              Expanded(
                                child: Text(
                                  '$provider Models',
                                  style: TextStyle(
                                    color: Colors.white,
                                    fontSize: 16,
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                              ),
                              if (!isSubscription)
                                IconButton(
                                  tooltip: 'Refresh models from provider',
                                  icon: isRefreshing
                                      ? SizedBox(
                                          width: 16,
                                          height: 16,
                                          child: CircularProgressIndicator(
                                            strokeWidth: 2,
                                            color: Colors.white70,
                                          ),
                                        )
                                      : Icon(Icons.refresh,
                                          color: Colors.white70, size: 18),
                                  onPressed: isRefreshing
                                      ? null
                                      : () => dialogRef
                                          .read(modelCatalogProvider.notifier)
                                          .refreshProvider(providerKey,
                                              forceRefresh: true),
                                  padding: EdgeInsets.zero,
                                  constraints: const BoxConstraints(),
                                ),
                              SizedBox(width: 8),
                              IconButton(
                                icon: Icon(Icons.close,
                                    color: Colors.white54, size: 20),
                                onPressed: () => Navigator.of(context).pop(),
                                padding: EdgeInsets.zero,
                                constraints: const BoxConstraints(),
                              ),
                            ],
                          ),
                        ),
                        // Search box
                        Padding(
                          padding: EdgeInsets.symmetric(
                              horizontal: 16.0, vertical: 8.0),
                          child: SizedBox(
                            height: 36,
                            child: TextField(
                              controller: searchController,
                              autofocus: true,
                              cursorColor: Colors.white,
                              style:
                                  TextStyle(color: Colors.white, fontSize: 13),
                              decoration: InputDecoration(
                                hintText: 'Search $provider models...',
                                hintStyle: TextStyle(
                                    color: Theme.of(context)
                                        .extension<AppThemeExtension>()!
                                        .textTertiary,
                                    fontSize: 13),
                                contentPadding:
                                    EdgeInsets.symmetric(horizontal: 12),
                                border: OutlineInputBorder(
                                  borderRadius: BorderRadius.circular(8),
                                  borderSide: BorderSide(
                                      color: Theme.of(context)
                                          .extension<AppThemeExtension>()!
                                          .borderColorStrong),
                                ),
                                enabledBorder: OutlineInputBorder(
                                  borderRadius: BorderRadius.circular(8),
                                  borderSide: BorderSide(
                                      color: Theme.of(context)
                                          .extension<AppThemeExtension>()!
                                          .borderColorStrong),
                                ),
                                focusedBorder: OutlineInputBorder(
                                  borderRadius: BorderRadius.circular(8),
                                  borderSide:
                                      BorderSide(color: Color(0xFF555555)),
                                ),
                              ),
                              onChanged: (val) {
                                setStateDialog(() {
                                  searchQuery = val;
                                });
                              },
                            ),
                          ),
                        ),
                        if (filteredEntries.isEmpty)
                          Padding(
                            padding: EdgeInsets.all(16.0),
                            child: Text('No models found',
                                style: TextStyle(
                                    color: Theme.of(context)
                                        .extension<AppThemeExtension>()!
                                        .textTertiary,
                                    fontSize: 13)),
                          )
                        else
                          Flexible(
                            child: ListView.builder(
                              shrinkWrap: true,
                              padding: EdgeInsets.symmetric(
                                  horizontal: 12, vertical: 4),
                              itemCount: filteredEntries.length,
                              itemBuilder: (context, index) {
                                final entry = filteredEntries[index];
                                final model = entry.id;
                                final isSelected =
                                    widget.selectedModel == model;
                                final isPinned =
                                    widget.pinnedModels.contains(model);
                                return HoverableModelRow(
                                  model: model,
                                  entry: isSubscription ? null : entry,
                                  isSelected: isSelected,
                                  isPinned: isPinned,
                                  onTap: () {
                                    dialogRef
                                        .read(acpRuntimeProvider.notifier)
                                        .selectRuntime(isSubscription
                                            ? AgentRuntimeType.antigravityAcp
                                            : AgentRuntimeType.veraxi);
                                    if (!isSubscription) {
                                      dialogRef
                                          .read(modelSelectionProvider.notifier)
                                          .selectModel(model,
                                              provider: providerKey);
                                    }
                                    widget.onModelSelected(model);
                                    Navigator.of(context).pop();
                                  },
                                  onPinToggle: () {
                                    if (isPinned) {
                                      widget.onModelUnpinned?.call(model);
                                    } else {
                                      widget.onModelPinned?.call(model);
                                    }
                                    setStateDialog(() {});
                                  },
                                  onRemoveCustom: entry.isCustom
                                      ? () => dialogRef
                                          .read(modelCatalogProvider.notifier)
                                          .removeCustomModel(providerKey, model)
                                      : null,
                                );
                              },
                            ),
                          ),
                        if (!isSubscription && legacyCount > 0 && query.isEmpty)
                          Padding(
                            padding: const EdgeInsets.symmetric(
                                horizontal: 16, vertical: 4),
                            child: GestureDetector(
                              onTap: () => setStateDialog(
                                  () => showLegacy = !showLegacy),
                              behavior: HitTestBehavior.opaque,
                              child: Row(
                                mainAxisAlignment:
                                    MainAxisAlignment.spaceBetween,
                                children: [
                                  Text(
                                    'Show legacy ($legacyCount)',
                                    style: TextStyle(
                                      color: Theme.of(context)
                                          .extension<AppThemeExtension>()!
                                          .textTertiary,
                                      fontSize: 12,
                                    ),
                                  ),
                                  AnimatedContainer(
                                    duration: const Duration(milliseconds: 150),
                                    width: 30,
                                    height: 16,
                                    padding: const EdgeInsets.all(2),
                                    decoration: BoxDecoration(
                                      color: showLegacy
                                          ? Colors.white.withValues(alpha: 0.35)
                                          : Theme.of(context)
                                              .extension<AppThemeExtension>()!
                                              .surfaceHighlight,
                                      borderRadius: BorderRadius.circular(8),
                                      border: Border.all(
                                        color: Theme.of(context)
                                            .extension<AppThemeExtension>()!
                                            .borderColorStrong,
                                      ),
                                    ),
                                    child: Align(
                                      alignment: showLegacy
                                          ? Alignment.centerRight
                                          : Alignment.centerLeft,
                                      child: Container(
                                        width: 10,
                                        height: 10,
                                        decoration: BoxDecoration(
                                          color: showLegacy
                                              ? Colors.white
                                              : Theme.of(context)
                                                  .extension<
                                                      AppThemeExtension>()!
                                                  .textTertiary,
                                          shape: BoxShape.circle,
                                        ),
                                      ),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                        if (!isSubscription)
                          Padding(
                            padding: const EdgeInsets.fromLTRB(16, 4, 16, 12),
                            child: Row(
                              children: [
                                Expanded(
                                  child: SizedBox(
                                    height: 32,
                                    child: TextField(
                                      controller: customModelController,
                                      cursorColor: Colors.white,
                                      style: const TextStyle(
                                          color: Colors.white, fontSize: 12),
                                      decoration: InputDecoration(
                                        hintText: 'Add custom model ID...',
                                        hintStyle: TextStyle(
                                          color: Theme.of(context)
                                              .extension<AppThemeExtension>()!
                                              .textTertiary,
                                          fontSize: 12,
                                        ),
                                        contentPadding:
                                            const EdgeInsets.symmetric(
                                                horizontal: 10),
                                        border: OutlineInputBorder(
                                          borderRadius:
                                              BorderRadius.circular(8),
                                          borderSide: BorderSide(
                                              color: Theme.of(context)
                                                  .extension<
                                                      AppThemeExtension>()!
                                                  .borderColorStrong),
                                        ),
                                        enabledBorder: OutlineInputBorder(
                                          borderRadius:
                                              BorderRadius.circular(8),
                                          borderSide: BorderSide(
                                              color: Theme.of(context)
                                                  .extension<
                                                      AppThemeExtension>()!
                                                  .borderColorStrong),
                                        ),
                                        focusedBorder: OutlineInputBorder(
                                          borderRadius:
                                              BorderRadius.circular(8),
                                          borderSide: const BorderSide(
                                              color: Color(0xFF555555)),
                                        ),
                                      ),
                                    ),
                                  ),
                                ),
                                const SizedBox(width: 8),
                                TextButton(
                                  style: TextButton.styleFrom(
                                    foregroundColor: Colors.white70,
                                    padding: const EdgeInsets.symmetric(
                                        horizontal: 10, vertical: 6),
                                    minimumSize: const Size(0, 32),
                                    shape: RoundedRectangleBorder(
                                      borderRadius: BorderRadius.circular(8),
                                      side: BorderSide(
                                        color: Theme.of(context)
                                            .extension<AppThemeExtension>()!
                                            .borderColorStrong,
                                      ),
                                    ),
                                  ),
                                  onPressed: () async {
                                    final id =
                                        customModelController.text.trim();
                                    if (id.isEmpty) return;
                                    await dialogRef
                                        .read(modelCatalogProvider.notifier)
                                        .addCustomModel(providerKey, id);
                                    customModelController.clear();
                                  },
                                  child: const Text('Add',
                                      style: TextStyle(fontSize: 12)),
                                ),
                              ],
                            ),
                          )
                        else
                          SizedBox(height: 8),
                      ],
                    ),
                  );
                },
              );
            },
          ),
        );
      },
    );
  }

  bool _shouldOpenUpward(BuildContext context) {
    if (widget.openUpward != null) return widget.openUpward!;
    final renderObject = context.findRenderObject();
    if (renderObject is! RenderBox || !renderObject.hasSize) return false;
    final bottomY =
        renderObject.localToGlobal(Offset(0, renderObject.size.height)).dy;
    final viewportHeight = MediaQuery.sizeOf(context).height;
    return viewportHeight - bottomY < 320;
  }

  OverlayEntry _createOverlayEntry() {
    final openUpward = _shouldOpenUpward(context);
    return OverlayEntry(
      builder: (context) {
        return Consumer(
          builder: (context, ref, child) {
            final allProviderModels = ref.watch(providerModelsProvider);
            final acpState = ref.watch(acpRuntimeProvider);
            final antigravityModels = acpState.status.models;

            return Stack(
              children: [
                // Full screen transparent detector to close the menu
                Positioned.fill(
                  child: GestureDetector(
                    behavior: HitTestBehavior.opaque,
                    onTap: _closeMenu,
                    onPanStart: (_) => _closeMenu(),
                    child: Container(color: Colors.transparent),
                  ),
                ),
                CompositedTransformFollower(
                  link: _layerLink,
                  showWhenUnlinked: false,
                  targetAnchor:
                      openUpward ? Alignment.topLeft : Alignment.bottomLeft,
                  followerAnchor:
                      openUpward ? Alignment.bottomLeft : Alignment.topLeft,
                  offset: openUpward ? const Offset(0, -8) : const Offset(0, 8),
                  child: Material(
                    color: Colors.transparent,
                    child: Container(
                      width: 200,
                      constraints: const BoxConstraints(maxHeight: 500),
                      decoration: BoxDecoration(
                        color: Theme.of(context)
                            .extension<AppThemeExtension>()!
                            .sidebarBackground,
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(
                            color: Theme.of(context)
                                .extension<AppThemeExtension>()!
                                .borderColorStrong),
                        boxShadow: [
                          BoxShadow(
                            color: Colors.black.withValues(alpha: 0.5),
                            blurRadius: 16,
                            offset: const Offset(0, 8),
                          ),
                        ],
                      ),
                      child: Builder(
                        builder: (context) {
                          final flatModels = allProviderModels.values
                              .expand((m) => m)
                              .toList();
                          final filteredMain = flatModels
                              .where((m) => m
                                  .toLowerCase()
                                  .contains(_mainSearchQuery.toLowerCase()))
                              .toList();
                          final isSearching = _mainSearchQuery.isNotEmpty;

                          return Column(
                            mainAxisSize: MainAxisSize.min,
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              Padding(
                                padding: EdgeInsets.all(8.0),
                                child: SizedBox(
                                  height: 36,
                                  child: TextField(
                                    controller: _mainSearchController,
                                    cursorColor: Colors.white,
                                    style: TextStyle(
                                        color: Colors.white, fontSize: 13),
                                    decoration: InputDecoration(
                                      hintText: 'Search models...',
                                      hintStyle: TextStyle(
                                          color: Theme.of(context)
                                              .extension<AppThemeExtension>()!
                                              .textTertiary,
                                          fontSize: 13),
                                      contentPadding:
                                          EdgeInsets.symmetric(horizontal: 12),
                                      border: OutlineInputBorder(
                                        borderRadius: BorderRadius.circular(8),
                                        borderSide: BorderSide(
                                            color: Theme.of(context)
                                                .extension<AppThemeExtension>()!
                                                .borderColorStrong),
                                      ),
                                      enabledBorder: OutlineInputBorder(
                                        borderRadius: BorderRadius.circular(8),
                                        borderSide: BorderSide(
                                            color: Theme.of(context)
                                                .extension<AppThemeExtension>()!
                                                .borderColorStrong),
                                      ),
                                      focusedBorder: OutlineInputBorder(
                                        borderRadius: BorderRadius.circular(8),
                                        borderSide: BorderSide(
                                            color: Color(0xFF555555)),
                                      ),
                                    ),
                                    onChanged: (val) {
                                      _overlayEntry?.markNeedsBuild();
                                      _mainSearchQuery = val;
                                      if (val.isNotEmpty) {
                                        _closeSubMenu();
                                      }
                                    },
                                  ),
                                ),
                              ),
                              Flexible(
                                child: ListView(
                                  key: _providerListKey,
                                  shrinkWrap: true,
                                  padding: EdgeInsets.symmetric(
                                      horizontal: 4, vertical: 0),
                                  children: [
                                    if (isSearching) ...[
                                      if (filteredMain.isEmpty)
                                        Padding(
                                          padding: EdgeInsets.all(16.0),
                                          child: Text('No models found',
                                              style: TextStyle(
                                                  color: Theme.of(context)
                                                      .extension<
                                                          AppThemeExtension>()!
                                                      .textTertiary,
                                                  fontSize: 13)),
                                        )
                                      else
                                        for (final model in filteredMain)
                                          HoverableModelRow(
                                            model: model,
                                            isSelected:
                                                widget.selectedModel == model,
                                            isPinned: widget.pinnedModels
                                                .contains(model),
                                            onTap: () {
                                              widget.onModelSelected(model);
                                              _closeMenu();
                                            },
                                            onPinToggle: () {
                                              if (widget.pinnedModels
                                                  .contains(model)) {
                                                widget.onModelUnpinned
                                                    ?.call(model);
                                              } else {
                                                widget.onModelPinned
                                                    ?.call(model);
                                              }
                                              _overlayEntry?.markNeedsBuild();
                                            },
                                          ),
                                    ] else ...[
                                      if (widget.pinnedModels.isNotEmpty) ...[
                                        Padding(
                                          padding: EdgeInsets.symmetric(
                                              horizontal: 12, vertical: 4),
                                          child: Text('Pinned',
                                              style: TextStyle(
                                                  color: Color(0xFF6E6E6E),
                                                  fontSize: 11,
                                                  fontWeight: FontWeight.w600)),
                                        ),
                                        for (final pinned
                                            in widget.pinnedModels)
                                          HoverableModelRow(
                                            model: pinned,
                                            isSelected:
                                                widget.selectedModel == pinned,
                                            isPinned: true,
                                            onTap: () {
                                              widget.onModelSelected(pinned);
                                              _closeMenu();
                                            },
                                            onPinToggle: () {
                                              widget.onModelUnpinned
                                                  ?.call(pinned);
                                              _overlayEntry?.markNeedsBuild();
                                            },
                                          ),
                                        Padding(
                                          padding:
                                              EdgeInsets.symmetric(vertical: 4),
                                          child: Divider(
                                              color: Theme.of(context)
                                                  .extension<
                                                      AppThemeExtension>()!
                                                  .borderColor,
                                              height: 1),
                                        ),
                                      ],
                                      if (ref
                                          .read(acpRuntimeProvider.notifier)
                                          .isPlatformSupported) ...[
                                        const Padding(
                                          padding: EdgeInsets.symmetric(
                                              horizontal: 12, vertical: 4),
                                          child: Text('Subscription',
                                              style: TextStyle(
                                                  color: Color(0xFF6E6E6E),
                                                  fontSize: 11,
                                                  fontWeight: FontWeight.w600)),
                                        ),
                                        HoverableProviderRow(
                                          provider: 'Antigravity',
                                          isHovered:
                                              _hoveredProvider == 'Antigravity',
                                          onEnter: (layerLink) {},
                                          onTap: (layerLink) {
                                            _openSubMenu(
                                              'Antigravity',
                                              antigravityModels,
                                              isSubscription: true,
                                            );
                                          },
                                          onSettingsTap: () {
                                            _openSubMenu(
                                              'Antigravity',
                                              antigravityModels,
                                              isSubscription: true,
                                            );
                                          },
                                        ),
                                        Padding(
                                          padding: const EdgeInsets.symmetric(
                                              vertical: 4),
                                          child: Divider(
                                              color: Theme.of(context)
                                                  .extension<
                                                      AppThemeExtension>()!
                                                  .borderColor,
                                              height: 1),
                                        ),
                                      ],
                                      if (allProviderModels.isNotEmpty) ...[
                                        Padding(
                                          padding: EdgeInsets.symmetric(
                                              horizontal: 12, vertical: 4),
                                          child: Text('Providers',
                                              style: TextStyle(
                                                  color: Color(0xFF6E6E6E),
                                                  fontSize: 11,
                                                  fontWeight: FontWeight.w600)),
                                        ),
                                      ],
                                      for (final providerEntry
                                          in allProviderModels.entries)
                                        HoverableProviderRow(
                                          provider: providerEntry.key,
                                          isHovered: _hoveredProvider ==
                                              providerEntry.key,
                                          onEnter: (layerLink) {
                                            // No longer open submenu on hover, wait for tap on mobile/desktop
                                          },
                                          onTap: (layerLink) {
                                            _openSubMenu(providerEntry.key,
                                                providerEntry.value);
                                          },
                                          onSettingsTap: () {
                                            _closeMenu();
                                            showDialog(
                                              context: context,
                                              builder: (context) =>
                                                  ApiKeyDialog(
                                                      providerName:
                                                          providerEntry.key,
                                                      onModelSaved: widget
                                                          .onModelSelected),
                                            );
                                          },
                                        )
                                    ],
                                  ],
                                ),
                              ),
                            ],
                          );
                        },
                      ),
                    ),
                  ),
                ),
              ],
            );
          },
        );
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    return CompositedTransformTarget(
      link: _layerLink,
      child: GestureDetector(
        onTap: _toggleMenu,
        child: widget.child,
      ),
    );
  }
}

// ---------------------------------------------------------
// Custom Hover Rows for precise styling
// ---------------------------------------------------------

class HoverableProviderRow extends StatefulWidget {
  final String provider;
  final bool isHovered;
  final ValueChanged<LayerLink> onEnter;
  final ValueChanged<LayerLink> onTap;
  final VoidCallback onSettingsTap;

  const HoverableProviderRow({
    required this.provider,
    required this.isHovered,
    required this.onEnter,
    required this.onTap,
    required this.onSettingsTap,
  });

  @override
  State<HoverableProviderRow> createState() => HoverableProviderRowState();
}

class HoverableProviderRowState extends State<HoverableProviderRow> {
  bool _isLocalHover = false;
  bool _isSettingsHovered = false;
  final LayerLink _layerLink = LayerLink();

  @override
  Widget build(BuildContext context) {
    final active = widget.isHovered || _isLocalHover;

    return CompositedTransformTarget(
      link: _layerLink,
      child: MouseRegion(
        onEnter: (_) {
          setState(() => _isLocalHover = true);
          widget.onEnter(_layerLink);
        },
        onExit: (_) => setState(() => _isLocalHover = false),
        child: GestureDetector(
          onTap: () => widget.onTap(_layerLink),
          behavior: HitTestBehavior.opaque,
          child: Container(
            height: 38,
            margin: EdgeInsets.only(bottom: 2),
            decoration: BoxDecoration(
              color: active
                  ? Theme.of(context)
                      .extension<AppThemeExtension>()!
                      .surfaceHighlight
                  : Colors.transparent,
              borderRadius: BorderRadius.circular(8),
            ),
            child: Row(
              children: [
                SizedBox(width: 12),
                buildProviderIcon(widget.provider),
                SizedBox(width: 12),
                Expanded(
                  child: Text(
                    widget.provider,
                    style: TextStyle(
                      color: active ? Colors.white : const Color(0xFFD1D1D1),
                      fontSize: 13,
                      fontWeight: active ? FontWeight.w500 : FontWeight.normal,
                    ),
                  ),
                ),
                MouseRegion(
                  onEnter: (_) => setState(() => _isSettingsHovered = true),
                  onExit: (_) => setState(() => _isSettingsHovered = false),
                  child: GestureDetector(
                    onTap: widget.onSettingsTap,
                    behavior: HitTestBehavior.opaque,
                    child: AnimatedContainer(
                      duration: const Duration(milliseconds: 150),
                      padding: EdgeInsets.symmetric(horizontal: 6, vertical: 4),
                      decoration: BoxDecoration(
                        color: _isSettingsHovered
                            ? const Color(0xFF444444)
                            : Colors.transparent,
                        borderRadius: BorderRadius.circular(4),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(Icons.settings_outlined,
                              size: 15,
                              color: _isSettingsHovered
                                  ? Colors.white
                                  : Theme.of(context)
                                      .extension<AppThemeExtension>()!
                                      .iconColor),
                          if (_isSettingsHovered) ...[
                            SizedBox(width: 4),
                            Text('Set API Key',
                                style: TextStyle(
                                    color: Colors.white, fontSize: 11)),
                          ]
                        ],
                      ),
                    ),
                  ),
                ),
                Icon(Icons.chevron_right,
                    size: 16,
                    color: active
                        ? Colors.white
                        : Theme.of(context)
                            .extension<AppThemeExtension>()!
                            .textTertiary),
                SizedBox(width: 8),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
