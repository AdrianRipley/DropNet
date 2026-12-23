// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.widget.*
import org.dropnet.core.AddResult
import org.dropnet.core.Contact
import org.dropnet.core.ContactState
import org.dropnet.core.Message
import org.dropnet.core.PublicIdentity
import org.dropnet.core.Sealed
import java.util.UUID

class MainActivity : Activity() {
    private lateinit var store: NodeStore
    private lateinit var transport: BleTransport
    private lateinit var state: TextView
    private lateinit var contents: TextView
    private lateinit var journal: TextView
    private lateinit var participation: Button
    private lateinit var background: Button
    private lateinit var contactList: LinearLayout
    private lateinit var recipients: Button
    private lateinit var encrypt: Button
    private lateinit var inbox: LinearLayout
    private lateinit var own: LinearLayout
    private lateinit var network: TextView
    private var selected: String? = null
    private var selectedCode: String? = null
    private var verified = emptyMap<String, String>()
    private var sending = false
    private var hasIdentity = false
    private val drafts = mutableMapOf<String, EditText>()
    private var restored: Bundle? = null
    private var receivedLimit = 30
    private var plainLimit = 30
    private var ownLimit = 30
    private val direction = Regex("[\u202A-\u202E\u2066-\u2069\u200E\u200F]")
    private fun clean(value: String) = value.replace(direction, "")
    private fun alive() = !closing && !isDestroyed
    private val listener: (String) -> Unit = { message -> if (alive()) show(message, notify = false) }
    private var foreground = false
    private var closing = false
    private val events = ArrayDeque<String>()
    private val teal = Color.rgb(0, 92, 91)
    private val ink = Color.rgb(30, 47, 49)
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        store = Participation.store(this)
        restored = savedInstanceState
        selected = savedInstanceState?.getString("recipient")
        selectedCode = savedInstanceState?.getString("recipientCode")
        transport = Participation.transport(this)
        Participation.submit({ store.nodeId to store.identity }, active = ::alive) { result ->
            result.onSuccess { (identity, keys) -> buildScreen(identity, keys) }
                .onFailure { setContentView(TextView(this).apply { text = "Archivio non disponibile" }) }
        }
    }

    private fun buildScreen(identity: UUID, keys: org.dropnet.core.LocalIdentity?) {
        hasIdentity = keys != null
        val version = packageManager.getPackageInfo(packageName, 0).versionName
        val scroll = ScrollView(this).apply { setBackgroundColor(Color.rgb(244, 248, 246)); isFillViewport = true }
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(42), dp(22), dp(30))
        }
        scroll.addView(column)
        setContentView(scroll)
        fun label(text: String, size: Float = 16f, bold: Boolean = false, parent: LinearLayout = column): TextView = TextView(this).apply {
            this.text = text; textSize = size; setTextColor(ink)
            if (bold) { setTypeface(typeface, Typeface.BOLD); if (Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true }
            setPadding(0, dp(8), 0, dp(8))
            parent.addView(this)
        }
        fun button(text: String, parent: LinearLayout = column, action: (() -> Unit)? = null): Button = Button(this).apply {
            this.text = text; isAllCaps = false; setTextColor(teal)
            minimumHeight = dp(48)
            parent.addView(this, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(6) })
            if (action != null) setOnClickListener { action() }
        }
        label("DropNet $version", 13f, true).setTextColor(teal)
        label("Un messaggio,\nun passaggio alla volta.", 28f, true)
        label("Prototipo non verificato su telefoni. Messaggi cifrati end-to-end solo verso contatti Verificati (crittografia NON sottoposta ad audit). Non è un servizio di emergenza.", 14f)
        state = label("In pausa", 17f, true)
        state.setTextColor(teal)
        state.accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        network = label("", 16f)
        Participation.addListener(listener)
        participation = button("Avvia partecipazione Bluetooth") { toggleParticipation() }
        label("Senza modalità background, la partecipazione si ferma uscendo da questa schermata. I messaggi restano salvati.", 13f)
        background = button("Avvia in background (schermo spento)") { toggleBackground() }
        label("Opzionale: mostra una notifica fissa con il pulsante Ferma. Consumo energetico non misurato.", 13f)
        column.addView(CheckBox(this).apply {
            text = "Riparti da solo dopo il riavvio del telefono"
            minimumHeight = dp(48)
            isChecked = Participation.autostart(this@MainActivity)
            setOnCheckedChangeListener { _, enabled -> Participation.setAutostart(this@MainActivity, enabled) }
        })
        if (Participation.identityLost) {
            val panel = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(12), dp(12), dp(12), dp(12))
                setBackgroundColor(Color.rgb(255, 239, 225))
                column.addView(this)
            }
            label("Identità mancante", 18f, true, panel)
            label("Se crei una nuova identità, i tuoi contatti dovranno verificarti di nuovo.", parent = panel)
            button("Crea una nuova identità", panel) {
                confirm("Creare una nuova identità? I tuoi contatti dovranno verificarti di nuovo.", "Crea") {
                    if (Participation.replaceLostIdentity(this)) recreate() else show("Identità non creata")
                }
            }
        }
        label("Scrivi un messaggio", 18f, true)
        recipients = button("Scegli un contatto") {
            val choices = verified
            val names = choices.keys.toList()
            AlertDialog.Builder(this).setTitle("Scegli un contatto")
                .setItems(names.map(::clean).toTypedArray()) { _, index ->
                    val name = names[index]
                    selected = name.takeIf { verified[it] == choices[it] }
                    selectedCode = selected?.let(choices::get)
                    updateRecipient()
                }.show()
        }
        val sealedText = EditText(this).apply {
            hint = "Testo (massimo ${Sealed.MAX_TEXT_BYTES} byte UTF-8, non compresso)"
            minLines = 2; maxLines = 5; gravity = Gravity.TOP
            inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE
            column.addView(this, LinearLayout.LayoutParams(-1, -2))
        }
        drafts["sealedText"] = sealedText
        encrypt = button("Cifra e salva") {
            val name = selected ?: return@button
            val code = selectedCode ?: return@button
            val text = sealedText.text.toString()
            if (text.isBlank()) { show("Scrivi prima il testo del messaggio"); return@button }
            sending = true
            updateRecipient()
            Participation.submit({
                val current = store.contacts().singleOrNull { it.petname == name }
                if (current?.state == ContactState.VERIFIED && current.key.contactCode() == code)
                    store.sendSealed(name, text)
                else NodeStore.SendResult.NO_VERIFIED_CONTACT
            }, active = ::alive) { result ->
                sending = false
                updateRecipient()
                show(when (result.getOrNull()) {
                    NodeStore.SendResult.SAVED -> {
                        if (selected == name && sealedText.text.toString() == text) sealedText.text.clear()
                        "Messaggio cifrato e salvato"
                    }
                    NodeStore.SendResult.NO_VERIFIED_CONTACT -> "Contatto non più verificato"
                    NodeStore.SendResult.NO_IDENTITY -> "Identità non disponibile"
                    NodeStore.SendResult.TOO_LONG -> "Testo troppo lungo"
                    NodeStore.SendResult.FULL -> "Memoria piena"
                    null -> "Salvataggio non riuscito"
                })
            }
        }
        updateRecipient()
        fun section(title: String): LinearLayout {
            label(title, 18f, true)
            return LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; column.addView(this) }
        }
        inbox = section("Ricevuti")
        own = section("I miei messaggi")
        label("Contatti", 18f, true)
        label("Solo i contatti Verificati possono ricevere messaggi cifrati e solo da loro accetti messaggi cifrati. I nomi sono solo locali.", 13f)
        contactList = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; column.addView(this) }
        val petname = EditText(this).apply {
            hint = "Nome locale del contatto"; textSize = 14f; setSingleLine(true)
            column.addView(this, LinearLayout.LayoutParams(-1, -2))
        }
        drafts["petname"] = petname
        val contactCode = EditText(this).apply {
            hint = "Codice dropnet:1:… incollato"; textSize = 13f; typeface = Typeface.MONOSPACE
            column.addView(this, LinearLayout.LayoutParams(-1, -2))
        }
        drafts["contactCode"] = contactCode
        button("Aggiungi contatto (da verificare)") {
            if (keys == null) { show("Identità non disponibile"); return@button }
            val key = runCatching { PublicIdentity.parse(contactCode.text.toString()) }.getOrNull()
            if (key == null) { show("Codice contatto non valido"); return@button }
            val name = petname.text.toString()
            val code = contactCode.text.toString()
            Participation.submit({ store.addContact(name, key) }, active = ::alive) { result ->
                show(when (result.getOrNull()) {
                    AddResult.ADDED -> "Contatto aggiunto: In attesa. Confronta il numero di sicurezza e poi verifica."
                    AddResult.UNCHANGED -> "Contatto già presente con la stessa chiave"
                    AddResult.REPLACED -> "Contatto non ancora verificato: chiave sostituita. Confronta il nuovo numero di sicurezza."
                    AddResult.KEY_CHANGED -> "ATTENZIONE: chiave cambiata. Invio e ricezione bloccati finché non riverifichi."
                    AddResult.DUPLICATE_KEY -> "Questa chiave appartiene già a un altro contatto"
                    AddResult.SELF -> "Questo è il tuo codice"
                    null -> result.exceptionOrNull()?.message ?: "Contatto non salvato"
                })
                if (result.getOrNull() in setOf(AddResult.ADDED, AddResult.REPLACED, AddResult.KEY_CHANGED)
                    && name == petname.text.toString() && code == contactCode.text.toString()) {
                    contactCode.text.clear()
                    petname.text.clear()
                }
            }
        }
        // ---------------------------------------------------------------- E2E identity (v3)
        label("La mia identità (cifratura end-to-end)", 18f, true)
        if (keys == null) {
            label("Identità non disponibile: messaggi cifrati disattivati. ${Participation.identityError ?: ""}", 14f).setTextColor(Color.rgb(160, 30, 30))
        } else {
            label("Fai scansionare questo QR o invia il codice a chi deve scriverti. Poi confrontate di persona il numero di sicurezza.", 14f)
            val code = keys.public.contactCode()
            column.addView(ImageView(this).apply { contentDescription = "Codice QR della mia identità DropNet"; setImageBitmap(Qr.bitmap(code, dp(240))) },
                LinearLayout.LayoutParams(dp(240), dp(240)).apply { gravity = Gravity.CENTER_HORIZONTAL })
            label(code, 12f).apply { typeface = Typeface.MONOSPACE; setTextIsSelectable(true) }
            label("Numero di sicurezza:\n" + keys.public.safetyNumber(), 13f).apply { typeface = Typeface.MONOSPACE; setTextIsSelectable(true) }
            button("Copia codice contatto") {
                getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("DropNet contatto", code))
                show("Codice copiato. Chi lo riceve deve confrontare con te il numero di sicurezza.")
            }
        }
        label("Dettagli tecnici", 18f, true)
        contents = label("", 14f)
        label("Attività recente", 18f, true)
        journal = label("Nessun evento", 13f)
        label("Test sul dispositivo", 18f, true)
        label("Verifica tre nodi sintetici, riapertura del relay, codec e deduplicazione. Non accende la radio.", 14f)
        button("Esegui test A → B → C") {
            show("Test locale in corso…")
            Thread {
                val result = runCatching { RelaySelfTest.run(this) }.getOrElse { "FAIL: ${it.javaClass.simpleName}: ${it.message}" }
                runOnUiThread { if (!closing && !isDestroyed) show(result) }
            }.start()
        }
        if ((applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0) {
            // ---------------------------------------------------------------- legacy plaintext (v1/v2 tests)
            label("Modalità legacy NON CIFRATA (solo test v1/v2)", 18f, true).setTextColor(Color.rgb(160, 30, 30))
            label("NON CIFRATO: chiunque lo inoltri può leggerlo e il mittente può essere falsificato. Bloccato verso i tuoi contatti.", 13f)
            label("Il tuo identificativo legacy", 14f, true)
            label(identity.toString(), 13f).apply { typeface = Typeface.MONOSPACE; setTextIsSelectable(true) }
            button("Copia identificativo legacy") {
                getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("DropNet ID", identity.toString()))
                show("Identificativo legacy copiato (solo modalità NON CIFRATA)")
            }
            val destination = EditText(this).apply {
                hint = "UUID del destinatario (NON CIFRATO)"
                textSize = 14f; setSingleLine(true); inputType = android.text.InputType.TYPE_CLASS_TEXT
                column.addView(this, LinearLayout.LayoutParams(-1, -2))
            }
            drafts["destination"] = destination
            val messageText = EditText(this).apply {
                hint = "Testo NON CIFRATO (massimo 512 byte UTF-8)"
                minLines = 2; maxLines = 5
                inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE
                gravity = Gravity.TOP
                column.addView(this, LinearLayout.LayoutParams(-1, -2))
            }
            drafts["messageText"] = messageText
            val save = button("Salva NON CIFRATO per l'inoltro")
            save.setOnClickListener {
                try {
                    val target = UUID.fromString(destination.text.toString().trim())
                    val now = System.currentTimeMillis()
                    val message = Message(UUID.randomUUID(), identity, target, now, now + 86400000,
                        messageText.text.toString(), 0, 8)
                    save.isEnabled = false
                    Participation.submit({ store.acceptLocal(message) }) { result ->
                        if (closing || isDestroyed) return@submit
                        save.isEnabled = true
                        val accepted = result.getOrElse {
                            show("Salvataggio non riuscito; nessuna conferma di presa in carico")
                            return@submit
                        }
                        if (accepted == NodeStore.Acceptance.RELAY || accepted == NodeStore.Acceptance.DELIVERED) {
                            if (messageText.text.toString() == message.text) messageText.text.clear()
                        }
                        show(when (accepted) {
                            NodeStore.Acceptance.RELAY -> "Salvato: scade tra 24 ore, massimo 8 passaggi"
                            NodeStore.Acceptance.DELIVERED -> "Destinatario locale: ricevuto su questo nodo"
                            else -> "Non salvato: quota esaurita, oppure il destinatario è un tuo contatto (solo cifrato)"
                        })
                    }
                } catch (_: IllegalArgumentException) { show("Controlla l'UUID e il limite di 512 byte UTF-8") }
            }
        }
        button("Sorgenti e licenza") {
            val notice = TextView(this).apply {
                text = "DropNet $version\nGPL-3.0-or-later · senza garanzia\n\nSorgenti:\nhttps://github.com/AdrianRipley/DropNet\n\n" +
                    assets.open("LICENSE").bufferedReader().use { it.readText() } +
                    "\n\nBouncy Castle Crypto APIs (bcprov) — Legion of the Bouncy Castle Inc., MIT-style licence:\n" +
                    assets.open("BouncyCastle-LICENSE.txt").bufferedReader().use { it.readText() } +
                    "\n\nKotlin standard library — JetBrains; ZXing core (QR encoder) — ZXing authors; both Apache License 2.0:\n" +
                    assets.open("Apache-2.0.txt").bufferedReader().use { it.readText() }
                setPadding(dp(18), dp(10), dp(18), dp(10)); textSize = 13f; setTextIsSelectable(true)
            }
            AlertDialog.Builder(this).setTitle("DropNet · software libero")
                .setView(ScrollView(this).apply { addView(notice) }).setPositiveButton("Chiudi", null).show()
        }
        drafts.forEach { (key, field) ->
            field.minHeight = dp(48)
            val draft = restored?.getString(key) ?: if (key == "sealedText") intent.getStringExtra(ShareActivity.EXTRA_SHARED_TEXT) else null
            draft?.let(field::setText)
        }
        refresh()
    }

    override fun onSaveInstanceState(out: Bundle) {
        super.onSaveInstanceState(out)
        if (drafts.isEmpty()) restored?.let(out::putAll)
        drafts.forEach { (key, field) -> out.putString(key, field.text.toString()) }
        out.putString("recipient", selected)
        out.putString("recipientCode", selectedCode)
    }

    private fun updateRecipient() {
        recipients.text = selected?.let(::clean) ?: "Scegli un contatto"
        recipients.isEnabled = verified.isNotEmpty()
        encrypt.text = selected?.let { "Cifra e salva per ${clean(it)}" } ?: "Cifra e salva"
        encrypt.isEnabled = hasIdentity && selected in verified && !sending
    }

    private fun permissions(): Array<String> = if (Build.VERSION.SDK_INT >= 31)
        arrayOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.BLUETOOTH_ADVERTISE)
    else arrayOf(Manifest.permission.ACCESS_FINE_LOCATION)

    private fun toggleParticipation() {
        if (!foreground || closing) return
        if (Participation.serviceActive) { ParticipationService.stop(this); refresh(); return }
        if (transport.running) { transport.stop(); refresh(); return }
        val missing = permissions().filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (missing.isNotEmpty()) requestPermissions(missing.toTypedArray(), 41)
        else { transport.start(); refresh() }
    }

    private fun toggleBackground() {
        if (!foreground || closing) return
        if (Participation.serviceActive) { ParticipationService.stop(this); refresh(); return }
        val needed = permissions() + if (Build.VERSION.SDK_INT >= 33) arrayOf(Manifest.permission.POST_NOTIFICATIONS) else emptyArray()
        val missing = needed.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (missing.isNotEmpty()) requestPermissions(missing.toTypedArray(), 42)
        else { ParticipationService.start(this); show("Partecipazione in background avviata") }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (closing || isDestroyed) return
        if (requestCode == 41) {
            if (grantResults.isNotEmpty() && grantResults.all { it == PackageManager.PERMISSION_GRANTED }) {
                if (foreground) transport.start()
                else show("Permessi acquisiti: torna alla schermata e avvia esplicitamente la partecipazione")
            }
            else show("Permessi non concessi: test locale e memoria restano disponibili")
            refresh()
        }
        if (requestCode == 42) {
            // Bluetooth permissions are mandatory; the notification permission is not
            // (the service still runs, its notification may be hidden on API 33+).
            val bluetoothOk = permissions().all { checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED }
            if (bluetoothOk && foreground) { ParticipationService.start(this); show("Partecipazione in background avviata") }
            else if (!bluetoothOk) show("Permessi Bluetooth non concessi: modalità background non avviata")
            else show("Permessi acquisiti: torna alla schermata e avvia esplicitamente la partecipazione")
            refresh()
        }
    }

    private fun show(message: String, notify: Boolean = true) {
        if (!::journal.isInitialized) return
        if (notify) Toast.makeText(this, clean(message), Toast.LENGTH_SHORT).show()
        events.addFirst(clean(message))
        while (events.size > 12) events.removeLast()
        if (::journal.isInitialized) journal.text = events.joinToString("\n\n")
        refresh()
    }

    private var refreshing = false
    private var refreshAgain = false

    private fun refresh() {
        if (::state.isInitialized) {
            val status = when {
                transport.radioOff -> "Bluetooth spento: l'inoltro riprende da solo quando lo riaccendi"
                transport.running -> "Partecipazione attiva"
                else -> "Partecipazione in pausa"
            }
            if (state.text != status) state.text = status
        }
        if (::participation.isInitialized) participation.text = if (transport.running) "Metti in pausa" else "Avvia partecipazione Bluetooth"
        if (::background.isInitialized) background.text = if (Participation.serviceActive) "Ferma background" else "Avvia in background (schermo spento)"
        if (!::contents.isInitialized || closing) return
        if (refreshing) { refreshAgain = true; return }
        refreshing = true
        Participation.submit({
            val contacts = store.contacts()
            val names = contacts.associateBy({ it.key.routingUuid }, { it.petname })
            val summary = store.networkSummary()
            val diagnostics = store.diagnostics().entries.joinToString { "${it.key}: ${it.value}" }
            val sealed = store.sealedInbox().map {
                Row("Cifrato, da " + clean(names[NodeStore.uuidOf(it.sender)] ?: "contatto rimosso"),
                    it.text, it.received) { store.deleteSealedReceived(it.seq) }
            }
            val plain = store.plainInbox().map {
                Row("NON CIFRATO · mittente non verificabile", it.text, it.received) { store.deletePlainReceived(it.seq) }
            }
            val sent = store.ownMessages().map {
                val status = when {
                    it.expires <= System.currentTimeMillis() -> "Scaduto"
                    !it.waiting && it.handedTo == 0 -> "Inoltro terminato"
                    it.handedTo == 0 -> "In attesa: nessun vicino l'ha ancora preso"
                    else -> "Preso in carico da ${it.handedTo} vicini; consegna finale sconosciuta"
                }
                Row("Per ${clean(it.petname)} · $status", it.text, it.expires,
                    if (it.waiting) ({ store.cancelOwn(it.key) }) else null)
            }
            val render: () -> Unit = {
                refreshContacts(contacts)
                renderRows(inbox, sealed, plain, false)
                renderRows(own, sent, emptyList(), true)
                network.text = when (summary.carriedForOthers) {
                    0 -> "Nessun messaggio di altri da trasportare per ora"
                    1 -> "Stai trasportando 1 messaggio di altri. DropNet non lo mostra a nessuno."
                    else -> "Stai trasportando ${summary.carriedForOthers} messaggi di altri. DropNet non li mostra a nessuno."
                }
                contents.text = "Memoria: ${summary.usedBytes} / ${summary.capacityBytes} byte\nScartati: ${diagnostics.ifEmpty { "0" }}"
            }
            render
        }) { result ->
            if (!alive()) return@submit
            refreshing = false
            result.onSuccess { it() }.onFailure { contents.text = "Archivio locale non disponibile" }
            if (refreshAgain) { refreshAgain = false; refresh() }
        }
    }

    private fun refreshContacts(contacts: List<Contact>) {
        contactList.removeAllViews()
        if (contacts.isEmpty()) contactList.addView(TextView(this).apply { text = "Nessun contatto"; textSize = 13f })
        for (contact in contacts) {
            val state = when (contact.state) {
                ContactState.VERIFIED -> "Verificato"
                ContactState.PENDING -> "In attesa di verifica"
                ContactState.KEY_CHANGED -> "CHIAVE CAMBIATA: bloccato"
            }
            contactList.addView(TextView(this).apply {
                minimumHeight = dp(48); text = "${clean(contact.petname)} · $state"; textSize = 15f; setTextColor(when (contact.state) {
                    ContactState.VERIFIED -> teal
                    ContactState.PENDING -> Color.rgb(140, 90, 0)
                    ContactState.KEY_CHANGED -> Color.rgb(160, 30, 30)
                })
                setPadding(0, dp(8), 0, 0)
                setOnClickListener { contactDialog(contact) }
            })
        }
        verified = contacts.filter { it.state == ContactState.VERIFIED }.associate { it.petname to it.key.contactCode() }
        selected = selected?.takeIf { it in verified && verified[it] == selectedCode }
        if (selected == null) selectedCode = null
        updateRecipient()
    }

    private data class Row(val label: String, val body: String, val timestamp: Long, val action: (() -> Unit)?)

    private fun confirm(message: String, action: String, run: () -> Unit) {
        AlertDialog.Builder(this).setMessage(message).setNegativeButton("Indietro", null)
            .setPositiveButton(action) { _, _ -> run() }.show()
    }

    private fun renderRows(parent: LinearLayout, rows: List<Row>, plain: List<Row>, outgoing: Boolean) {
        parent.removeAllViews()
        fun line(container: LinearLayout, value: String, color: Int = ink) = TextView(this).apply {
            text = value
            textSize = 16f
            setTextColor(color)
            container.addView(this)
        }
        if (rows.isEmpty() && plain.isEmpty()) line(parent, "Nessun messaggio")
        fun group(items: List<Row>, limit: Int, unverified: Boolean) {
            val color = if (unverified) Color.rgb(150, 25, 25) else teal
            val date = java.text.DateFormat.getDateTimeInstance(java.text.DateFormat.SHORT, java.text.DateFormat.SHORT)
            items.take(limit).forEach { row ->
                val card = LinearLayout(this).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(dp(12), dp(12), dp(12), dp(12))
                    setBackgroundColor(Color.WHITE)
                    parent.addView(this, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(8) })
                }
                line(card, row.label, color).setTypeface(null, Typeface.BOLD)
                line(card, (if (outgoing) "Scadenza: " else "Ricevuto: ") + date.format(java.util.Date(row.timestamp)))
                line(card, clean(row.body))
                row.action?.let { action ->
                    card.addView(Button(this).apply {
                        text = if (outgoing) "Annulla" else "Elimina"
                        minimumHeight = dp(48)
                        setOnClickListener {
                            confirm(if (outgoing) "Annullare l’inoltro? Le copie già consegnate non si possono ritirare." else "Eliminare questo messaggio?", text.toString()) {
                                Participation.submit(action, active = ::alive) { result ->
                                    if (result.isSuccess) refresh() else show("Operazione non riuscita")
                                }
                            }
                        }
                    })
                }
            }
            if (items.size > limit) parent.addView(Button(this).apply {
                text = "Mostra altri"
                minimumHeight = dp(48)
                setOnClickListener {
                    if (outgoing) ownLimit += 30 else if (unverified) plainLimit += 30 else receivedLimit += 30
                    refresh()
                }
            })
        }
        group(rows, if (outgoing) ownLimit else receivedLimit, false)
        if (plain.isNotEmpty()) {
            line(parent, "Messaggi non cifrati", Color.rgb(150, 25, 25)).apply {
                if (Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true
            }
            group(plain, plainLimit, true)
        }
    }

    private fun contactDialog(contact: Contact) {
        val key = contact.pendingKey ?: contact.key
        val message = (if (contact.state == ContactState.KEY_CHANGED)
            "La chiave di ${contact.petname} è cambiata. Potrebbe essere un nuovo telefono o un attacco. Verifica di persona prima di accettarla.\n\n" else "") +
            "Confronta questo numero di sicurezza con quello mostrato da ${contact.petname} nella sua schermata \"La mia identità\", " +
            "di persona o su un canale già fidato:\n\n${key.safetyNumber()}"
        fun edit(verify: Boolean) {
            Participation.submit({
                val current = store.contacts().single { it.petname == contact.petname }
                check(current.key == contact.key && current.pendingKey == contact.pendingKey && current.state == contact.state)
                if (verify) store.markVerified(contact.petname) else store.removeContact(contact.petname)
            }, active = ::alive) { result ->
                if (result.isFailure) show("Operazione non riuscita. Ricontrolla il contatto.")
                else if (verify) show("${contact.petname} verificato") else refresh()
            }
        }
        val builder = AlertDialog.Builder(this).setTitle(contact.petname).setMessage(message)
            .setNegativeButton("Chiudi", null)
            .setNeutralButton("Rimuovi") { _, _ -> edit(false) }
        if (contact.state != ContactState.VERIFIED)
            builder.setPositiveButton("Coincide: verifica") { _, _ -> edit(true) }
        builder.show()
    }

    override fun onStart() { super.onStart(); foreground = true; Participation.screenVisible = true; refresh() }
    override fun onStop() {
        foreground = false
        Participation.screenVisible = false
        // Default stays foreground-only; only the user-started service keeps running. A rotation is not a departure.
        if (::transport.isInitialized && !Participation.serviceActive && !isChangingConfigurations) transport.stop()
        super.onStop()
    }
    override fun onDestroy() {
        closing = true
        Participation.removeListener(listener)
        if (::transport.isInitialized && !Participation.serviceActive && !isChangingConfigurations) transport.stop()
        // The process-wide store stays open for the service; SQLite closes with the process.
        super.onDestroy()
    }
}
