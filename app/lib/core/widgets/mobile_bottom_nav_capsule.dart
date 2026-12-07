import 'package:material_ui/material_ui.dart';
import 'package:veraxi_app/core/theme_extension.dart';

/// Top-level mobile workspace destinations for the floating bottom capsule.
enum MobileWorkspaceTab {
  chat,
  projects,
  code,
  knowledge,
}

/// Claude-style floating pill bottom navigation bar for phone viewports.
///
/// Keeps primary workspace switching (`Chat`, `Projects`, `Code`, `Knowledge`)
/// inside the natural bottom thumb zone while reserving the hamburger drawer
/// for conversation history and account settings.
class MobileBottomNavCapsule extends StatelessWidget {
  final MobileWorkspaceTab activeTab;
  final ValueChanged<MobileWorkspaceTab> onSelectTab;

  const MobileBottomNavCapsule({
    super.key,
    required this.activeTab,
    required this.onSelectTab,
  });

  static const List<({MobileWorkspaceTab tab, IconData icon, String label})>
      _items = [
    (
      tab: MobileWorkspaceTab.chat,
      icon: Icons.chat_bubble_outline_rounded,
      label: 'Chat',
    ),
    (
      tab: MobileWorkspaceTab.projects,
      icon: Icons.folder_outlined,
      label: 'Projects',
    ),
    (
      tab: MobileWorkspaceTab.code,
      icon: Icons.code_rounded,
      label: 'Code',
    ),
    (
      tab: MobileWorkspaceTab.knowledge,
      icon: Icons.library_books_outlined,
      label: 'Knowledge',
    ),
  ];

  @override
  Widget build(BuildContext context) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    return SafeArea(
      top: false,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 6, 14, 10),
        child: Container(
          height: 60,
          padding: const EdgeInsets.all(5),
          decoration: BoxDecoration(
            color: const Color(0xFF1A1A1A),
            borderRadius: BorderRadius.circular(30),
            border: Border.all(color: ext.borderColorStrong),
            boxShadow: [
              BoxShadow(
                color: Colors.black.withValues(alpha: 0.36),
                blurRadius: 16,
                offset: const Offset(0, 6),
              ),
            ],
          ),
          child: Row(
            children: [
              for (final item in _items)
                Expanded(
                  child: _CapsuleTabButton(
                    key: Key('mobile-nav-${item.tab.name}'),
                    icon: item.icon,
                    label: item.label,
                    isActive: item.tab == activeTab,
                    onTap: () => onSelectTab(item.tab),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _CapsuleTabButton extends StatelessWidget {
  final IconData icon;
  final String label;
  final bool isActive;
  final VoidCallback onTap;

  const _CapsuleTabButton({
    super.key,
    required this.icon,
    required this.label,
    required this.isActive,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    final color = isActive ? Colors.white : const Color(0xFF9E9E9E);
    return Material(
      color: Colors.transparent,
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(25),
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 200),
          curve: Curves.easeOutCubic,
          height: double.infinity,
          decoration: BoxDecoration(
            color: isActive ? const Color(0xFF2B2B2B) : Colors.transparent,
            borderRadius: BorderRadius.circular(25),
          ),
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Icon(icon, size: 19, color: color),
              const SizedBox(height: 2),
              Text(
                label,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  color: color,
                  fontSize: 10.5,
                  fontWeight: isActive ? FontWeight.w600 : FontWeight.w500,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
