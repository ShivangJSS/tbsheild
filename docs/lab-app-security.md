# Lab app ↔ server: security hardening (app 1.3.0)

**Status on 6 December 2026**
- Server part: released to iStage on 5 December (`063a5a6`, 46 of 46 staging checks).
- App 1.3.0: built on 6 December as a **staging build signed with the development (debug) key**, the same key as the 1.2 app, and placed in iStage's `downloads/`. It installs over 1.2 without an uninstall, and unsent work stays on the phone. Download checked: after web sign-in the file is the built one; without sign-in it is refused.
- **Finding 2 stays open:** Kedar chose this on 6 December to avoid the release-key steps for now. Before production the app must move to a release key (see "Release key"); that move needs one uninstall and reinstall on every phone.
- 7 December: replaced by app 1.3.1 (same key; an X-ray result can be submitted with the report PDF alone). It installs over 1.3.0.
- 7 December: replaced by app 1.3.2 (same key; a lab user can record that the beneficiary did not come, the test stays pending). It installs over 1.3.1; the phone's database is updated in place and work waiting for upload is kept.
- 9 December: replaced by app 1.4.0 (same key; SHA-256 of the file starts 2542f6f9): the lab switches home visits on or off per test in Profile. The 1.3.2 file is kept as `TB-Shield-Staging-1.3.2.apk.old`. Phone database version 5; it updates a 1.3.2 database in place and keeps work waiting for upload.
- Not yet installed or tried on a real phone. `LAB_MIN_APP_VERSION` is not set, so 1.2 keeps working.

The assessment of 5 December found no open door: every lab request already needed a 15-minute JWT, a session checked in the
database, and a signature from a registered phone. It listed eleven points to harden. This file records what was done for each.

## What changed

| # | Finding | What was done | Where |
|---|---|---|---|
| 1 | The app accepted any valid HTTPS certificate | The app trusts only Let's Encrypt's two root authorities (ISRG Root X1, X2) for the server. Any other certificate, including one added to the phone to read traffic, is refused. An address that is not `https://` is refused, except a local test server | `lib/data/pinned_http.dart`, `assets/certs/server_roots.pem` |
| 2 | Release build signed with the debug key | Release builds are signed with a release key named in `android/key.properties` (not in Git). `build_release.sh` stops if that file is missing | `android/app/build.gradle.kts`, `build_release.sh` |
| 3 | No app lock | The app covers itself after 5 minutes without a touch and opens only with the phone's fingerprint, face or PIN. Sign out is offered on the lock screen. A phone with no screen lock is warned (it cannot be locked) | `lib/widgets/lock_gate.dart` |
| 4 | The phone's signing key was exportable data | The key is made inside the Android key store (ECDSA P-256, StrongBox where the phone has it) and cannot be read out, not even by the app. The server accepts both the old kind (Ed25519) and the new | `MainActivity.kt`, `lib/data/device_signer.dart`, `backend/app/device_auth.py` |
| 5 | A token without an expiry would be accepted | Expiry, issue time, issuer, audience, user, session and role are all mandatory in every token | `backend/app/security.py` |
| 6 | One-time numbers were kept in memory | They are kept in the database (new table `device_nonce`), so a captured request cannot be replayed after a server restart | `backend/app/device_auth.py`, migration `d5e8a1f37b24` |
| 7 | No minimum app version | The app sends `X-App-Version`. When `LAB_MIN_APP_VERSION` is set, an older app gets `426 app_update_required` at sign-in, registration and every lab call. Empty (the default) means no minimum | `backend/app/device_auth.py`, `backend/app/config.py` |
| 8 | Screenshots possible on patient screens | Screenshots, screen recording and the recent-apps preview are blocked for the whole app (`FLAG_SECURE`) | `MainActivity.kt` |
| 9 | Code not obfuscated; no rooted-phone check | Release builds scramble Dart names and shrink the Android code. A phone that looks rooted gets a warning strip; it is a warning only | `build_release.sh`, `proguard-rules.pro`, `lib/data/phone_check.dart` |
| 10 | APK downloadable by anyone with the link | The web server sends nothing from `downloads/`, so only the newest build can be fetched, through `/api/v1/downloads/lab-app`. **Changed 7 Dec 2026 at Kedar's request:** that link no longer needs a sign-in, because a lab phone has no web account; anyone with the link can download the app. The app holds no data or passwords and does nothing without a lab sign-in | `backend/app/routers/pages.py`, `deploy/htaccess`, `web/assets/app.js` |
| 11 | JWT secret in an account shared with other projects | **Not done: an IT matter.** TB Shield needs its own server account | – |

