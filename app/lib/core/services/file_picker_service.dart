import 'dart:convert';

import 'package:file_picker/file_picker.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:veraxi_app/core/models/picked_file.dart';

export 'package:veraxi_app/core/models/picked_file.dart';

/// Abstraction over platform file picking so views perform no direct file I/O
/// and view models can be unit-tested with fake pickers.
abstract class FilePickerService {
  Future<PickedTextFile?> pickTextFile({
    required List<String> allowedExtensions,
  });

  Future<List<PickedFile>> pickFiles({
    List<String>? allowedExtensions,
    bool allowMultiple = false,
    bool withData = true,
    bool audioOnly = false,
  });
}

class PlatformFilePickerService implements FilePickerService {
  const PlatformFilePickerService();

  @override
  Future<PickedTextFile?> pickTextFile({
    required List<String> allowedExtensions,
  }) async {
    final picked = await FilePicker.pickFiles(
      type: FileType.custom,
      allowedExtensions: allowedExtensions,
    );
    if (picked.isEmpty) return null;
    final file = picked.first;
    final bytes = await file.readAsBytes();
    return PickedTextFile(
      name: file.name,
      text: utf8.decode(bytes, allowMalformed: true),
    );
  }

  @override
  Future<List<PickedFile>> pickFiles({
    List<String>? allowedExtensions,
    bool allowMultiple = false,
    bool withData = true,
    bool audioOnly = false,
  }) async {
    final hasExtensions =
        allowedExtensions != null && allowedExtensions.isNotEmpty;
    final picked = await FilePicker.pickFiles(
      type: audioOnly
          ? FileType.audio
          : (hasExtensions ? FileType.custom : FileType.any),
      allowedExtensions:
          (!audioOnly && hasExtensions) ? allowedExtensions : null,
    );
    if (picked.isEmpty) return const <PickedFile>[];
    final selected = allowMultiple ? picked : <PlatformFile>[picked.first];
    final results = <PickedFile>[];
    for (final file in selected) {
      final bytes = withData ? await file.readAsBytes() : null;
      results.add(
        PickedFile(
          name: file.name,
          size: bytes?.length ?? 0,
          bytes: bytes,
          path: file.path,
          extension: file.extension,
        ),
      );
    }
    return results;
  }
}

final filePickerServiceProvider = Provider<FilePickerService>(
  (ref) => const PlatformFilePickerService(),
);
