// ignore_for_file: invalid_use_of_protected_member

part of 'knowledge_hub_screen.dart';

extension _KnowledgeHubScreenStatePart on _KnowledgeHubScreenState {
  Widget _buildIndexedSourcesTable(KnowledgeHubState hubState) {
    final sources = hubState.sources;
    final query = _sourceSearchController.text.trim().toLowerCase();
    final filtered = sources.where((s) {
      if (_sourceCategoryFilter == 'REPOS' && s.category != 'repo') {
        return false;
      }
      if (_sourceCategoryFilter == 'DOCS' && s.category != 'doc') {
        return false;
      }
      if (_sourceCategoryFilter == 'STALE' && !s.isStale) {
        return false;
      }
      if (query.isNotEmpty) {
        final hay = '${s.name} ${s.type} ${s.isStale ? 'stale' : 'indexed'}'
            .toLowerCase();
        if (!hay.contains(query)) return false;
      }
      return true;
    }).toList();

    final repoCount = sources.where((s) => s.category == 'repo').length;
    final docCount = sources.where((s) => s.category == 'doc').length;
    final staleCount = sources.where((s) => s.isStale).length;

    Widget chip(String key, String label, {bool isWarning = false}) {
      final selected = _sourceCategoryFilter == key;
      return InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: () => setState(() => _sourceCategoryFilter = key),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
          decoration: BoxDecoration(
            color: isWarning
                ? const Color(0xFF272017)
                : (selected
                    ? const Color(0xFF2A2A2F)
                    : const Color(0xFF18181B)),
            borderRadius: BorderRadius.circular(14),
            border: Border.all(
              color: isWarning
                  ? const Color(0xFF92400E)
                  : (selected
                      ? const Color(0xFF52525B)
                      : const Color(0xFF2F2F35)),
            ),
          ),
          child: Text(
            label,
            style: TextStyle(
              color: isWarning
                  ? const Color(0xFFFBBF24)
                  : (selected ? Colors.white : const Color(0xFFA1A1AA)),
              fontSize: 11.5,
              fontWeight: FontWeight.w500,
            ),
          ),
        ),
      );
    }

    return Container(
      decoration: BoxDecoration(
        color: const Color(0xFF1A1A1D),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFF2D2D32)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.all(14),
            child: Wrap(
              spacing: 12,
              runSpacing: 10,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                const Text(
                  'Indexed Sources',
                  style: TextStyle(
                    color: Color(0xFFF4F4F5),
                    fontSize: 14,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                SizedBox(
                  width: 260,
                  height: 30,
                  child: TextField(
                    controller: _sourceSearchController,
                    onChanged: (_) => setState(() {}),
                    style: const TextStyle(color: Colors.white, fontSize: 12),
                    decoration: InputDecoration(
                      isDense: true,
                      contentPadding: const EdgeInsets.symmetric(
                          horizontal: 12, vertical: 7),
                      hintText: 'Filter sources by name, type, or status...',
                      hintStyle: const TextStyle(
                          color: Color(0xFF71717A), fontSize: 12),
                      filled: true,
                      fillColor: const Color(0xFF151518),
                      border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(7),
                        borderSide: const BorderSide(color: Color(0xFF2E2E34)),
                      ),
                      enabledBorder: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(7),
                        borderSide: const BorderSide(color: Color(0xFF2E2E34)),
                      ),
                    ),
                  ),
                ),
                chip('ALL', 'All (${sources.length})'),
                chip('REPOS', 'Repos ($repoCount)'),
                chip('DOCS', 'Docs ($docCount)'),
                chip('STALE', 'Stale ($staleCount)', isWarning: true),
              ],
            ),
          ),
          const Divider(color: Color(0xFF2B2B30), height: 1),
          if (!hubState.sourcesLoaded)
            _buildSourcesLoadingSkeleton()
          else if (filtered.isEmpty)
            Padding(
              padding: const EdgeInsets.all(24),
              child: Text(
                sources.isEmpty
                    ? 'No indexed sources yet. Upload a document or ingest a URL above.'
                    : 'No sources match the current filter.',
                style:
                    const TextStyle(color: Color(0xFF71717A), fontSize: 12.5),
              ),
            )
          else
            for (final row in filtered)
              _buildSourceRow(
                row,
                isBusy: hubState.busySourceId == row.id,
              ),
        ],
      ),
    );
  }

  Widget _buildSourcesLoadingSkeleton() {
    return Column(
      children: [
        for (int i = 0; i < 3; i++)
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
            decoration: BoxDecoration(
              border: Border(
                bottom: i < 2
                    ? const BorderSide(color: Color(0xFF242428), width: 1)
                    : BorderSide.none,
              ),
            ),
            child: Row(
              children: [
                Container(
                  width: 160,
                  height: 12,
                  decoration: BoxDecoration(
                    color: const Color(0xFF27272B),
                    borderRadius: BorderRadius.circular(4),
                  ),
                ),
                const Spacer(),
                Container(
                  width: 72,
                  height: 12,
                  decoration: BoxDecoration(
                    color: const Color(0xFF232327),
                    borderRadius: BorderRadius.circular(4),
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }

  Future<void> _confirmDeleteSource(
    BuildContext context,
    IndexedSourceItem row,
  ) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF171717),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(12),
          side: const BorderSide(color: Color(0xFF2E2E34)),
        ),
        title: const Text(
          'Delete Indexed Source?',
          style: TextStyle(
            color: Colors.white,
            fontSize: 15,
            fontWeight: FontWeight.w600,
          ),
        ),
        content: Text(
          'Permanently purge "${row.name}" from both Neo4j and Qdrant? This cannot be undone.',
          style: const TextStyle(
            color: Color(0xFFA1A1AA),
            fontSize: 13,
            height: 1.45,
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text(
              'Cancel',
              style: TextStyle(color: Color(0xFFA1A1AA)),
            ),
          ),
          ElevatedButton(
            style: ElevatedButton.styleFrom(
              backgroundColor: const Color(0xFF7F1D1D),
              foregroundColor: const Color(0xFFFCA5A5),
            ),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('Delete Source'),
          ),
        ],
      ),
    );
    if (confirmed == true && mounted) {
      await ref.read(knowledgeHubViewModelProvider.notifier).deleteSource(row);
    }
  }

  Widget _buildSourceRow(IndexedSourceItem row, {required bool isBusy}) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
      decoration: const BoxDecoration(
        border: Border(
          bottom: BorderSide(color: Color(0xFF242428), width: 1),
        ),
      ),
      child: Wrap(
        spacing: 16,
        runSpacing: 10,
        crossAxisAlignment: WrapCrossAlignment.center,
        alignment: WrapAlignment.spaceBetween,
        children: [
          SizedBox(
            width: 240,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  row.name,
                  style: const TextStyle(
                    color: Color(0xFFF4F4F5),
                    fontSize: 13,
                    fontWeight: FontWeight.w500,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  row.subtitle,
                  style: const TextStyle(
                    color: Color(0xFF71717A),
                    fontSize: 11,
                  ),
                  overflow: TextOverflow.ellipsis,
                ),
              ],
            ),
          ),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
            decoration: BoxDecoration(
              color: const Color(0xFF27272A),
              borderRadius: BorderRadius.circular(6),
            ),
            child: Text(
              row.type,
              style: const TextStyle(color: Color(0xFFD4D4D8), fontSize: 11),
            ),
          ),
          Text(
            row.counts,
            style: const TextStyle(color: Color(0xFFD4D4D8), fontSize: 12.5),
          ),
          Text(
            row.lastSynced,
            style: TextStyle(
              color: row.isStale
                  ? const Color(0xFFFBBF24)
                  : const Color(0xFFA1A1AA),
              fontSize: 12,
            ),
          ),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
            decoration: BoxDecoration(
              color: row.isStale
                  ? const Color(0xFF272017)
                  : const Color(0xFF064E3B),
              borderRadius: BorderRadius.circular(6),
              border: row.isStale
                  ? Border.all(color: const Color(0xFF92400E), width: 0.8)
                  : null,
            ),
            child: Text(
              row.isStale ? 'Stale' : 'Indexed',
              style: TextStyle(
                color: row.isStale
                    ? const Color(0xFFFBBF24)
                    : const Color(0xFF34D399),
                fontSize: 11,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              InkWell(
                borderRadius: BorderRadius.circular(6),
                onTap: isBusy
                    ? null
                    : () => ref
                        .read(knowledgeHubViewModelProvider.notifier)
                        .reindexSource(row),
                child: Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                  decoration: BoxDecoration(
                    color: const Color(0xFF27272A),
                    borderRadius: BorderRadius.circular(6),
                    border:
                        Border.all(color: const Color(0xFF3F3F46), width: 0.8),
                  ),
                  child: Text(
                    isBusy ? 'Working…' : 'Re-index',
                    style: const TextStyle(
                        color: Color(0xFFD4D4D8), fontSize: 11.5),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              InkWell(
                borderRadius: BorderRadius.circular(6),
                onTap: isBusy ? null : () => _confirmDeleteSource(context, row),
                child: Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                  decoration: BoxDecoration(
                    color: const Color(0xFF27272A),
                    borderRadius: BorderRadius.circular(6),
                    border:
                        Border.all(color: const Color(0xFF3F3F46), width: 0.8),
                  ),
                  child: const Text(
                    'Del',
                    style: TextStyle(color: Color(0xFFFCA5A5), fontSize: 11.5),
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildInfraMonitorsTab(ThemeData theme) {
    final stats = ref.watch(knowledgeHubViewModelProvider).stats;
    final qdrantTelemetry = stats != null
        ? '${stats.vectorCount} vectors · ${stats.sourceCount} indexed sources'
        : null;
    final neo4jTelemetry =
        stats != null ? '${stats.nodeCount} graph nodes' : null;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          'Database Monitors',
          style: TextStyle(
            color: Color(0xFFF4F4F5),
            fontWeight: FontWeight.w600,
            fontSize: 16,
          ),
        ),
        const SizedBox(height: 4),
        const Text(
          'Launch web dashboards to inspect the raw Qdrant and Neo4j databases.',
          style: TextStyle(
            color: Color(0xFFA1A1AA),
            fontSize: 13,
          ),
        ),
        const SizedBox(height: 16),
        LayoutBuilder(
          builder: (context, constraints) {
            final qdrantCard = DatabaseMonitorCard(
              title: 'Qdrant',
              subtitle: 'Vector Database',
              url: const String.fromEnvironment('QDRANT_DASHBOARD_URL',
                  defaultValue: 'http://localhost:6333/dashboard'),
              icon: Icons.data_array,
              telemetry: qdrantTelemetry,
            );
            final neo4jCard = DatabaseMonitorCard(
              title: 'Neo4j',
              subtitle: 'Knowledge Graph',
              url: const String.fromEnvironment('NEO4J_DASHBOARD_URL',
                  defaultValue: 'http://localhost:7474'),
              icon: Icons.hub,
              telemetry: neo4jTelemetry,
            );
            if (constraints.maxWidth < 600) {
              return Column(
                children: [
                  qdrantCard,
                  const SizedBox(height: 16),
                  neo4jCard,
                ],
              );
            }
            return Row(
              children: [
                Expanded(child: qdrantCard),
                const SizedBox(width: 16),
                Expanded(child: neo4jCard),
              ],
            );
          },
        ),
      ],
    );
  }

  Widget _buildKnowledgeHubScaffold(BuildContext context) {
    final theme = Theme.of(context);
    final isSidebarOpen = ref.watch(sidebarStateProvider);
    final hubState = ref.watch(knowledgeHubViewModelProvider);

    ref.listen<KnowledgeHubState>(knowledgeHubViewModelProvider,
        (previous, next) {
      if (previous?.queue != next.queue ||
          previous?.isIngesting != next.isIngesting) {
        final mapped = next.queue
            .map((j) => IngestionQueueItem(
                  jobId: j.jobId,
                  source: j.source,
                  stage: j.stage,
                  progress: j.progress,
                ))
            .toList();
        if (mapped.isEmpty && next.isIngesting) {
          mapped.add(IngestionQueueItem(
            jobId: 'active',
            source: _activeQueueItem ?? 'Ingesting document...',
            stage: 'Chunking + Dual-Write',
            progress: 0.5,
          ));
        }
        ref.read(ingestionQueueProvider.notifier).state = mapped;
      }
      if (previous?.successMessage != next.successMessage &&
          next.successMessage != null) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text(next.successMessage!),
            backgroundColor: Colors.green.shade800));
      }
      if (previous?.error != next.error && next.error != null) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text('Error: ${next.error}'),
            backgroundColor: Colors.red.shade800));
      }
    });

    return Scaffold(
      backgroundColor: Theme.of(context).scaffoldBackgroundColor,
      bottomNavigationBar: (MediaQuery.sizeOf(context).width < 800 &&
              MediaQuery.viewInsetsOf(context).bottom == 0)
          ? MobileBottomNavCapsule(
              activeTab: MobileWorkspaceTab.knowledge,
              onSelectTab: (tab) {
                switch (tab) {
                  case MobileWorkspaceTab.chat:
                    ref.read(workspaceModeProvider.notifier).state =
                        WorkspaceMode.chat;
                    ref.read(chatViewModelProvider.notifier).exitProject();
                    context.go('/chat');
                  case MobileWorkspaceTab.projects:
                    ref.read(workspaceModeProvider.notifier).state =
                        WorkspaceMode.chat;
                    ref
                        .read(chatViewModelProvider.notifier)
                        .openAllProjectsDashboard();
                    context.go('/chat');
                  case MobileWorkspaceTab.code:
                    ref.read(workspaceModeProvider.notifier).state =
                        WorkspaceMode.code;
                    context.go('/chat');
                  case MobileWorkspaceTab.knowledge:
                    break;
                }
              },
            )
          : null,
      drawer: Builder(builder: (context) {
        return SizedBox(
          width: MediaQuery.sizeOf(context).width,
          child: Drawer(
            backgroundColor: const Color(0xFF171717),
            shape:
                const RoundedRectangleBorder(borderRadius: BorderRadius.zero),
            child: const ChatSidebar(
              isSidebarOpen: true,
              isMobile: true,
              isKnowledgeHubRoute: true,
            ),
          ),
        );
      }),
      body: LayoutBuilder(
        builder: (context, constraints) {
          final isMobile = constraints.maxWidth < 800;
          final content = SafeArea(
            child: Column(
              children: [
                if (isMobile)
                  Padding(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                    child: Row(
                      children: [
                        IconButton(
                          icon:
                              const Icon(Icons.menu, color: Color(0xFFB4B4B4)),
                          onPressed: () => Scaffold.of(context).openDrawer(),
                        ),
                        const SizedBox(width: 8),
                        const Text('Knowledge Hub',
                            style: TextStyle(
                                color: Color(0xFFE0E0E0),
                                fontSize: 16,
                                fontWeight: FontWeight.w600)),
                      ],
                    ),
                  ),
                _buildAdminHeader(hubState, isMobile),
                Expanded(
                  child: IndexedStack(
                    index: _activeTab,
                    children: [
                      SingleChildScrollView(
                        padding: EdgeInsets.all(isMobile ? 16.0 : 36.0),
                        child: _buildSourcesAndIngestionTab(theme, hubState),
                      ),
                      SingleChildScrollView(
                        padding: EdgeInsets.all(isMobile ? 16.0 : 36.0),
                        child: RepoXrayPanel(
                          repoPathController: _hubRepoPathController,
                        ),
                      ),
                      SingleChildScrollView(
                        padding: EdgeInsets.all(isMobile ? 16.0 : 36.0),
                        child: const CorpusBriefingPanel(),
                      ),
                      SingleChildScrollView(
                        padding: EdgeInsets.all(isMobile ? 16.0 : 36.0),
                        child: _buildSchemaCard(theme),
                      ),
                      SingleChildScrollView(
                        padding: EdgeInsets.all(isMobile ? 16.0 : 36.0),
                        child: _buildInfraMonitorsTab(theme),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          );
          if (isMobile) return content;
          return DesktopSidebarShell(
            isSidebarOpen: isSidebarOpen,
            onOpenSidebar: () =>
                ref.read(sidebarStateProvider.notifier).state = true,
            sidebar: const ChatSidebar(
              isSidebarOpen: true,
              isMobile: false,
              isKnowledgeHubRoute: true,
            ),
            body: content,
          );
        },
      ),
    );
  }
}
