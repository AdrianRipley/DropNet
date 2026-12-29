// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.Manifest.permission.*
import android.app.Activity
import android.app.AlarmManager
import android.app.PendingIntent
import android.app.Application
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.bluetooth.le.BluetoothLeScanner
import android.bluetooth.le.ScanResult
import android.content.*
import android.content.pm.PackageManager
import android.database.sqlite.SQLiteDatabaseCorruptException
import android.os.*
import android.widget.Toast
import org.dropnet.core.*
import java.io.InputStream
import java.util.zip.ZipFile
import kotlin.random.Random

internal enum class ParticipationMode { PAUSED, OPEN, BACKGROUND }

// Older installations only stored backgroundWanted. False then meant paused after restart.
internal fun participationMode(settings: Map<String, *>) = when (settings["backgroundWanted"]) {
    true -> if ("whileOpenWanted" !in settings || settings["whileOpenWanted"] == false) ParticipationMode.BACKGROUND
        else ParticipationMode.PAUSED
    false -> if (settings["whileOpenWanted"] == true) ParticipationMode.OPEN else ParticipationMode.PAUSED
    else -> ParticipationMode.PAUSED
}

/** Main thread changes consent. A worker ticket cannot survive Stop, even if
 * the person starts again before opening storage has finished. */
internal class ParticipationGate(initial: ParticipationMode, private val permitted: () -> Boolean) {
    @Volatile var mode = initial
        private set
    @Volatile private var generation = 0L
    var stopNotSaved = false
        private set

    fun choose(choice: ParticipationMode) {
        mode = choice
        generation++
        if (choice != ParticipationMode.PAUSED) stopNotSaved = false
    }

    fun stopSaved(saved: Boolean) {
        if (mode == ParticipationMode.PAUSED) stopNotSaved = !saved
    }

    fun eligible(backgroundOnly: Boolean = true) =
        (mode == ParticipationMode.BACKGROUND || !backgroundOnly && mode == ParticipationMode.OPEN) && permitted()

    inner class Start(private val backgroundOnly: Boolean) {
        private val issued = generation
        fun allowed() = issued == generation && eligible(backgroundOnly)
        fun <T : Any> open(load: () -> T): T? = if (allowed()) load().takeIf { allowed() } else null
    }
}

/** Retry once. Never infer disk success from the in-memory preference values. */
internal fun saveStop(write: () -> Boolean): Boolean =
    runCatching(write).getOrDefault(false) || runCatching(write).getOrDefault(false)

