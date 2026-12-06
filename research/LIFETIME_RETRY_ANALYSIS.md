# Analisi: Separazione Lifetime Assoluto vs Retry su Coda Occupata

**Commit**: `77b941e` — "Transfer: separa lifetime assoluto da retry su coda GATT occupata"

---

## 🎯 Problema Risolto

**Prima**: `Transfer.poll(now)` controllava sia scadenza lifetime (45s) che possibilità di retry (ack timeout 15s, max 2 tentativi). Se la coda GATT era occupata, il retry veniva bloccato ma il contatore `attempts` non avanzava correttamente, e un ACK tardivo poteva teoricamente bypassare la deadline assoluta.

**Dopo**: `Transfer.poll(now, allowRetry)` separa le due responsabilità:
- **Lifetime check** → **SEMPRE** eseguito (deadline dura 45s)
- **Retry logic** → **SOLO** se `allowRetry = true` (coda GATT libera)

---

## 🔧 Cambiamenti Tecnici

### Transfer.kt (core)

```kotlin
// PRIMA
fun poll(nowMillis: Long): List<ByteArray>

// DOPO
fun poll(nowMillis: Long, allowRetry: Boolean = true): List<ByteArray>
```

**Logica aggiornata:**
```kotlin
// 1. SEMPRE: controlla lifetime assoluto
if (nowMillis - first >= lifetimeMillis) {
    finished = true
    return emptyList()
}

// 2. SOLO se allowRetry: controlla retry conditions
if (!allowRetry) return emptyList()
if (nowMillis - lastAttempt < ackTimeoutMillis) return emptyList()
if (attempts >= maxAttempts) {
    finished = true
    return emptyList()
}
```

### BleTransport.kt (app)

```kotlin
fun pollTransfer(expected: BoundedTransfer) {
    val idle = !busy && queue.isEmpty()
    // allowRetry = true SOLO quando coda GATT libera
    val retry = expected.poll(SystemClock.elapsedRealtime(), allowRetry = idle)
    
    // Se lifetime scaduto MA coda occupata → chiudi sessione, CONSERVA COPIA
    if (expected.finished && !idle) {
        close("Limite trasferimento raggiunto; copia conservata")
        return@postDelayed
    }
    if (idle) enqueue(retry)
    // ...
}
```

---

## 🧪 Test di Regressione

**Nuovo test**: `busyOutputDefersRetryButNotAbsoluteLifetime`

```kotlin
@Test fun busyOutputDefersRetryButNotAbsoluteLifetime() {
    val transfer = BoundedTransfer(ByteArray(587), 5, maxValueBytes = 20,
        maxAttempts = 2, ackTimeoutMillis = 15000, lifetimeMillis = 45000)
    
    // A 15s e 44.5s con allowRetry=false (coda occupata):
    assertTrue(transfer.poll(15000, allowRetry = false).isEmpty())
    assertTrue(transfer.poll(44500, allowRetry = false).isEmpty())
    assertEquals(1, transfer.attempts)  // NON incrementato
    assertFalse(transfer.finished)
    
    // A 45s esatti con allowRetry=false:
    assertTrue(transfer.poll(45000, allowRetry = false).isEmpty())
    assertTrue(transfer.finished)       // Lifetime RISPETTATO
    assertFalse(transfer.succeeded)
    assertEquals(1, transfer.attempts)
    
    // ACK tardivo a 45s:
    transfer.acknowledge(45000)
    assertFalse(transfer.succeeded)     // NON bypassa deadline
}
```

---

## 📊 Impatto su Scenari Reali

| Scenario | Comportamento PRIMA | Comportamento DOPO |
|----------|---------------------|-------------------|
| **Coda GATT occupata, lifetime non scaduto** | Retry bloccato, attempts non incrementa | ✅ Uguale (corretto) |
| **Coda GATT occupata, lifetime SCADE (45s)** | Messaggio **perso** (sessione non chiusa, copia non salvata) | ✅ **Sessione chiusa, copia conservata** per prossimo incontro |
| **Coda si libera prima di 45s** | Retry accodato normalmente | ✅ Uguale (corretto) |
| **ACK arriva DOPO 45s** | Poteva marcare `succeeded = true` | ✅ **Rifiutato** — deadline assoluta non bypassabile |

---

## 🎯 Allineamento a SPEC.md

> *"A DATA transfer has at most two whole-frame attempts, a 15-second ACK timeout from attempt enqueue and a 45-second total lifetime. Retry polling waits until the GATT output queue is idle. Errors/disconnection keep the durable message for another encounter."*

**Ora implementato correttamente:**
- ✅ 45s total lifetime = **deadline dura** (sempre controllata)
- ✅ Retry polling = **aspetta coda idle** (`allowRetry = idle`)
- ✅ Errori/disconnessione = **copia durevole** conservata (`close` + messaggio "copia conservata")

---

## 🔬 Validazione Sperimentale

La campagna `CAMPAGNA-20261205` (2.160 run) valida che il **modello simulatore** (che non ha coda GATT ma ha loss model) produce risultati consistenti. Il fix Android allinea l'implementazione reale al modello.

**Prossima validazione fisica**: Test 3 telefoni - Esperimento 3 (Busy Queue) in `TEST_PLAN_3_PHONES.md`.

---

## 📝 Note per Futuri Contributori

- `allowRetry` default `true` = backward compatible con chiamanti esistenti
- Solo `BleTransport` passa `allowRetry = false` quando coda occupata
- Qualsiasi nuovo trasporto (Wi-Fi Direct, LoRa, ecc.) deve seguire stesso pattern:
  1. Chiama `poll(now, allowRetry = canQueueNow)`
  2. Se `finished && !canQueueNow` → chiudi sessione, conserva copia
  3. Non fidarsi mai di ACK tardivi oltre `lifetimeMillis`

---

*Analisi v1.0 — Commit `77b941e` — Parte di v0.5.0-three-phone-validated*