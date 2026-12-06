# Reclutamento Tester — DropNet Three-Phone Experiment

**Cerchiamo tester per validare il relay store-carry-forward su telefoni Android reali.**

---

## 🎯 Cosa serve

| Requisito | Dettaglio |
|-----------|-----------|
| **3 telefoni Android** | Qualsiasi modello, Android 10+ (API 29) consigliato |
| **Tempo** | ~45 minuti totali (3 esperimenti × 15 min) |
| **Spazio** | Stanza tranquilla, telefoni su tavolo ~1-2m |
| **Nessuna competenza speciale** | Solo seguire passi scritti |

---

## 📱 Cosa testerete

L'app DropNet consente a **dispositivi di scambiarsi messaggi senza Internet**, passando per intermediari (relay).

**Esperimento chiave**: A invia a C (irraggiungibile) → A affida a B → B salva → B riavviato → B incontra C → C riceve **una sola copia**.

Questo testa:
- ✅ Persistenza SQLite sopravvive a riavvio
- ✅ Deduplicazione applicativa (no duplicati)
- ✅ Lifetime 45s: copia conservata se scade durante coda occupata
- ✅ Retry differiti su coda GATT occupata

---

## 🛠️ Cosa forniremo

- **APK debug** precompilata (installabile via `adb` o trasferimento file)
- **Guida passo-passo** (`TEST_PLAN_3_PHONES.md`)
- **Modulo registrazione risultati** (semplice checklist + note)

---

## 📋 Cosa chiediamo a te

1. **Esegui i 3 esperimenti** seguendo la guida
2. **Registra**: successo/fallimento, tempi, screenshot, logcat se errori
3. **Condividi risultati** (anche parziali/falliti sono utili!)

---

## 🎁 Cosa ottieni

- **Credito** in `CONTRIBUTORS.md` e GitHub Release notes
- **Accesso anticipato** a future release (background BLE, encryption)
- **Soddisfazione** di aver validato comunicazione resiliente offline-first

---

## 📞 Come partecipare

1. **Commenta su GitHub Discussions** → "Three-phone tester volunteer"
2. **Oppure** apri Issue: "Vorrei testare con 3 telefoni"
3. **Ti invieremo** APK + guida + modulo risultati

---

## ❓ Domande frequenti

**Q: Devo essere sviluppatore?**
A: No. Solo 3 telefoni e seguire istruzioni scritte.

**Q: Funziona su iPhone?**
A: Solo Android per ora. iOS è roadmap futura.

**Q: Serve Internet durante il test?**
A: **No**. Test in modalità aereo + Bluetooth on.

**Q: Cosa succede se fallisce?**
A: **I fallimenti sono preziosi** — ci dicono dove migliorare. Registra tutto.

**Q: Quanto tempo serve davvero?**
A: ~45 min totali. 15 min per esperimento + setup.

---

## 🔗 Link utili

- **Repository**: https://github.com/AdrianRipley/DropNet
- **Demo release**: https://github.com/AdrianRipley/DropNet/releases/tag/v0.4.0-demo
- **Test Plan**: `TEST_PLAN_3_PHONES.md` (nel repo)
- **Discussions**: https://github.com/AdrianRipley/DropNet/discussions

---

*Grazie per considerare di aiutare! Ogni test reale ci avvicina a comunicazione resiliente per tutti.*