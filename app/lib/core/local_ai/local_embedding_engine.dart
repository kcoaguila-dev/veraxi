import 'dart:math' as math;

/// Deterministic, zero-dependency on-device 384-dimensional text embedder.
///
/// Uses signed feature hashing over normalized word unigrams and character
/// trigrams with L2 normalization so local cosine-similarity retrieval works
/// offline without requiring a discontinued native TFLite runtime.
class LocalEmbeddingEngine {
  static const int dimensions = 384;
  static final RegExp _tokenPattern = RegExp(r'[\p{L}\p{N}]+', unicode: true);
  static final RegExp _cjkPattern =
      RegExp(r'[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]');

  bool _isLoaded = true;

  Future<void> loadModel(String modelPath) async {
    _isLoaded = true;
  }

  List<double> getEmbedding(String text) {
    if (!_isLoaded) {
      throw StateError('Embedding engine not initialized');
    }
    final vec = List<double>.filled(dimensions, 0.0);
    final lower = text.toLowerCase();
    final tokens = _tokenPattern.allMatches(lower).map((m) => m.group(0)!);

    for (final token in tokens) {
      _accumulate(vec, 'w:$token', 2.0);
      if (_cjkPattern.hasMatch(token)) {
        for (var i = 0; i < token.length; i++) {
          _accumulate(vec, 'c:${token[i]}', 1.5);
          if (i + 1 < token.length) {
            _accumulate(vec, 'b:${token.substring(i, i + 2)}', 1.5);
          }
        }
      } else if (token.length >= 3) {
        for (var i = 0; i <= token.length - 3; i++) {
          _accumulate(vec, 'g:${token.substring(i, i + 3)}', 1.0);
        }
      }
    }

    var normSq = 0.0;
    for (final v in vec) {
      normSq += v * v;
    }
    if (normSq == 0.0) return vec;
    final invNorm = 1.0 / math.sqrt(normSq);
    for (var i = 0; i < dimensions; i++) {
      vec[i] *= invNorm;
    }
    return vec;
  }

  static void _accumulate(List<double> vec, String feature, double weight) {
    // FNV-1a 32-bit hash for deterministic cross-platform feature projection.
    var hash = 0x811c9dc5;
    for (var i = 0; i < feature.length; i++) {
      hash ^= feature.codeUnitAt(i);
      hash = (hash * 0x01000193) & 0xffffffff;
    }
    final bucket = hash % dimensions;
    final sign = ((hash >> 16) & 1) == 0 ? 1.0 : -1.0;
    vec[bucket] += sign * weight;
  }
}
