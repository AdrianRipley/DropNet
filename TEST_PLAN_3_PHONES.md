# Piano Test 3 Telefoni — DropNet Relay Experiment

**Obiettivo**: Validare end-to-end store-carry-forward su dispositivi Android reali con la build identificabile corrente.

---

## 📋 Prerequisiti

| Requisito | Dettaglio |
|-----------|-----------|
| **3 telefoni Android** | Modelli diversi consigliati (es. Pixel, Samsung, Xiaomi) |
| **Android version** | ≥ 10 (API 29) — BLE GATT stabile |
| **Build DropNet** | APK debug da commit `3f97446` (include fix Transfer lifetime) |
| **Ambiente** | Stanza tranquilla, telefoni su tavolo a ~1-2m distanza |
| **Registrazione** | Carta/penna + cronometro + screenshot logcat |

---

## 🔨 Build APK (da fare una volta)

```bash
# Su macchina con JDK 17 + Android SDK
cd /home/pietro/Documenti/ChatGPT/DropNet/publication/DropNet/android
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk  # adatta al tuo path
export ANDROID_HOME=/home/pietro/Android/Sdk    # adatta al tuo path
sh gradlew :core:test :app:assembleDebug :app:assembleDebugAndroidTest

# APK risultato:
# app/build/outputs/apk/debug/app-debug.apk
# app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
```

**Installa su tutti e 3 i telefoni:**
```bash
adb install -r app-debug.apk
```

---

## 🎯 Protocollo Sperimentale

### Setup iniziale (5 min)
1. **Abilita Bluetooth** su tutti i telefoni
2. **Apri app DropNet** su tutti e 3 → schermata principale (foreground required per BLE GATT demo)
3. **Disabilita Wi-Fi e dati mobili** (modalità aereo + BT on) — forza solo trasporto locale
4. **Nota modelli/versioni**:
   - Telefono A (mittente): _______________
   - Telefono B (relay):   _______________
   - Telefono C (destinatario): _______________

### Esperimento 1: A→B→C base (15 min)

| Step | Azione | Osservazione attesa | Registra |
|------|--------|---------------------|----------|
| 1 | Su A: componi messaggio "TEST-001" → invia a C | A mostra "inviato", coda locale | ✓/✗ + tempo |
| 2 | Avvicina A a B (≤2m) | B riceve, salva su SQLite, mostra "relay" | ✓/✗ + tempo |
| 3 | **Spegni A** (power off completo) | A offline | ✓/✗ |
| 4 | **Riavvia B** (power off → on → apri app) | B riparte, mantiene coda SQLite | ✓/✗ + tempo boot |
| 5 | Avvicina B a C (≤2m) | C riceve "TEST-001" una sola volta | ✓/✗ + tempo |
| 6 | Ripeti incontro B↔C (avvicina/allontana 2x) | **Nessun duplicato** su C | ✓/✗ |

**Criteri successo Esperimento 1:**
- [ ] C riceve **esattamente 1 copia** del messaggio
- [ ] Nessun duplicato al ripetere incontro B↔C
- [ ] Logcat B mostra: `salvato → riavvio → inoltrato → ACK ricevuto`

---

### Esperimento 2: Lifetime scadenza (10 min)

| Step | Azione | Osservazione attesa |
|------|--------|---------------------|
| 1 | Su A: invia "TEST-002" a C (C spento/lontano) | A coda locale |
| 2 | Avvicina A↔B → B riceve e salva | B mostra relay |
| 3 | **Allontana B da C per >45 secondi** (lifetime) | B: "Limite trasferimento raggiunto; copia conservata" |
| 4 | Riavvicina B↔C | C riceve "TEST-002" |

**Criteri successo Esperimento 2:**
- [ ] B **non perde** il messaggio alla scadenza 45s (copia conservata)
- [ ] C riceve al successivo incontro

---

### Esperimento 3: Coda GATT occupata (10 min)

| Step | Azione | Osservazione attesa |
|------|--------|---------------------|
| 1 | Su A: invia 3 messaggi rapidi "TEST-003a/b/c" a C | A coda 3 frammenti |
| 2 | Avvicina A↔B → B riceve primo, coda GATT occupata | B: retry differito, lifetime continua |
| 3 | Attendi >45s senza avvicinar B a C | B: chiude sessione, conserva tutte le copie |
| 4 | Riavvicina B↔C | C riceve tutti e 3 (ordinati, no dup) |

**Criteri successo Esperimento 3:**
- [ ] B gestisce coda occupata senza perdere messaggi
- [ ] Lifetime 45s assoluto rispettato anche con retry differiti

---

## 📊 Cosa Registrare (per ogni esperimento)

| Campo | Esempio |
|-------|---------|
| **Timestamp inizio/fine** | 14:32:10 → 14:35:45 |
| **Modello telefono + Android** | Pixel 7a, Android 14 |
| **Build DropNet** | commit `3f97446`, versionCode 4 |
| **Distanza telefoni** | ~1.5m su tavolo |
| **Risultato** | SUCCESS / PARTIAL / FAIL |
| **Logcat chiave** | `grep -i "dropnet\|ble\|transfer" logcat.txt` |
| **Screenshot** | Schermata app su ogni telefono a fine test |
| **Note anomalie** | "B ha impiegato 12s per riavviare app" |

---

## 📁 Output Atteso

```
test-results/
├── 2026-12-06_EXP1_BASE/
│   ├── logcat_A.txt, logcat_B.txt, logcat_C.txt
│   ├── screenshots/
│   ├── notes.md
│   └── RESULT.md  (SUCCESS/PARTIAL/FAIL + evidenze)
├── 2026-12-06_EXP2_LIFETIME/
│   └── ...
├── 2026-12-06_EXP3_BUSY_QUEUE/
│   └── ...
└── SUMMARY.md  (tabella riassuntiva tutti esperimenti)
```

---

## 🔍 Troubleshooting Comune

| Sintomo | Causa probabile | Azione |
|---------|-----------------|--------|
| B non riceve da A | BLE advertising/scanning fallito | Riavvia BT su entrambi, riapri app |
| C non riceve da B | C non in foreground / BT off | Verifica app aperta, BT on |
| Duplicati su C | Dedup non funziona dopo riavvio B | Controlla log: `recipient_dedup_survives_process_restart` |
| Messaggio perso a 45s | Lifetime non conservato | Bug: fix Transfer non incluso nella build |
| Crash app | SQLite / GATT exception | `adb logcat *:E` → riporta stack trace |

---

## ✅ Checklist Pre-Test

- [ ] JDK 17 + Android SDK configurati
- [ ] APK buildata da commit `3f97446` (verifica `git log -1 --oneline`)
- [ ] 3 telefoni carichi (≥50%)
- [ ] Cavi USB + `adb` funzionante
- [ ] Cartella `test-results/` creata
- [ ] Cronometro / timer pronto
- [ ] Wi-Fi/dati disabilitati su tutti i telefoni

---

## 📝 Note per Pubblicazione

Se **tutti e 3 gli esperimenti = SUCCESS**:
- Tagga release `v0.5.0-three-phone-validated`
- Allega `test-results/` + APK + logcat a GitHub Release
- Aggiorna README: "✅ Validato 3-phone relay (A→B→C, riavvio B, lifetime, busy queue)"
- Condividi su Discussions/forum per reclutare tester

Se **PARZIALE/FAIL**:
- Apri issue GitHub con log + note
- Priorità fix: dedup riavvio > lifetime conservazione > busy queue

---

*Documento versione 1.0 — Commit riferimento: `3f97446` (README + fix Transfer)*