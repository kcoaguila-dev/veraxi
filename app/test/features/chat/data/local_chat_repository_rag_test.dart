import 'dart:convert';

import 'package:drift/native.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:veraxi_app/core/api_key_storage.dart';
import 'package:veraxi_app/core/local_ai/local_embedding_engine.dart';
import 'package:veraxi_app/core/local_ai/local_llm_engine.dart';
import 'package:veraxi_app/core/local_ai/local_vector_db.dart';
import 'package:veraxi_app/core/network/api_client.dart';
import 'package:veraxi_app/features/chat/data/local_chat_data_source.dart';
import 'package:veraxi_app/features/chat/data/local_chat_database.dart';
import 'package:veraxi_app/features/chat/data/local_chat_repository.dart';

void main() {
  test(
      'LocalChatRepository indexes offline attachments into LocalVectorDb and supports removal',
      () async {
    final vectorDb = LocalVectorDb();
    final dataSource = LocalChatDataSource(
      llmEngine: LocalLlmEngine(),
      vectorDb: vectorDb,
      embeddingEngine: LocalEmbeddingEngine(),
    );
    final chatDb = LocalChatDatabase.forTesting(NativeDatabase.memory());
    addTearDown(() async {
      vectorDb.close();
      await chatDb.close();
    });

    final repo = LocalChatRepository(
      apiClient: ApiClient(baseUrl: 'http://127.0.0.1:1'),
      apiKeyStorage: ApiKeyStorage(),
      database: chatDb,
      localDataSource: dataSource,
      localRagDbPath: ':memory:',
    );

    final bytes = utf8.encode('Veraxi offline RAG stores vectors in SQLite.');
    final extracted = await repo.uploadAttachment(bytes, 'offline_notes.md');
    expect(extracted, 'Veraxi offline RAG stores vectors in SQLite.');
    expect(await repo.indexedLocalChunkCount(), 1);

    final removed = await repo.removeLocalDocument('offline_notes.md');
    expect(removed, 1);
    expect(await repo.indexedLocalChunkCount(), 0);

    // Re-index and verify deleteAllThreads clears LocalVectorDb as well.
    await repo.uploadAttachment(bytes, 'offline_notes_2.md');
    expect(await repo.indexedLocalChunkCount(), 1);
    await repo.deleteAllThreads();
    expect(await repo.indexedLocalChunkCount(), 0);
  });
}
