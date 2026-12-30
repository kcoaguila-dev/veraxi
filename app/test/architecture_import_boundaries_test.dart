import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

void main() {
  final featuresDir = Directory('lib/features');
  final importPattern = RegExp(
    r'''import\s+['"]package:veraxi_app/features/([^/]+)/([^/]+)/([^'"]+)['"]''',
  );

  test('no feature imports another feature data layer directly', () {
    final violations = <String>[];
    for (final entity in featuresDir.listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) continue;
      final normalized = entity.path.replaceAll('\\', '/');
      final parts = normalized.split('/');
      final featIdx = parts.indexOf('features');
      if (featIdx < 0 || featIdx + 1 >= parts.length) continue;
      final ownerFeature = parts[featIdx + 1];

      for (final match in importPattern.allMatches(entity.readAsStringSync())) {
        final targetFeature = match.group(1)!;
        final targetLayer = match.group(2)!;
        if (targetFeature != ownerFeature && targetLayer == 'data') {
          violations.add('$normalized -> ${match.group(0)}');
        }
      }
    }
    expect(violations, isEmpty, reason: violations.join('\n'));
  });

  test('no data layer imports any view_models layer', () {
    final violations = <String>[];
    for (final entity in featuresDir.listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) continue;
      final normalized = entity.path.replaceAll('\\', '/');
      if (!normalized.contains('/data/')) continue;

      for (final match in importPattern.allMatches(entity.readAsStringSync())) {
        final targetLayer = match.group(2)!;
        if (targetLayer == 'view_models') {
          violations.add('$normalized -> ${match.group(0)}');
        }
      }
    }
    expect(violations, isEmpty, reason: violations.join('\n'));
  });

  test('no unscoped ref.watch(chatViewModelProvider) calls in lib/', () {
    final libDir = Directory('lib');
    final unscopedWatch = RegExp(r'ref\.watch\(\s*chatViewModelProvider\s*\)');
    final violations = <String>[];
    for (final entity in libDir.listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) continue;
      final normalized = entity.path.replaceAll('\\', '/');
      if (unscopedWatch.hasMatch(entity.readAsStringSync())) {
        violations.add(normalized);
      }
    }
    expect(violations, isEmpty, reason: violations.join('\n'));
  });

  test('no hand-written dart file under lib/ exceeds 1000 LOC', () {
    final libDir = Directory('lib');
    final violations = <String>[];
    for (final entity in libDir.listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) continue;
      if (entity.path.endsWith('.g.dart')) continue;
      final lineCount = entity.readAsLinesSync().length;
      if (lineCount > 1000) {
        final normalized = entity.path.replaceAll('\\', '/');
        violations.add('$normalized: $lineCount LOC');
      }
    }
    expect(violations, isEmpty, reason: violations.join('\n'));
  });

  test(
      'no feature view imports package:file_picker or file_picker_service directly',
      () {
    final violations = <String>[];
    for (final entity in featuresDir.listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) continue;
      final normalized = entity.path.replaceAll('\\', '/');
      if (!normalized.contains('/views/')) continue;
      final content = entity.readAsStringSync();
      if (content.contains("package:file_picker/") ||
          content.contains("core/services/file_picker_service.dart")) {
        violations.add(normalized);
      }
    }
    expect(
      violations,
      isEmpty,
      reason:
          'Views must delegate file picking to a ViewModel instead of importing file_picker or file_picker_service directly: $violations',
    );
  });
}