/** Main-thread facade. Node, SQLite, events and all BLE callbacks share the worker looper. */
class Participation private constructor(
    private val context: Application,
    private var create: (Db, LocalIdentity?, KeyVault) -> NodeApi,
) : Host {
    private val main = Handler(Looper.getMainLooper())
    private val worker = Handler(HandlerThread("DropNet").apply { start() }.looper)
    private val listeners = mutableSetOf<() -> Unit>()
    private val prefs = context.getSharedPreferences("node", Context.MODE_PRIVATE)
    private val schedule by lazy {
        BleWindows(prefs.getString("scanStarts", null).orEmpty(),
            if (prefs.getBoolean("scanning", false)) SystemClock.elapsedRealtime() else null)
    }
    private var peers = BlePeers()
    private var metrics = BleMetrics()
    private val handoff = ScanHandoff<BluetoothDevice>()
    private val userStopped by lazy { ScanReceiver.userStopped(context) }
    private var calling: ScanRuns.Call? = null
    private var shortCall: BleLink? = null
    private val alarms by lazy { context.getSystemService(AlarmManager::class.java) }
    private val wake by lazy { PendingIntent.getBroadcast(context, 0,
        Intent(context, BootReceiver::class.java).setAction(BootReceiver.WAKE), PendingIntent.FLAG_IMMUTABLE) }
    private var armed = Long.MAX_VALUE
    private var radioDue = Long.MAX_VALUE
    private var db: AndroidDb? = null
    private var node: NodeApi? = null
    private var transport: BleTransport? = null
    private var due = Long.MAX_VALUE
    private var maintaining = false
    private var recheckQueued = false
    private val maintenance = Runnable { maintain() }
    private var origin = SystemClock.elapsedRealtime()
    private val events = ReportEvents()
    private var visible = false
    private var service = false
    private var interrupted = !Erase.pending(context) && prefs.all.let { it["serviceRunning"] == true || it["serviceDenied"] == true }
    // An erase that was cut short clears every saved choice when storage next opens. Start paused.
    private val gate = ParticipationGate(if (Erase.pending(context)) ParticipationMode.PAUSED else participationMode(prefs.all)) { missingPermissions().isEmpty() }
    private val mode get() = gate.mode
    internal fun eligible() = gate.eligible()
    override val stopNotSaved get() = gate.stopNotSaved

    override var stopHidden = false
        private set

    private fun updateNotification() {
        val hidden = background && !ParticipationService.canNotify(context)
        if (hidden != stopHidden) {
            stopHidden = hidden
            changed()
        }
    }

    override var radio = Host.Radio.OFF
        private set
    override val participating get() = mode != ParticipationMode.PAUSED
    override val background get() = mode == ParticipationMode.BACKGROUND
    override var autostart: Boolean
        get() = prefs.all["autostart"] == true
        set(value) {
            prefs.edit().putBoolean("autostart", value).apply()
            changed()
        }
    @Volatile override var identityProblem: Host.IdentityProblem? = null
        private set

    init {
        context.registerActivityLifecycleCallbacks(object : Application.ActivityLifecycleCallbacks {
            private val started = mutableSetOf<Activity>()
            override fun onActivityStarted(activity: Activity) {
                started.add(activity)
                if (!visible && background && interrupted) {
                    notice(R.string.service_interrupted)
                    interrupted = false
                }
                visible = true
                if (participating && background && (!service || Build.VERSION.SDK_INT == 30)) participate(true, true) else refresh()
            }
            override fun onActivityStopped(activity: Activity) {
                started.remove(activity)
                if (started.isEmpty() && !activity.isChangingConfigurations) {
                    visible = false
                    if (!service || !background) refresh() else {
                        val start = gate.Start(true)
                        worker.post { if (start.allowed()) transport?.start(true, false) }
                    }
                }
            }
            override fun onActivityResumed(activity: Activity) {
                if (activity !in started) onActivityStarted(activity)
                updateNotification()
                worker.post { catchUp() }
            }
            override fun onActivityCreated(activity: Activity, state: Bundle?) = Unit
            override fun onActivityDestroyed(activity: Activity) = Unit
            override fun onActivityPaused(activity: Activity) = Unit
            override fun onActivitySaveInstanceState(activity: Activity, state: Bundle) = Unit
        })
    }

    private fun event(line: String) {
        events.add(SystemClock.elapsedRealtime() - origin, line)
    }

    private fun open(): NodeApi {
        node?.let {
            catchUp()
            return it
        }
        if (Erase.pending(context)) {
            Erase.resume(context)
            // The erase cleared every saved choice, also one made while it was pending.
            main.post {
                if (participating) prefs.edit().putBoolean("backgroundWanted", background)
                    .putBoolean("whileOpenWanted", !background).apply()
            }
        }
        val identity = runCatching { IdentityStore.loadOrCreate(context) }
        identityProblem = when (identity.exceptionOrNull()) {
            null -> null
            is IdentityStore.Lost -> Host.IdentityProblem.LOST
            else -> Host.IdentityProblem.UNREADABLE
        }
        val store = AndroidDb(context.openOrCreateDatabase("dropnet4.sqlite", Context.MODE_PRIVATE, null) {
            throw SQLiteDatabaseCorruptException()
        })
        try {
            val current = create(store, identity.getOrNull(), AndroidVault(context))
            val old = context.getDatabasePath("dropnet.sqlite")
            if (old.exists()) {
                runCatching { LegacyImport.run(old, store, current) }
                    .onSuccess { event("legacy archive unmatched=$it") }
                    .onFailure { event("legacy import pending") }
            }
            db = store
            node = current
            current.onChange = { change ->
                if (change == Change.OFFER) {
                    peers.pauses.offered()
                    transport?.offered()
                }
                // For example, an arrival can bring forward the next receipt release.
                if (!maintaining && !recheckQueued) {
                    recheckQueued = true
                    worker.post(maintenance)
                }
                main.post {
                    if (change == Change.ARRIVED) ParticipationService.message(context)
                    changed()
                }
            }
            maintain()
            main.post { changed() }
            return current
        } catch (failure: Throwable) {
            node = null
            db = null
            store.close()
            throw failure
        }
    }

    // One inexact wakeup for BLE and maintenance. Android may batch it in Doze.
    private fun arm(radio: Long = radioDue) {
        radioDue = radio
        val at = if (transport == null) Long.MAX_VALUE else
            nextWake(SystemClock.elapsedRealtime(), System.currentTimeMillis(), due, radio)
        if (at == armed) return
        if (at == Long.MAX_VALUE) alarms.cancel(wake)
        else alarms.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, at, wake)
        armed = at
    }

    internal fun alarm(finish: () -> Unit) {
        worker.post {
            try {
                armed = Long.MAX_VALUE
                if (transport != null) {
                    catchUp()
                    transport?.scheduleScan()
                    arm()
                }
            } finally { finish() }
        }
    }

    // Keep scan extras and all address handling off the main thread.
    @Suppress("DEPRECATION")
    internal fun scanned(intent: Intent, received: Long, finish: () -> Unit) {
        worker.post {
            try {
                metrics.scanWake(received - origin)
                val current = transport
                val optedIn = background && prefs.getBoolean("serviceRunning", false)
                val action = scanAction(Build.VERSION.SDK_INT, optedIn, current != null,
                    current != null || missingPermissions().isEmpty(), current == null && userStopped)
                if (action == ScanAction.IGNORE) {
                    if (current == null) ScanReceiver.stop(context)
                    return@post
                }
                val code = intent.getIntExtra(BluetoothLeScanner.EXTRA_ERROR_CODE, 0)
                if (code != 0) {
                    current?.scanFailed(code, true)
                    return@post
                }
                val results = intent.getParcelableArrayListExtra<ScanResult>(BluetoothLeScanner.EXTRA_LIST_SCAN_RESULT)
                    ?: return@post
                if (action == ScanAction.DELIVER) {
                    current?.matches(results, received, listener = true)
                    return@post
                }
                val now = SystemClock.elapsedRealtime()
                for (result in results) metrics.sighting(result.seenMillis, received, now)
                if (shortCall != null) return@post
                val matches = results.asSequence().filter { it.usable() && peers.canCall(it.device.address, now) }
                    .map { Candidate(it.device, it.seenMillis) }
                if (!handoff.offer(matches, now)) return@post
                val extras = candidateExtras(handoff.candidates)
                worker.postDelayed({ handoff.expire(now) }, FRESH_MS)
                if (action == ScanAction.START_SERVICE) {
                    // Keep the broadcast alive until Android accepts the request.
                    context.startForegroundService(Intent(context, ParticipationService::class.java).putExtras(extras))
                } else if (!ScanJob.schedule(context, extras)) event("ble job deferred")
            } catch (_: RuntimeException) {
                event("ble scan failed")
            } finally { finish() }
        }
    }

    internal fun callOnce(extras: Bundle, job: ScanRuns.Call) {
        val start = gate.Start(true)
        worker.post {
            if (!job.active) return@post
            try {
                if (transport != null || shortCall != null || !start.allowed() || userStopped ||
                    !prefs.getBoolean("serviceRunning", false)) return@post
                val candidates = handoff.take(extras.candidates())
                if (candidates.none { it.fresh(SystemClock.elapsedRealtime()) }) return@post
                val current = start.open(::open) ?: return@post
                val twoMegabit = runCatching {
                    context.getSystemService(BluetoothManager::class.java)?.adapter?.isLe2MPhySupported == true
                }.getOrDefault(false)
                if (!job.active || !start.allowed() || !ParticipationService.canNotify(context)) return@post
                val now = SystemClock.elapsedRealtime()
                val device = candidates.firstOrNull { it.fresh(now) && peers.canCall(it.device.address, now) }?.device ?: return@post
                val label = peers.label(device.address)
                val encounter = peers.pauses.Encounter(label, true)
                val link = BleLink(device, true, worker, current, label, metrics, ::catchUp, { false }, { it.lost() }) { ended, outcome, line ->
                    metrics.ended(true, outcome)
                    event(line)
                    encounter.ended(SystemClock.elapsedRealtime(), outcome, false, Random.nextLong(3000), ended.stalledSetup)
                    shortCall = null
                    calling = null
                    main.post { job.done() }
                }
                shortCall = link
                calling = job
                link.connect(context, twoMegabit)
            } catch (_: Exception) {
                event("ble job failed")
            } finally {
                if (calling !== job) main.post { job.done() }
            }
        }
    }

    internal fun cancelCall(job: ScanRuns.Call) {
        worker.post { if (calling === job) shortCall?.stop() }
    }

    private fun catchUp() {
        if (System.currentTimeMillis() >= due) maintain()
    }

    private fun maintain() {
        val current = node ?: return
        worker.removeCallbacks(maintenance)
        recheckQueued = false
        maintaining = true
        try {
            due = runCatching { current.maintain() }.getOrElse {
                event("maintenance failed")
                System.currentTimeMillis() + 60_000
            }
        } finally { maintaining = false }
        arm()
        worker.postDelayed(maintenance, (due - System.currentTimeMillis()).coerceIn(100, 3_600_000))
    }

    override fun import(open: () -> InputStream, done: (Result<Imported>) -> Unit) =
        importFile(worker, main, this::open, open, done)

    override fun <T> ask(work: (NodeApi) -> T, done: (Result<T>) -> Unit) {
        worker.post {
            val result = runCatching { work(open()) }
            main.post { done(result) }
        }
    }

    private fun changed() = listeners.toList().forEach { it() }
    override fun observe(listener: () -> Unit) { listeners.add(listener) }
    override fun unobserve(listener: () -> Unit) { listeners.remove(listener) }

    override fun missingPermissions(): List<String> {
        val needed = if (Build.VERSION.SDK_INT >= 31) listOf(BLUETOOTH_SCAN, BLUETOOTH_CONNECT, BLUETOOTH_ADVERTISE)
            else listOf(ACCESS_FINE_LOCATION)
        return needed.filter { context.checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
    }

    override fun participate(on: Boolean, background: Boolean) {
        gate.choose(when {
            !on -> ParticipationMode.PAUSED
            background -> ParticipationMode.BACKGROUND
            else -> ParticipationMode.OPEN
        })
        if (!this.background) interrupted = false
        val intent = Intent(context, ParticipationService::class.java)
        val startService = eligible()
        // Start saving immediately even if the worker is opening storage.
        prefs.edit().putBoolean("backgroundWanted", this.background).putBoolean("whileOpenWanted", on && !background).apply {
            if (!on || !background) remove("serviceRunning").remove("serviceDenied")
        }.apply()
        worker.post {
            if (!on) {
                // Commit waits for apply. Force a real edit even on retry, without
                // overwriting a newer choice. Do this even without a transport.
                val saved = saveStop {
                    prefs.edit().putBoolean("stopCheckpoint", !prefs.getBoolean("stopCheckpoint", false)).commit()
                }
                if (!saved) event("stop save failed")
                main.post {
                    if (!participating) {
                        gate.stopSaved(saved)
                        if (!saved) notice(R.string.stop_not_saved)
                        changed()
                    }
                }
            }
            if (!startService) {
                handoff.reset()
                ScanReceiver.stop(context)
                ScanJob.cancel(context)
                main.post { if (!eligible()) context.stopService(intent) }
            }
        }
        if (startService) {
            try { context.startForegroundService(intent) } catch (_: RuntimeException) { denied() }
        }
        refresh()
    }

    private fun notice(text: Int) = Toast.makeText(context, text, Toast.LENGTH_LONG).show()

    internal fun denied() {
        if (background) {
            interrupted = true
            prefs.edit().putBoolean("serviceDenied", true).apply()
            if (visible) notice(R.string.service_denied)
        }
        service = false
        refresh()
    }

    internal fun serviceChanged(active: Boolean, extras: Bundle? = null) {
        if (active) {
            interrupted = false
            prefs.edit().putBoolean("serviceRunning", true).remove("serviceDenied").apply()
        } else if (background && service) {
            interrupted = true
            if (visible) notice(R.string.service_denied)
        }
        service = active
        refresh(extras)
    }

    private fun refresh(extras: Bundle? = null) {
        updateNotification()
        val enabled = participating && (visible || (background && service))
        val listen = background && service
        val foreground = visible
        val start = gate.Start(listen)
        val missing = participating && missingPermissions().isNotEmpty()
        radio = when {
            participating && missing -> Host.Radio.NO_PERMISSION
            !enabled -> Host.Radio.OFF
            else -> Host.Radio.STARTING
        }
        changed()
        worker.post {
            if (!enabled || missing) {
                stopTransport()
                return@post
            }
            if (!start.allowed()) return@post
            shortCall?.stop()
            runCatching {
                val current = start.open(::open) ?: return@post
                if (transport == null) {
                    transport = BleTransport(context, worker, current, schedule, peers, metrics, ::arm, ::catchUp, ::radioChanged, ::event)
                    if (!prefs.edit().putBoolean("scanning", true).commit()) event("scan quota save failed")
                } else radioChanged(lastRadio)
                if (!start.allowed()) return@post
                transport!!.start(listen, foreground)
                if (listen) transport?.recovered(handoff.take(extras.candidates()))
                arm()
            }.onFailure {
                stopTransport()
                radioChanged(if (it is SecurityException) Host.Radio.NO_PERMISSION else Host.Radio.OFF)
            }
        }
    }

    private var lastRadio = Host.Radio.OFF
    private fun radioChanged(value: Host.Radio) {
        lastRadio = value
        event("radio $value")
        main.post {
            if (participating && (visible || (background && service)) && radio != value) {
                radio = value
                changed()
            }
        }
    }

    private fun stopTransport() {
        shortCall?.stop()
        if (!background) {
            handoff.reset()
            peers = BlePeers()
        }
        transport?.stop() ?: return
        transport = null
        // Save once on orderly shutdown, never at every scan window.
        if (!prefs.edit().putString("scanStarts", schedule.checkpoint()).remove("scanning").commit())
            event("scan quota save failed")
        arm(Long.MAX_VALUE)
        lastRadio = Host.Radio.OFF
    }

    private fun closeNode() {
        stopTransport()
        worker.removeCallbacks(maintenance)
        node?.onChange = null
        runCatching { node?.close() }  // a damaged database must not keep the app from closing it
        node = null
        db?.close()
        db = null
    }

    override fun retryIdentity(done: (Boolean) -> Unit) {
        worker.post {
            val ok = runCatching {
                if (identityProblem != null) closeNode()
                open().me != null
            }.getOrDefault(false)
            main.post { refresh(); done(ok) }
        }
    }

    override fun replaceIdentity(done: (Boolean) -> Unit) {
        worker.post {
            val ok = runCatching {
                check(identityProblem == Host.IdentityProblem.LOST)
                closeNode()
                IdentityStore.loadOrCreate(context, replaceLost = true)
                check(open().me != null)
            }.isSuccess
            main.post { refresh(); done(ok) }
        }
    }

    override fun eraseEverything(done: (Boolean) -> Unit) {
        participate(false, false)
        worker.post {
            val ok = runCatching {
                closeNode()
                Erase.run(context)
                events.clear()
                metrics = BleMetrics()
                origin = SystemClock.elapsedRealtime()
                identityProblem = null
                open()
            }.isSuccess
            main.post {
                context.getSystemService(android.app.NotificationManager::class.java)?.cancelAll()
                changed()
                done(ok)
            }
        }
    }

    override fun report(done: (String) -> Unit) {
        val state = radio
        val choice = mode
        worker.post {
            val text = buildString {
                val info = context.packageManager.getPackageInfo(context.packageName, 0)
                // Read only ZIP metadata, on request. Development APKs often share the version code.
                val stamp = runCatching {
                    ZipFile(context.applicationInfo.sourceDir).use { apk ->
                        apk.entries().asSequence().filter { it.name.startsWith("classes") && it.name.endsWith(".dex") }
                            .joinToString("-") { it.crc.toString(16) }
                    }
                }.getOrNull()
                @Suppress("DEPRECATION")
                appendLine(reportHeader(info.versionName, info.versionCode, stamp, Build.VERSION.RELEASE,
                    choice, state, SystemClock.elapsedRealtime() - origin))
                metrics.report().forEach { appendLine(it) }
                runCatching { open().counters() }.getOrDefault(emptyMap()).forEach { (name, count) ->
                    appendLine("$name=$count")
                }
                events.lines().forEach { appendLine(it) }
            }
            main.post { done(text) }
        }
    }

    companion object {
        private var instance: Participation? = null
        internal fun current() = instance
        internal fun of(context: Context): Participation =
            instance ?: Participation(context.applicationContext as Application) { db, identity, vault ->
                Node(db, identity, vault, System::currentTimeMillis, SystemClock::elapsedRealtime)
            }.also { instance = it }

        /** For the checks: the next node is made by [create], also when the system has started the app before them. */
        internal fun of(context: Context, create: (Db, LocalIdentity?, KeyVault) -> NodeApi) =
            of(context).also { it.create = create }
    }
}

internal fun reportHeader(version: String?, build: Int, stamp: String?, release: String,
                          mode: ParticipationMode, radio: Host.Radio, elapsed: Long): String {
    val major = release.substringBefore('.').toIntOrNull()?.takeIf { it in 1..99 }
    return "DropNet $version build=$build dex=${stamp.orEmpty().ifEmpty { "unknown" }} Android ${major ?: "?"}\n" +
        "role=phone mode=$mode radio=$radio elapsed_ms=$elapsed"
}

internal class ReportEvents {
    private class Entry(val first: Long, val text: String, var last: Long = first, var count: Int = 1)
    private val entries = ArrayDeque<Entry>()

    fun add(elapsed: Long, text: String) {
        val previous = entries.lastOrNull()
        if (previous != null && previous.text == text) {
            previous.last = elapsed
            previous.count++
        } else {
            if (entries.size == 200) entries.removeFirst()
            entries.add(Entry(elapsed, text))
        }
    }

    fun lines() = entries.map {
        val repeat = if (it.count == 1) "" else " [x${it.count}, last +${it.last} ms]"
        "+${it.first} ms ${it.text}$repeat"
    }

    fun clear() = entries.clear()
}
