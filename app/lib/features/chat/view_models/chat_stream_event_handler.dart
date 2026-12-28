// ignore_for_file: invalid_use_of_protected_member, invalid_use_of_visible_for_testing_member
part of 'chat_view_model.dart';

extension _ChatStreamEventHandler on ChatViewModel {
  void _handleStreamEvent(Map<String, dynamic> event) {
    // Code Mode Phase 2/5: the per-turn files_changed summary arrives
    // as its own SSE frame (`{'type': 'files_changed', ...diff}`),
    // after the chain ends and before [DONE]. Attach it to the
    // streaming assistant message so its FilesChangedCard renders.
    if (event['type'] == 'files_changed') {
      _updateLastMessage(
        filesChanged: FilesChangedSummary.fromJson(event),
      );
      return;
    }
    if (event.containsKey('error')) {
      final rawError = event['error'].toString();
      if (event['code'] == 'quota_exhausted') {
        _acpNotifier?.markQuotaExhausted(rawError);
      }
      String uiError = rawError;
      if (rawError.contains("API key") ||
          rawError.contains("API_KEY_INVALID") ||
          rawError.contains("AuthenticationError")) {
        uiError = "Please check your API key in Settings -> API Keys.";
      } else if (rawError.contains("model_not_found") ||
          rawError.contains("does not have access to model") ||
          rawError.contains("selected model is unavailable")) {
        uiError =
            "The selected model is unavailable. Please choose another model.";
      } else if (rawError.contains("quota") ||
          rawError.contains("rate limit") ||
          rawError.contains("RateLimitError")) {
        uiError =
            "This provider has reached its quota or rate limit. Please switch models or try again later.";
      } else if (rawError.contains("Internal server error:")) {
        final match = RegExp(r"Internal server error: ([^:]+): (.+)")
            .firstMatch(rawError);
        if (match != null) {
          uiError = match.group(2) ?? rawError;
        }
      }
      _updateLastMessage(
          content: "Error: $uiError",
          isStreaming: false,
          isError: true,
          activity: _markRunningActivityAsErrored());
      return;
    }

    final type = event['event']; // astream_events v2 provides 'event'
    if (type == 'acp_permission_request') {
      _acpNotifier?.setPendingPermission(AcpPermissionPrompt.fromEvent(event));
      return;
    }
    if (type == 'metadata') {
      final data = event['data'];
      bool shouldLoad = false;
      if (data != null) {
        if (data['thread_id'] != null) {
          final isNewThread = state.threadId == null;
          final newThreadId = data['thread_id'] as String;
          state = state.copyWith(threadId: newThreadId);
          _persistActiveThreadId(newThreadId);
          if (isNewThread && state.activeProjectId != null) {
            try {
              _repository
                  .assignThreadToProject(newThreadId, state.activeProjectId)
                  .catchError((e, s) {
                Sentry.captureException(e, stackTrace: s);
              });
            } catch (e, s) {
              Sentry.captureException(e, stackTrace: s);
            }
          }
        }
        if (data['thread_title'] != null) {
          _applyThreadTitle(data['thread_title'] as String);
          shouldLoad = true;
        }
        if (data['metrics'] is Map) {
          _updateLastMessage(
              metrics: Map<String, dynamic>.from(data['metrics'] as Map));
        }
      }
      if (shouldLoad) {
        loadThreads();
      }
      return;
    }
    if (type == 'on_step_start') {
      final step = (event['step'] as num?)?.toInt() ?? 1;
      final name = event['name'] as String? ?? 'Processing';
      final description =
          event['description'] as String? ?? 'Working on your request...';
      final current = state.messages.last;
      final activity = List<ActivityStep>.from(current.activity);
      final existingIndex = activity.indexWhere((item) => item.number == step);
      for (var index = 0; index < activity.length; index++) {
        if (index != existingIndex &&
            activity[index].status == ActivityStepStatus.running) {
          activity[index] = activity[index].copyWith(
            status: ActivityStepStatus.complete,
          );
        }
      }
      final nextStep = ActivityStep(
        number: step,
        name: name,
        description: description,
        status: ActivityStepStatus.running,
        toolEvents:
            existingIndex >= 0 ? activity[existingIndex].toolEvents : const [],
      );
      if (existingIndex >= 0) {
        activity[existingIndex] = nextStep;
      } else {
        activity.add(nextStep);
      }
      _updateLastMessage(
        activeTool: 'Step $step: $description',
        activity: activity,
      );
      return;
    } else if (type == 'on_reasoning_stream') {
      final text = event['data']?['text'] ?? '';
      if (text is String && text.isNotEmpty && state.messages.isNotEmpty) {
        final last = state.messages.last;
        final currentReasoning = last.reasoning ?? '';
        final updatedReasoning = currentReasoning + text;
        final msgs = List<ChatMessage>.from(state.messages);
        msgs[msgs.length - 1] = last.copyWith(reasoning: updatedReasoning);
        state = state.copyWith(messages: msgs);
      }
      return;
    } else if (type == 'on_reasoning_end') {
      // The backend SSE payload nests the timing under 'data'; the
      // top-level keys are kept as a fallback for other producers.
      final seconds = (event['data']?['seconds'] as num?)?.toDouble() ??
          (event['seconds'] as num?)?.toDouble() ??
          ((event['data']?['duration_ms'] as num?) != null
              ? (event['data']['duration_ms'] as num).toDouble() / 1000.0
              : null) ??
          ((event['duration_ms'] as num?) != null
              ? (event['duration_ms'] as num).toDouble() / 1000.0
              : null);
      if (seconds != null && state.messages.isNotEmpty) {
        final last = state.messages.last;
        final msgs = List<ChatMessage>.from(state.messages);
        msgs[msgs.length - 1] =
            last.copyWith(reasoningDurationSeconds: seconds);
        state = state.copyWith(messages: msgs);
      }
      return;
    } else if (type == 'on_chat_model_stream') {
      final chunk = event['data']?['chunk'];
      if (chunk != null) {
        final content = chunk['content'];
        if (content != null && content is String) {
          final msgs = List<ChatMessage>.from(state.messages);
          final last = msgs.last;

          // Remove the default 'Thinking...' if this is the first chunk of real text
          String newContent = last.content;
          if (newContent == 'Thinking...') {
            newContent = '';
          }
          newContent += content;

          msgs[msgs.length - 1] = last.copyWith(content: newContent);
          state = state.copyWith(messages: msgs);
        }
      }
    } else if (type == 'on_tool_start') {
      final toolName = event['name'];
      final friendlyName = event['label'] ?? _friendlyToolLabel(toolName);
      final step = event['step'];
      final stepPrefix = step != null ? 'Step $step: ' : '';
      final runId =
          event['run_id'] ?? DateTime.now().millisecondsSinceEpoch.toString();
      final args = event['data']?['input'] ?? {};

      if (state.messages.isNotEmpty) {
        final last = state.messages.last;
        final newEvents = List<ToolEvent>.from(last.toolEvents);
        final toolEvent = ToolEvent(
          id: runId,
          name: toolName,
          args: args is Map ? Map<String, dynamic>.from(args) : {},
          isComplete: false,
        );
        newEvents.add(toolEvent);
        final activity = _addToolToActivity(
          last.activity,
          step is num ? step.toInt() : null,
          toolEvent,
        );
        _updateLastMessage(
          activeTool: '$stepPrefix$friendlyName...',
          toolEvents: newEvents,
          activity: activity,
        );
      } else {
        _updateLastMessage(activeTool: '$stepPrefix$friendlyName...');
      }
    } else if (type == 'on_tool_end') {
      final runId = event['run_id'];
      final output = event['data']?['output'];
      final artifact = event['data']?['artifact'];

      if (state.messages.isNotEmpty && runId != null) {
        final last = state.messages.last;
        final newEvents = last.toolEvents.map((t) {
          if (t.id == runId) {
            return t.copyWith(
              isComplete: true,
              result: artifact ?? output,
              durationMs: (event['duration_ms'] as num?)?.toInt(),
              summary: event['summary'] as String?,
            );
          }
          return t;
        }).toList();
        final activity = last.activity.map((step) {
          final updatedTools = step.toolEvents.map((tool) {
            if (tool.id == runId) {
              return tool.copyWith(
                isComplete: true,
                result: artifact ?? output,
                durationMs: (event['duration_ms'] as num?)?.toInt(),
                summary: event['summary'] as String?,
              );
            }
            return tool;
          }).toList();
          if (!updatedTools.any((tool) => tool.id == runId)) return step;
          return step.copyWith(
            toolEvents: updatedTools,
            status: event['status'] == 'error'
                ? ActivityStepStatus.error
                : step.status,
          );
        }).toList();
        _updateLastMessage(
          activeTool: null,
          toolEvents: newEvents,
          activity: activity,
        );
      } else {
        _updateLastMessage(activeTool: null); // Clear tool indicator
      }
    } else if (type == 'on_chain_end' && event['name'] == 'LangGraph') {
      // Graph finished
      Map<String, dynamic>? updatedMetrics;
      if (state.messages.isNotEmpty) {
        final lastMsg = state.messages.last;
        updatedMetrics = Map<String, dynamic>.from(lastMsg.metrics ?? {});
        if (_currentRequestStartTime != null) {
          final elapsed = DateTime.now()
                  .difference(_currentRequestStartTime!)
                  .inMilliseconds /
              1000.0;
          updatedMetrics['generation_seconds'] = elapsed;
        }
        updatedMetrics['response_at'] =
            DateTime.now().toUtc().toIso8601String();
      }
      final activity = state.messages.isNotEmpty
          ? state.messages.last.activity.map((step) {
              if (step.status != ActivityStepStatus.error) {
                return step.copyWith(status: ActivityStepStatus.complete);
              }
              return step;
            }).toList()
          : const <ActivityStep>[];
      final finalContent = _extractFinalAssistantContent(event);
      final reconciledContent = (finalContent != null &&
              state.messages.isNotEmpty &&
              state.messages.last.role == 'assistant' &&
              finalContent != state.messages.last.content)
          ? finalContent
          : null;
      _updateLastMessage(
        content: reconciledContent,
        isStreaming: false,
        activeTool: null,
        metrics: updatedMetrics,
        activity: activity,
      );
      state = state.copyWith(isLoading: false);
      _currentRequestStartTime = null;

      // If this was a new chat, we need to extract the thread ID from somewhere, or reload threads
      loadThreads();
    }
  }

