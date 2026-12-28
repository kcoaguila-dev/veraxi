// ignore_for_file: invalid_use_of_protected_member
part of 'chat_input.dart';

extension _ChatInputToolChips on _ChatInputState {
  Widget _buildAddContextItem({
    required IconData icon,
    required String label,
    required VoidCallback? onPressed,
    Widget? leading,
    String? keycap,
    String? trailingHint,
    bool trailingAccent = false,
    bool checked = false,
    bool closeOnActivate = true,
  }) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    const activeBlue = Color(0xFF60A5FA);
    return MenuItemButton(
      closeOnActivate: closeOnActivate,
      onPressed: onPressed,
      child: SizedBox(
        width: 210,
        child: Row(
          children: [
            leading ??
                Icon(
                  icon,
                  color: checked ? activeBlue : ext.iconColor,
                  size: 16,
                ),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                label,
                style: TextStyle(
                  color: Theme.of(context).colorScheme.onSurface,
                  fontSize: 13,
                  fontWeight: FontWeight.w500,
                ),
              ),
            ),
            if (checked)
              const Icon(Icons.check, color: activeBlue, size: 16)
            else if (keycap != null)
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                decoration: BoxDecoration(
                  color: ext.cardBackground,
                  borderRadius: BorderRadius.circular(5),
                  border: Border.all(color: ext.borderColorStrong),
                ),
                child: Text(
                  keycap,
                  style: TextStyle(
                    color: ext.textTertiary,
                    fontSize: 11,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              )
            else if (trailingHint != null)
              Text(
                trailingHint,
                style: TextStyle(
                  color: trailingAccent
                      ? const Color(0xFF60A5FA)
                      : ext.textTertiary,
                  fontSize: 11.5,
                  fontWeight:
                      trailingAccent ? FontWeight.w600 : FontWeight.w400,
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _buildToolItem(String value, String text, IconData icon,
      {bool isActive = false, bool isPinned = false, String? subtitle}) {
    return MenuItemButton(
      style: const ButtonStyle(
          padding:
              WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 10))),
      onPressed: () => _toggleActive(value, isActive),
      child: Container(
        width: 185,
        height: subtitle != null ? 44 : 38,
        padding: EdgeInsets.zero,
        child: Row(
          children: [
            Icon(icon,
                color: isActive
                    ? Theme.of(context).colorScheme.secondary
                    : Theme.of(context)
                        .extension<AppThemeExtension>()!
                        .iconColor,
                size: 14),
            SizedBox(width: 8),
            Expanded(
              child: subtitle == null
                  ? Text(text,
                      style: TextStyle(
                          color: Color(0xFFE0E0E0),
                          fontSize: 13,
                          fontWeight: FontWeight.w400),
                      overflow: TextOverflow.ellipsis)
                  : Column(
                      mainAxisAlignment: MainAxisAlignment.center,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(text,
                            style: TextStyle(
                                color: Color(0xFFE0E0E0),
                                fontSize: 13,
                                fontWeight: FontWeight.w400),
                            overflow: TextOverflow.ellipsis),
                        Text(subtitle,
                            style: const TextStyle(
                                color: Color(0xFF8C8C8C),
                                fontSize: 10.5,
                                fontWeight: FontWeight.w400),
                            overflow: TextOverflow.ellipsis),
                      ],
                    ),
            ),
            GestureDetector(
              onTap: () => _togglePin(value, isPinned),
              child: Padding(
                padding: EdgeInsets.all(4.0),
                child: Icon(isPinned ? LucideIcons.pinOff : LucideIcons.pin,
                    color: isPinned
                        ? Theme.of(context).colorScheme.secondary
                        : const Color(0xFF6E6E6E),
                    size: 14),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildWebSearchItem({bool isActive = false, bool isPinned = false}) {
    return SubmenuButton(
      style: const ButtonStyle(
          padding:
              WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 10))),
      menuStyle: MenuStyle(
        backgroundColor: WidgetStatePropertyAll(Theme.of(context)
            .extension<AppThemeExtension>()!
            .sidebarBackground),
        shape: WidgetStatePropertyAll(RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(12),
          side: BorderSide(
              color: Theme.of(context)
                  .extension<AppThemeExtension>()!
                  .borderColor),
        )),
      ),
      menuChildren: [
        MenuItemButton(
          style: const ButtonStyle(
              padding: WidgetStatePropertyAll(EdgeInsets.zero)),
          onPressed: () {
            _toggleHighAccuracy(_highAccuracyEnabled);
          },
          child: Container(
            width: 165,
            padding: EdgeInsets.only(left: 14, right: 10, top: 4, bottom: 4),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text('High-Accuracy',
                    style: TextStyle(
                        color: Color(0xFFE0E0E0),
                        fontSize: 13,
                        fontWeight: FontWeight.w400)),
                Transform.scale(
                  scale: 0.6,
                  child: Switch(
                    value: _highAccuracyEnabled,
                    activeThumbColor: Theme.of(context).colorScheme.secondary,
                    activeTrackColor: Theme.of(context)
                        .colorScheme
                        .secondary
                        .withValues(alpha: 0.3),
                    inactiveThumbColor: Theme.of(context)
                        .extension<AppThemeExtension>()!
                        .iconColor,
                    inactiveTrackColor: Theme.of(context)
                        .extension<AppThemeExtension>()!
                        .borderColor,
                    onChanged: (val) {
                      _toggleHighAccuracy(!val);
                    },
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
      child: Container(
        width: 155,
        height: 38,
        padding: EdgeInsets.zero,
        child: Row(
          children: [
            Icon(Icons.language,
                color: isActive
                    ? Theme.of(context).colorScheme.secondary
                    : Theme.of(context)
                        .extension<AppThemeExtension>()!
                        .iconColor,
                size: 14),
            SizedBox(width: 8),
            const Expanded(
              child: Text('Web Search',
                  style: TextStyle(
                      color: Color(0xFFE0E0E0),
                      fontSize: 13,
                      fontWeight: FontWeight.w400),
                  overflow: TextOverflow.ellipsis),
            ),
            GestureDetector(
              onTap: () async {
                Navigator.of(context).popUntil((route) => route.isFirst);
                await showDialog(
                  context: context,
                  builder: (context) => const WebSearchDialog(),
                );
                _loadToolSettings();
              },
              child: Padding(
                padding: EdgeInsets.all(4.0),
                child: Icon(Icons.settings_outlined,
                    color: Color(0xFF6E6E6E), size: 14),
              ),
            ),
            SizedBox(width: 4),
            GestureDetector(
              onTap: () => _togglePin('web_search', isPinned),
              child: Padding(
                padding: EdgeInsets.all(4.0),
                child: Icon(isPinned ? LucideIcons.pinOff : LucideIcons.pin,
                    color: isPinned
                        ? Theme.of(context).colorScheme.secondary
                        : const Color(0xFF6E6E6E),
                    size: 14),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildSkillsItem({bool isActive = false, bool isPinned = false}) {
    return MenuItemButton(
      style: const ButtonStyle(
          padding:
              WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 10))),
      onPressed: () => _toggleActive('skills', isActive),
      child: Container(
        width: 155,
        height: 38,
        padding: EdgeInsets.zero,
        child: Row(
          children: [
            Icon(Icons.extension_outlined,
                color: isActive
                    ? Theme.of(context).colorScheme.secondary
                    : Theme.of(context)
                        .extension<AppThemeExtension>()!
                        .iconColor,
                size: 14),
            SizedBox(width: 8),
            const Expanded(
              child: Text('Skills',
                  style: TextStyle(
                      color: Color(0xFFE0E0E0),
                      fontSize: 13,
                      fontWeight: FontWeight.w400),
                  overflow: TextOverflow.ellipsis),
            ),
            GestureDetector(
              onTap: () {
                Navigator.of(context).popUntil((route) => route.isFirst);
                context.go('/admin');
              },
              child: Padding(
                padding: EdgeInsets.all(4.0),
                child: Icon(Icons.settings_outlined,
                    color: Color(0xFF6E6E6E), size: 14),
              ),
            ),
            SizedBox(width: 4),
            GestureDetector(
              onTap: () => _togglePin('skills', isPinned),
              child: Padding(
                padding: EdgeInsets.all(4.0),
                child: Icon(isPinned ? LucideIcons.pinOff : LucideIcons.pin,
                    color: isPinned
                        ? Theme.of(context).colorScheme.secondary
                        : const Color(0xFF6E6E6E),
                    size: 14),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildActiveToolChip(String label, IconData icon, VoidCallback onTap,
      {bool isActive = true, bool isToggle = false, String? badge}) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        margin: EdgeInsets.only(right: 8),
        padding: EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        decoration: BoxDecoration(
          color: (isToggle && isActive)
              ? Theme.of(context).colorScheme.secondary.withValues(alpha: 0.1)
              : Theme.of(context).extension<AppThemeExtension>()!.borderColor,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(
              color: (isToggle && isActive)
                  ? Theme.of(context)
                      .colorScheme
                      .secondary
                      .withValues(alpha: 0.3)
                  : const Color(0xFF3A3A3A)),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon,
                color: (isToggle && isActive)
                    ? Theme.of(context).colorScheme.secondary
                    : Theme.of(context)
                        .extension<AppThemeExtension>()!
                        .iconColor,
                size: 12),
            SizedBox(width: 6),
            Text(label,
                style: TextStyle(
                    color: (isToggle && isActive)
                        ? Theme.of(context).colorScheme.secondary
                        : const Color(0xFFE0E0E0),
                    fontSize: 11,
                    fontWeight: FontWeight.w500)),
            if (badge != null) ...[
              const SizedBox(width: 5),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 1),
                decoration: BoxDecoration(
                  color: const Color(0xFF2B2B2F),
                  borderRadius: BorderRadius.circular(6),
                ),
                child: Text(
                  badge,
                  style: const TextStyle(
                    color: Color(0xFFA1A1AA),
                    fontSize: 9.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}
