import 'dart:convert';

import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:markdown/markdown.dart' as md;
import 'package:material_ui/material_ui.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:veraxi_app/features/chat/view_models/chat_view_model.dart';
import 'package:veraxi_app/features/chat/views/widgets/citation_chip.dart';

/// Builds inline [CitationChip] widgets for markdown `<cite>` and `<a>` nodes.
class CitationElementBuilder extends MarkdownElementBuilder {
  final ChatMessage message;
  final VoidCallback? onInspectSources;

  CitationElementBuilder({required this.message, this.onInspectSources});

  @override
  Widget? visitElementAfter(md.Element element, TextStyle? preferredStyle) {
    final claimText = element.attributes['claim'] ?? '';
    if (element.tag == 'a') {
      final text = element.textContent;
      final href = element.attributes['href'];
      return _wrapInlineChip(
        CitationChip(
          text: text,
          url: href ?? '',
          claimText: claimText,
          message: message,
          onInspectSources: onInspectSources,
        ),
      );
    } else if (element.tag == 'cite') {
      final citations = _decodeCitations(element.attributes['citations']);
      final firstText = (citations != null && citations.isNotEmpty)
          ? citations.first.text
          : element.textContent;
      final firstUrl = (citations != null && citations.isNotEmpty)
          ? citations.first.url
          : (element.attributes['href'] ?? '');
      return _wrapInlineChip(
        CitationChip(
          text: firstText,
          url: firstUrl,
          citations: citations,
          claimText: claimText,
          message: message,
          onInspectSources: onInspectSources,
        ),
      );
    }
    return null;
  }

  /// Wraps [CitationChip] in a `Text.rich(WidgetSpan(...))` so
  /// `flutter_markdown_plus` merges it directly into the surrounding
  /// paragraph's [TextSpan] instead of breaking it onto a new `Wrap` row.
  Widget _wrapInlineChip(Widget chip) {
    return Text.rich(
      WidgetSpan(
        alignment: PlaceholderAlignment.middle,
        child: chip,
      ),
    );
  }

  List<CitationEntry>? _decodeCitations(String? rawJson) {
    if (rawJson == null || rawJson.isEmpty) return null;
    try {
      final decoded = jsonDecode(rawJson);
      if (decoded is! List) return null;
      return decoded
          .whereType<Map>()
          .map((item) => CitationEntry(
                text: item['text']?.toString() ?? '',
                url: item['url']?.toString() ?? '',
              ))
          .where((entry) => entry.text.isNotEmpty)
          .toList();
    } catch (e, st) {
      Sentry.captureException(e, stackTrace: st);
      return null;
    }
  }
}

/// Parses one or more consecutive inline citations into a single `<cite>` node.
///
/// Adjacent citations separated by optional whitespace, commas, or semicolons
/// (e.g. `[Source A] [Source B]`, `[Source A](urlA) [Source B](urlB)`, or
/// `[Source A], [Source B], [Source C]`) are grouped into one `<cite>` element
/// while preserving every citation label and URL.
class CitationSyntax extends md.InlineSyntax {
  static const String _urlPattern =
      r'(?:https?|file):\/\/(?:[^\s\(\)]|\([^\s\(\)]*\))+';
  static const String _singleCitationPattern =
      r'(?:\[([^\]\n]+)\](?:\s*\(\s*(?:-\s*)?(' +
          _urlPattern +
          r')\s*\))?|【([^】\n]+)】(?:\*\*)?(?:\s*\(\s*(?:-\s*)?(' +
          _urlPattern +
          r')\s*\))?)';
  static final RegExp _singleCitationRegex = RegExp(_singleCitationPattern);
  static const String _singleAtomPattern =
      r'(?:\[[^\]\n]+\](?:\s*\(\s*(?:-\s*)?' +
          _urlPattern +
          r'\s*\))?|【[^】\n]+】(?:\*\*)?(?:\s*\(\s*(?:-\s*)?' +
          _urlPattern +
          r'\s*\))?)';
  static const String _groupPattern = r'([ \t]*)' +
      _singleAtomPattern +
      r'(?:\s*[,;]?\s*' +
      _singleAtomPattern +
      r')*([.,;:])?';

  CitationSyntax() : super(_groupPattern);

  @override
  bool onMatch(md.InlineParser parser, Match match) {
    final raw = match[0];
    if (raw == null) return false;
    final leadingSpace = match.group(1) ?? '';
    final trailingPunct = match.group(match.groupCount) ?? '';

    final entries = <Map<String, String>>[];
    for (final item in _singleCitationRegex.allMatches(raw)) {
      final text = (item.group(1) ?? item.group(3) ?? '').trim();
      final url = (item.group(2) ?? item.group(4) ?? '').trim();
      if (text.isNotEmpty) {
        entries.add({'text': text, 'url': url});
      }
    }
    if (entries.isEmpty) return false;

    final prevChar = match.start > 0 ? parser.source[match.start - 1] : '';
    final hasPrecedingPunct = RegExp(r'[.!?…,;:]').hasMatch(prevChar);

    if (trailingPunct.isNotEmpty && !hasPrecedingPunct) {
      parser.addNode(
        md.Text('$trailingPunct${leadingSpace.isEmpty ? ' ' : leadingSpace}'),
      );
    } else if (leadingSpace.isNotEmpty) {
      parser.addNode(md.Text(leadingSpace));
    }

    final first = entries.first;
    final element = md.Element.text('cite', first['text']!);
    if (first['url']!.isNotEmpty) {
      element.attributes['href'] = first['url']!;
    }
    element.attributes['citations'] = jsonEncode(entries);
    final claim = _extractClaimContext(parser.source, match.start);
    if (claim.isNotEmpty) {
      element.attributes['claim'] = claim;
    }
    parser.addNode(element);
    return true;
  }

  static String _extractClaimContext(String source, int matchStart) {
    if (source.isEmpty || matchStart <= 0) return '';
    final safeEnd = matchStart.clamp(0, source.length);
    var prefix = source.substring(0, safeEnd);
    prefix = prefix.replaceAll(_singleCitationRegex, ' ');
    prefix = prefix.replaceAll(RegExp(r'[*_`#>|]'), ' ');
    prefix = prefix.replaceAll(RegExp(r'<br\s*/?>', caseSensitive: false), ' ');
    prefix = prefix.replaceAll(RegExp(r'[ \t]+'), ' ').trim();
    if (prefix.isEmpty) return '';

    final segments = prefix
        .split(RegExp(r'(?<=[.!?])\s+|\n+'))
        .map((s) => s.trim())
        .where((s) => s.isNotEmpty)
        .toList();
    if (segments.isEmpty) return '';

    var claim = segments.last;
    if (claim.length < 20 && segments.length >= 2) {
      claim = '${segments[segments.length - 2]} $claim';
    }
    claim = claim.replaceFirst(RegExp(r'^(?:[-*•]|\d+[.)])\s+'), '');
    claim = claim.replaceFirst(RegExp(r'[,;:(\s]+$'), '').trim();
    return claim;
  }
}
