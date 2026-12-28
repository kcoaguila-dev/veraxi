import 'dart:convert';

import 'package:file_picker/file_picker.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// A user-picked text file with its decoded UTF-8 content and filename.
class PickedTextFile {
  const PickedTextFile({required this.name, required this.text});

  final String name;
  final String text;
}

/// Abstraction over platform file picking so views perform no direct file I/O
/// and view models can be unit-tested with fake pickers.
abstract class FilePickerService {
  Future<PickedTextFile?> pickTextFile(
      {required List<String> allowedExtensions});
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
}

final filePickerServiceProvider = Provider<FilePickerService>(
  (ref) => const PlatformFilePickerService(),
);
