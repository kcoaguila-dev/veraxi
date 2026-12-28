// ignore_for_file: invalid_use_of_protected_member
part of 'chat_input.dart';

extension _ChatInputMobileSheet on _ChatInputState {
  Widget _buildMobileSheetHeader(String title, VoidCallback onBack) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    return InkWell(
      onTap: onBack,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
        child: Row(
          children: [
            Icon(Icons.arrow_back, size: 18, color: ext.iconColor),
            const SizedBox(width: 10),
            Text(
              title,
              style: TextStyle(
                color: Theme.of(context).colorScheme.onSurface,
                fontSize: 15,
                fontWeight: FontWeight.w600,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildMobileMainPage(
    BuildContext sheetCtx,
    StateSetter setSheetState,
    ValueChanged<_MobileSheetPage> navigate,
    VoidCallback closeSheet,
  ) {
    final sandboxState = _readSandboxState();
    final sandboxActive = sandboxState?.enabled ?? false;
    return Column(
      key: const ValueKey('mobile_main'),
      mainAxisSize: MainAxisSize.min,
      children: [
        _buildMobileSheetRow(
          icon: Icons.attach_file,
          label: 'Add files or photos',
          onTap: () {
            closeSheet();
            _pickFiles();
          },
        ),
        _buildMobileSheetRow(
          icon: Icons.description_outlined,
          label: 'Paste text',
          trailingText: 'Snippet',
          onTap: () {
            closeSheet();
            _showPasteTextDialog();
          },
        ),
        const Divider(height: 12),
        _buildMobileSheetRow(
          icon: Icons.bolt_outlined,
          label: 'Skills',
          hasSubmenu: true,
          onTap: () => navigate(_MobileSheetPage.skills),
        ),
        _buildMobileSheetRow(
          icon: Icons.grid_view_rounded,
          label: 'Connectors',
          hasSubmenu: true,
          onTap: () => navigate(_MobileSheetPage.connectors),
        ),
        _buildMobileSheetRow(
          icon: Icons.language,
          label: 'Web & Browser',
          checked: _webSearchActive,
          hasSubmenu: true,
          onTap: () => navigate(_MobileSheetPage.web),
        ),
        const Divider(height: 12),
        _buildMobileSheetRow(
          icon: Icons.code_rounded,
          label: 'Sandbox',
          checked: sandboxActive,
          onTap: sandboxState == null
              ? null
              : () {
                  try {
                    ProviderScope.containerOf(context)
                        .read(sandboxToggleViewModelProvider.notifier)
                        .toggle();
                    setState(() {});
                    setSheetState(() {});
                  } catch (_) {}
                },
        ),
      ],
    );
  }

  Widget _buildMobileSkillsPage(
    ValueChanged<_MobileSheetPage> navigate,
    VoidCallback closeSheet,
  ) {
    return Column(
      key: const ValueKey('mobile_skills'),
      mainAxisSize: MainAxisSize.min,
      children: [
        _buildMobileSheetHeader(
            'Skills', () => navigate(_MobileSheetPage.main)),
        const Divider(height: 8),
        if (_configuredSkills.isEmpty)
          _buildMobileSheetRow(
            icon: Icons.bolt_outlined,
            label: 'Insert \$ skill trigger',
            onTap: () {
              closeSheet();
              _insertTriggerSigil(r'$');
            },
          )
        else
          ..._configuredSkills.map(
            (skill) => _buildMobileSheetRow(
              icon: Icons.bolt_outlined,
              label: skill.name,
              onTap: () {
                closeSheet();
                _insertTriggerSigil('\$${skill.name} ');
              },
            ),
          ),
      ],
    );
  }

  Widget _buildMobileConnectorsPage(
    StateSetter setSheetState,
    ValueChanged<_MobileSheetPage> navigate,
    VoidCallback closeSheet,
  ) {
    final integrationState = _readIntegrationState();
    return Column(
      key: const ValueKey('mobile_connectors'),
      mainAxisSize: MainAxisSize.min,
      children: [
        _buildMobileSheetHeader(
            'Connectors', () => navigate(_MobileSheetPage.main)),
        const Divider(height: 8),
        if (integrationState != null)
          ...integrationState.integrations.map((item) {
            final selected = integrationState.isSelected(item);
            final ext = Theme.of(context).extension<AppThemeExtension>()!;
            return _buildMobileSheetRow(
              icon: Icons.extension_outlined,
              leading: buildConnectorIcon(
                item.displayName,
                color: selected ? const Color(0xFF60A5FA) : ext.iconColor,
                size: 18,
              ),
              label: item.displayName,
              checked: selected,
              onTap: () {
                ProviderScope.containerOf(context)
                    .read(integrationChipsViewModelProvider.notifier)
                    .toggle(item);
                setState(() {});
                setSheetState(() {});
              },
            );
          }),
        _buildMobileSheetRow(
          icon: Icons.more_horiz,
          label: integrationState == null
              ? 'Set up connectors'
              : 'Manage connectors',
          onTap: () {
            closeSheet();
            context.go('/admin');
          },
        ),
      ],
    );
  }

  Widget _buildMobileWebPage(
    StateSetter setSheetState,
    ValueChanged<_MobileSheetPage> navigate,
    VoidCallback closeSheet,
  ) {
    return Column(
      key: const ValueKey('mobile_web'),
      mainAxisSize: MainAxisSize.min,
      children: [
        _buildMobileSheetHeader(
            'Web & Browser', () => navigate(_MobileSheetPage.main)),
        const Divider(height: 8),
        _buildMobileSheetRow(
          icon: Icons.language,
          label: 'Enable Web & Browser',
          checked: _webSearchActive,
          onTap: () async {
            await _togglePin('web_search', _webSearchPinned);
            if (mounted) setSheetState(() {});
          },
        ),
        _buildMobileSheetRow(
          icon: Icons.tune,
          label: 'Search settings...',
          onTap: () {
            closeSheet();
            _openWebSearchSettings();
          },
        ),
      ],
    );
  }

  Widget _buildMobileSheetRow({
    required IconData icon,
    required String label,
    required VoidCallback? onTap,
    Widget? leading,
    bool checked = false,
    bool hasSubmenu = false,
    String? trailingText,
  }) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    const activeBlue = Color(0xFF60A5FA);
    return InkWell(
      onTap: onTap,
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 48),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 12),
          child: Row(
            children: [
              leading ??
                  Icon(icon,
                      color: checked ? activeBlue : ext.iconColor, size: 18),
              const SizedBox(width: 14),
              Expanded(
                child: Text(
                  label,
                  style: TextStyle(
                    color: Theme.of(context).colorScheme.onSurface,
                    fontSize: 15,
                    fontWeight: FontWeight.w500,
                  ),
                ),
              ),
              if (checked) ...[
                const Icon(Icons.check, color: activeBlue, size: 18),
                if (hasSubmenu) const SizedBox(width: 6),
              ],
              if (hasSubmenu)
                Icon(Icons.chevron_right, color: ext.textTertiary, size: 18)
              else if (!checked && trailingText != null)
                Text(
                  trailingText,
                  style: TextStyle(color: ext.textTertiary, fontSize: 13),
                ),
            ],
          ),
        ),
      ),
    );
  }
}
