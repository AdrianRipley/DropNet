# Test Results Template — DropNet Three-Phone Experiment

**Copia questa cartella per ogni sessione di test: `cp -r test-results/TEMPLATE test-results/2026-12-06_SESSION_NAME`**

---

## 📋 Metadati Sessione

| Campo | Valore |
|-------|--------|
| **Data** | 2026-12-06 |
| **Ora inizio** | 14:30 |
| **Ora fine** | 15:20 |
| **Commit APK** | `3f97446` |
| **Tag APK** | `v0.5.0-three-phone-validated` |
| **Tester** | [Nome/GitHub handle] |
| **Luogo** | [Es. ufficio, casa, laboratorio] |

---

## 📱 Dispositivi

| Ruolo | Modello | Android | Note |
|-------|---------|---------|------|
| **A (Sender)** | Pixel 7a | 14 | Bluetooth 5.3 |
| **B (Relay)** | Samsung Galaxy S22 | 13 | Bluetooth 5.2 |
| **C (Recipient)** | Xiaomi 13 | 14 | Bluetooth 5.3 |

---

## ⚙️ Setup Confermato

- [ ] Stessa APK debug su tutti e 3
- [ ] Modalità aereo + Bluetooth ON
- [ ] App in foreground (schermo aperto) sempre
- [ ] Telefoni a ~1.5m su tavolo
- [ ] `adb logcat` attivo su tutti: `adb logcat -v time -d > logcat_X.txt`

---

## 🧪 Esperimento 1: Base A→B→C

| Step | Azione | Tempo | Risultato | Note |
|------|--------|-------|-----------|------|
| 1 | A crea msg "TEST-001" per C (C spento) | 14:32 | ✅ | A: "inviato" |
| 2 | A↔B vicini (≤2m) | 14:33 | ✅ | B: "salvato per inoltro" |
| 3 | **Spegni A** (power off) | 14:34 | ✅ | A offline |
| 4 | **Riavvia B** → apri app | 14:35 | ✅ | B riparte, coda intatta |
| 5 | B↔C vicini | 14:36 | ✅ | C riceve "TEST-001" |
| 6 | Ripeti B↔C (2x) | 14:37 | ✅ | **Zero duplicati** |

**Risultato finale**: ☐ SUCCESS ☐ PARTIAL ☐ FAIL

---

## 🧪 Esperimento 2: Lifetime 45s

| Step | Azione | Tempo | Risultato | Note |
|------|--------|-------|-----------|------|
| 1 | A invia "TEST-002" a C (C spento) | 14:40 | ✅ | |
| 2 | A↔B vicini → B riceve | 14:41 | ✅ | |
| 3 | **Allontana B da C >45s** | 14:42 | ✅ | Timer: 46s |
| 4 | B mostra "Limite trasferimento raggiunto; copia conservata" | 14:42 | ✅ | |
| 5 | Riavvicina B↔C | 14:43 | ✅ | C riceve "TEST-002" |

**Risultato finale**: ☐ SUCCESS ☐ PARTIAL ☐ FAIL

---

## 🧪 Esperimento 3: Busy Queue

| Step | Azione | Tempo | Risultato | Note |
|------|--------|-------|-----------|------|
| 1 | A invia 3 msg rapidi "TEST-003a/b/c" | 14:50 | ✅ | |
| 2 | A↔B vicini → B riceve primo, coda GATT occupata | 14:51 | ✅ | |
| 3 | Attendi >45s senza B↔C | 14:52 | ✅ | Timer: 47s |
| 4 | B chiude sessione, "copia conservata" x3 | 14:52 | ✅ | |
| 5 | Riavvicina B↔C | 14:53 | ✅ | C riceve tutti e 3 (ordinati, no dup) |

**Risultato finale**: ☐ SUCCESS ☐ PARTIAL ☐ FAIL

---

## 📊 Giudizio Complessivo

| Esperimento | Risultato |
|-------------|-----------|
| 1. Base | ☐ SUCCESS ☐ PARTIAL ☐ FAIL |
| 2. Lifetime | ☐ SUCCESS ☐ PARTIAL ☐ FAIL |
| 3. Busy Queue | ☐ SUCCESS ☐ PARTIAL ☐ FAIL |

**Overall**: ☐ ALL_SUCCESS ☐ MOSTLY_SUCCESS ☐ MIXED ☐ MOSTLY_FAIL

---

## 📁 File Allegati

```
test-results/2026-12-06_SESSION_NAME/
├── RESULT.md              # Questo file compilato
├── logcat_A.txt           # adb logcat da telefono A
├── logcat_B.txt           # adb logcat da telefono B (più importante)
├── logcat_C.txt           # adb logcat da telefono C
├── screenshots/
│   ├── exp1_A_sent.png
│   ├── exp1_B_relay.png
│   ├── exp1_C_received.png
│   ├── exp2_B_timeout.png
│   ├── exp3_B_busy.png
│   └── exp3_C_all_three.png
└── notes.md               # Note libere, anomalie, osservazioni
```

---

## 📝 Note Libere / Anomalie

```
[Scrivi qui qualsiasi osservazione non coperta sopra]

Esempi:
- B ha impiegato 12s per riavviare app dopo power on
- Messaggio "copia conservata" apparso a 44.8s invece di 45s
- Un duplicato su C al 2° incontro B↔C (dedup fallito?)
- Schermo B si è spento durante attesa 45s (riacceso manualmente)
```

---

## ✅ Checklist Chiusura

- [ ] Tutti i logcat salvati
- [ ] Screenshot rinominati chiaramente
- [ ] RESULT.md compilato completamente
- [ ] Cartella pronta per condivisione (zip + upload su GitHub Issue)
- [ ] Issue GitHub creata da template `.github/ISSUE_TEMPLATE/three-phone-experiment.yml`

---

*Template v1.0 — Commit `3f97446`*