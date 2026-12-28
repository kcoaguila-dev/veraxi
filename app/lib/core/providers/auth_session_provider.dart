import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:supabase_flutter/supabase_flutter.dart';

/// Core auth-session stream shared across features so `data/` layers never
/// import `features/auth/view_models/`.
final coreAuthStateProvider = StreamProvider<AuthState>((ref) {
  try {
    return Supabase.instance.client.auth.onAuthStateChange;
  } catch (_) {
    return const Stream<AuthState>.empty();
  }
});
