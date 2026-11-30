import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mocktail/mocktail.dart';
import 'package:veraxi_app/core/providers/indexed_sources_provider.dart';
import 'package:veraxi_app/features/knowledge_hub/data/knowledge_hub_repository.dart';
import 'package:veraxi_app/features/knowledge_hub/view_models/knowledge_hub_view_model.dart';
import 'package:veraxi_app/core/network/api_client.dart';

class MockKnowledgeHubRepository extends Mock
    implements KnowledgeHubRepository {}

void main() {
  late MockKnowledgeHubRepository mockRepository;
  late KnowledgeHubViewModel viewModel;

  setUp(() {
    mockRepository = MockKnowledgeHubRepository();
    when(() => mockRepository.fetchStats())
        .thenAnswer((_) async => BackendStats(nodeCount: 0, vectorCount: 0));
    when(() => mockRepository.getSchema()).thenAnswer((_) async => {});
  });

  test('initial state loads successfully', () async {
    viewModel = KnowledgeHubViewModel(mockRepository);
    await Future.delayed(Duration.zero);
    expect(viewModel.state.stats, isNotNull);
    expect(viewModel.state.isIngesting, isFalse);
    expect(viewModel.state.error, isNull);
    expect(viewModel.state.requiresPayment, isFalse);
  });

  test(
      'fetchStats sets requiresPayment when PaymentRequiredException is thrown',
      () async {
    when(() => mockRepository.fetchStats())
        .thenAnswer((_) => Future.error(PaymentRequiredException()));
    viewModel = KnowledgeHubViewModel(mockRepository);
    // Let async constructors finish
    await Future.delayed(Duration.zero);
    expect(viewModel.state.requiresPayment, isTrue);
  });

  test('fetchSources sets error instead of silently showing empty state',
      () async {
    when(() => mockRepository.fetchSources())
        .thenAnswer((_) => Future.error(Exception('404 Not Found')));
    viewModel = KnowledgeHubViewModel(mockRepository);
    await Future.delayed(Duration.zero);
    await viewModel.fetchSources();
    expect(viewModel.state.sourcesLoaded, isTrue);
    expect(viewModel.state.sources, isEmpty);
    expect(viewModel.state.error, contains('Failed to load indexed sources'));
  });

  test('fetchSources syncs category, type, and counts into core provider',
      () async {
    when(() => mockRepository.fetchSources()).thenAnswer(
      (_) async => const SourcesSnapshot(
        sources: [
          IndexedSourceItem(
            id: 'kcoaguila-dev/veraxi',
            name: 'kcoaguila-dev/veraxi',
            subtitle: '/repo/veraxi',
            type: 'Code AST',
            category: 'repo',
            counts: '50 files · 200 nodes',
            lastSynced: 'Just now',
          ),
          IndexedSourceItem(
            id: 'guide.pdf',
            name: 'guide.pdf',
            subtitle: 'Ingested Document',
            type: 'PDF',
            category: 'doc',
            counts: '12 chunks · 5 nodes',
            lastSynced: '1h ago',
          ),
        ],
      ),
    );
    final container = ProviderContainer(
      overrides: [
        knowledgeHubRepositoryProvider.overrideWithValue(mockRepository),
      ],
    );
    addTearDown(container.dispose);

    container.read(knowledgeHubViewModelProvider);
    await Future.delayed(Duration.zero);
    await Future.delayed(Duration.zero);

    final synced = container.read(indexedKnowledgeSourcesProvider);
    expect(synced, hasLength(2));
    expect(synced[0].category, 'repo');
    expect(synced[0].type, 'Code AST');
    expect(synced[0].subtitle, '50 files · 200 nodes');
    expect(synced[1].category, 'doc');
    expect(synced[1].type, 'PDF');
    expect(synced[1].subtitle, '12 chunks · 5 nodes');
  });
}
