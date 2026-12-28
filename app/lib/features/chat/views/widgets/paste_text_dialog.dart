import 'package:material_ui/material_ui.dart';
import 'package:veraxi_app/core/theme_extension.dart';

class PasteTextDialog extends StatefulWidget {
  const PasteTextDialog({super.key});

  @override
  State<PasteTextDialog> createState() => _PasteTextDialogState();
}

class _PasteTextDialogState extends State<PasteTextDialog> {
  final TextEditingController _controller = TextEditingController();

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final ext = Theme.of(context).extension<AppThemeExtension>()!;
    return AlertDialog(
      backgroundColor: ext.cardBackground,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(color: ext.borderColorStrong),
      ),
      title: const Text(
        'Paste Text Snippet',
        style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600),
      ),
      content: SizedBox(
        width: 480,
        child: TextField(
          controller: _controller,
          autofocus: true,
          minLines: 6,
          maxLines: 14,
          style: const TextStyle(fontSize: 13),
          decoration: InputDecoration(
            hintText: 'Paste logs, code, or raw text here…',
            hintStyle: TextStyle(color: ext.textTertiary, fontSize: 13),
            filled: true,
            fillColor: ext.sidebarBackground,
            border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(10),
              borderSide: BorderSide(color: ext.borderColor),
            ),
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('Cancel'),
        ),
        FilledButton(
          onPressed: () => Navigator.of(context).pop(_controller.text),
          child: const Text('Attach Snippet'),
        ),
      ],
    );
  }
}
