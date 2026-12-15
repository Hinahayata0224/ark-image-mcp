# Android signing

The APK is signed with a stable release key so later builds install over the
previous app without uninstalling it.

- The keystore and its password are **not** in git. They live in the GitHub
  repository secrets `ARK_KEYSTORE_B64` (base64 PKCS#12), `ARK_KEYSTORE_PASSWORD`
  and `ARK_KEY_ALIAS`.
- `gradle -p android :app:assembleRelease` uses them when `ARK_KEYSTORE_FILE`,
  `ARK_KEYSTORE_PASSWORD` and `ARK_KEY_ALIAS` are set in the environment;
  otherwise it falls back to debug signing for local builds.
- The Android APK workflow decodes the keystore, builds the release APK, runs
  `apksigner verify --verbose --print-certs` (v1/v2/v3 signing) and
  `zipalign -c -v 4`, then uploads the APK and its SHA-256 checksum.
- Keep a backup of the keystore and password somewhere safe. If the key is lost
  or changed, Android refuses the update and users must uninstall the old app
  first. Bump `versionCode`/`versionName` in `android/app/build.gradle` for each
  release (currently `versionCode 4`, `versionName "1.0.3"`).
- A self-signed sideloaded APK is still an "unknown source" app for Honor/
  Huawei security checks. Signing removes signature errors, not the system's
  Pure Mode / risk-scan prompts; only distribution through the official app
  market (or explicitly disabling those protections) changes that.
