import 'dart:math' as math;

import 'package:flutter_test/flutter_test.dart';
import 'package:veraxi_app/core/local_ai/local_embedding_engine.dart';
import 'package:veraxi_app/core/local_ai/local_llm_engine.dart';
import 'package:veraxi_app/core/local_ai/local_vector_db.dart';
import 'package:veraxi_app/features/chat/data/local_chat_data_source.dart';

void main() {
  test('LocalEmbeddingEngine produces L2-normalized 384-dim vectors', () {
    final engine = LocalEmbeddingEngine();
    final vec = engine.getEmbedding('Veraxi hybrid GraphRAG retrieval');
    expect(vec.length, LocalEmbeddingEngine.dimensions);

    final norm = math.sqrt(vec.fold<double>(0.0, (acc, v) => acc + v * v));
    expect(norm, closeTo(1.0, 1e-6));
  });

  test('LocalEmbeddingEngine handles Unicode and CJK text without zeroing out',
      () {
    final engine = LocalEmbeddingEngine();
    final cjkVec = engine.getEmbedding('東京は日本の首都です');
    final norm = math.sqrt(cjkVec.fold<double>(0.0, (acc, v) => acc + v * v));
    expect(norm, closeTo(1.0, 1e-6));

    final accentedVec = engine.getEmbedding('résumé naïve café');
    final accentedNorm =
        math.sqrt(accentedVec.fold<double>(0.0, (acc, v) => acc + v * v));
    expect(accentedNorm, closeTo(1.0, 1e-6));
  });

  test('LocalVectorDb persists chunks, ranks matches, and supports deletion',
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

    expect(db.chunkCount, 3);

    final hits = db.searchSimilar(
      engine.getEmbedding('What is the capital city of France?'),
      maxResults: 2,
    );
    expect(hits.length, 2);
    expect(hits.first.metadata, 'doc-france');

    expect(db.deleteByMetadata('doc-france'), 1);
    expect(db.chunkCount, 2);

    db.clear();
    expect(db.chunkCount, 0);
  });

  test('LocalChatDataSource indexes, counts, and removes local documents',
      () async {
    final db = LocalVectorDb();
    final ds = LocalChatDataSource(
      llmEngine: LocalLlmEngine(),
      vectorDb: db,
      embeddingEngine: LocalEmbeddingEngine(),
    );
    addTearDown(db.close);

    final inserted = await ds.indexLocalDocument(
      'Veraxi supports offline local RAG with SQLite.',
      source: 'notes.md',
      dbPath: ':memory:',
    );
    expect(inserted, 1);
    expect(await ds.indexedChunkCount(dbPath: ':memory:'), 1);

    final removed =
        await ds.removeLocalDocument('notes.md', dbPath: ':memory:');
    expect(removed, 1);
    expect(await ds.indexedChunkCount(dbPath: ':memory:'), 0);
  });
}
