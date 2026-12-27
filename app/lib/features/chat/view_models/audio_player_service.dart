import 'dart:io';
import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:just_audio/just_audio.dart';
import 'package:path_provider/path_provider.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:veraxi_app/features/chat/data/chat_repository.dart';
import 'package:veraxi_app/core/tts_settings_storage.dart';
import 'package:veraxi_app/core/web_speech_service.dart';
import 'package:veraxi_app/features/chat/view_models/chat_view_model.dart';

class AudioPlayerState {
  final bool isPlaying;
  final Duration position;
  final Duration duration;
  final String? playingMessageId;
  final String? playingText;
  final double speed;
  final bool isLoading;
  final String? errorMessage;
  final String? playingVoiceSignature;

  AudioPlayerState({
    this.isPlaying = false,
    this.position = Duration.zero,
    this.duration = Duration.zero,
    this.playingMessageId,
    this.playingText,
    this.speed = 1.0,
    this.isLoading = false,
    this.errorMessage,
    this.playingVoiceSignature,
  });

  AudioPlayerState copyWith({
    bool? isPlaying,
    Duration? position,
    Duration? duration,
    String? playingMessageId,
    String? playingText,
    double? speed,
    bool? isLoading,
    String? errorMessage,
    String? playingVoiceSignature,
  }) {
    return AudioPlayerState(
      isPlaying: isPlaying ?? this.isPlaying,
      position: position ?? this.position,
      duration: duration ?? this.duration,
      playingMessageId: playingMessageId ?? this.playingMessageId,
      playingText: playingText ?? this.playingText,
      speed: speed ?? this.speed,
      isLoading: isLoading ?? this.isLoading,
      errorMessage: errorMessage ?? this.errorMessage,
      playingVoiceSignature:
          playingVoiceSignature ?? this.playingVoiceSignature,
    );
  }

  AudioPlayerState clearError() {
    return AudioPlayerState(
      isPlaying: isPlaying,
      position: position,
      duration: duration,
      playingMessageId: playingMessageId,
      playingText: playingText,
      speed: speed,
      isLoading: isLoading,
      errorMessage: null,
      playingVoiceSignature: playingVoiceSignature,
    );
  }
}

class AudioPlayerService extends StateNotifier<AudioPlayerState> {
  final AudioPlayer _player = AudioPlayer();
  final TTSRepository _ttsRepository;
  final TTSSettingsStorage _ttsSettingsStorage;

  AudioPlayerService(this._ttsRepository, this._ttsSettingsStorage)
      : super(AudioPlayerState()) {
    _init();
  }

  void _init() {
    _player.positionStream.listen((position) {
      state = state.copyWith(position: position);
    });

    _player.durationStream.listen((duration) {
      if (duration != null) {
        state = state.copyWith(duration: duration);
      }
    });

    _player.playerStateStream.listen((playerState) {
      final isPlaying = playerState.playing;
      final processingState = playerState.processingState;
      if (processingState == ProcessingState.completed) {
        state = state.copyWith(isPlaying: false, position: Duration.zero);
        _player.seek(Duration.zero);
        _player.pause();
      } else {
        state = state.copyWith(isPlaying: isPlaying);
      }
    });
  }

