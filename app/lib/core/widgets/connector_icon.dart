import 'package:flutter_svg/flutter_svg.dart';
import 'package:material_ui/material_ui.dart';

/// Renders a monochrome brand icon for known connector slugs or names.
///
/// Falls back to [Icons.extension_outlined] for custom or unrecognized MCPs.
Widget buildConnectorIcon(
  String nameOrProvider, {
  required Color color,
  double size = 16,
}) {
  final assetPath = _connectorAssetPath(nameOrProvider);
  if (assetPath != null) {
    return SizedBox(
      width: size,
      height: size,
      child: Center(
        child: SvgPicture.asset(
          assetPath,
          width: size,
          height: size,
          colorFilter: ColorFilter.mode(color, BlendMode.srcIn),
        ),
      ),
    );
  }
  return Icon(Icons.extension_outlined, color: color, size: size);
}

String? _connectorAssetPath(String nameOrProvider) {
  final lower = nameOrProvider.trim().toLowerCase();
  if (lower.contains('github')) return 'assets/icons/github.svg';
  if (lower.contains('drive')) return 'assets/icons/google_drive.svg';
  if (lower.contains('notion')) return 'assets/icons/notion.svg';
  if (lower.contains('linear')) return 'assets/icons/linear.svg';
  if (lower.contains('slack')) return 'assets/icons/slack.svg';
  return null;
}