  /// Extracts the authoritative final assistant message content from a
  /// LangGraph `on_chain_end` event so post-stream backend mutations
  /// (e.g. deterministic artifact block attachment) appear immediately.
  String? _extractFinalAssistantContent(Map<String, dynamic> event) {
    final output = event['data']?['output'];
    if (output is! Map) return null;
    final messages = output['messages'];
    if (messages is! List || messages.isEmpty) return null;
    for (var i = messages.length - 1; i >= 0; i--) {
      final msg = messages[i];
      if (msg is! Map) continue;
      final type = msg['type'] ?? msg['role'];
      if (type != 'ai' && type != 'assistant') continue;
      final content = msg['content'];
      if (content is String && content.isNotEmpty) return content;
    }
    return null;
  }

  void _updateLastMessage(
      {String? content,
      bool? isStreaming,
      String? activeTool,
      String? reasoning,
      double? reasoningDurationSeconds,
      List<ToolEvent>? toolEvents,
      List<ActivityStep>? activity,
      bool? isError,
      Map<String, dynamic>? metrics,
      FilesChangedSummary? filesChanged}) {
    if (state.messages.isEmpty) return;
    final msgs = List<ChatMessage>.of(state.messages, growable: false);
    final last = msgs.last;

    msgs[msgs.length - 1] = ChatMessage(
      id: last.id,
      role: last.role,
      content: content ?? last.content,
      isStreaming: isStreaming ?? last.isStreaming,
      activeTool: activeTool, // This will clear it if activeTool is null
      reasoning: reasoning ?? last.reasoning,
      reasoningDurationSeconds:
          reasoningDurationSeconds ?? last.reasoningDurationSeconds,
      toolEvents: toolEvents ?? last.toolEvents,
      activity: activity ?? last.activity,
      isError: isError ?? last.isError,
      feedback: last.feedback,
      modelName: last.modelName,
      metrics: metrics ?? last.metrics,
      filesChanged: filesChanged ?? last.filesChanged,
    );
    state = state.copyWith(messages: msgs);
  }

