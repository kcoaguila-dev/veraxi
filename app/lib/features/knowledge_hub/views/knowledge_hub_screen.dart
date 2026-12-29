import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';
import 'package:veraxi_app/core/widgets/mobile_bottom_nav_capsule.dart';
import 'package:veraxi_app/features/chat/view_models/chat_view_model.dart';
import 'package:veraxi_app/core/providers/model_catalog_provider.dart';
import 'package:veraxi_app/core/providers/model_selection_provider.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:veraxi_app/core/providers/workspace_mode_provider.dart';
import 'package:veraxi_app/features/knowledge_hub/view_models/knowledge_hub_view_model.dart';

import 'package:veraxi_app/features/chat/views/widgets/chat_sidebar.dart';
import 'package:veraxi_app/core/sidebar_provider.dart';
import 'package:veraxi_app/core/widgets/desktop_sidebar_shell.dart';
import 'widgets/corpus_briefing_panel.dart';
import 'widgets/database_monitor_card.dart';
import 'widgets/repo_xray_panel.dart';
import 'widgets/schema_visual_builder.dart';
import 'package:veraxi_app/core/services/file_picker_service.dart';
import 'package:veraxi_app/core/widgets/model_selector_popup.dart';
import 'package:veraxi_app/core/widgets/veraxi_switch.dart';
part 'knowledge_hub_sources_table.dart';

class KnowledgeHubScreen extends ConsumerStatefulWidget {
  const KnowledgeHubScreen({super.key});

  @override
  ConsumerState<KnowledgeHubScreen> createState() => _KnowledgeHubScreenState();
}

class _KnowledgeHubScreenState extends ConsumerState<KnowledgeHubScreen> {
  final TextEditingController _textController = TextEditingController();
  final TextEditingController _customStopWordsController =
      TextEditingController();
  final TextEditingController _schemaSampleTextController =
      TextEditingController();
  final TextEditingController _urlController = TextEditingController();
  final TextEditingController _sourceSearchController = TextEditingController();

