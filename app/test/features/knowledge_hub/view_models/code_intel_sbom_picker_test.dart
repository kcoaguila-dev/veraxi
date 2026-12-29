import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:veraxi_app/core/services/file_picker_service.dart';
import 'package:veraxi_app/features/knowledge_hub/view_models/code_intel_view_model.dart';

class _FakeFilePickerService implements FilePickerService {
  _FakeFilePickerService(this._result);

  final PickedTextFile? _result;
  List<String>? lastAllowedExtensions;

  @override
  Future<PickedTextFile?> pickTextFile({
    required List<String> allowedExtensions,
  }) async {
    lastAllowedExtensions = allowedExtensions;
    return _result;
  }

  @override
  Future<List<PickedFile>> pickFiles({
    List<String>? allowedExtensions,
    bool allowMultiple = false,
    bool withData = true,
    bool audioOnly = false,
  }) async =>
      const <PickedFile>[];
}

void main() {
  test('pickSbomFile loads valid JSON SBOM via FilePickerService', () async {
    final fakePicker = _FakeFilePickerService(
      const PickedTextFile(
        name: 'bom.json',
        text: '{"bomFormat": "CycloneDX", "specVersion": "1.5"}',
      ),
    );
    final container = ProviderContainer(
      overrides: [filePickerServiceProvider.overrideWithValue(fakePicker)],
    );
    addTearDown(container.dispose);

    await container.read(codeIntelViewModelProvider.notifier).pickSbomFile();

    final state = container.read(codeIntelViewModelProvider);
    expect(fakePicker.lastAllowedExtensions, ['json']);
    expect(state.sbomFileName, 'bom.json');
    expect(state.sbomJson?['bomFormat'], 'CycloneDX');
    expect(state.vulnError, isNull);
  });

  test('pickSbomFile is a no-op when user cancels picker', () async {
    final fakePicker = _FakeFilePickerService(null);
    final container = ProviderContainer(
      overrides: [filePickerServiceProvider.overrideWithValue(fakePicker)],
    );
    addTearDown(container.dispose);

    await container.read(codeIntelViewModelProvider.notifier).pickSbomFile();

    final state = container.read(codeIntelViewModelProvider);
    expect(state.sbomFileName, isNull);
    expect(state.sbomJson, isNull);
  });
}
