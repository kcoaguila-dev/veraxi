import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:veraxi_app/core/local_ai/local_embedding_engine.dart';
import 'package:veraxi_app/core/local_ai/local_llm_engine.dart';
import 'package:veraxi_app/core/local_ai/local_vector_db.dart';
import 'package:veraxi_app/core/local_ai/think_tag_stream_parser.dart';
import 'package:veraxi_app/core/models/model_thinking_capability.dart';
import 'package:veraxi_app/core/web_search/mobile_web_search_service.dart';

class LocalChatDataSource {
  final LocalLlmEngine _llmEngine;
  final LocalVectorDb _vectorDb;
  final LocalEmbeddingEngine _embeddingEngine;
  final MobileWebSearchService _webSearchService;

  LocalChatDataSource({
    required LocalLlmEngine llmEngine,
    required LocalVectorDb vectorDb,
    required LocalEmbeddingEngine embeddingEngine,
    MobileWebSearchService? webSearchService,
  })  : _llmEngine = llmEngine,
        _vectorDb = vectorDb,
        _embeddingEngine = embeddingEngine,
        _webSearchService = webSearchService ?? MobileWebSearchService();

  static LocalChatDataSource forModel() {
    return LocalChatDataSource(
      llmEngine: LocalLlmEngine(),
      vectorDb: LocalVectorDb(),
      embeddingEngine: LocalEmbeddingEngine(),
    );
  }

  /// Index a local document into the on-device SQLite vector store.
  Future<int> indexLocalDocument(
    String text, {
    required String source,
    String? dbPath,
    int chunkSize = 800,
  }) async {
    await _vectorDb.init(dbPath: dbPath);
    final trimmed = text.trim();
    if (trimmed.isEmpty) return 0;
    var count = 0;
    for (var start = 0; start < trimmed.length; start += chunkSize) {
      final end = (start + chunkSize).clamp(0, trimmed.length);
      final chunk = trimmed.substring(start, end).trim();
      if (chunk.isEmpty) continue;
      final embedding = _embeddingEngine.getEmbedding(chunk);
      _vectorDb.insertChunk(chunk, embedding, metadata: source);
      count++;
    }
    return count;
  }

  /// Remove all locally indexed chunks for [source].
  Future<int> removeLocalDocument(String source, {String? dbPath}) async {
    await _vectorDb.init(dbPath: dbPath);
    return _vectorDb.deleteByMetadata(source);
  }

  /// Return the number of locally indexed chunks.
  Future<int> indexedChunkCount({String? dbPath}) async {
    await _vectorDb.init(dbPath: dbPath);
    return _vectorDb.chunkCount;
  }

  /// Clear all locally indexed vector chunks.
  Future<void> clearLocalKnowledge({String? dbPath}) async {
    await _vectorDb.init(dbPath: dbPath);
    _vectorDb.clear();
  }

  /// Exact total token count for [texts] under the model's own
  /// tokenizer (loads the model once). Null when the model file is
  /// missing or any count fails — callers fall back to estimates
  /// rather than fabricate.
  Future<int?> countTokensTotal(List<String> texts, String modelName) async {
    try {
      final appDocsDir = await getApplicationDocumentsDirectory();
      final modelPath = p.join(appDocsDir.path, modelName);
      if (!await File(modelPath).exists()) return null;
      await _llmEngine.loadModel(modelPath);
      var total = 0;
      for (final text in texts) {
        final count = await _llmEngine.countTokens(text);
        if (count == null) return null;
        total += count;
      }
      return total;
    } catch (e, st) {
      debugPrint('LocalChatDataSource.countTokensTotal failed: $e');
      await Sentry.captureException(e, stackTrace: st);
      return null;
    }
  }

  /// One-shot raw generation with the on-device model — used by
  /// local compaction to summarize a thread without any server.
  /// Throws when the model file is missing.
  Future<String> generateText(String prompt, String modelName) async {
    final appDocsDir = await getApplicationDocumentsDirectory();
    final modelPath = p.join(appDocsDir.path, modelName);
    if (!await File(modelPath).exists()) {
      throw StateError(
          'Model file $modelName not found on device. Download it from the Local API Key settings.');
    }
    await _llmEngine.loadModel(modelPath);
    final buffer = StringBuffer();
    await for (final chunk in _llmEngine.streamGenerate(prompt)) {
      buffer.write(chunk);
    }
    return buffer.toString();
  }

