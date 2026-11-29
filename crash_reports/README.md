# AstraCradle Internal Crash Log Service (`crash_reports/`)

This directory acts as AstraCradle's repo-integrated crash-log inbox.

- **Consent-First**: Crash reports are only written or submitted here after the user explicitly approves sending crash data from `CrashRecoveryDialog` or **Safeguards → Submit Redacted Crash Log**.
- **Privacy Redacted**: All logs pass through `astracradle.core.support_bundle.redact_sensitive_text()` before saving, stripping API keys, Bearer tokens, MAC addresses, emails, Wi-Fi SSIDs, OS usernames, and hostnames.
- **Triage & Scanning**: Maintainers or AI assistants can inspect all reports directly here or via `python3 -m astracradle --scan-crash-reports`.
