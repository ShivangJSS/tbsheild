/// Build-time settings. Override with --dart-define, e.g.
///   flutter build apk --dart-define=API_BASE=https://example.org/tbshield/api/v1
const String apiBase = String.fromEnvironment('API_BASE', defaultValue: 'https://istage.indevconsultancy.com/tbshield/api/v1');
const String appVersion = '1.4.0';
const String buildLabel = String.fromEnvironment('BUILD_LABEL', defaultValue: 'Staging build 1.3.2');
