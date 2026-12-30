import 'dart:math' as math;

import 'package:flutter_test/flutter_test.dart';
import 'package:veraxi_app/core/local_ai/local_embedding_engine.dart';
import 'package:veraxi_app/core/local_ai/local_vector_db.dart';

void main() {
  test('LocalEmbeddingEngine produces L2-normalized 384-dim vectors', () {
    final engine = LocalEmbeddingEngine();
    final vec = engine.getEmbedding('Veraxi hybrid GraphRAG retrieval');
    expect(vec.length, LocalEmbeddingEngine.dimensions);

    final norm = math.sqrt(vec.fold<double>(0.0, (acc, v) => acc + v * v));
    expect(norm, closeTo(1.0, 1e-6));
  });

  test('LocalVectorDb persists chunks in SQLite and ranks relevant match first',
      () async {
    final engine = LocalEmbeddingEngine();
    final db = LocalVectorDb();
    await db.init(dbPath: ':memory:');
    addTearDown(db.close);

    db.insertChunk(
      'Water has chemical formula H2O and boils at 100 degrees Celsius.',
      engine.getEmbedding(
          'Water has chemical formula H2O and boils at 100 degrees Celsius.'),
      metadata: 'doc-water',
    );
    db.insertChunk(
      'Paris is the capital city of France in Western Europe.',
      engine.getEmbedding(
          'Paris is the capital city of France in Western Europe.'),
      metadata: 'doc-france',
    );
    db.insertChunk(
      'Mitochondria generate ATP inside eukaryotic cells.',
      engine.getEmbedding('Mitochondria generate ATP inside eukaryotic cells.'),
      metadata: 'doc-bio',
    );

    final hits = db.searchSimilar(
      engine.getEmbedding('What is the capital city of France?'),
      maxResults: 2,
    );
    expect(hits.length, 2);
    expect(hits.first.metadata, 'doc-france');
  });
}
