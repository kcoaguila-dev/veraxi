class LocalChatDataSource {
  const LocalChatDataSource._();

  static LocalChatDataSource forModel() => const LocalChatDataSource._();

  Stream<Map<String, dynamic>> streamChat(
    String question,
    String modelName, {
    String? thinkingLevel,
    Map<String, dynamic>? toolSettings,
  }) {
    return Stream.error(
      UnsupportedError('Local models are not supported on Flutter Web.'),
    );
  }

  Future<String> generateText(String prompt, String modelName) {
    return Future.error(
      UnsupportedError('Local models are not supported on Flutter Web.'),
    );
  }

  Future<int?> countTokensTotal(List<String> texts, String modelName) async {
    return null;
  }

  Future<int> indexLocalDocument(
    String text, {
    required String source,
    String? dbPath,
    int chunkSize = 800,
  }) async {
    return 0;
  }

  Future<int> removeLocalDocument(String source, {String? dbPath}) async {
    return 0;
  }

  Future<int> indexedChunkCount({String? dbPath}) async {
    return 0;
  }

  Future<void> clearLocalKnowledge({String? dbPath}) async {}
}
