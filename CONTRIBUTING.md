# Contributing to DropNet

**Grazie per voler contribuire!** DropNet è un progetto sperimentale open source per comunicazione store-carry-forward tra dispositivi partecipanti. Ogni contributo — codice, test, documentazione, idee, report di bug — è benvenuto.

---

## 🎯 Principi del progetto

1. **Autonomia locale** — Nessun server centrale, nessun operatore richiesto
2. **Partecipazione volontaria** — I nodi scelgono se inoltrare
3. **Formati documentati** — PROTOCOL.md, SPEC.md, test vectors
4. **Implementazioni compatibili** — Python (reference) + Kotlin (Android)
5. **Risultati riproducibili** — Campagne versionate, baseline byte-identiche

---

## 🚀 Quick Start per Contributor

```bash
# 1. Fork su GitHub
# 2. Clone il tuo fork
git clone https://github.com/TUO-USERNAME/DropNet.git
cd DropNet

# 3. Test simulatore (zero setup)
cd publication/DropNet/simulator
python3 -m unittest discover -s tests -v
python3 scripts/run_local_demo.py

# 4. (Opzionale) Build Android - serve JDK 17 + Android SDK
# Vedi docs/ANDROID.md
```

---

## 🐛 Bug Report

**Prima di aprire un issue**, verifica:
- [ ] Riproducibile con simulatore Python (nessun hardware necessario)
- [ ] Include: comando esatto, output atteso vs effettivo, `git log -1 --oneline`
- [ ] Per Android: modello telefono, versione Android, logcat rilevante

**Template issue:**
```markdown
## Bug Description
Breve descrizione del problema.

## Steps to Reproduce
1. Comando/esatto/da/eseguire
2. Cosa succede
3. Cosa dovrebbe succedere

## Environment
- OS: Ubuntu 24.04 / Android 14 / etc.
- Python: 3.11+ / JDK: 17 / Android SDK: 36
- Commit: `git log -1 --oneline`

## Logs/Output
```
incolla output rilevante
```
```

---

## 💡 Feature Request / Ideas

Usa **GitHub Discussions** per:
- Nuove politiche di inoltro (simulatore)
- Miglioramenti BLE transport (Android)
- Threat model / privacy / security
- UI/UX app demo
- Reclutamento tester / community

---

## 🔧 Pull Request Workflow

### 1. Scegli l'area giusta

| Area | Cartella | Linguaggio | Test |
|------|----------|------------|------|
| **Simulatore core** | `publication/DropNet/simulator/dropnet/` | Python 3.11+ | `python3 -m unittest` |
| **Esperimenti/Report** | `publication/DropNet/simulator/scripts/` | Python | `validate_campaign.py` |
| **Android Core** | `publication/DropNet/android/core/` | Kotlin (JVM) | `gradlew :core:test` |
| **Android App/BLE** | `publication/DropNet/android/app/` | Kotlin + Android | `gradlew :app:assembleDebugAndroidTest` |
| **Documentazione** | `publication/DropNet/docs/` | Markdown | — |
| **Community/Research** | `publication/DropNet/community/`, `research/` | Varie | — |

### 2. Regole per PR

- **Un PR = una singola modifica logica** (non mischiare refactor + feature + bugfix)
- **Test prima del codice** se possibile (TDD benvenuto)
- **Non rompere baseline storici** — `validate_campaign.py` deve passare
- **Documenta cambiamenti a**: unità, scadenze, limiti, loss model, persistenza, criterio consegna
- **Mantieni diff minimi** — leggi `AGENTS.md` applicabili prima di modificare

### 3. Checklist PR

- [ ] `git status` pulito (solo file modificati intenzionalmente)
- [ ] Test passano nell'area modificata
- [ ] Se simulatore: `validate_campaign.py` su campagna completa PASS
- [ ] Se Android: `:core:test` + `:app:assembleDebug` PASS
- [ ] Documentazione aggiornata (README, docs/, commenti codice)
- [ ] Commit message chiaro (vedi sotto)

### 4. Commit Message Style

```
Area: breve descrizione imperativa (max 50 char)

- Dettaglio 1
- Dettaglio 2
- Perché questa modifica (contesto, non cosa)

Refs: #issue-number (se applicabile)
```

**Esempi:**
```
Simulator: fix inventory frame budget accounting at contact boundary

- Control frames now reserve full bytes at initiation
- Prevents partial transfers that could exceed contact budget
- Aligns with SPEC.md section 4.2

Refs: #42
```

```
Android: separate transfer lifetime from retry on busy GATT queue

- Transfer.poll(now, allowRetry) distinguishes deadline from retry
- BleTransport passes allowRetry=idle (queue free)
- New test busyOutputDefersRetryButNotAbsoluteLifetime

Fixes: lifetime expiry during busy queue lost messages
```

---

## 🧪 Running Tests

### Simulatore Python (sempre)
```bash
cd publication/DropNet/simulator
python3 -m unittest discover -s tests -v          # 66 test
python3 scripts/run_local_demo.py                  # UDP demo
python3 scripts/run_experiments.py --output out    # campagna completa
python3 scripts/validate_campaign.py out           # validazione
```

### Android (serve JDK 17 + SDK)
```bash
cd publication/DropNet/android
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export ANDROID_HOME=~/Android/Sdk
sh gradlew :core:test :app:assembleDebug :app:assembleDebugAndroidTest
```

### Emulatore Android (per test persistenza SQLite)
```bash
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb install -r app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
adb shell am instrument -w -r org.dropnet.demo.test/org.dropnet.demo.SelfTestInstrumentation
```

---

## 📝 Documentation Standards

- **Inglese** per codice, documenti pubblici, commit, PR
- **Italiano** per issue/discussioni se preferisci (repo bilingue)
- **Mantieni terminologia** del repo: `store-carry-forward`, `relay`, `contact`, `inventory`, `compact summary`, `DATA`, `ACK`, `lifetime`, `hop limit`
- **Aggiorna** `README.md`, `docs/`, `simulator/README.md` se cambi comportamento
- **Versiona** campagne: `--output scripts/outputs/NOME-DESCRITTIVO`

---

## 🔐 Security & Privacy

- **Nessuna crittografia implementata** — solo testo sintetico
- **Non segnalare vulnerabilità crypto** — non c'è
- **Segnala** logic bug che potrebbero diventare security issue se crypto aggiunta
- Vedi `docs/THREAT_MODEL.md` per assunzioni fiducia attuali

---

## 🏷️ Release Process

Solo maintainer (Adrian Ripley):
1. Completa `RELEASE_CHECKLIST.md`
2. Tag: `git tag -a vX.Y.Z-name -m "descrizione"`
3. Push tag + GitHub Release con APK + report campagna
4. Aggiorna `ROADMAP.md`, chiudi milestone

---

## 📞 Contatti

- **GitHub Issues**: bug riproducibili, feature concrete
- **GitHub Discussions**: idee, domande, reclutamento tester
- **Email**: adrian.ripley@proton.me (per security/privacy)
- **Manifesto**: `MANIFESTO.md` per filosofia progetto

---

## 📄 Licenza

Contribuendo, accetti che il tuo contributo sia licenziato **GPL-3.0-or-later** (come il resto del progetto). Vedi `COPYING.md` e `LICENSE`.

---

*Grazie per aiutare a rendere la comunicazione resiliente una realtà!*