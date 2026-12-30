import 'dart:convert';
import 'dart:typed_data';

/// A user-picked text file with its decoded UTF-8 content and filename.
class PickedTextFile {
  const PickedTextFile({required this.name, required this.text});

  final String name;
  final String text;
}

/// Domain-neutral representation of a user-picked file so feature views and
/// view models do not import `package:file_picker/file_picker.dart` or
/// `core/services/file_picker_service.dart`.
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
