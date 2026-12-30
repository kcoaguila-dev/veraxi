/// A locally indexed document chunk with its 384-dimensional embedding vector.
class LocalDocumentChunk {
  LocalDocumentChunk({
    this.id = 0,
    required this.text,
    this.embedding,
    this.metadata,
  });

  int id;
  String text;
  List<double>? embedding;
  String? metadata;
}
