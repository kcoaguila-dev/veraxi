import 'package:material_ui/material_ui.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:veraxi_app/core/theme_extension.dart';

class AppTheme {
  // Shared Colors
  static const Color primary = Color(0xFF6366F1); // Indigo 500
  static const Color secondary = Color(0xFF10B981); // Emerald 500
  static const Color accent = Color(0xFFEAB308); // Yellow 500
  static const Color error = Color(0xFFEF4444); // Red 500

  static ThemeData get darkTheme {
    const Color background = Color(0xFF212121);
    const Color surface = Color(0xFF171717);
    const Color surfaceHighlight = Color(0xFF2F2F2F);
    const Color textPrimary = Colors.white;
    const Color textSecondary = Color(0xFF878787);

    return ThemeData.dark().copyWith(
      scaffoldBackgroundColor: background,
      colorScheme: const ColorScheme.dark(
        primary: Color(0xFF3B82F6),
        secondary: Color(0xFF10B981),
        surface: surface,
        error: error,
        onPrimary: Colors.white,
        onSurface: textPrimary,
      ),
      extensions: const <ThemeExtension<dynamic>>[
        AppThemeExtension(
          primaryGradientStart: Color(0xFF3B82F6),
          primaryGradientEnd: Color(0xFF2563EB),
          surfaceHighlight: surfaceHighlight,
          sidebarBackground: Color(0xFF171717),
          cardBackground: Color(0xFF1E1E1E),
          dialogBackground: Color(0xFF131313),
          borderColor: Color(0xFF2A2A2A),
          borderColorStrong: Color(0xFF333333),
          textTertiary: Color(0xFF878787),
          iconColor: Color(0xFFB4B4B4),
        ),
      ],
      textTheme: GoogleFonts.interTextTheme(ThemeData.dark().textTheme).apply(
        fontFamilyFallback: const [
          'Noto Color Emoji',
          'Apple Color Emoji',
          'Segoe UI Emoji',
          'Noto Sans Symbols 2',
          'sans-serif',
        ],
      ).copyWith(
        bodyLarge: GoogleFonts.inter(
          color: textPrimary,
          fontSize: 16,
        ).copyWith(
          fontFamilyFallback: const [
            'Noto Color Emoji',
            'Apple Color Emoji',
            'Segoe UI Emoji',
            'Noto Sans Symbols 2',
            'sans-serif',
          ],
        ),
        bodyMedium: GoogleFonts.inter(
          color: textSecondary,
          fontSize: 14,
        ).copyWith(
          fontFamilyFallback: const [
            'Noto Color Emoji',
            'Apple Color Emoji',
            'Segoe UI Emoji',
            'Noto Sans Symbols 2',
            'sans-serif',
          ],
        ),
        titleLarge: GoogleFonts.inter(
                color: textPrimary, fontSize: 20, fontWeight: FontWeight.bold)
            .copyWith(
          fontFamilyFallback: const [
            'Noto Color Emoji',
            'Apple Color Emoji',
            'Segoe UI Emoji',
            'Noto Sans Symbols 2',
            'sans-serif',
          ],
        ),
      ),
      cardTheme: CardThemeData(
        color: surfaceHighlight,
        elevation: 0,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(16),
          side: const BorderSide(color: Color(0xFF333333), width: 1),
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: surface,
        hintStyle: const TextStyle(color: textSecondary),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: BorderSide.none,
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: Color(0xFF333333), width: 1),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: Color(0xFF3B82F6), width: 2),
        ),
        contentPadding:
            const EdgeInsets.symmetric(horizontal: 16, vertical: 16),
      ),
      textSelectionTheme: const TextSelectionThemeData(
        cursorColor: Colors.white,
      ),
    );
  }

  static ThemeData get lightTheme {
    const Color background = Color(0xFFF8FAFC); // Slate 50
    const Color surface = Color(0xFFFFFFFF); // White
    const Color surfaceHighlight = Color(0xFFE2E8F0); // Slate 200
    const Color textPrimary = Color(0xFF0F172A); // Slate 900
    const Color textSecondary = Color(0xFF64748B); // Slate 500

    return ThemeData.light().copyWith(
      scaffoldBackgroundColor: background,
      colorScheme: const ColorScheme.light(
        primary: primary,
        secondary: secondary,
        surface: surface,
        error: error,
        onPrimary: Colors.white,
        onSurface: textPrimary,
      ),
      extensions: const <ThemeExtension<dynamic>>[
        AppThemeExtension(
          primaryGradientStart: Color(0xFF818CF8),
          primaryGradientEnd: Color(0xFF6366F1),
          surfaceHighlight: surfaceHighlight,
          sidebarBackground: Color(0xFFF1F5F9), // Slate 100
          cardBackground: surface, // White
          dialogBackground: surface, // White
          borderColor: Color(0xFFE2E8F0), // Slate 200
          borderColorStrong: Color(0xFFCBD5E1), // Slate 300
          textTertiary: Color(0xFF94A3B8), // Slate 400
          iconColor: Color(0xFF64748B), // Slate 500
        ),
      ],
      textTheme:
          GoogleFonts.interTextTheme(ThemeData.light().textTheme).copyWith(
        bodyLarge: GoogleFonts.inter(color: textPrimary, fontSize: 16),
        bodyMedium: GoogleFonts.inter(color: textSecondary, fontSize: 14),
        titleLarge: GoogleFonts.inter(
            color: textPrimary, fontSize: 20, fontWeight: FontWeight.bold),
      ),
      cardTheme: CardThemeData(
        color: surface,
        elevation: 0,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(16),
          side: const BorderSide(color: surfaceHighlight, width: 1),
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: surface,
        hintStyle: const TextStyle(color: textSecondary),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: BorderSide.none,
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: surfaceHighlight, width: 1),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: primary, width: 2),
        ),
        contentPadding:
            const EdgeInsets.symmetric(horizontal: 16, vertical: 16),
      ),
      textSelectionTheme: const TextSelectionThemeData(
        cursorColor: textPrimary,
      ),
    );
  }
}