  List<ActivityStep> _addToolToActivity(
      List<ActivityStep> current, int? stepNumber, ToolEvent toolEvent) {
    final activity = List<ActivityStep>.from(current);
    final targetNumber =
        stepNumber ?? (activity.isNotEmpty ? activity.last.number : 1);
    final targetIndex =
        activity.indexWhere((step) => step.number == targetNumber);
    if (targetIndex < 0) {
      activity.add(ActivityStep(
        number: targetNumber,
        name: 'Activity',
        status: ActivityStepStatus.running,
        toolEvents: [toolEvent],
      ));
      return activity;
    }
    final step = activity[targetIndex];
    activity[targetIndex] = step.copyWith(
      status: ActivityStepStatus.running,
      toolEvents: [...step.toolEvents, toolEvent],
    );
    return activity;
  }

  List<ActivityStep> _markRunningActivityAsErrored() {
    if (state.messages.isEmpty) return const [];
    return state.messages.last.activity.map((step) {
      if (step.status == ActivityStepStatus.running) {
        return step.copyWith(status: ActivityStepStatus.error);
      }
      return step;
    }).toList();
  }

  /// Maps internal tool names to user-friendly display labels.
  String _friendlyToolLabel(String toolName) {
    // Hybrid search uses both vectors and the knowledge graph via merge_rank.
    if (toolName == 'search_vectors') return 'Running hybrid search';
    if (toolName == 'query_graph') return 'Traversing knowledge graph';
    if (toolName == 'web_search') return 'Searching the web';
    if (toolName == 'run_python_code') return 'Running code';
    if (toolName == 'fetch_url') return 'Fetching URL';
    if (toolName == 'get_current_time') return 'Checking time';
    // Dynamic MCP tool: mcp__{server}__{tool}
    if (toolName.startsWith('mcp__')) {
      final parts = toolName.split('__');
      if (parts.length >= 3) {
        final serverName = parts[1].replaceAll('_', ' ');
        return 'Using skill ($serverName)';
      }
    }
    return 'Calling $toolName';
  }
}