  /// Repo path shared with the embedded Repo X-Ray tab (Phase 6).
  final TextEditingController _hubRepoPathController = TextEditingController();
  bool _fastExtractionEnabled = false;
  final String _selectedLanguage = 'English';
  String _selectedModel = '';
  int _activeTab = 0;
  String _sourceCategoryFilter = 'ALL';
  String? _activeQueueItem;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (_selectedModel.isEmpty) {
        final chosen = ref.read(modelSelectionProvider).selectedModel;
        final fallback =
            ref.read(modelCatalogProvider).firstActiveModel() ?? '';
        setState(() {
          _selectedModel = (chosen != 'Select a model' && chosen.isNotEmpty)
              ? chosen
              : fallback;
        });
      }
      final q = ref.read(knowledgeHubViewModelProvider).queue;
      if (q.isNotEmpty) {
        ref.read(ingestionQueueProvider.notifier).state = q
            .map((j) => IngestionQueueItem(
                  jobId: j.jobId,
                  source: j.source,
                  stage: j.stage,
                  progress: j.progress,
                ))
            .toList();
      }
    });
  }

  void _submitUrl() {
    final url = _urlController.text.trim();
    if (url.isEmpty) return;
    setState(() {
      _activeQueueItem = url;
    });
    ref.read(knowledgeHubViewModelProvider.notifier).ingestUrl(
          url,
          fastExtraction: _fastExtractionEnabled,
          language: _selectedLanguage,
          model: _selectedModel,
          customStopWords: _customStopWordsController.text.trim(),
        );
    _urlController.clear();
  }

  @override
  void dispose() {
    _textController.dispose();
    _customStopWordsController.dispose();
    _schemaSampleTextController.dispose();
    _urlController.dispose();
    _sourceSearchController.dispose();
    _hubRepoPathController.dispose();
    super.dispose();
  }

  Widget _buildSchemaCard(ThemeData theme) {
    final state = ref.watch(knowledgeHubViewModelProvider);
    final viewModel = ref.read(knowledgeHubViewModelProvider.notifier);

    return Container(
      padding: const EdgeInsets.all(24),
      decoration: BoxDecoration(
        color: const Color(0xFF1A1A1D),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFF2D2D32)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'Information Extraction Rules',
            style: TextStyle(
              color: Color(0xFFF4F4F5),
              fontWeight: FontWeight.w600,
              fontSize: 16,
            ),
          ),
          const SizedBox(height: 4),
          const Text(
            'Define the entities and relationships that the AI should extract during ingestion.',
            style: TextStyle(
              color: Color(0xFFA1A1AA),
              fontSize: 13,
            ),
          ),
          const SizedBox(height: 20),
          LayoutBuilder(
            builder: (context, constraints) {
              final isMobile = constraints.maxWidth < 860;
              final autoGenerateSection = Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text(
                    'Auto-Generate from Sample',
                    style: TextStyle(
                      color: Color(0xFFE4E4E7),
                      fontSize: 13,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                  const SizedBox(height: 8),
                  TextField(
                    controller: _schemaSampleTextController,
                    maxLines: 7,
                    style:
                        const TextStyle(color: Color(0xFFF4F4F5), fontSize: 13),
                    decoration: InputDecoration(
                      hintText:
                          'Paste a sample of your text here (e.g., an abstract or executive summary). The AI will auto-generate an appropriate schema.',
                      hintStyle: const TextStyle(
                        color: Color(0xFF71717A),
                        fontSize: 12.5,
                      ),
                      filled: true,
                      fillColor: const Color(0xFF141416),
                      contentPadding: const EdgeInsets.all(14),
                      enabledBorder: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(8),
                        borderSide: const BorderSide(color: Color(0xFF2D2D32)),
                      ),
                      focusedBorder: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(8),
                        borderSide: const BorderSide(color: Color(0xFF3F3F46)),
                      ),
                    ),
                  ),
                  const SizedBox(height: 12),
                  ElevatedButton.icon(
                    onPressed: state.isIngesting
                        ? null
                        : () {
                            if (_schemaSampleTextController.text
                                .trim()
                                .isNotEmpty) {
                              viewModel.autoGenerateSchema(
                                  _schemaSampleTextController.text.trim());
                            }
                          },
                    icon: state.isIngesting
                        ? const SizedBox(
                            width: 14,
                            height: 14,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Icon(
                            Icons.auto_awesome,
                            size: 15,
                            color: Color(0xFFA78BFA),
                          ),
                    label: const Text('Auto-Generate'),
                    style: ElevatedButton.styleFrom(
                      backgroundColor: const Color(0xFF27272B),
                      foregroundColor: const Color(0xFFE4E4E7),
                      disabledBackgroundColor: const Color(0xFF1F1F23),
                      disabledForegroundColor: const Color(0xFF71717A),
                      elevation: 0,
                      shadowColor: Colors.transparent,
                      padding: const EdgeInsets.symmetric(
                        horizontal: 14,
                        vertical: 9,
                      ),
                      minimumSize: const Size(0, 32),
                      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                      textStyle: const TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w500,
                      ),
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(7),
                        side: const BorderSide(
                          color: Color(0xFF3A3A40),
                          width: 0.8,
                        ),
                      ),
                    ),
                  ),
                ],
              );
              final schemaVisualSection = SchemaVisualBuilder(
                initialSchema: state.schema,
                isSaving: state.isIngesting,
                onSave: (schema) {
                  viewModel.saveSchema(schema);
                },
              );

              if (isMobile) {
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    autoGenerateSection,
                    SizedBox(height: 32),
                    schemaVisualSection,
                  ],
                );
              }

              return Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(flex: 2, child: autoGenerateSection),
                  const SizedBox(width: 24),
                  Expanded(flex: 3, child: schemaVisualSection),
                ],
              );
            },
          ),
        ],
      ),
    );
  }

  Widget _buildCorpusHealthPill(KnowledgeHubState state) {
    final stats = state.stats;
    final vectorCount = stats?.vectorCount ?? 0;
    final nodeCount = stats?.nodeCount ?? 0;
    final sourceCount = (stats != null && stats.sourceCount > 0)
        ? stats.sourceCount
        : state.sources.length;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
      decoration: BoxDecoration(
        color: const Color(0xFF18181B),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: const Color(0xFF2D2D32)),
      ),
      child: Wrap(
        spacing: 14,
        runSpacing: 4,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          RichText(
            text: TextSpan(
              style: const TextStyle(color: Color(0xFFD4D4D8), fontSize: 11.5),
              children: [
                TextSpan(
                  text: '$sourceCount',
                  style: const TextStyle(
                      color: Color(0xFF34D399), fontWeight: FontWeight.w600),
                ),
                const TextSpan(text: ' sources'),
              ],
            ),
          ),
          RichText(
            text: TextSpan(
              style: const TextStyle(color: Color(0xFFD4D4D8), fontSize: 11.5),
              children: [
                TextSpan(
                  text: '$vectorCount',
                  style: const TextStyle(
                      color: Color(0xFF93C5FD), fontWeight: FontWeight.w600),
                ),
                const TextSpan(text: ' Qdrant pts'),
              ],
            ),
          ),
          RichText(
            text: TextSpan(
              style: const TextStyle(color: Color(0xFFD4D4D8), fontSize: 11.5),
              children: [
                TextSpan(
                  text: '$nodeCount',
                  style: const TextStyle(
                      color: Color(0xFFC4B5FD), fontWeight: FontWeight.w600),
                ),
                const TextSpan(text: ' Neo4j nodes'),
              ],
            ),
          ),
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Container(
                width: 7,
                height: 7,
                decoration: BoxDecoration(
                  color: state.isIngesting
                      ? const Color(0xFFFBBF24)
                      : const Color(0xFF10B981),
                  shape: BoxShape.circle,
                ),
              ),
              const SizedBox(width: 6),
              Text(
                state.isIngesting ? 'Syncing' : 'Synced',
                style: TextStyle(
                  color: state.isIngesting
                      ? const Color(0xFFFBBF24)
                      : const Color(0xFF34D399),
                  fontSize: 11.5,
                  fontWeight: FontWeight.w500,
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildAdminHeader(KnowledgeHubState state, bool isMobile) {
    Widget tabButton(int index, String label, {bool showDot = false}) {
      final selected = _activeTab == index;
      return InkWell(
        borderRadius: BorderRadius.circular(8),
        onTap: () => setState(() => _activeTab = index),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
          decoration: BoxDecoration(
            color: selected ? const Color(0xFF27272B) : Colors.transparent,
            borderRadius: BorderRadius.circular(8),
            border: selected
                ? Border.all(color: const Color(0xFF3A3A40), width: 0.8)
                : null,
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                label,
                style: TextStyle(
                  color: selected ? Colors.white : const Color(0xFFA1A1AA),
                  fontSize: 12.5,
                  fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
                ),
              ),
              if (showDot) ...[
                const SizedBox(width: 8),
                Container(
                  width: 6,
                  height: 6,
                  decoration: const BoxDecoration(
                    color: Color(0xFF10B981),
                    shape: BoxShape.circle,
                  ),
                ),
              ],
            ],
          ),
        ),
      );
    }

    return Container(
      padding: EdgeInsets.fromLTRB(
        isMobile ? 16 : 36,
        isMobile ? 10 : 18,
        isMobile ? 16 : 36,
        14,
      ),
      decoration: const BoxDecoration(
        color: Color(0xFF212121),
        border: Border(
          bottom: BorderSide(color: Color(0xFF2B2B2E), width: 1),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 16,
            runSpacing: 10,
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              if (!isMobile)
                const Text(
                  'Knowledge Hub',
                  style: TextStyle(
                    color: Colors.white,
                    fontSize: 18,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              _buildCorpusHealthPill(state),
            ],
          ),
          const SizedBox(height: 14),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              tabButton(0, 'Sources & Ingestion'),
              tabButton(1, 'Repo X-Ray'),
              tabButton(2, 'Corpus & Lineage'),
              tabButton(3, 'Schema & Extraction'),
              tabButton(4, 'Infra & Monitors', showDot: true),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildSourcesAndIngestionTab(
      ThemeData theme, KnowledgeHubState state) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _buildCompactIngestionBar(theme, state),
        if (state.isIngesting || state.queue.isNotEmpty) ...[
          const SizedBox(height: 16),
          _buildLiveIngestionQueueCard(state),
        ],
        const SizedBox(height: 20),
        _buildIndexedSourcesTable(state),
      ],
    );
  }

  Widget _buildCompactIngestionBar(ThemeData theme, KnowledgeHubState state) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: const Color(0xFF1A1A1D),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFF2D2D32)),
      ),
      child: LayoutBuilder(
        builder: (context, constraints) {
          final isNarrow = constraints.maxWidth < 820;
          final dropzone = InkWell(
            borderRadius: BorderRadius.circular(10),
            onTap: _pickAndUploadFile,
            child: Container(
              height: 116,
              padding: const EdgeInsets.symmetric(horizontal: 16),
              decoration: BoxDecoration(
                color: const Color(0xFF151518),
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: const Color(0xFF3A3A40)),
              ),
              child: const Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Icon(Icons.upload_rounded,
                      color: Color(0xFF9CA3AF), size: 24),
                  SizedBox(height: 8),
                  Text(
                    'Drop files to ingest (PDF, MD, TXT, CSV, DOCX, Images)',
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      color: Color(0xFFE4E4E7),
                      fontSize: 13,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                  SizedBox(height: 4),
                  Text(
                    'Dual-writes to Qdrant (dense + SPLADE) & Neo4j with linked IDs',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: Color(0xFF71717A), fontSize: 11),
                  ),
                ],
              ),
            ),
          );

          final urlAndModelControls = Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text(
                'Ingest URL or Git Repo',
                style: TextStyle(
                  color: Color(0xFFA1A1AA),
                  fontSize: 11.5,
                  fontWeight: FontWeight.w500,
                ),
              ),
              const SizedBox(height: 6),
              Row(
                children: [
                  Expanded(
                    child: SizedBox(
                      height: 36,
                      child: TextField(
                        controller: _urlController,
                        style: const TextStyle(
                            color: Colors.white, fontSize: 12.5),
                        decoration: InputDecoration(
                          isDense: true,
                          contentPadding: const EdgeInsets.symmetric(
                              horizontal: 12, vertical: 9),
                          hintText: 'https://example.com/docs or /path/to/repo',
                          hintStyle: const TextStyle(
                              color: Color(0xFF71717A), fontSize: 12.5),
                          filled: true,
                          fillColor: const Color(0xFF151518),
                          border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(8),
                            borderSide:
                                const BorderSide(color: Color(0xFF2E2E34)),
                          ),
                          enabledBorder: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(8),
                            borderSide:
                                const BorderSide(color: Color(0xFF2E2E34)),
                          ),
                        ),
                        onSubmitted: (_) => _submitUrl(),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  SizedBox(
                    height: 36,
                    child: ElevatedButton(
                      onPressed: state.isIngesting ? null : _submitUrl,
                      style: ElevatedButton.styleFrom(
                        backgroundColor: const Color(0xFF2563EB),
                        foregroundColor: Colors.white,
                        elevation: 0,
                        padding: const EdgeInsets.symmetric(horizontal: 18),
                        shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(8)),
                      ),
                      child: const Text(
                        'Ingest',
                        style: TextStyle(
                            fontSize: 12.5, fontWeight: FontWeight.w600),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              Wrap(
                spacing: 20,
                runSpacing: 8,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const Text(
                        'Extraction Model',
                        style: TextStyle(
                          color: Color(0xFFA1A1AA),
                          fontSize: 11,
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                      const SizedBox(height: 4),
                      InkWell(
                        borderRadius: BorderRadius.circular(6),
                        onTap: () {
                          showDialog(
                            context: context,
                            builder: (context) => ModelSelectorPopup(
                              selectedModel: _selectedModel,
                              onModelSelected: (model) {
                                setState(() => _selectedModel = model);
                                Navigator.of(context).pop();
                              },
                            ),
                          );
                        },
                        child: Container(
                          padding: const EdgeInsets.symmetric(
                              horizontal: 12, vertical: 6),
                          decoration: BoxDecoration(
                            color: const Color(0xFF232327),
                            borderRadius: BorderRadius.circular(6),
                            border: Border.all(color: const Color(0xFF323238)),
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(
                                _selectedModel,
                                style: const TextStyle(
                                    color: Color(0xFFE4E4E7), fontSize: 12),
                              ),
                              const SizedBox(width: 8),
                              const Icon(Icons.keyboard_arrow_down,
                                  size: 15, color: Color(0xFF9CA3AF)),
                            ],
                          ),
                        ),
                      ),
                    ],
                  ),
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      const Text(
                        'Fast Extraction (90% NLP)',
                        style: TextStyle(
                          color: Color(0xFFA1A1AA),
                          fontSize: 11.5,
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                      const SizedBox(width: 8),
                      VeraxiSwitch(
                        value: _fastExtractionEnabled,
                        onChanged: (v) =>
                            setState(() => _fastExtractionEnabled = v),
                        semanticLabel: 'Fast Extraction (90% NLP)',
                      ),
                    ],
                  ),
                ],
              ),
            ],
          );

          if (isNarrow) {
            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                dropzone,
                const SizedBox(height: 16),
                urlAndModelControls,
              ],
            );
          }

          return Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(child: dropzone),
              const SizedBox(width: 20),
              Expanded(child: urlAndModelControls),
            ],
          );
        },
      ),
    );
  }

  Future<void> _pickAndUploadFile() async {
    try {
      final result = await ref.read(filePickerServiceProvider).pickFiles(
        allowedExtensions: const [
          'pdf',
          'txt',
          'md',
          'csv',
          'html',
          'doc',
          'docx',
          'ppt',
          'pptx',
          'xls',
          'xlsx',
          'png',
          'jpg',
          'jpeg',
          'tiff',
          'bmp',
        ],
      );
      if (result.isNotEmpty && mounted) {
        final fileName = result.first.name;
        setState(() => _activeQueueItem = fileName);
        ScaffoldMessenger.of(context)
            .showSnackBar(const SnackBar(content: Text('Uploading file...')));
        final viewModel = ref.read(knowledgeHubViewModelProvider.notifier);
        final fileBytes = result.first.bytes;
        if (fileBytes != null && fileBytes.isNotEmpty) {
          await viewModel.ingestUpload(
            fileBytes,
            fileName,
            fastExtraction: _fastExtractionEnabled,
            language: _selectedLanguage,
            model: _selectedModel,
            customStopWords: _customStopWordsController.text.trim(),
          );
          if (mounted) {
            ScaffoldMessenger.of(context).showSnackBar(
                const SnackBar(content: Text('File queued for ingestion!')));
          }
        }
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('Upload failed: $e')));
      }
    }
  }

  Widget _buildLiveIngestionQueueCard(KnowledgeHubState state) {
    final activeTitle = state.queue.isNotEmpty
        ? state.queue.first.source
        : (_activeQueueItem ?? 'Ingesting document...');
    final activeStage = state.queue.isNotEmpty
        ? state.queue.first.stage
        : 'Chunking + Dual-Write';
    final progress = state.queue.isNotEmpty && state.queue.first.progress > 0
        ? state.queue.first.progress
        : null;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFF1F1F23),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: const Color(0xFF2E2E34)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Text(
                'INGESTION QUEUE',
                style: TextStyle(
                  color: Color(0xFF8E8E93),
                  fontSize: 11,
                  fontWeight: FontWeight.w600,
                  letterSpacing: 0.6,
                ),
              ),
              const Spacer(),
              Flexible(
                child: Text(
                  activeTitle,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    color: Color(0xFFF4F4F5),
                    fontSize: 12,
                    fontWeight: FontWeight.w500,
                  ),
                ),
              ),
              const SizedBox(width: 10),
              Text(
                activeStage,
                style: const TextStyle(color: Color(0xFF34D399), fontSize: 11),
              ),
            ],
          ),
          const SizedBox(height: 8),
          ClipRRect(
            borderRadius: BorderRadius.circular(2),
            child: LinearProgressIndicator(
              value: progress,
              minHeight: 4,
              backgroundColor: const Color(0xFF2A2A2F),
              valueColor:
                  const AlwaysStoppedAnimation<Color>(Color(0xFF10B981)),
            ),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) => _buildKnowledgeHubScaffold(context);
}
