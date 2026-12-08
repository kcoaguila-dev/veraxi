import 'dart:math' as math;

import 'package:veraxi_app/core/web_search/web_search_models.dart';

/// Pure-Dart BM25 chunker and ranker for fitting scraped web pages into
/// small on-device LLM context windows (4K–8K tokens).
class Bm25ChunkRanker {
  final int chunkSizeChars;
  final int chunkOverlapChars;
  final double k1;
  final double b;

  const Bm25ChunkRanker({
    this.chunkSizeChars = 480,
    this.chunkOverlapChars = 80,
    this.k1 = 1.5,
    this.b = 0.75,
  });

  List<RankedWebChunk> rank(
    String query,
    List<WebSearchResult> results, {
    int maxChunks = 6,
    int maxTotalChars = 3200,
  }) {
    final queryTerms = _tokenize(query);
    final chunks = <_CandidateChunk>[];

    for (final res in results) {
      final body = res.content.trim().isNotEmpty ? res.content : res.snippet;
      if (body.trim().isEmpty) continue;
      final split = _splitText(body.trim());
      for (final piece in split) {
        chunks.add(
          _CandidateChunk(
            title: res.title.isNotEmpty ? res.title : res.url,
            url: res.url,
            text: piece,
            tokens: _tokenize(piece),
          ),
        );
      }
    }

    if (chunks.isEmpty) return const [];

    if (queryTerms.isEmpty) {
      return _takeWithinBudget(
        chunks
            .map((c) => RankedWebChunk(
                title: c.title, url: c.url, text: c.text, score: 1.0))
            .toList(),
        maxChunks: maxChunks,
        maxTotalChars: maxTotalChars,
      );
    }

    final n = chunks.length;
    final avgLen =
        chunks.fold<int>(0, (sum, c) => sum + c.tokens.length) / math.max(n, 1);

    final df = <String, int>{};
    for (final term in queryTerms.toSet()) {
      var count = 0;
      for (final c in chunks) {
        if (c.tokens.contains(term)) count++;
      }
      df[term] = count;
    }

    final scored = <RankedWebChunk>[];
    for (final c in chunks) {
      final tfMap = <String, int>{};
      for (final t in c.tokens) {
        tfMap[t] = (tfMap[t] ?? 0) + 1;
      }
      final dl = c.tokens.length;
      var score = 0.0;
      for (final term in queryTerms) {
        final tf = tfMap[term] ?? 0;
        if (tf == 0) continue;
        final docFreq = df[term] ?? 0;
        final idf = math.log(1.0 + (n - docFreq + 0.5) / (docFreq + 0.5));
        final denom = tf + k1 * (1.0 - b + b * (dl / math.max(avgLen, 1.0)));
        score += idf * ((tf * (k1 + 1.0)) / denom);
      }
      scored.add(
        RankedWebChunk(
          title: c.title,
          url: c.url,
          text: c.text,
          score: score,
        ),
      );
    }

    scored.sort((a, b) => b.score.compareTo(a.score));
    return _takeWithinBudget(
      scored,
      maxChunks: maxChunks,
      maxTotalChars: maxTotalChars,
    );
  }

  List<RankedWebChunk> _takeWithinBudget(
    List<RankedWebChunk> ranked, {
    required int maxChunks,
    required int maxTotalChars,
  }) {
    final selected = <RankedWebChunk>[];
    var totalChars = 0;
    for (final item in ranked) {
      if (selected.length >= maxChunks) break;
      if (totalChars + item.text.length > maxTotalChars &&
          selected.isNotEmpty) {
        break;
      }
      selected.add(item);
      totalChars += item.text.length;
    }
    return selected;
  }

  List<String> _splitText(String text) {
    if (text.length <= chunkSizeChars) return [text];
    final out = <String>[];
    var start = 0;
    final step = math.max(1, chunkSizeChars - chunkOverlapChars);
    while (start < text.length) {
      final end = math.min(start + chunkSizeChars, text.length);
      out.add(text.substring(start, end).trim());
      if (end == text.length) break;
      start += step;
    }
    return out;
  }

  static List<String> _tokenize(String input) {
    return RegExp(r'[a-z0-9]+')
        .allMatches(input.toLowerCase())
        .map((m) => m.group(0)!)
        .where((w) => w.length > 1)
        .toList();
  }
}

class _CandidateChunk {
  final String title;
  final String url;
  final String text;
  final List<String> tokens;

  const _CandidateChunk({
    required this.title,
    required this.url,
    required this.text,
    required this.tokens,
  });
}
