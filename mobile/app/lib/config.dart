/// Build-time settings. Override with --dart-define, e.g.
///   flutter build apk --dart-define=API_BASE=https://example.org/tbshield/api/v1
const String apiBase = String.fromEnvironment('API_BASE', defaultValue: 'https://tbshield.in/api/v1');
const String appVersion = '1.4.0';
const String buildLabel = String.fromEnvironment('BUILD_LABEL', defaultValue: 'Live build 1.4.0');
