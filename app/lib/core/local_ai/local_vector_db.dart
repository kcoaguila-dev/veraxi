import 'dart:math' as math;
import 'dart:typed_data';

import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';
import 'package:sqlite3/sqlite3.dart';

import 'local_document_chunk.dart';

/// SQLite-backed on-device vector store using Float32 BLOB embeddings and
/// exact cosine-similarity top-k retrieval (unified with Drift's SQLite stack).
class LocalVectorDb {
  Database? _db;

  bool get isOpen => _db != null;

  /// Open (or create) the on-device SQLite vector database.
  /// Pass [dbPath] = `':memory:'` for isolated unit tests.
  Future<void> init({String? dbPath}) async {
    if (_db != null) return;
    final resolvedPath = dbPath ??
        p.join(
          (await getApplicationDocumentsDirectory()).path,
          'local_rag_vectors.db',
        );
    final db = resolvedPath == ':memory:'
        ? sqlite3.openInMemory()
        : sqlite3.open(resolvedPath);
    db.execute('''
      CREATE TABLE IF NOT EXISTS local_document_chunks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT NOT NULL,
        embedding BLOB NOT NULL,
        metadata TEXT
      );
    ''');
    _db = db;
  }

  void insertChunk(String text, List<double> embedding, {String? metadata}) {
    final db = _db;
    if (db == null) {
      throw StateError(
          'LocalVectorDb.init() must be called before insertChunk');
    }
    final blob = _encodeFloat32(embedding);
    db.execute(
      'INSERT INTO local_document_chunks (text, embedding, metadata) VALUES (?, ?, ?)',
      [text, blob, metadata],
    );
  }

  List<LocalDocumentChunk> searchSimilar(
    List<double> queryVector, {
    int maxResults = 3,
  }) {
    final db = _db;
    if (db == null || queryVector.isEmpty || maxResults <= 0) {
      return const <LocalDocumentChunk>[];
    }
    final rows = db.select(
      'SELECT id, text, embedding, metadata FROM local_document_chunks',
    );
    final scored = <({LocalDocumentChunk chunk, double score})>[];
    for (final row in rows) {
      final rawBlob = row['embedding'];
      if (rawBlob is! Uint8List) continue;
      final vec = _decodeFloat32(rawBlob);
      final score = _cosineSimilarity(queryVector, vec);
      scored.add((
        chunk: LocalDocumentChunk(
          id: row['id'] as int,
          text: row['text'] as String,
          embedding: vec,
          metadata: row['metadata'] as String?,
        ),
        score: score,
      ));
    }
    scored.sort((a, b) => b.score.compareTo(a.score));
    return scored.take(maxResults).map((entry) => entry.chunk).toList();
  }

  int get chunkCount {
    final db = _db;
    if (db == null) return 0;
    final rows = db.select('SELECT COUNT(*) AS cnt FROM local_document_chunks');
    return rows.isEmpty ? 0 : (rows.first['cnt'] as int? ?? 0);
  }

  int deleteByMetadata(String metadata) {
    final db = _db;
    if (db == null) return 0;
    db.execute(
      'DELETE FROM local_document_chunks WHERE metadata = ?',
      [metadata],
    );
    return db.updatedRows;
  }

  void clear() {
    final db = _db;
    if (db == null) return;
    db.execute('DELETE FROM local_document_chunks');
  }

  void close() {
    _db?.close();
    _db = null;
  }

  static Uint8List _encodeFloat32(List<double> values) {
    final floats = Float32List(values.length);
    for (var i = 0; i < values.length; i++) {
      floats[i] = values[i];
    }
    return floats.buffer.asUint8List();
  }

  static List<double> _decodeFloat32(Uint8List bytes) {
    final aligned = Uint8List.fromList(bytes);
    final floats = aligned.buffer.asFloat32List();
    return List<double>.generate(floats.length, (i) => floats[i]);
  }

  static double _cosineSimilarity(List<double> a, List<double> b) {
    final len = math.min(a.length, b.length);
    if (len == 0) return 0.0;
    var dot = 0.0;
    var normA = 0.0;
    var normB = 0.0;
    for (var i = 0; i < len; i++) {
      final av = a[i];
      final bv = b[i];
      dot += av * bv;
      normA += av * av;
      normB += bv * bv;
    }
    if (normA == 0.0 || normB == 0.0) return 0.0;
    return dot / (math.sqrt(normA) * math.sqrt(normB));
  }
}
