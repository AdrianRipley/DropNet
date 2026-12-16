// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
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
    private lateinit var recipients: Spinner
    private val listener: (String) -> Unit = { message -> if (!closing && !isDestroyed) show(message) }
    private var foreground = false
    private var closing = false
    private val events = ArrayDeque<String>()
    private val teal = Color.rgb(0, 92, 91)
    private val ink = Color.rgb(30, 47, 49)
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        store = Participation.store(this)
        val identity = store.nodeId
        val scroll = ScrollView(this).apply { setBackgroundColor(Color.rgb(244, 248, 246)); isFillViewport = true }
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(42), dp(22), dp(30))
        }
        scroll.addView(column)
        setContentView(scroll)
        fun label(text: String, size: Float = 16f, bold: Boolean = false): TextView = TextView(this).apply {
            this.text = text; textSize = size; setTextColor(ink)
            if (bold) setTypeface(typeface, Typeface.BOLD)
            setPadding(0, dp(8), 0, dp(8))
            column.addView(this)
        }
        fun button(text: String, action: (() -> Unit)? = null): Button = Button(this).apply {
            this.text = text; isAllCaps = false; setTextColor(teal)
            column.addView(this, LinearLayout.LayoutParams(-1, dp(52)).apply { topMargin = dp(6) })
            if (action != null) setOnClickListener { action() }
        }
        label("DROPNET / DEMO 0.4", 13f, true).setTextColor(teal)
        label("Un messaggio,\nun passaggio alla volta.", 28f, true)
        label("Prototipo non verificato su telefoni. Messaggi cifrati end-to-end solo verso contatti Verificati (crittografia NON sottoposta ad audit); la modalità legacy resta NON CIFRATA. Non è un servizio di emergenza.", 14f)
        state = label("In pausa", 17f, true)
        state.setTextColor(teal)
        transport = Participation.transport(this)
        Participation.addListener(listener)
        participation = button("Avvia partecipazione Bluetooth") { toggleParticipation() }
        label("Senza modalità background, la partecipazione si ferma uscendo da questa schermata. I messaggi restano salvati.", 13f)
        background = button("Avvia in background (schermo spento)") { toggleBackground() }
        label("Opzionale: mostra una notifica fissa con il pulsante Ferma. Consumo energetico non misurato.", 13f)
        // ---------------------------------------------------------------- E2E identity (v3)
        label("La mia identità (cifratura end-to-end)", 18f, true)
        val keys = store.identity
        if (keys == null) {
            label("Identità non disponibile: messaggi cifrati disattivati. ${Participation.identityError ?: ""}", 14f).setTextColor(Color.rgb(160, 30, 30))
        } else {
            label("Fai scansionare questo QR o invia il codice a chi deve scriverti. Poi confrontate di persona il numero di sicurezza.", 14f)
            val code = keys.public.contactCode()
            column.addView(ImageView(this).apply { setImageBitmap(Qr.bitmap(code, dp(240))) },
                LinearLayout.LayoutParams(dp(240), dp(240)).apply { gravity = Gravity.CENTER_HORIZONTAL })
            label(code, 12f).apply { typeface = Typeface.MONOSPACE; setTextIsSelectable(true) }
            label("Numero di sicurezza:\n" + keys.public.safetyNumber(), 13f).apply { typeface = Typeface.MONOSPACE; setTextIsSelectable(true) }
            button("Copia codice contatto") {
                getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("DropNet contatto", code))
                show("Codice copiato. Chi lo riceve deve confrontare con te il numero di sicurezza.")
            }
        }
        label("Contatti", 18f, true)
        label("Solo i contatti Verificati possono ricevere messaggi cifrati e solo da loro accetti messaggi cifrati. I nomi sono solo locali.", 13f)
        contactList = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; column.addView(this) }
        val petname = EditText(this).apply {
            hint = "Nome locale del contatto"; textSize = 14f; setSingleLine(true)
            column.addView(this, LinearLayout.LayoutParams(-1, -2))
        }
        val contactCode = EditText(this).apply {
            hint = "Codice dropnet:1:… incollato"; textSize = 13f; typeface = Typeface.MONOSPACE
            column.addView(this, LinearLayout.LayoutParams(-1, -2))
        }
        button("Aggiungi contatto (da verificare)") {
            if (keys == null) { show("Identità non disponibile"); return@button }
            val key = runCatching { PublicIdentity.parse(contactCode.text.toString()) }.getOrNull()
            if (key == null) { show("Codice contatto non valido"); return@button }
            val name = petname.text.toString()
            val code = contactCode.text.toString()
            Participation.submit({ store.addContact(name, key) }, active = { !closing }) { result ->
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
        label("Messaggio cifrato", 18f, true)
        recipients = Spinner(this).apply { column.addView(this, LinearLayout.LayoutParams(-1, -2)) }
        val sealedText = EditText(this).apply {
            hint = "Testo (massimo ${Sealed.MAX_TEXT_BYTES} byte UTF-8, non compresso)"
            minLines = 2; maxLines = 5; gravity = Gravity.TOP
            inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE
            column.addView(this, LinearLayout.LayoutParams(-1, -2))
        }
        intent?.getStringExtra(ShareActivity.EXTRA_SHARED_TEXT)?.let { sealedText.setText(it) }
        val encrypt = button("Cifra e salva per l'inoltro")
        encrypt.setOnClickListener {
            val name = recipients.selectedItem as? String
            if (keys == null || name == null) { show("Scegli un contatto Verificato"); return@setOnClickListener }
            val text = sealedText.text.toString()
            encrypt.isEnabled = false
            Participation.submit({
                val contact = store.contacts().firstOrNull { it.petname == name && it.state == ContactState.VERIFIED }
                    ?: return@submit null
                val now = System.currentTimeMillis()
                val frame = Sealed.seal(keys, contact.key, UUID.randomUUID(), now, 86_400_000, 8, text)
                store.acceptSealed(frame, now, local = true)
            }, active = { !closing }) { result ->
                encrypt.isEnabled = true
                val status = result.getOrElse {
                    show(if (it is IllegalArgumentException) "Controlla il limite di ${Sealed.MAX_TEXT_BYTES} byte UTF-8"
                        else "Cifratura o salvataggio non riusciti")
                    return@submit
                }
                when (status) {
                    null -> show("Scegli un contatto Verificato")
                    NodeStore.Acceptance.RELAY -> {
                        if (sealedText.text.toString() == text) sealedText.text.clear()
                        show("Cifrato per $name e salvato: scade tra 24 ore, viaggia solo su collegamenti v3")
                    }
                    else -> show("Non salvato: quota locale esaurita")
                }
            }
        }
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
        val messageText = EditText(this).apply {
            hint = "Testo NON CIFRATO (massimo 512 byte UTF-8)"
            minLines = 2; maxLines = 5
            inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE
            gravity = Gravity.TOP
            column.addView(this, LinearLayout.LayoutParams(-1, -2))
        }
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
        label("Test sul dispositivo", 18f, true)
        label("Verifica tre nodi sintetici, riapertura del relay, codec e deduplicazione. Non accende la radio.", 14f)
        button("Esegui test A → B → C") {
            show("Test locale in corso…")
            Thread {
                val result = runCatching { RelaySelfTest.run(this) }.getOrElse { "FAIL: ${it.javaClass.simpleName}: ${it.message}" }
                runOnUiThread { if (!closing && !isDestroyed) show(result) }
            }.start()
        }
        label("Memoria e messaggi ricevuti", 18f, true)
        contents = label("", 14f)
        label("Attività recente", 18f, true)
        journal = label("Nessun evento", 13f)
        button("Sorgenti e licenza") {
            val notice = TextView(this).apply {
                text = "DropNet demo 0.5.0\nGPL-3.0-or-later · senza garanzia\n\nSorgenti:\nhttps://github.com/AdrianRipley/DropNet\n\n" +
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
        refresh()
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

    private fun show(message: String) {
        state.text = message
        events.addFirst(message)
        while (events.size > 12) events.removeLast()
        if (::journal.isInitialized) journal.text = events.joinToString("\n\n")
        refresh()
    }

    private var refreshing = false
    private var refreshAgain = false

    private fun refresh() {
        if (::participation.isInitialized) participation.text = if (transport.running) "Metti in pausa" else "Avvia partecipazione Bluetooth"
        if (::background.isInitialized) background.text = if (Participation.serviceActive) "Ferma background" else "Avvia in background (schermo spento)"
        if (!::contents.isInitialized || closing) return
        if (refreshing) { refreshAgain = true; return }
        refreshing = true
        Participation.submit({
            val contacts = store.contacts()
            val queued = store.queued().size + store.queuedSealed().size
            val sealed = store.sealedInbox()
            val received = store.inbox()
            val names = contacts.associateBy({ it.key.routingUuid }, { it.petname })
            val diag = store.diagnostics()
            val blocked = store.blockedOwn()
            contacts to ( "$queued copie in attesa · ${store.usedBytes()} / 65536 byte\n" +
                "${sealed.size} messaggi cifrati verificati · ${received.size} NON CIFRATI (ultimi 100)" +
                (if (diag.isEmpty()) "" else "\nScartati: " + diag.entries.joinToString(", ") { "${it.key}=${it.value}" }) +
                blocked.take(5).joinToString("") {
                    "\nNON INVIATO: contatto ora cifrato (${names[it.destination] ?: it.destination.toString().take(8)}): ${it.text}"
                } +
                sealed.take(5).joinToString("", prefix = if (sealed.isEmpty()) "" else "\n\n") {
                    "Cifrato, da ${names[NodeStore.uuidOf(it.sender)] ?: "contatto rimosso"}: ${it.text}\n\n"
                } +
                received.take(5).joinToString("", prefix = if (received.isEmpty()) "" else "\n\n") {
                    "NON CIFRATO, mittente non verificabile ${it.source.toString().take(8)}: ${it.text}\n\n"
                })
        }) { result ->
            if (closing || isDestroyed) return@submit
            refreshing = false
            result.onSuccess { (contacts, description) ->
                refreshContacts(contacts)
                contents.text = description
            }.onFailure { contents.text = "Archivio locale non disponibile" }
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
                text = "${contact.petname} · $state"; textSize = 15f; setTextColor(when (contact.state) {
                    ContactState.VERIFIED -> teal
                    ContactState.PENDING -> Color.rgb(140, 90, 0)
                    ContactState.KEY_CHANGED -> Color.rgb(160, 30, 30)
                })
                setPadding(0, dp(8), 0, 0)
                setOnClickListener { contactDialog(contact) }
            })
        }
        val verified = contacts.filter { it.state == ContactState.VERIFIED }.map { it.petname }
        val previous = recipients.selectedItem as? String
        recipients.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item,
            verified.ifEmpty { listOf("(nessun contatto verificato)") })
        verified.indexOf(previous).takeIf { it >= 0 }?.let { recipients.setSelection(it) }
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
            }, active = { !closing }) { result ->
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

    override fun onStart() { super.onStart(); foreground = true; refresh() }
    override fun onStop() {
        foreground = false
        // Default stays foreground-only; only the user-started service keeps running.
        if (::transport.isInitialized && !Participation.serviceActive) transport.stop()
        super.onStop()
    }
    override fun onDestroy() {
        closing = true
        Participation.removeListener(listener)
        if (::transport.isInitialized && !Participation.serviceActive) transport.stop()
        // The process-wide store stays open for the service; SQLite closes with the process.
        super.onDestroy()
    }
}
