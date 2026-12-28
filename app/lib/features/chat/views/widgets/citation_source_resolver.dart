part of 'citation_chip.dart';

const Set<String> _citationNoiseTokens = {
  'http',
  'https',
  'www',
  'com',
  'org',
  'net',
  'edu',
  'gov',
  'io',
  'co',
  'html',
  'htm',
  'php',
  'the',
  'and',
  'for',
  'from',
  'with',
};

const Set<String> _genericHostLabels = {
  'www',
  'com',
  'org',
  'net',
  'edu',
  'gov',
  'io',
  'co',
  'uk',
  'jp',
  'ai',
  'app',
  'news',
  'blog',
  'docs',
};

final RegExp _nonWordUnicodeRegex = RegExp(r'[^\p{L}\p{N}]+', unicode: true);
final RegExp _bareDomainRegex = RegExp(
  r'^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+(?:/\S*)?$',
  caseSensitive: false,
);
final RegExp _pageRefSuffixRegex = RegExp(
  r',\s*(?:pp?\.|page|ch\.|chap\.|sec\.|fig\.)',
  caseSensitive: false,
);
final RegExp _lineAnchorFragmentRegex = RegExp(r'^L\d+(?:-L\d+)?$');

/// Normalize [value] into lowercase space-separated alphanumeric tokens.
String normalizeCitationMatchText(String value) {
  return value.toLowerCase().replaceAll(_nonWordUnicodeRegex, ' ').trim();
}

/// Extract meaningful lowercase tokens from [value] for citation matching.
List<String> extractCitationTokens(String value) {
  final normalized = normalizeCitationMatchText(value);
  if (normalized.isEmpty) return const [];
  final raw = normalized.split(' ').where((t) => t.length >= 2).toList();
  final filtered = raw.where((t) => !_citationNoiseTokens.contains(t)).toList();
  return filtered.isNotEmpty ? filtered : raw;
}

/// Check whether a citation label/URL corresponds to a retrieved source item.
bool citationMatchesSourceItem({
  required String citation,
  String citationUrl = '',
  required String title,
  required String url,
  String snippet = '',
}) {
  if (citationUrl.isNotEmpty &&
      url.isNotEmpty &&
      _urlsMatch(citationUrl, url)) {
    return true;
  }

  final search = citation.toLowerCase().trim();
  if (search.isEmpty) return false;

  if (_containsRawSubstring(search, title, url)) return true;
  if (_matchesNormalizedPhrase(citation, title, url)) return true;

  final tokens = extractCitationTokens(citation);
  if (tokens.isEmpty) return false;

  if (_allTokensPresent(tokens, '$title $url')) return true;
  if (snippet.isNotEmpty && _allTokensPresent(tokens, '$title $url $snippet')) {
    return true;
  }

  return _hasMatchingHostDomain(tokens, url);
}

/// Resolve the URL handed to the platform launcher when a `file://`
/// citation is tapped.
///
/// A line anchor (`#L<start>` / `#L<start>-L<end>`, as emitted for code
/// citations) is preserved so the receiving editor or viewer can
/// position at the cited line. Any other fragment (e.g. `#page=158`)
/// keeps the historical behavior of launching the bare file path.
String fileCitationLaunchUrl(String url) {
  final hashIndex = url.indexOf('#');
  if (hashIndex < 0) return url;
  final fragment = url.substring(hashIndex + 1);
  if (_lineAnchorFragmentRegex.hasMatch(fragment)) return url;
  return url.substring(0, hashIndex);
}

final RegExp _resultIndexRegex =
    RegExp(r'^(?:result|source)\s+#?(\d+)\b', caseSensitive: false);

int? _extractResultIndex(String value) {
  final match = _resultIndexRegex.firstMatch(value.trim());
  if (match == null) return null;
  return int.tryParse(match.group(1)!);
}

bool _urlsMatch(String a, String b) {
  final la = a.toLowerCase().trim();
  final lb = b.toLowerCase().trim();
  if (la.contains(lb) || lb.contains(la)) return true;
  final uriA = Uri.tryParse(la);
  final uriB = Uri.tryParse(lb);
  if (uriA == null || uriB == null) return false;
  final hostA = uriA.host.replaceFirst('www.', '');
  final hostB = uriB.host.replaceFirst('www.', '');
  return hostA.isNotEmpty && hostA == hostB && uriA.path == uriB.path;
}

