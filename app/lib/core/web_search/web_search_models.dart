class WebSearchResult {
  final String title;
  final String url;
  final String snippet;
  final String content;
  final String source;

  const WebSearchResult({
    required this.title,
    required this.url,
    required this.snippet,
    required this.content,
    this.source = 'web',
  });

  WebSearchResult copyWith({
    String? title,
    String? url,
    String? snippet,
    String? content,
    String? source,
  }) {
    return WebSearchResult(
      title: title ?? this.title,
      url: url ?? this.url,
      snippet: snippet ?? this.snippet,
      content: content ?? this.content,
      source: source ?? this.source,
    );
  }

  Map<String, dynamic> toJson() => {
        'title': title,
        'url': url,
        'snippet': snippet,
        'content': content,
        'source': source,
      };
}

class RankedWebChunk {
  final String title;
  final String url;
  final String text;
  final double score;

  const RankedWebChunk({
    required this.title,
    required this.url,
    required this.text,
    required this.score,
  });
}
