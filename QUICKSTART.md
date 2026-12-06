# Quickstart — DropNet in 5 minuti

**Solo Python 3.11+, zero dipendenze, zero installazioni, offline.**

---

## 🐍 Simulatore Python (subito)

```bash
# 1. Vai nella cartella simulatore
cd /home/pietro/Documenti/ChatGPT/DropNet/publication/DropNet/simulator

# 2. Test unitari (66 test, ~0.3s)
python3 -m unittest discover -s tests -v

# 3. Demo UDP loopback (processi separati, SQLite, restart relay)
python3 scripts/run_local_demo.py

# 4. Campagna completa (2160 run, ~30s)
python3 scripts/run_experiments.py --output scripts/outputs/mia-campagna

# 5. Valida contro baseline storiche
python3 scripts/validate_campaign.py scripts/outputs/mia-campagna

# 6. Apri report HTML
xdg-open scripts/outputs/mia-campagna/report.html  # Linux
open scripts/outputs/mia-campagna/report.html      # macOS
```

**Output chiave:** `report.html` — grafici SVG, tabelle, zero rete.

---

## 📱 App Android (serve JDK 17 + Android SDK)

### Una volta sola: setup ambiente

```bash
# Ubuntu/Debian
sudo apt update && sudo apt install -y openjdk-17-jdk

# Android SDK (command line)
mkdir -p ~/Android/Sdk/cmdline-tools
cd ~/Android/Sdk/cmdline-tools
wget https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip
unzip commandlinetools-linux-11076708_latest.zip
mv cmdline-tools latest
export ANDROID_HOME=~/Android/Sdk
export PATH=$PATH:$ANDROID_HOME/cmdline-tools/latest/bin
yes | sdkmanager --licenses
sdkmanager "platforms;android-36" "build-tools;36.1.0" "platform-tools"
```

### Build APK

```bash
cd /home/pietro/Documenti/ChatGPT/DropNet/publication/DropNet/android
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export ANDROID_HOME=~/Android/Sdk
sh gradlew :core:test :app:assembleDebug :app:assembleDebugAndroidTest

# APK pronta:
ls -lh app/build/outputs/apk/debug/app-debug.apk
```

### Installa su telefono

```bash
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

---

## 🧪 Test 3 Telefoni (protocollo completo)

Vedi [`TEST_PLAN_3_PHONES.md`](TEST_PLAN_3_PHONES.md) per:
- Esperimento 1: A→B→C base (riavvio B, no duplicati)
- Esperimento 2: Lifetime 45s (copia conservata)
- Esperimento 3: Coda GATT occupata (retry differiti)

---

## 📊 Risultati chiave (campagna 2026-12-05)

| Policy | Delivery (240 contatti, no loss) | Overhead | Note |
|--------|----------------------------------|----------|------|
| **compact** | **28.2% ± 7.3%** | medio | Migliore ad alta densità |
| **inventory** | 18.1% ± 4.2% | **zero duplicati** | Più efficiente in byte |
| **epidemic** | 25.5% → 0.6% (con loss) | altissimo | Crolla con perdita |
| **direct** | 7.6% → 0% | basso | Baseline no multi-hop |

> ⚠️ **Sintetico** — 512B msg, 45s lifetime, 2 hop, 64 KiB/nodo. Non misure Bluetooth.

---

## 📁 Struttura progetto

```
DropNet/
├── android/                 # App Kotlin + core JVM + BLE GATT
│   ├── app/                 # UI demo, transport BLE
│   └── core/                # Protocollo condiviso (Kotlin/Python)
├── simulator/               # Simulatore Python offline
│   ├── dropnet/             # Core: core.py, compact.py, inventory.py
│   ├── scripts/             # run_experiments.py, validate_campaign.py
│   ├── tests/               # 66 test unitari
│   └── fixtures/baselines/  # v0.1, v0.2 storici (byte-identici)
├── docs/
│   ├── PROTOCOL.md          # Formati binari, clock, ACK, compatibilità
│   ├── ANDROID.md           # Build, test, transport, storage
│   ├── TESTING.md           # Guida test su telefoni
│   └── THREAT_MODEL.md      # Assunzioni fiducia, rischi
├── community/               # Reclutamento, divulgazione
├── research/                # Indagini tecniche
└── TEST_PLAN_3_PHONES.md    # Piano esperimento 3 telefoni
```

---

## 🔗 Link utili

- **Repository**: https://github.com/AdrianRipley/DropNet
- **Demo release**: https://github.com/AdrianRipley/DropNet/releases/tag/v0.4.0-demo
- **Issues/Discussions**: per bug, idee, reclutamento tester

---

## ⚡ Un comando per tutto (simulatore)

```bash
cd /home/pietro/Documenti/ChatGPT/DropNet/publication/DropNet/simulator && \
python3 -m unittest discover -s tests -q && \
python3 scripts/run_local_demo.py && \
python3 scripts/run_experiments.py --output scripts/outputs/quick-$(date +%s) && \
python3 scripts/validate_campaign.py scripts/outputs/quick-*
```

---

*GPL-3.0-or-later — Adrian Ripley — Nessuna garanzia — Solo testo sintetico*