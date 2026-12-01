import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:mocktail/mocktail.dart';
import 'package:veraxi_app/core/network/api_client.dart';
import 'package:veraxi_app/core/providers/indexed_sources_provider.dart';
import 'package:veraxi_app/core/providers/workspace_mode_provider.dart';
import 'package:veraxi_app/core/theme.dart';
import 'package:veraxi_app/features/chat/views/widgets/code_sources_popover.dart';

class _MockApiClient extends Mock implements ApiClient {}

void main() {
  Widget buildHarness({
    List<IndexedRepoItem> repos = const [],
    String? activeRepoKey,
    List<IndexedSourceSummary> knowledgeSources = const [],
    CodeSelectedSources initialSelected = const CodeSelectedSources(),
    WorkspaceMode workspaceMode = WorkspaceMode.code,
    ApiClient? apiClient,
  }) {
    return ProviderScope(
      overrides: [
        if (apiClient != null) apiClientProvider.overrideWithValue(apiClient),
        workspaceModeProvider.overrideWith((ref) => workspaceMode),
        indexedReposProvider.overrideWith((ref) => repos),
        selectedIndexedRepoProvider.overrideWith((ref) => activeRepoKey),
        indexedKnowledgeSourcesProvider.overrideWith((ref) => knowledgeSources),
        indexedKnowledgeSourcesLoadedProvider.overrideWith((ref) => true),
        codeSelectedSourcesProvider.overrideWith((ref) => initialSelected),
      ],
      child: MaterialApp(
        theme: AppTheme.darkTheme,
        home: const Scaffold(
          body: Align(
            alignment: Alignment.bottomCenter,
            child: Padding(
              padding: EdgeInsets.all(24),
              child: CodeSourcesPill(),
            ),
          ),
        ),
      ),
    );
  }

  group('parseIndexedSourceSummaries', () {
    test('preserves category, type, and counts-based subtitle', () {
      final parsed = parseIndexedSourceSummaries({
        'sources': [
          {
            'id': 'kcoaguila-dev/veraxi',
            'name': 'kcoaguila-dev/veraxi',
            'category': 'repo',
            'type': 'Code AST',
            'counts': '42 files · 310 nodes',
          },
          {
            'id': 'guide.pdf',
            'name': 'guide.pdf',
            'category': 'doc',
            'type': 'PDF',
            'counts': '12 chunks · 5 nodes',
          },
          {
            'id': 'nvd_kev_catalog',
            'name': 'NVD + CISA KEV Catalog',
            'category': 'feed',
            'type': 'Vuln Graph',
            'counts': '42 CVE · 3 KEV',
          },
        ],
      });

      expect(parsed, hasLength(3));
      expect(parsed[0].category, 'repo');
      expect(parsed[0].type, 'Code AST');
      expect(parsed[0].subtitle, '42 files · 310 nodes');
      expect(parsed[1].category, 'doc');
      expect(parsed[1].type, 'PDF');
      expect(parsed[1].subtitle, '12 chunks · 5 nodes');
      expect(parsed[2].category, 'feed');
    });
  });

  group('CodeSourcesPill & popover separation', () {
    const repos = [
      IndexedRepoItem(
        repoKey: 'kcoaguila-dev/veraxi',
        displayName: 'kcoaguila-dev/veraxi',
        fileCount: 100,
        symbolCount: 500,
      ),
      IndexedRepoItem(
        repoKey: 'veraxi/docs-site',
        displayName: 'veraxi/docs-site',
        fileCount: 25,
        symbolCount: 80,
      ),
    ];

    const mixedKnowledgeSources = [
      IndexedSourceSummary(
        id: 'kcoaguila-dev/veraxi',
        name: 'kcoaguila-dev/veraxi',
        subtitle: '100 files · 500 nodes',
        category: 'repo',
        type: 'Code AST',
      ),
      IndexedSourceSummary(
        id: 'veraxi/docs-site',
        name: 'veraxi/docs-site',
        subtitle: '25 files · 80 nodes',
        category: 'repo',
        type: 'Code AST',
      ),
      IndexedSourceSummary(
        id: 'nvd_kev_catalog',
        name: 'NVD + CISA KEV Catalog',
        subtitle: '42 CVE · 3 KEV',
        category: 'feed',
        type: 'Vuln Graph',
      ),
      IndexedSourceSummary(
        id: 'financial-shenanigans.pdf',
        name: 'Financial Shenanigans',
        subtitle: '142 chunks · 38 nodes',
        category: 'doc',
        type: 'PDF',
      ),
    ];

    testWidgets(
        'shows All sources when only activeRepoKey is in repoKeys (no ghost count)',
        (WidgetTester tester) async {
      await tester.pumpWidget(buildHarness(
        repos: repos,
        activeRepoKey: 'kcoaguila-dev/veraxi',
        knowledgeSources: mixedKnowledgeSources,
        initialSelected: const CodeSelectedSources(
          repoKeys: {'kcoaguila-dev/veraxi'},
        ),
      ));
      await tester.pumpAndSettle();

      expect(find.text('All sources'), findsOneWidget);
      expect(find.text('1 sources'), findsNothing);
    });

    testWidgets(
        'uses singular 1 source and plural N sources for extra selections',
        (WidgetTester tester) async {
      await tester.pumpWidget(buildHarness(
        repos: repos,
        activeRepoKey: 'kcoaguila-dev/veraxi',
        knowledgeSources: mixedKnowledgeSources,
        initialSelected: const CodeSelectedSources(
          repoKeys: {'kcoaguila-dev/veraxi'},
          docIds: {'financial-shenanigans.pdf'},
        ),
      ));
      await tester.pumpAndSettle();

      expect(find.text('1 source'), findsOneWidget);

      final container = ProviderScope.containerOf(
        tester.element(find.byType(CodeSourcesPill)),
      );
      container.read(codeSelectedSourcesProvider.notifier).state =
          const CodeSelectedSources(
        repoKeys: {'kcoaguila-dev/veraxi', 'veraxi/docs-site'},
        docIds: {'financial-shenanigans.pdf'},
      );
      await tester.pumpAndSettle();

      expect(find.text('2 sources'), findsOneWidget);
    });

    testWidgets(
        'shows Active Workspace banner and excludes repos/feeds from Knowledge Hub Docs',
        (WidgetTester tester) async {
      await tester.pumpWidget(buildHarness(
        repos: repos,
        activeRepoKey: 'kcoaguila-dev/veraxi',
        knowledgeSources: mixedKnowledgeSources,
        initialSelected: const CodeSelectedSources(
          repoKeys: {'kcoaguila-dev/veraxi'},
        ),
      ));
      await tester.pumpAndSettle();

      await tester.tap(find.text('All sources'));
      await tester.pumpAndSettle();

      // Active workspace banner is visible and read-only.
      expect(find.text('Active Workspace'), findsOneWidget);
      expect(find.text('Included'), findsOneWidget);
      // Active repo appears once (in the Active Workspace banner), not as a checkbox.
      expect(find.text('kcoaguila-dev/veraxi'), findsOneWidget);

      // Reference Repos shows only other repos, not duplicated under Docs.
      expect(find.text('Reference Repos'), findsOneWidget);
      expect(find.text('veraxi/docs-site'), findsOneWidget);

      // Knowledge Hub Docs shows only category == 'doc'.
      expect(find.text('Knowledge Hub Docs'), findsOneWidget);
      expect(find.text('Financial Shenanigans'), findsOneWidget);
      expect(find.text('NVD + CISA KEV Catalog'), findsNothing);

      // Deselect all is hidden when nothing is selected; Select all is shown.
      expect(find.text('Select all'), findsOneWidget);
      expect(find.text('Deselect all'), findsNothing);
    });

    testWidgets(
        'in Chat Mode hides Active Workspace banner and shows repos as opt-in',
        (WidgetTester tester) async {
      await tester.pumpWidget(buildHarness(
        repos: repos,
        activeRepoKey: 'kcoaguila-dev/veraxi',
        knowledgeSources: mixedKnowledgeSources,
        workspaceMode: WorkspaceMode.chat,
      ));
      await tester.pumpAndSettle();

      await tester.tap(find.text('All sources'));
      await tester.pumpAndSettle();

      expect(find.text('Active Workspace'), findsNothing);
      expect(find.text('Indexed Repos'), findsOneWidget);
      expect(find.text('kcoaguila-dev/veraxi'), findsOneWidget);
      expect(find.text('Knowledge Hub Docs'), findsOneWidget);
    });

    testWidgets(
        'Select all toggles to Deselect all and clears instantly without modal',
        (WidgetTester tester) async {
      await tester.pumpWidget(buildHarness(
        repos: repos,
        activeRepoKey: 'kcoaguila-dev/veraxi',
        knowledgeSources: mixedKnowledgeSources,
        initialSelected: const CodeSelectedSources(
          repoKeys: {'kcoaguila-dev/veraxi'},
        ),
      ));
      await tester.pumpAndSettle();

      await tester.tap(find.text('All sources'));
      await tester.pumpAndSettle();

      await tester.tap(find.text('Select all'));
      await tester.pumpAndSettle();

      final container = ProviderScope.containerOf(
        tester.element(find.byType(CodeSourcesPill)),
      );
      final afterSelectAll = container.read(codeSelectedSourcesProvider);
      expect(afterSelectAll.repoKeys,
          {'kcoaguila-dev/veraxi', 'veraxi/docs-site'});
      expect(afterSelectAll.docIds, {'financial-shenanigans.pdf'});
      expect(find.text('2 sources'), findsOneWidget);

      // Button now toggles to Deselect all and clears in one tap (no dialog).
      expect(find.text('Deselect all'), findsOneWidget);
      expect(find.text('Select all'), findsNothing);
      await tester.tap(find.text('Deselect all'));
      await tester.pumpAndSettle();

      final afterDeselectAll = container.read(codeSelectedSourcesProvider);
      expect(afterDeselectAll.repoKeys, {'kcoaguila-dev/veraxi'});
      expect(afterDeselectAll.docIds, isEmpty);
      expect(find.text('All sources'), findsOneWidget);
      expect(find.text('Select all'), findsOneWidget);
    });

    testWidgets('Select all / Deselect all respects active search filter',
        (WidgetTester tester) async {
      const twoDocs = [
        IndexedSourceSummary(
          id: 'doc-a.pdf',
          name: 'Alpha Guide',
          subtitle: '10 chunks',
          category: 'doc',
          type: 'PDF',
        ),
        IndexedSourceSummary(
          id: 'doc-b.pdf',
          name: 'Beta Manual',
          subtitle: '20 chunks',
          category: 'doc',
          type: 'PDF',
        ),
      ];

      await tester.pumpWidget(buildHarness(
        repos: repos,
        activeRepoKey: 'kcoaguila-dev/veraxi',
        knowledgeSources: twoDocs,
        initialSelected: const CodeSelectedSources(
          repoKeys: {'kcoaguila-dev/veraxi'},
        ),
      ));
      await tester.pumpAndSettle();

      await tester.tap(find.text('All sources'));
      await tester.pumpAndSettle();

      await tester.enterText(find.byType(TextField), 'Alpha');
      await tester.pumpAndSettle();

      await tester.tap(find.text('Select all'));
      await tester.pumpAndSettle();

      final container = ProviderScope.containerOf(
        tester.element(find.byType(CodeSourcesPill)),
      );
      expect(container.read(codeSelectedSourcesProvider).docIds, {'doc-a.pdf'});
      expect(find.text('Deselect all'), findsOneWidget);
    });

    testWidgets(
        'per-row trash icon deletes Knowledge Hub doc after confirmation',
        (WidgetTester tester) async {
      final mockApi = _MockApiClient();
      const deletedResponse = {
        'status': 'deleted',
        'source_id': 'financial-shenanigans.pdf',
      };
      when(() => mockApi.delete(any()))
          .thenAnswer((_) async => deletedResponse);

      await tester.pumpWidget(buildHarness(
        repos: repos,
        activeRepoKey: 'kcoaguila-dev/veraxi',
        knowledgeSources: mixedKnowledgeSources,
        initialSelected: const CodeSelectedSources(
          repoKeys: {'kcoaguila-dev/veraxi'},
          docIds: {'financial-shenanigans.pdf'},
        ),
        apiClient: mockApi,
      ));
      await tester.pumpAndSettle();

      await tester.tap(find.text('1 source'));
      await tester.pumpAndSettle();

      // Only the single Knowledge Hub Doc row has a trash icon (not Reference Repos).
      expect(find.byIcon(Icons.delete_outline), findsOneWidget);

      await tester.tap(find.byIcon(Icons.delete_outline));
      await tester.pumpAndSettle();

      expect(find.text('Delete source?'), findsOneWidget);
      await tester.tap(find.text('Delete'));
      await tester.pumpAndSettle();

      const expectedUrl =
          '/admin/sources?source_id=financial-shenanigans.pdf&category=doc';
      verify(() => mockApi.delete(expectedUrl)).called(1);

      final container = ProviderScope.containerOf(
        tester.element(find.byType(CodeSourcesPill)),
      );
      expect(
        container
            .read(indexedKnowledgeSourcesProvider)
            .where((s) => s.id == 'financial-shenanigans.pdf'),
        isEmpty,
      );
      expect(container.read(codeSelectedSourcesProvider).docIds, isEmpty);
      expect(find.text('All sources'), findsOneWidget);
    });
  });
}
