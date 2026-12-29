import 'dart:convert';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// A user-picked text file with its decoded UTF-8 content and filename.
class PickedTextFile {
  const PickedTextFile({required this.name, required this.text});

  final String name;
  final String text;
}

/// Domain-neutral representation of a user-picked file so feature views and
/// view models do not import `package:file_picker/file_picker.dart`.
class PickedFile {
  const PickedFile({
    required this.name,
    required this.size,
    this.bytes,
    this.path,
    this.extension,
  });

  final String name;
  final int size;
  final Uint8List? bytes;
  final String? path;
  final String? extension;

  String decodeUtf8() =>
      utf8.decode(bytes ?? const <int>[], allowMalformed: true);
}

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
