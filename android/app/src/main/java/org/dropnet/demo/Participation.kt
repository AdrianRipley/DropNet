// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.Manifest.permission.*
import android.app.Activity
import android.app.AlarmManager
import android.app.PendingIntent
import android.app.Application
import android.content.*
import android.content.pm.PackageManager
import android.database.sqlite.SQLiteDatabaseCorruptException
import android.os.*
import android.widget.Toast
import org.dropnet.core.*
import java.io.File
import java.io.InputStream
import java.util.concurrent.FutureTask

/** Main-thread facade. Node, SQLite, events and all BLE callbacks share the worker looper. */
class Participation private constructor(
    private val context: Application,
    private var create: (Db, LocalIdentity?, KeyVault) -> NodeApi,
) : Host {
    private val main = Handler(Looper.getMainLooper())
    private val worker = Handler(HandlerThread("DropNet").apply { start() }.looper)
    private val listeners = mutableSetOf<() -> Unit>()
    private val prefs = context.getSharedPreferences("node", Context.MODE_PRIVATE)
    private val schedule = BleWindows(prefs.getString("scanStarts", null).orEmpty())
    private val alarms = context.getSystemService(AlarmManager::class.java)
    private val wake = PendingIntent.getBroadcast(context, 0,
        Intent(context, BootReceiver::class.java).setAction(BootReceiver.WAKE), PendingIntent.FLAG_IMMUTABLE)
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
    private var interrupted = prefs.getBoolean("serviceRunning", false) || prefs.getBoolean("serviceDenied", false)

    override var radio = Host.Radio.OFF
        private set
    override var participating = prefs.getBoolean("backgroundWanted", false)
        private set
    override var background = participating
        private set
    override var autostart: Boolean
        get() = prefs.getBoolean("autostart", false)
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
                if (participating && background) participate(true, true) else refresh()
            }
            override fun onActivityStopped(activity: Activity) {
                started.remove(activity)
                if (started.isEmpty() && !activity.isChangingConfigurations) {
                    visible = false
                    if (!service || !background) refresh()
                }
            }
            override fun onActivityResumed(activity: Activity) {
                if (activity !in started) onActivityStarted(activity)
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
                if (change == Change.OFFER) transport?.offered()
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
        participating = on
        this.background = on && background
        prefs.edit().putBoolean("backgroundWanted", this.background).apply {
            if (!this@Participation.background) {
                interrupted = false
                remove("serviceRunning")
                remove("serviceDenied")
            }
        }.apply()
        val intent = Intent(context, ParticipationService::class.java)
        if (this.background && missingPermissions().isEmpty()) {
            try { context.startForegroundService(intent) } catch (_: RuntimeException) { denied() }
        } else context.stopService(intent)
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

    internal fun serviceChanged(active: Boolean) {
        if (active) {
            interrupted = false
            prefs.edit().putBoolean("serviceRunning", true).remove("serviceDenied").apply()
        } else if (background && service) {
            interrupted = true
            if (visible) notice(R.string.service_denied)
        }
        service = active
        refresh()
    }

    private fun refresh() {
        val enabled = participating && (visible || (background && service))
        val missing = missingPermissions().isNotEmpty()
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
            runCatching {
                val current = open()
                if (transport == null) {
                    transport = BleTransport(context, worker, current, schedule, ::arm, ::catchUp, ::radioChanged, ::event)
                    transport!!.start()
                    arm()
                } else radioChanged(lastRadio)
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
        transport?.stop() ?: return
        transport = null
        // Save once on orderly shutdown, never at every scan window.
        if (!prefs.edit().putString("scanStarts", schedule.checkpoint()).commit()) event("scan quota save failed")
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

    override fun replaceIdentity(): Boolean {
        if (identityProblem != Host.IdentityProblem.LOST) return false
        // Host needs an immediate answer; serialize the replacement with all other key operations.
        val result = FutureTask {
            runCatching {
                closeNode()
                IdentityStore.loadOrCreate(context, replaceLost = true)
                open()
            }.isSuccess
        }
        worker.post(result)
        return result.get().also { refresh() }
    }

    override fun eraseEverything(done: (Boolean) -> Unit) {
        participate(false, false)
        worker.post {
            val ok = runCatching {
                closeNode()
                for (name in listOf("dropnet4.sqlite", "dropnet.sqlite", "dropnet-old.sqlite")) {
                    context.deleteDatabase(name)
                    check(!context.getDatabasePath(name).exists())
                }
                IdentityStore.erase(context)
                AndroidVault(context).erase()
                for (file in File(context.applicationInfo.dataDir, "shared_prefs").listFiles().orEmpty()) {
                    if (file.extension == "xml") check(context.getSharedPreferences(file.nameWithoutExtension, 0).edit().clear().commit())
                }
                check(prefs.edit().clear().commit())
                events.clear()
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
        worker.post {
            val text = buildString {
                val version = context.packageManager.getPackageInfo(context.packageName, 0).versionName
                appendLine("DropNet $version Android ${Build.VERSION.RELEASE} ${Build.MODEL}")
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
