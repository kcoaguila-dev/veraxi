import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:veraxi_app/core/services/file_picker_service.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:veraxi_app/features/settings/data/voices_repository.dart';
import 'package:veraxi_app/core/tts_settings_storage.dart';

final ttsSettingsViewModelProvider =
    StateNotifierProvider<TTSSettingsViewModel, TTSSettingsState>((ref) {
  final repository = ref.watch(ttsRepositoryProvider);
  return TTSSettingsViewModel(repository);
});

class TTSSettingsState {
  final bool isLoading;
  final String? error;
  final List<Map<String, dynamic>> voices;
  final String selectedVoiceId;
  final String selectedEngine;
  final String gptSovitsUrl;
  final String fishAudioApiKey;
  final String fishAudioModel;
  final List<Map<String, dynamic>> fishModels;
  final String fishAudioReferenceId;
  final String fishSpeechUrl;
  final bool isSelfHostedFish;
  // False until the locally saved settings have been read, so the UI never
  // flashes the default values (e.g. 'Browser') before the real ones load.
  final bool isSettingsLoaded;

  static const List<Map<String, dynamic>> defaultFishModels = [
    {
      'id': 's3-pro-free',
      'label': 'Free (s3-pro-free)',
      'is_free': true,
      'is_default': false,
      'is_default_free': true,
      'is_legacy': false,
    },
    {
      'id': 's3-pro',
      'label': 'Pro (s3-pro)',
      'is_free': false,
      'is_default': true,
      'is_default_free': false,
      'is_legacy': false,
    },
  ];

  TTSSettingsState({
    this.isLoading = false,
    this.error,
    this.voices = const [],
    this.selectedVoiceId = 'default_system',
    this.selectedEngine = 'Browser',
    this.gptSovitsUrl = 'http://localhost:9880',
    this.fishAudioApiKey = '',
    this.fishAudioModel = 's3-pro',
    this.fishModels = defaultFishModels,
    this.fishAudioReferenceId = '',
    this.fishSpeechUrl = 'http://localhost:8080',
    this.isSelfHostedFish = false,
    this.isSettingsLoaded = false,
  });

  TTSSettingsState copyWith({
    bool? isLoading,
    String? error,
    bool clearError = false,
    List<Map<String, dynamic>>? voices,
    String? selectedVoiceId,
    String? selectedEngine,
    String? gptSovitsUrl,
    String? fishAudioApiKey,
    String? fishAudioModel,
    List<Map<String, dynamic>>? fishModels,
    String? fishAudioReferenceId,
    String? fishSpeechUrl,
    bool? isSelfHostedFish,
    bool? isSettingsLoaded,
  }) {
    return TTSSettingsState(
      isLoading: isLoading ?? this.isLoading,
      error: clearError ? null : (error ?? this.error),
      voices: voices ?? this.voices,
      selectedVoiceId: selectedVoiceId ?? this.selectedVoiceId,
      selectedEngine: selectedEngine ?? this.selectedEngine,
      gptSovitsUrl: gptSovitsUrl ?? this.gptSovitsUrl,
      fishAudioApiKey: fishAudioApiKey ?? this.fishAudioApiKey,
      fishAudioModel: fishAudioModel ?? this.fishAudioModel,
      fishModels: fishModels ?? this.fishModels,
      fishAudioReferenceId: fishAudioReferenceId ?? this.fishAudioReferenceId,
      fishSpeechUrl: fishSpeechUrl ?? this.fishSpeechUrl,
      isSelfHostedFish: isSelfHostedFish ?? this.isSelfHostedFish,
      isSettingsLoaded: isSettingsLoaded ?? this.isSettingsLoaded,
    );
  }
}

class TTSSettingsViewModel extends StateNotifier<TTSSettingsState> {
  final TTSRepository _repository;
  final TTSSettingsStorage _storage = TTSSettingsStorage();

  TTSSettingsViewModel(this._repository) : super(TTSSettingsState()) {
    _init();
  }

  /// Applies the locally saved settings to [state] immediately (no network),
  /// so the UI reflects the user's real choices before voices are fetched.
  Future<void> _applySavedSettings() async {
    state = state.copyWith(
      selectedVoiceId: await _storage.getVoiceId() ?? 'default_system',
      selectedEngine: await _storage.getEngine() ?? 'Browser',
      gptSovitsUrl: await _storage.getGptSovitsUrl() ?? 'http://localhost:9880',
      fishAudioApiKey: await _storage.getFishAudioApiKey() ?? '',
      fishAudioModel: await _storage.getFishAudioModel() ?? 's3-pro',
      fishAudioReferenceId: await _storage.getFishAudioReferenceId() ?? '',
      fishSpeechUrl:
          await _storage.getFishSpeechUrl() ?? 'http://localhost:8080',
      isSelfHostedFish: await _storage.getIsSelfHostedFish(),
      isSettingsLoaded: true,
    );
  }

  Future<List<Map<String, dynamic>>> _loadFishModelsSafe() async {
    try {
      final catalog = await _repository.getFishModels();
      final rawModels = catalog['models'];
      if (rawModels is List && rawModels.isNotEmpty) {
        return rawModels
            .whereType<Map>()
            .map((m) => Map<String, dynamic>.from(m))
            .toList();
      }
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
    }
    return TTSSettingsState.defaultFishModels;
  }