bool _containsRawSubstring(String search, String title, String url) {
  return (url.isNotEmpty && url.toLowerCase().contains(search)) ||
      (title.isNotEmpty && title.toLowerCase().contains(search));
}

bool _matchesNormalizedPhrase(String citation, String title, String url) {
  final normQ = normalizeCitationMatchText(citation);
  if (normQ.length < 3) return false;
  final normUrl = normalizeCitationMatchText(url);
  final normTitle = normalizeCitationMatchText(title);
  if (normUrl.contains(normQ) || normTitle.contains(normQ)) return true;

  final spacelessQ = normQ.replaceAll(' ', '');
  if (spacelessQ.length < 4) return false;
  return normUrl.replaceAll(' ', '').contains(spacelessQ) ||
      normTitle.replaceAll(' ', '').contains(spacelessQ);
}

bool _allTokensPresent(List<String> tokens, String haystack) {
  final haystackSet = extractCitationTokens(haystack).toSet();
  if (haystackSet.isEmpty) return false;
  return tokens.every(haystackSet.contains);
}

bool _hasMatchingHostDomain(List<String> searchTokens, String itemUrl) {
  if (!itemUrl.startsWith('http')) return false;
  final uri = Uri.tryParse(itemUrl);
  if (uri == null || uri.host.isEmpty) return false;
  final parts = uri.host
      .toLowerCase()
      .replaceFirst('www.', '')
      .split('.')
      .where((p) => p.length >= 2 && !_genericHostLabels.contains(p))
      .toSet();
  if (parts.isEmpty) return false;
  return searchTokens.any(parts.contains);
}

const Set<String> _claimStopwords = {
  'an',
  'as',
  'at',
  'be',
  'by',
  'do',
  'go',
  'he',
  'if',
  'in',
  'is',
  'it',
  'me',
  'my',
  'no',
  'of',
  'on',
  'or',
  'so',
  'to',
  'up',
  'us',
  'we',
  'the',
  'and',
  'for',
  'are',
  'but',
  'not',
  'you',
  'all',
  'can',
  'had',
  'her',
  'was',
  'one',
  'our',
  'out',
  'has',
  'his',
  'how',
  'its',
  'may',
  'new',
  'now',
  'old',
  'see',
  'two',
  'way',
  'who',
  'did',
  'get',
  'let',
  'put',
  'say',
  'she',
  'too',
  'use',
  'that',
  'this',
  'with',
  'have',
  'from',
  'they',
  'been',
  'were',
  'what',
  'when',
  'will',
  'more',
  'also',
  'into',
  'than',
  'then',
  'them',
  'some',
  'such',
  'only',
  'over',
  'very',
  'just',
  'about',
  'after',
  'being',
  'could',
  'other',
  'since',
  'their',
  'there',
  'these',
  'those',
  'under',
  'where',
  'which',
  'while',
  'would',
  'according',
  'reported',
  'shows',
};

final RegExp _wordTokenRegex = RegExp(r'[\p{L}\p{N}]+', unicode: true);
final RegExp _digitRegex = RegExp(r'\d');
final RegExp _sentenceSplitRegex = RegExp(r'(?<=[.!?])\s+|\n+');
final RegExp _alphaThreeRegex = RegExp(r'[a-zA-Z]{3,}');
final RegExp _tocTrailingDigitRegex = RegExp(r'\d+$');

/// Select the verbatim sentence(s) from [fullText] that best support [claim].
///
/// Falls back to [fallbackSnippet] or the opening sentence of [fullText] when
/// [claim] has no meaningful overlap with any sentence in [fullText].
String extractRelevantSourceExcerpt({
  required String claim,
  required String fullText,
  required String fallbackSnippet,
}) {
  final primarySentences = _splitSourceSentences(fullText);
  final fallbackSentences = _splitSourceSentences(fallbackSnippet);
  final candidates = <String>[
    ...primarySentences,
    for (final s in fallbackSentences)
      if (!primarySentences.contains(s)) s,
  ];

  if (candidates.isEmpty) {
    final cleanFallback = fallbackSnippet.trim();
    return cleanFallback.isNotEmpty ? cleanFallback : fullText.trim();
  }

  final weights = _weightedClaimTokens(claim);
  if (weights.isEmpty) {
    final cleanFallback = fallbackSnippet.trim();
    return cleanFallback.isNotEmpty ? cleanFallback : candidates.first;
  }

  var bestIdx = -1;
  var bestScore = 0.0;
  for (var i = 0; i < candidates.length; i++) {
    final score = _scoreSentenceAgainstClaim(candidates[i], weights);
    if (score > bestScore) {
      bestScore = score;
      bestIdx = i;
    }
  }

  if (bestIdx < 0 || bestScore <= 0) {
    final cleanFallback = fallbackSnippet.trim();
    return cleanFallback.isNotEmpty ? cleanFallback : candidates.first;
  }

  var excerpt = candidates[bestIdx];
  if (excerpt.length < 180 && bestIdx + 1 < candidates.length) {
    final next = candidates[bestIdx + 1];
    final combinedLen = excerpt.length + 1 + next.length;
    if (combinedLen <= 280 &&
        _scoreSentenceAgainstClaim(next, weights) >= bestScore * 0.45) {
      excerpt = '$excerpt $next';
    }
  }
  return excerpt;
}