## How it was checked

- Server tests: 273 pass, including mandatory expiry, replay after a restart, the minimum version, the app file download and a P-256 phone.
- App tests: 10 unit tests (pinning rules, rooted-phone check, the lock, a missing phone key) and the 62 live tests against a local server (`backend/scripts/app_live_test.sh --concurrency=1`; the files share one MIS test user, so they are run one at a time).
- Pinning, checked with the bundled file from this Mac: iStage is accepted; other public sites are refused.
- Android emulator (Pixel 6, Android 15), debug build against a local test server: sign-in, first password change, key made in the key store, phone registered, signed sync answered 200, still signed in and syncing after an app restart, screenshots come out black, warning shown when the emulator had no screen lock; with a PIN set, the app locked after 5 minutes without use and opened again with the PIN.
- The same run found and fixed one fault: an app still signed in from version 1.2 had no key-store key and failed to sync. It now asks for the password once instead (covered by a unit test; not re-run on the emulator as a real 1.2-to-1.3 update).
- Debug and release builds compile (the release build with shrinking and obfuscation).

**Not checked:** a real phone; a build signed with the real release key; the pinned connection from an Android device to iStage (iStage does not yet run the server part); StrongBox (the emulator has none).
**Cannot be proved by the server:** that a phone's key really sits in hardware. That would need key attestation, which is not built.

## Release key (to be done once, by the person who holds the key)

The key's passwords are typed by that person only. They are not put in the repository, in chat or in a script.

1. Create the key store, outside the repository:
   `keytool -genkeypair -v -keystore ~/tbshield-release.jks -alias tbshield -keyalg RSA -keysize 4096 -validity 10000`
2. Create `mobile/app/android/key.properties` (Git ignores it) with four lines: `storeFile=` (full path), `storePassword=`, `keyAlias=tbshield`, `keyPassword=`.
3. Keep a copy of the key store and its passwords in a password manager. **If the key is lost, no update can be installed over the app; every phone would have to uninstall and install again.**
4. Build: `mobile/app/build_release.sh`. Keep `build/symbols` for that version.

## Rollout (one combined release; each step needs its own go-ahead)

1. Release the server to iStage. Old phones (1.2) keep working: `LAB_MIN_APP_VERSION` stays empty.
2. Build 1.3.0 with the release key and upload it to `downloads/`.
3. (Staging build with the development key: just install 1.3.0 over the old app and sign in when asked; the rest of this step applies when the release key is introduced.) On each lab phone: **sync first** (the Profile tab shows nothing waiting). Uninstall the old app (it is signed with a different key, so Android will not update over it; uninstalling removes unsent work). Install 1.3.0, sign in. The phone registers its new key by itself.
4. When every phone is on 1.3.0, set `LAB_MIN_APP_VERSION=1.3.0` on the server. From then the old app is refused with "please update".

An app that is updated in place (same signing key, for example a later 1.3.x over 1.3.0) keeps its data. If the phone's key is missing after an update, the app keeps its queued work and asks for the password once; that registers the new key.

## Duties that come with this

- **Certificate authority.** iStage's certificate is from Let's Encrypt and renews by itself; the app pins the authority, so renewals need nothing. If the server ever moves to another authority, add its root to `server_roots.pem` and get the new app onto phones **before** the server changes, or the phones cannot connect.
- **Debug builds** may use plain http to a local test server (`src/debug/AndroidManifest.xml`). Release builds cannot.
- A debug-signed build must never be handed to a lab.