  Future<void> _init() async {
    state = state.copyWith(isLoading: true, clearError: true);
    try {
      await _applySavedSettings();
      final savedEngine = state.selectedEngine;
      final results = await Future.wait([
        _repository.getVoices(gptSovitsUrl: state.gptSovitsUrl),
        _loadFishModelsSafe(),
      ]);
      final voices = results[0];
      final fishModels = results[1];

      String activeVoiceId = state.selectedVoiceId;
      if (savedEngine == 'GPT-SoVITS' && activeVoiceId == 'default_system') {
        final customVoices =
            voices.where((v) => v['id'] != 'default_system').toList();
        if (customVoices.isNotEmpty) {
          activeVoiceId = customVoices.first['id'] as String;
          await _storage.saveVoiceId(activeVoiceId);
        }
      }

      state = state.copyWith(
        isLoading: false,
        voices: voices,
        fishModels: fishModels,
        selectedVoiceId: activeVoiceId,
      );
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      // Fallback to default if API fails
      final defaultVoices = [
        {'id': 'default_system', 'name': 'Default (System)'}
      ];
      final savedVoiceId = await _storage.getVoiceId() ?? 'default_system';
      final savedUrl =
          await _storage.getGptSovitsUrl() ?? 'http://localhost:9880';
      state = state.copyWith(
        isLoading: false,
        isSettingsLoaded: true,
        error: 'Failed to load voices: $e',
        voices: defaultVoices,
        selectedVoiceId: savedVoiceId,
        gptSovitsUrl: savedUrl,
      );
    }
  }

  Future<void> setVoice(String voiceId) async {
    await _storage.saveVoiceId(voiceId);
    state = state.copyWith(selectedVoiceId: voiceId);
  }

  Future<void> setEngine(String engine) async {
    await _storage.saveEngine(engine);

    String? newVoiceId;
    if (engine == 'Browser') {
      newVoiceId = 'default_system';
    } else if (engine == 'GPT-SoVITS' &&
        state.selectedVoiceId == 'default_system') {
      final customVoices =
          state.voices.where((v) => v['id'] != 'default_system').toList();
      if (customVoices.isNotEmpty) {
        newVoiceId = customVoices.first['id'] as String?;
      }
    }

    if (newVoiceId != null && newVoiceId != state.selectedVoiceId) {
      await _storage.saveVoiceId(newVoiceId);
      state =
          state.copyWith(selectedEngine: engine, selectedVoiceId: newVoiceId);
    } else {
      state = state.copyWith(selectedEngine: engine);
    }
  }

  Future<void> setGptSovitsUrl(String url) async {
    await _storage.saveGptSovitsUrl(url);
    state = state.copyWith(gptSovitsUrl: url);
    // Reload voices when URL changes
    _init();
  }

  Future<void> setFishAudioApiKey(String apiKey) async {
    await _storage.saveFishAudioApiKey(apiKey);
    state = state.copyWith(fishAudioApiKey: apiKey);
  }

  Future<void> setFishAudioModel(String model) async {
    await _storage.saveFishAudioModel(model);
    state = state.copyWith(fishAudioModel: model);
  }

  Future<void> setFishAudioReferenceId(String refId) async {
    await _storage.saveFishAudioReferenceId(refId);
    state = state.copyWith(fishAudioReferenceId: refId);
  }

  Future<void> setFishSpeechUrl(String url) async {
    await _storage.saveFishSpeechUrl(url);
    state = state.copyWith(fishSpeechUrl: url);
  }

  Future<void> setIsSelfHostedFish(bool isSelfHosted) async {
    await _storage.saveIsSelfHostedFish(isSelfHosted);
    state = state.copyWith(isSelfHostedFish: isSelfHosted);
  }

  Future<void> saveVoices(List<Map<String, dynamic>> newVoices) async {
    state = state.copyWith(isLoading: true, clearError: true);
    try {
      await _repository.saveVoices(newVoices);
      await _init(); // Refresh voices after saving
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(
        isLoading: false,
        error: 'Failed to save voices: $e',
      );
    }
  }

  Future<void> uploadVoice(String name, String promptText, List<int> fileBytes,
      String fileName) async {
    state = state.copyWith(isLoading: true, clearError: true);
    try {
      await _repository.uploadVoice(name, promptText, fileBytes, fileName);
      await _init(); // Refresh voices after saving
    } catch (e, st) {
      await Sentry.captureException(e, stackTrace: st);
      state = state.copyWith(
        isLoading: false,
        error: 'Failed to upload voice: $e',
      );
      rethrow;
    }
  }

  /// Pick a reference audio file via [FilePickerService].
  Future<PickedFile?> pickVoiceAudioFile() async {
    final picked = await const PlatformFilePickerService().pickFiles(
      audioOnly: true,
    );
    return picked.isEmpty ? null : picked.first;
  }

  /// Pick a reference transcript `.txt` file via [FilePickerService].
  Future<PickedTextFile?> pickVoiceTranscriptFile() {
    return const PlatformFilePickerService().pickTextFile(
      allowedExtensions: const ['txt'],
    );
  }
}