List<String> _splitSourceSentences(String text) {
  final trimmed = text.trim();
  if (trimmed.isEmpty) return const [];

  final raw = trimmed
      .split(_sentenceSplitRegex)
      .map((s) => s.replaceAll(RegExp(r'\s+'), ' ').trim())
      .where((s) => s.isNotEmpty)
      .toList();
  if (raw.isEmpty) return const [];

  final filtered = <String>[];
  for (final s in raw) {
    if (s.split(' ').length < 4) continue;
    if (_isBoilerplateLine(s)) continue;
    filtered.add(s);
  }
  return filtered.isNotEmpty ? filtered : raw;
}

final RegExp _datelineOnlyRegex = RegExp(
  r'^(?:(?:updated|published)\s+)?(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2},?\s+\d{4}(?:\s+(?:at\s+)?\d{1,2}:\d{2}(?:\s*[ap]m)?(?:\s+[a-z]{2,5})?)?\.?$',
  caseSensitive: false,
);
final RegExp _isoTimestampOnlyRegex = RegExp(
  r'^\d{4}-\d{2}-\d{2}(?:[T\s]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?\.?$',
  caseSensitive: false,
);

bool _isBoilerplateLine(String line) {
  final trimmed = line.trim();
  if (_datelineOnlyRegex.hasMatch(trimmed) ||
      _isoTimestampOnlyRegex.hasMatch(trimmed)) {
    return true;
  }
  final pipeCount = '|'.allMatches(line).length;
  if (pipeCount >= 2 && _alphaThreeRegex.allMatches(line).length < 6) {
    return true;
  }
  if ((line.contains('...') || line.contains('.....')) &&
      _tocTrailingDigitRegex.hasMatch(line)) {
    return true;
  }
  return false;
}

Map<String, double> _weightedClaimTokens(String claim) {
  final weights = <String, double>{};
  for (final match in _wordTokenRegex.allMatches(claim)) {
    final raw = match.group(0) ?? '';
    final lower = raw.toLowerCase();
    final hasDigit = _digitRegex.hasMatch(raw);
    if (!hasDigit && (lower.length < 2 || _claimStopwords.contains(lower))) {
      continue;
    }
    var weight = 1.0;
    if (hasDigit) {
      weight = 3.0;
    } else if (raw != lower && raw.length >= 2) {
      weight = 2.0;
    } else if (lower.length >= 6) {
      weight = 1.5;
    }
    final existing = weights[lower] ?? 0.0;
    if (weight > existing) weights[lower] = weight;
  }
  return weights;
}

double _scoreSentenceAgainstClaim(
  String sentence,
  Map<String, double> claimWeights,
) {
  final sentenceWords = _wordTokenRegex
      .allMatches(sentence.toLowerCase())
      .map((m) => m.group(0)!)
      .toSet();
  if (sentenceWords.isEmpty) return 0.0;

  var overlap = 0.0;
  for (final entry in claimWeights.entries) {
    final token = entry.key;
    if (sentenceWords.contains(token)) {
      overlap += entry.value;
    } else if (token.length >= 5) {
      final prefix = token.substring(0, 5);
      if (sentenceWords.any((w) => w.length >= 5 && w.startsWith(prefix))) {
        overlap += entry.value * 0.75;
      }
    }
  }
  if (overlap <= 0) return 0.0;
  return overlap / (math.sqrt(sentenceWords.length) + 1.0);
}

/// A single citation label and optional target URL parsed from markdown.