  Stream<Map<String, dynamic>> streamChat(
    String question,
    String modelName, {
    String? thinkingLevel,
    Map<String, dynamic>? toolSettings,
  }) async* {
    final appDocsDir = await getApplicationDocumentsDirectory();
    final modelPath = p.join(appDocsDir.path, modelName);

    if (!await File(modelPath).exists()) {
      yield {
        'event': 'on_chat_model_stream',
        'data': {
          'chunk': {
            'content':
                'Error: Model file $modelName not found on device. Please download it from the Local API Key settings.'
          }
        }
      };
      return;
    }

    await _llmEngine.loadModel(modelPath);

    String contextText = '';
    try {
      await _vectorDb.init();
      // 1. Embed user question
      final queryVector = _embeddingEngine.getEmbedding(question);

      // 2. Search for relevant context
      final results = _vectorDb.searchSimilar(queryVector);
      contextText = results.map((r) => r.text).join('\n\n');
    } catch (e, st) {
      debugPrint('LocalChatDataSource local RAG lookup failed: $e');
      await Sentry.captureException(e, stackTrace: st);
    }

    // 2b. Deterministic pre-search when Web Search is enabled
    final webSettings = toolSettings?['web_search'] is Map
        ? Map<String, dynamic>.from(toolSettings!['web_search'] as Map)
        : const <String, dynamic>{};
    final webEnabled = webSettings['enabled'] == true;
    var webContext = '';
    if (webEnabled) {
      final runId = 'local_web_${DateTime.now().microsecondsSinceEpoch}';
      yield {
        'event': 'on_tool_start',
        'name': 'web_search',
        'run_id': runId,
        'data': {
          'input': {'query': question},
        },
      };
      try {
        final webOutput = await _webSearchService.searchAndRank(
          question,
          webSettings: webSettings,
        );
        webContext = webOutput.toPromptContext();
        yield {
          'event': 'on_tool_end',
          'name': 'web_search',
          'run_id': runId,
          'data': {
            'output': webOutput.results.map((r) => r.toJson()).toList(),
          },
        };
      } catch (_) {
        yield {
          'event': 'on_tool_end',
          'name': 'web_search',
          'run_id': runId,
          'data': {'output': const <dynamic>[]},
        };
      }
    }

    final capability = ModelThinkingCapability.forModel(modelName);
    final effectiveLevel = capability.clampLevel(thinkingLevel);
    final isReasoningOff = effectiveLevel == 'off';
    final temperature =
        (capability.supportsReasoning && !isReasoningOff) ? 0.6 : 0.2;

    final lowerModel = modelName.toLowerCase();
    final thinkingHint = _buildLocalThinkingHint(modelName, effectiveLevel);
    final effectiveQuestion = (isReasoningOff && lowerModel.contains('qwen3'))
        ? '$question /no_think'
        : question;
    final prefill = (isReasoningOff && _isR1Family(lowerModel))
        ? '<think>\n</think>\n'
        : '';

    final combinedContext = [
      if (contextText.trim().isNotEmpty) 'Local Documents:\n$contextText',
      if (webContext.isNotEmpty)
        'Live Web Results (cite sources inline as [Title](URL)):\n$webContext',
    ].join('\n\n');

    // 3. Augment the prompt
    final prompt = '''
Use the following context to answer the user's question. If the context is empty or unhelpful, answer from your general knowledge.$thinkingHint

Context:
$combinedContext

Question:
$effectiveQuestion
$prefill''';

    // 4. Stream response back, separating <think> blocks into reasoning events
    // without silently truncating the user's chosen thinking level.
    final parser = ThinkTagStreamParser();
    await for (final chunk
        in _llmEngine.streamGenerate(prompt, temperature: temperature)) {
      final parsed = parser.feed(chunk);
      for (final ev in _eventsFromParsed(parsed)) {
        yield ev;
      }
    }
    for (final ev in _eventsFromParsed(parser.flush())) {
      yield ev;
    }

    // 5. Report the engine's real usage when the binding surfaced
    // it, in the same metadata shape the cloud path uses, so the
    // message is saved with provider-style token metrics.
    final usage = _llmEngine.lastCompletionUsage;
    if (usage != null) {
      yield {
        'event': 'metadata',
        'data': {
          'metrics': {
            'prompt_tokens': usage.promptTokens,
            'completion_tokens': usage.completionTokens,
            'total_tokens': usage.promptTokens + usage.completionTokens,
          }
        }
      };
    }
  }

  static bool _isR1Family(String lowerModel) {
    return lowerModel.contains('deepseek-r1') ||
        lowerModel.contains('r1-distill') ||
        lowerModel.contains('qwq');
  }

  static String _buildLocalThinkingHint(
      String modelName, String? effectiveLevel) {
    if (effectiveLevel == null) return '';
    if (effectiveLevel == 'off') {
      return '\nRespond directly and concisely without step-by-step scratchpad thinking.';
    }
    if (effectiveLevel == 'low') {
      return '\nKeep internal reasoning brief before answering.';
    }
    if (effectiveLevel == 'high' || effectiveLevel == 'max') {
      return '\nThink carefully and thoroughly step-by-step before answering.';
    }
    return '';
  }

  static Iterable<Map<String, dynamic>> _eventsFromParsed(
      ThinkParseResult parsed) sync* {
    for (final r in parsed.reasoningDeltas) {
      yield {
        'event': 'on_reasoning_stream',
        'data': {'text': r},
      };
    }
    if (parsed.reasoningEndedMs != null) {
      yield {
        'event': 'on_reasoning_end',
        'data': {
          'duration_ms': parsed.reasoningEndedMs,
          'seconds': double.parse(
              (parsed.reasoningEndedMs! / 1000).toStringAsFixed(1)),
        },
      };
    }
    for (final c in parsed.contentDeltas) {
      yield {
        'event': 'on_chat_model_stream',
        'data': {
          'chunk': {'content': c},
        },
      };
    }
  }
}
