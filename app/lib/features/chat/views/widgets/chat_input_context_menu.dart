// ignore_for_file: invalid_use_of_protected_member
part of 'chat_input.dart';

extension _ChatInputContextMenu on _ChatInputState {
  Widget _buildAddContextMenu() {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    final isMobile = MediaQuery.sizeOf(context).width < 600;
    final menuStyle = MenuStyle(
      backgroundColor: WidgetStatePropertyAll(ext.sidebarBackground),
      elevation: const WidgetStatePropertyAll(10),
      shape: WidgetStatePropertyAll(RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(color: ext.borderColorStrong),
      )),
      padding: const WidgetStatePropertyAll(EdgeInsets.symmetric(vertical: 6)),
    );
    return MenuAnchor(
      style: menuStyle,
      alignmentOffset: const Offset(0, 8),
      builder: (context, controller, child) {
        return Tooltip(
          message: 'Add context',
          child: InkWell(
            borderRadius: BorderRadius.circular(8),
            onTap: widget.isLoading
                ? null
                : () {
                    if (isMobile) {
                      _showMobileAddContextSheet();
                      return;
                    }
                    if (controller.isOpen) {
                      controller.close();
                    } else {
                      controller.open();
                    }
                  },
            child: Container(
              width: 30,
              height: 30,
              decoration: BoxDecoration(
                color: ext.borderColor.withValues(alpha: 0.45),
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: ext.borderColorStrong),
              ),
              child: Icon(Icons.add, color: ext.iconColor, size: 18),
            ),
          ),
        );
      },
      menuChildren: [
        _buildAddContextItem(
          icon: Icons.attach_file,
          label: 'Add files or photos',
          trailingHint: '⌘U',
          onPressed: _pickFiles,
        ),
        _buildAddContextItem(
          icon: Icons.description_outlined,
          label: 'Paste text',
          trailingHint: 'Snippet',
          onPressed: _showPasteTextDialog,
        ),
        const Divider(height: 8),
        _buildSkillsSubmenu(menuStyle),
        _buildConnectorsSubmenu(menuStyle),
        const Divider(height: 8),
        _buildWebAddContextSubmenu(menuStyle),
        _buildSandboxAddContextItem(),
      ],
    );
  }

  SandboxToggleState? _readSandboxState() {
    try {
      final container = ProviderScope.containerOf(context);
      final state = container.read(sandboxToggleViewModelProvider);
      return state.loaded ? state : null;
    } catch (_) {
      return null;
    }
  }

  Widget _buildSandboxAddContextItem() {
    final sandboxState = _readSandboxState();
    final isActive = sandboxState?.enabled ?? false;
    void toggleSandbox() {
      try {
        ProviderScope.containerOf(context)
            .read(sandboxToggleViewModelProvider.notifier)
            .toggle();
        setState(() {});
      } catch (_) {}
    }

    return _buildAddContextItem(
      icon: Icons.code_rounded,
      label: 'Sandbox',
      checked: isActive,
      closeOnActivate: false,
      onPressed: sandboxState == null ? null : toggleSandbox,
    );
  }

  Widget _buildSkillsSubmenu(MenuStyle menuStyle) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    return SubmenuButton(
      menuStyle: menuStyle,
      menuChildren: [
        if (_configuredSkills.isEmpty)
          MenuItemButton(
            onPressed: () => _insertTriggerSigil(r'$'),
            child: SizedBox(
              width: 200,
              child: Text(
                'No skills configured — insert \$',
                style: TextStyle(color: ext.textTertiary, fontSize: 12.5),
              ),
            ),
          )
        else
          ..._configuredSkills.map(
            (skill) => MenuItemButton(
              onPressed: () => _insertTriggerSigil('\$${skill.name} '),
              child: SizedBox(
                width: 210,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      skill.name,
                      style: TextStyle(
                        color: Theme.of(context).colorScheme.onSurface,
                        fontSize: 13,
                        fontWeight: FontWeight.w500,
                      ),
                      overflow: TextOverflow.ellipsis,
                    ),
                    if (skill.description.isNotEmpty)
                      Text(
                        skill.description,
                        style: TextStyle(color: ext.textTertiary, fontSize: 11),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                  ],
                ),
              ),
            ),
          ),
      ],
      child: SizedBox(
        width: 186,
        child: Row(
          children: [
            Icon(Icons.bolt_outlined, color: ext.iconColor, size: 16),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                'Skills',
                style: TextStyle(
                  color: Theme.of(context).colorScheme.onSurface,
                  fontSize: 13,
                  fontWeight: FontWeight.w500,
                ),
              ),
            ),
            Text(
              r'$',
              style: TextStyle(
                color: ext.textTertiary,
                fontSize: 11.5,
                fontWeight: FontWeight.w500,
              ),
            ),
          ],
        ),
      ),
    );
  }

  IntegrationChipsState? _readIntegrationState() {
    try {
      final container = ProviderScope.containerOf(context);
      final state = container.read(integrationChipsViewModelProvider);
      return (state.loaded && state.integrations.isNotEmpty) ? state : null;
    } catch (_) {
      return null;
    }
  }

  Widget _buildConnectorsSubmenu(MenuStyle menuStyle) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    final integrationState = _readIntegrationState();
    return SubmenuButton(
      menuStyle: menuStyle,
      menuChildren: [
        if (integrationState != null)
          ...integrationState.integrations.map((item) {
            final selected = integrationState.isSelected(item);
            void toggleConnector() {
              ProviderScope.containerOf(context)
                  .read(integrationChipsViewModelProvider.notifier)
                  .toggle(item);
              setState(() {});
            }

            return _buildAddContextItem(
              icon: Icons.extension_outlined,
              leading: buildConnectorIcon(
                item.displayName,
                color: selected ? const Color(0xFF60A5FA) : ext.iconColor,
              ),
              label: item.displayName,
              checked: selected,
              closeOnActivate: false,
              onPressed: toggleConnector,
            );
          }),
        if (integrationState != null) const Divider(height: 8),
        MenuItemButton(
          onPressed: () => context.go('/admin'),
          child: SizedBox(
            width: 210,
            child: Row(
              children: [
                Icon(Icons.more_horiz, color: ext.iconColor, size: 16),
                const SizedBox(width: 10),
                Expanded(
                  child: Text(
                    integrationState == null
                        ? 'Set up connectors'
                        : 'Manage connectors',
                    style: const TextStyle(
                      color: Color(0xFF60A5FA),
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
      child: SizedBox(
        width: 186,
        child: Row(
          children: [
            Icon(Icons.grid_view_rounded, color: ext.iconColor, size: 16),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                'Connectors',
                style: TextStyle(
                  color: Theme.of(context).colorScheme.onSurface,
                  fontSize: 13,
                  fontWeight: FontWeight.w500,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _openWebSearchSettings() async {
    await showDialog(
      context: context,
      builder: (_) => const WebSearchDialog(),
    );
    _loadToolSettings();
  }

  Widget _buildWebAddContextSubmenu(MenuStyle menuStyle) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    const activeBlue = Color(0xFF60A5FA);
    return SubmenuButton(
      menuStyle: menuStyle,
      menuChildren: [
        _buildAddContextItem(
          icon: Icons.language,
          label: 'Enable Web & Browser',
          checked: _webSearchActive,
          closeOnActivate: false,
          onPressed: () => _togglePin('web_search', _webSearchPinned),
        ),
        _buildAddContextItem(
          icon: Icons.tune,
          label: 'Search settings...',
          onPressed: _openWebSearchSettings,
        ),
      ],
      child: SizedBox(
        width: 186,
        child: Row(
          children: [
            Icon(
              Icons.language,
              color: _webSearchActive ? activeBlue : ext.iconColor,
              size: 16,
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                'Web & Browser',
                style: TextStyle(
                  color: Theme.of(context).colorScheme.onSurface,
                  fontSize: 13,
                  fontWeight: FontWeight.w500,
                ),
              ),
            ),
            if (_webSearchActive)
              const Icon(Icons.check, color: activeBlue, size: 15),
          ],
        ),
      ),
    );
  }

  void _showMobileAddContextSheet() {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    var page = _MobileSheetPage.main;
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: ext.sidebarBackground,
      isScrollControlled: true,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (sheetCtx) {
        return StatefulBuilder(
          builder: (sheetCtx, setSheetState) {
            void navigate(_MobileSheetPage next) =>
                setSheetState(() => page = next);
            void closeSheet() => Navigator.of(sheetCtx).pop();

            return SafeArea(
              top: false,
              child: Padding(
                padding: const EdgeInsets.only(top: 10, bottom: 12),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Container(
                      width: 40,
                      height: 4,
                      margin: const EdgeInsets.only(bottom: 10),
                      decoration: BoxDecoration(
                        color: ext.borderColorStrong,
                        borderRadius: BorderRadius.circular(2),
                      ),
                    ),
                    AnimatedSwitcher(
                      duration: const Duration(milliseconds: 180),
                      child: switch (page) {
                        _MobileSheetPage.main => _buildMobileMainPage(
                            sheetCtx,
                            setSheetState,
                            navigate,
                            closeSheet,
                          ),
                        _MobileSheetPage.skills => _buildMobileSkillsPage(
                            navigate,
                            closeSheet,
                          ),
                        _MobileSheetPage.connectors =>
                          _buildMobileConnectorsPage(
                            setSheetState,
                            navigate,
                            closeSheet,
                          ),
                        _MobileSheetPage.web => _buildMobileWebPage(
                            setSheetState,
                            navigate,
                            closeSheet,
                          ),
                      },
                    ),
                  ],
                ),
              ),
            );
          },
        );
      },
    );
  }
}
