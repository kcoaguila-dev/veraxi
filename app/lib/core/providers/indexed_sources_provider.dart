import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:veraxi_app/core/network/api_client.dart';
import 'package:veraxi_app/core/providers/workspace_mode_provider.dart';

/// Lightweight summary of one indexed Knowledge Hub source, shared
/// across features through `core/` (AGENTS.md: features never import
/// another feature's `data/` or `view_models/` directly).
///
/// The Knowledge Hub view model owns the full source records and
/// syncs these summaries here whenever its source list changes —
/// the same pattern as `indexedReposProvider` /
/// `activeKevCountProvider` in `workspace_mode_provider.dart`.
class IndexedSourceSummary {
  final String id;
  final String name;
  final String subtitle;
  final String category; // 'repo' | 'doc' | 'feed'
  final String type;

  const IndexedSourceSummary({
    required this.id,
    required this.name,
    required this.subtitle,
    this.category = 'doc',
    this.type = 'Document',
  });
}

/// Parses `/api/admin/sources` response payloads into [IndexedSourceSummary]
/// records, preserving `category` and `type` so consumers can separate
/// code repositories and feeds from Knowledge Hub documents.
List<IndexedSourceSummary> parseIndexedSourceSummaries(dynamic data) {
  final raw = (data is Map ? data['sources'] : data) as List? ?? const [];
  final summaries = <IndexedSourceSummary>[];
  for (final item in raw.whereType<Map>()) {
    final id = (item['id'] ?? item['source'] ?? '').toString();
    if (id.isEmpty) continue;
    final name = (item['name'] ?? item['title'] ?? id).toString();
    final category = (item['category'] ?? 'doc').toString();
    final type = (item['type'] ?? 'Document').toString();
    final counts = (item['counts'] ?? '').toString().trim();
    final count = item['chunk_count'] ?? item['chunks'];
    final fallbackSubtitle = (item['subtitle'] ?? '').toString().trim();
    final subtitle = counts.isNotEmpty
        ? counts
        : (count != null ? '$count chunks' : fallbackSubtitle);
    summaries.add(
      IndexedSourceSummary(
        id: id,
        name: name,
        subtitle: subtitle,
        category: category,
        type: type,
      ),
    );
  }
  return summaries;
}

/// Indexed Knowledge Hub sources (GET /api/admin/sources), synced by
/// the Knowledge Hub view model.
final indexedKnowledgeSourcesProvider =
    StateProvider<List<IndexedSourceSummary>>((ref) => const []);

/// Whether the Knowledge Hub source list has been loaded at least
/// once this session (synced alongside [indexedKnowledgeSourcesProvider]).
final indexedKnowledgeSourcesLoadedProvider =
    StateProvider<bool>((ref) => false);

/// Load-request counter for the indexed source list. A feature that
/// needs the sources (e.g. the Code sources popover) increments this
/// instead of importing the Knowledge Hub view model; the view model
/// listens and refetches. If it has never been created, its
/// constructor fetch on first creation satisfies the request.
final indexedSourcesLoadRequestProvider = StateProvider<int>((ref) => 0);

/// Whether a cold-start `/admin/sources` fetch is currently in flight.
final indexedKnowledgeSourcesLoadingProvider =
    StateProvider<bool>((ref) => false);

Future<void>? _inFlightSourcesLoad;

/// Ensures [indexedKnowledgeSourcesProvider] is populated on cold start
/// even when the Knowledge Hub screen has not been visited yet.
/// Concurrent calls coalesce onto the same in-flight request.
Future<void> ensureIndexedKnowledgeSourcesLoaded(WidgetRef ref) {
  if (ref.read(indexedKnowledgeSourcesLoadedProvider)) {
    return Future.value();
  }
  if (_inFlightSourcesLoad != null) {
    return _inFlightSourcesLoad!;
  }
  ref.read(indexedSourcesLoadRequestProvider.notifier).state++;
  ref.read(indexedKnowledgeSourcesLoadingProvider.notifier).state = true;
  final future = () async {
    try {
      final client = ref.read(apiClientProvider);
      final data = await client.get('/admin/sources');
      ref.read(indexedKnowledgeSourcesProvider.notifier).state =
          parseIndexedSourceSummaries(data);
      ref.read(indexedKnowledgeSourcesLoadedProvider.notifier).state = true;
    } catch (_) {
      // Fail-soft: KnowledgeHubViewModel will still populate when visited.
    } finally {
      ref.read(indexedKnowledgeSourcesLoadingProvider.notifier).state = false;
      _inFlightSourcesLoad = null;
    }
  }();
  _inFlightSourcesLoad = future;
  return future;
}

/// Permanently deletes an ingested Knowledge Hub source via
/// `DELETE /api/admin/sources` and removes it from both
/// [indexedKnowledgeSourcesProvider] and [codeSelectedSourcesProvider].
Future<void> deleteIndexedKnowledgeSource(
  WidgetRef ref, {
  required String sourceId,
  String category = 'doc',
}) async {
  final client = ref.read(apiClientProvider);
  final encodedId = Uri.encodeQueryComponent(sourceId);
  final encodedCategory = Uri.encodeQueryComponent(category);
  try {
    await client.delete(
      '/admin/sources?source_id=$encodedId&category=$encodedCategory',
    );
  } catch (e, st) {
    await Sentry.captureException(e, stackTrace: st);
    rethrow;
  }

  final currentSources = ref.read(indexedKnowledgeSourcesProvider);
  ref.read(indexedKnowledgeSourcesProvider.notifier).state =
      currentSources.where((s) => s.id != sourceId).toList();

  final selected = ref.read(codeSelectedSourcesProvider);
  if (selected.docIds.contains(sourceId)) {
    final nextDocIds = {...selected.docIds}..remove(sourceId);
    ref.read(codeSelectedSourcesProvider.notifier).state =
        selected.copyWith(docIds: nextDocIds);
  }
  ref.read(indexedSourcesLoadRequestProvider.notifier).state++;
}
