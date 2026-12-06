# Release Checklist — DropNet v0.5.0 "Three-Phone Validated"

**Obiettivo**: Rilasciare versione con validazione sperimentale completa (simulatore + 3 telefoni).

---

## ✅ Pre-release (già fatto in questa sessione)

- [x] **Commit fix Android** (`77b941e`): Transfer lifetime vs retry separati
- [x] **Campagna sperimentale** (`CAMPAGNA-20261205`): 2.160 run, PASSED validation
- [x] **Baseline storici byte-identici**: v0.1 (1080) + v0.2 (1620) verificati
- [x] **README aggiornato** (`3f97446`): tabella risultati 4 politiche
- [x] **simulator/README.md**: sezione "Latest campaign results"
- [x] **docs/ANDROID.md**: quickstart JDK 17 + Android SDK
- [x] **TEST_PLAN_3_PHONES.md**: piano 3 esperimenti completo
- [x] **QUICKSTART.md**: entry point 5 minuti

---

## 🔨 Build & Test (da fare con JDK 17 + Android SDK)

### Ambiente
- [ ] JDK 17 installato (`openjdk-17-jdk`)
- [ ] Android SDK `android-36` + Build Tools `36.1.0` + Platform Tools
- [ ] `ANDROID_HOME` e `JAVA_HOME` configurati

### Build
- [ ] `cd android && sh gradlew :core:test` → **tutti PASS** (incluso nuovo test)
- [ ] `sh gradlew :app:assembleDebug` → APK generata
- [ ] `sh gradlew :app:assembleDebugAndroidTest` → test APK generata
- [ ] Verifica APK: `ls -lh app/build/outputs/apk/debug/app-debug.apk`

### Test JVM
- [ ] `cat core/build/reports/tests/test/index.html` → 0 failures
- [ ] Verifica test `busyOutputDefersRetryButNotAbsoluteLifetime` presente

### Simulatore (già OK)
- [x] `python3 -m unittest discover -s tests -v` → 66/66 PASS
- [x] `python3 scripts/run_local_demo.py` → PASSED
- [x] `python3 scripts/validate_campaign.py scripts/outputs/CAMPAGNA-20261205` → PASSED

---

## 📱 Test 3 Telefoni (richiede hardware)

*Vedi `TEST_PLAN_3_PHONES.md` per protocollo completo*

- [ ] **Esperimento 1** (A→B→C base): SUCCESS — 1 copia, no duplicati, riavvio B OK
- [ ] **Esperimento 2** (Lifetime 45s): SUCCESS — copia conservata, consegnata dopo
- [ ] **Esperimento 3** (Busy queue): SUCCESS — retry differiti, lifetime rispettato
- [ ] Logcat + screenshot + note salvati in `test-results/`
- [ ] `SUMMARY.md` compilato con tabella risultati

---

## 📦 Release Assets

### GitHub Release `v0.5.0-three-phone-validated`
- [ ] Tag: `git tag -a v0.5.0-three-phone-validated -m "Three-phone relay validated"`
- [ ] Push tag: `git push origin v0.5.0-three-phone-validated`
- [ ] Crea Release su GitHub UI con:
  - [ ] `app-debug.apk` (build da commit `3f97446`)
  - [ ] `app-debug-androidTest.apk`
  - [ ] `test-results/` (se esperimenti SUCCESS)
  - [ ] `simulator/scripts/outputs/CAMPAGNA-20261205/report.html`
  - [ ] Note: "✅ 3-phone relay validated (A→B→C, restart B, lifetime, busy queue)"

### Changelog (auto-generato + manuale)
- [ ] `git log --oneline v0.4.0-demo..HEAD` → base changelog
- [ ] Aggiungi sezione "Validated" con risultati 3 telefoni

---

## 📢 Comunicazione

- [ ] **README.md** badge: `![Validated](https://img.shields.io/badge/3--phone-validated-brightgreen)`
- [ ] **GitHub Discussions**: annuncio "v0.5.0 — Three-phone relay experiment validated"
- [ ] **Community/**: aggiorna materiale reclutamento tester
- [ ] **Issues**: chiudi issue correlate a lifetime/busy queue/dup

---

## 🔐 Firmatura (per release future, non v0.5.0 debug)

- [ ] Genera keystore: `keytool -genkey -v -keystore dropnet-release.jks -keyalg RSA -keysize 2048 -validity 10000 -alias dropnet`
- [ ] Configura `android/app/build.gradle` signingConfig
- [ ] Build release: `sh gradlew :app:assembleRelease`
- [ ] Verifica: `apksigner verify app-release.apk`

---

## 📋 Post-release

- [ ] Chiudi milestone GitHub "v0.5.0 Three-Phone Validation"
- [ ] Aggiorna `ROADMAP.md`: spunta "Three-phone relay experiment"
- [ ] Apri issue "v0.6.0: Background BLE + encryption design"
- [ ] Backup `test-results/` + campagna + APK su storage esterno

---

## 🚀 Comandi rapidi (copia-incolla)

```bash
# Build completo (da android/)
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export ANDROID_HOME=~/Android/Sdk
sh gradlew :core:test :app:assembleDebug :app:assembleDebugAndroidTest

# Tag release
cd /home/pietro/Documenti/ChatGPT/DropNet/publication/DropNet
git tag -a v0.5.0-three-phone-validated -m "Three-phone relay validated"
git push origin v0.5.0-three-phone-validated

# Verifica simulatore
cd simulator
python3 -m unittest discover -s tests -q
python3 scripts/run_local_demo.py
python3 scripts/validate_campaign.py scripts/outputs/CAMPAGNA-20261205
```

---

*Checklist v1.0 — Commit base: `3f97446`*