  Future<void> playMessage(String messageId, String text) async {
    final engine = await _ttsSettingsStorage.getEngine() ?? 'Browser';

    String currentSignature = engine;
    if (engine == 'Fish Audio') {
      final fishModel =
          await _ttsSettingsStorage.getFishAudioModel() ?? 's2.1-pro';
      final fishRefId =
          await _ttsSettingsStorage.getFishAudioReferenceId() ?? '';
      currentSignature = '$engine-$fishModel-$fishRefId';
    } else if (engine == 'GPT-SoVITS') {
      final voiceId = await _ttsSettingsStorage.getVoiceId() ?? 'default';
      currentSignature = '$engine-$voiceId';
    }

    if (state.playingMessageId == messageId &&
        state.playingVoiceSignature == currentSignature) {
      if (state.isLoading) {
        return; // Ignore click if already loading this message
      }
      if (engine == 'Browser') {
        if (state.isPlaying) {
          WebSpeechService.instance.stop();
          state = state.copyWith(isPlaying: false);
        } else {
          WebSpeechService.instance.speak(text);
          state = state.copyWith(isPlaying: true);
        }
        return;
      }
      if (state.isPlaying) {
        await _player.pause();
      } else {
        await _player.play();
      }
      return;
    }

    await _player.stop();
    WebSpeechService.instance.stop();

    state = state.copyWith(
        playingMessageId: messageId,
        playingText: text,
        isLoading: true,
        errorMessage: null, // Clear any previous errors
        position: Duration.zero,
        duration: Duration.zero,
        playingVoiceSignature: currentSignature);

    try {
      final engine = await _ttsSettingsStorage.getEngine() ?? 'Browser';

      List<int> bytes = [];

      if (engine == 'Fish Audio') {
        final fishApiKey = await _ttsSettingsStorage.getFishAudioApiKey() ?? '';
        final fishModel =
            await _ttsSettingsStorage.getFishAudioModel() ?? 's2.1-pro';
        final fishRefId =
            await _ttsSettingsStorage.getFishAudioReferenceId() ?? '';

        bytes = await _ttsRepository.getFishAudioBytes(
            text, fishApiKey, fishModel, fishRefId,
            messageId: messageId);
      } else if (engine == 'GPT-SoVITS') {
        final voiceId = await _ttsSettingsStorage.getVoiceId() ?? 'default';
        final gptSovitsUrl = await _ttsSettingsStorage.getGptSovitsUrl();

        bytes = await _ttsRepository.getAudioBytes(
          text,
          voiceId,
          gptSovitsUrl: gptSovitsUrl,
          messageId: messageId,
        );
      } else {
        if (!WebSpeechService.instance.isSupported) {
          throw Exception('Text-to-speech is not supported in this browser.');
        }
        WebSpeechService.instance.speak(text);
        state = state.copyWith(isLoading: false, isPlaying: true);
        return;
      }

      if (state.playingMessageId != messageId) {
        // Player was closed or another message started while fetching bytes
        return;
      }

      if (kIsWeb) {
        await _player.setAudioSource(
            AudioSource.uri(Uri.dataFromBytes(bytes, mimeType: 'audio/wav')));
      } else {
        // Save to temp file on mobile
        final tempDir = await getTemporaryDirectory();
        final safeSignature =
            currentSignature.replaceAll(RegExp(r'[^a-zA-Z0-9]'), '_');
        final file = File('${tempDir.path}/${messageId}_$safeSignature.wav');
        await file.writeAsBytes(bytes);
        await _player.setFilePath(file.path);
      }

      await _player.setSpeed(state.speed);

      // Update loading state before playing, because play() returns a Future that completes when playback ends
      state = state.copyWith(isLoading: false);

      await _player.play();
    } catch (e, stackTrace) {
      state = state.copyWith(isLoading: false);
      state = AudioPlayerState(
        isPlaying: state.isPlaying,
        position: state.position,
        duration: state.duration,
        playingMessageId: state.playingMessageId,
        playingText: state.playingText,
        speed: state.speed,
        isLoading: false,
        errorMessage: _getFriendlyErrorMessage(e),
      );
      debugPrint('Error playing audio: $e');
      try {
        Sentry.captureException(e, stackTrace: stackTrace);
      } catch (sentryError) {
        debugPrint('Sentry failed to capture exception: $sentryError');
      }
    }
  }

  String _getFriendlyErrorMessage(dynamic e) {
    final str = e.toString();
    if (str.contains('Fish Audio API key missing')) {
      return 'Missing Fish Audio API Key. Please add it in Settings.';
    }
    if (str.contains('402')) {
      return 'Fish Audio credits or free quota exhausted. Please check your balance at fish.audio or switch to the Free model in Speech Settings.';
    }
    if (str.contains('AuthRetryableFetchException') ||
        str.contains('ERR_NETWORK_CHANGED')) {
      return 'Network connection dropped. Please check your internet and try again.';
    }
    if (str.contains('Failed to fetch')) {
      return 'Failed to connect to the server. An adblocker might be blocking the request.';
    }
    return 'An unexpected error occurred while loading audio.';
  }

  void clearErrorMessage() {
    if (state.errorMessage != null) {
      state = state.clearError();
    }
  }

  Future<void> pause() async {
    WebSpeechService.instance.pause();
    await _player.pause();
    state = state.copyWith(isPlaying: false);
  }

  Future<void> seek(Duration position) async {
    await _player.seek(position);
  }

  Future<void> setSpeed(double speed) async {
    await _player.setSpeed(speed);
    state = state.copyWith(speed: speed);
  }

  void closePlayer() {
    WebSpeechService.instance.stop();
    _player.stop();
    state = AudioPlayerState();
  }

  @override
  void dispose() {
    WebSpeechService.instance.stop();
    _player.dispose();
    super.dispose();
  }
}

final audioPlayerServiceProvider =
    StateNotifierProvider<AudioPlayerService, AudioPlayerState>((ref) {
  final ttsRepo = ref.watch(ttsRepositoryProvider);
  final ttsSettings = TTSSettingsStorage();
  final service = AudioPlayerService(ttsRepo, ttsSettings);

  ref.listen<String?>(
    chatViewModelProvider.select((state) => state.threadId),
    (previous, next) {
      if (previous != next) {
        service.closePlayer();
      }
    },
  );

  return service;
});
