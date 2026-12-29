// SPDX-License-Identifier: GPL-3.0-or-later
@file:Suppress("DEPRECATION")
package org.dropnet.demo

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.job.JobInfo
import android.app.job.JobScheduler
import android.bluetooth.BluetoothManager
import android.content.ComponentName
import android.content.Context
import android.content.res.Configuration
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.provider.OpenableColumns
import com.google.zxing.qrcode.QRCodeReader
import org.dropnet.core.*
import java.io.ByteArrayInputStream
import java.io.File
import java.lang.reflect.Proxy
import java.security.KeyStore
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

object PlatformCheck {
    fun run(test: SelfTestInstrumentation) {
        val context = test.targetContext
        if (test.disposable && test.part?.startsWith("relay-") == true) {
            return RelayCheck(test).run(test.part!!)
        }
        val request = File(context.cacheDir, "ble-check")
        if (test.disposable && request.exists()) {
            val fields = request.readText().trim().split(" ")
            val (role, mtu) = fields
            check(request.delete())
            return BleCheck.run(test, role, mtu.toInt(), fields.getOrNull(2) == "close")
        }
        BleCheck.policy()
        languages(context)
        reportEvents()
        check(BootReceiver.restart(Intent.ACTION_MY_PACKAGE_REPLACED, true, false))
        check(!BootReceiver.restart(Intent.ACTION_MY_PACKAGE_REPLACED, false, true))
        check(!BootReceiver.restart(Intent.ACTION_BOOT_COMPLETED, true, false))
        check(BootReceiver.restart(Intent.ACTION_BOOT_COMPLETED, true, true))
        qr()
        apk(context)
        vault(context)
        LegacyCheck.run(context)
        if (test.disposable) {
            identity(context)
            service(test)
        }
    }

    private fun languages(context: Context) {
        val delivered = mapOf(
            "en" to "Delivered", "it" to "Consegnato", "fr" to "Remis",
            "es" to "Entregado", "de" to "Zugestellt", "pt-PT" to "Entregue",
            "ja" to "Delivered", // An unsupported language uses the English resources.
        )
        for ((tag, text) in delivered) {
            val configuration = Configuration(context.resources.configuration)
            configuration.setLocale(Locale.forLanguageTag(tag))
            val localized = context.createConfigurationContext(configuration)
            check(localized.getString(R.string.state_delivered) == text) { tag }
        }
    }

    private fun reportEvents() {
        val events = ReportEvents()
        events.add(0, "started")
        repeat(1000) { events.add(it * 420_000L, "ble scan continuous") }
        events.add(420_000_000, "ble scan failed")
        events.add(420_010_000, "ble scan continuous")
        check(events.lines() == listOf(
            "+0 ms started",
            "+0 ms ble scan continuous [x1000, last +419580000 ms]",
            "+420000000 ms ble scan failed",
            "+420010000 ms ble scan continuous",
        ))
        repeat(197) { events.add(420_020_000L + it, "event $it") }
        check(events.lines().size == 200 && events.lines().first().contains("x1000"))
        events.clear()
        check(events.lines().isEmpty())
    }

    private fun qr() {
        val scanner = QRCodeReader()
        // Alice of protocol/vectors: about one random code in eighty cannot be read from this one picture.
        val code = "dropnet:1:Jc4cmI20YP12bvhcb8MD02xHPTtNK-IOjZA5Dq6yuArn09uI4MmxWCcJS_dbN05K6nV3fpzhXPVfJjJwiOyWVQ"
        for (text in listOf(code, "other")) {
            val bitmap = Qr.bitmap(text, 320)
            val rotated = ByteArray(320 * 320) { bitmap.getPixel(it / 320, 319 - it % 320).toByte() }
            val decoded = checkNotNull(decodeQr(scanner, rotated, 320, 320))
            check(decoded == text && isContactCode(decoded) == (text == code))
            bitmap.recycle()
        }
        check(decodeQr(scanner, ByteArray(320 * 320), 320, 320) == null)
    }

    private fun apk(context: Context) {
        if (!context.applicationInfo.splitSourceDirs.isNullOrEmpty()) {
            check(ShareApp.intent(context) == null)
            return
        }
        val chooser = checkNotNull(ShareApp.intent(context))
        val send = checkNotNull(chooser.getParcelableExtra<Intent>(Intent.EXTRA_INTENT))
        check(send.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION != 0)
        val uri = checkNotNull(send.getParcelableExtra<Uri>(Intent.EXTRA_STREAM))
        val resolver = context.contentResolver
        check(resolver.getType(uri) == "application/vnd.android.package-archive")
        val version = context.packageManager.getPackageInfo(context.packageName, 0).versionName
        checkNotNull(resolver.query(uri, null, null, null, null)).use {
            check(it.moveToFirst())
            check(it.getString(it.getColumnIndexOrThrow(OpenableColumns.DISPLAY_NAME)) == "DropNet-$version.apk")
            check(it.getLong(it.getColumnIndexOrThrow(OpenableColumns.SIZE)) == File(context.applicationInfo.sourceDir).length())
        }
        checkNotNull(resolver.openInputStream(uri)).use { check(it.read() == 80 && it.read() == 75) }
        check(runCatching { resolver.openFileDescriptor(uri, "w")?.close() }.isFailure)
        check(runCatching { resolver.openInputStream(Uri.withAppendedPath(uri, "other"))?.close() }.isFailure)
    }

    private fun vault(context: Context) {
        val vault = AndroidVault(context)
        val name = "test/${System.nanoTime()}"
        val secret = ByteArray(32) { it.toByte() }
        fun aliases() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.aliases().toList().toSet()
        val before = aliases()
        val files = context.noBackupFilesDir.listFiles().orEmpty().toSet()
        try {
            vault.save(name, secret)
            val file = (context.noBackupFilesDir.listFiles().orEmpty().toSet() - files).single()
            check(!file.readBytes().contentEquals(secret))
            vault.save(name + "b", secret)
            check((aliases() - before).size == 2)
            check(AndroidVault(context).load(name).contentEquals(secret))
            // Damaged for good is the same as gone.
            val whole = file.readBytes()
            for (damaged in listOf(whole.clone().also { it[20] = (it[20] + 1).toByte() }, whole.copyOf(27), ByteArray(0), whole + 0.toByte())) {
                file.writeBytes(damaged)
                check(vault.load(name) == null)
            }
            file.writeBytes(whole)
            check(vault.load(name).contentEquals(secret))
            vault.delete(name)
            check(!file.exists() && vault.load(name) == null && (aliases() - before).size == 1)
            check(vault.load(name + "b").contentEquals(secret))
        } finally {
            vault.delete(name)
            vault.delete(name + "b")
        }
        check(aliases() == before)
    }

    private fun identity(context: Context) {
        val first = IdentityStore.loadOrCreate(context).public
        check(first == IdentityStore.loadOrCreate(context).public)
        val file = File(context.noBackupFilesDir, "identity_v1.bin")
        val bytes = file.readBytes()
        file.writeBytes(bytes.copyOf(12))
        repeat(2) { check(runCatching { IdentityStore.loadOrCreate(context) }.exceptionOrNull() is IdentityStore.Lost) }
        check(file.readBytes().contentEquals(bytes.copyOf(12)))
        file.writeBytes(bytes)
        // Even a confirmation already on screen cannot replace a key that has come back.
        check(runCatching { IdentityStore.loadOrCreate(context, true) }.isFailure)
        check(IdentityStore.loadOrCreate(context).public == first)
        file.writeBytes(bytes.copyOf(12))
        val recovered = IdentityStore.loadOrCreate(context, true).public
        check(recovered != first && IdentityStore.loadOrCreate(context).public == recovered)
        check(file.delete())
        check(runCatching { IdentityStore.loadOrCreate(context) }.exceptionOrNull() is IdentityStore.Lost)
        check(IdentityStore.loadOrCreate(context, true).public != first)
        // An undeletable stale path must not be paired with a new wrapping key.
        val keys = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        keys.deleteEntry("dropnet_identity_wrap_v1")
        check(file.delete() && file.mkdir())
        val child = File(file, "occupied").apply { writeBytes(bytes) }
        try {
            check(runCatching { IdentityStore.loadOrCreate(context, true) }.isFailure)
            check(!keys.containsAlias("dropnet_identity_wrap_v1"))
        } finally { child.delete(); file.delete() }
        IdentityStore.loadOrCreate(context, true)
    }

    private fun service(test: SelfTestInstrumentation) {
        val app = test.targetContext
        val manager = app.getSystemService(NotificationManager::class.java)
        var calls = 0
        val timed = CountDownLatch(1)
        var callback: ((Change) -> Unit)? = null
        val node = Proxy.newProxyInstance(NodeApi::class.java.classLoader, arrayOf(NodeApi::class.java)) { _, method, args ->
            check(Looper.myLooper() != Looper.getMainLooper())
            when (method.name) {
                "setOnChange" -> {
                    @Suppress("UNCHECKED_CAST")
                    callback = args[0] as ((Change) -> Unit)?
                    null
                }
                "maintain" -> {
                    if (++calls == 2) timed.countDown()
                    System.currentTimeMillis() + if (calls == 1) 200 else 60_000
                }
                "importSteps" -> iterator {
                    val stream = args[0] as ByteArrayInputStream
                    var ran = false
                    Handler(Looper.myLooper()!!).post { ran = true }
                    yield(Imported(1, 0, 0, false))
                    check(ran)
                    if (stream.read() == 0) throw java.io.IOException()
                    yield(Imported(2, 1, 0, false))
                }
                "open" -> null
                "counters" -> mapOf("calls" to calls.toLong())
                else -> error(method.name)
            }
        } as NodeApi
        lateinit var host: Participation
        fun awaitState(condition: () -> Boolean) {
            val end = SystemClock.elapsedRealtime() + 15_000
            do {
                var ready = false
                test.runOnMainSync { ready = condition() }
                if (ready) return
                SystemClock.sleep(100)
            } while (SystemClock.elapsedRealtime() < end)
            error("Unexpected service state ${host.radio}")
        }
        fun bluetooth(command: String) {
            ParcelFileDescriptor.AutoCloseInputStream(test.uiAutomation.executeShellCommand("svc bluetooth $command"))
                .use { it.readBytes() }
        }
        val opening = CountDownLatch(1)
        val resume = CountDownLatch(1)
        var missing = emptyList<String>()
        test.runOnMainSync {
            // Just after an installation the system may tell the app that the phone has started, before this check begins.
            BootReceiver().onReceive(app, Intent(Intent.ACTION_BOOT_COMPLETED))
            host = Participation.of(app) { _, _, _ ->
                opening.countDown()
                check(resume.await(15, TimeUnit.SECONDS))
                node
            }
            missing = host.missingPermissions()
        }
        check(missing.isEmpty()) { "Install the app with adb install -g: without $missing nothing can be tried" }
        // The emulators of older systems have no Bluetooth: there the app must say so and keep serving files and messages.
        val bluetooth = app.getSystemService(BluetoothManager::class.java)?.adapter != null
        val working = if (bluetooth) Host.Radio.ON else Host.Radio.UNSUPPORTED
        test.runOnMainSync { host.participate(true, true) }
        try {
            // Hold the first start inside database opening until Stop has been requested.
            try {
                check(opening.await(15, TimeUnit.SECONDS))
                test.runOnMainSync { host.participate(false, false) }
            } finally { resume.countDown() }
            val stopped = CountDownLatch(1)
            test.runOnMainSync {
                host.report { text ->
                    if (" ms radio " !in text && !host.stopNotSaved &&
                        participationMode(app.getSharedPreferences("node", 0).all) == ParticipationMode.PAUSED) stopped.countDown()
                }
            }
            check(stopped.await(10, TimeUnit.SECONDS))
            awaitState { host.radio == Host.Radio.OFF && manager.activeNotifications.none { it.id == 7 } }
            test.runOnMainSync { host.participate(true, true) }
            awaitState { host.radio == working && manager.activeNotifications.any { it.id == 7 } }
            check(timed.await(30, TimeUnit.SECONDS)) { "maintained $calls times" }
            val answer = CountDownLatch(1)
            test.runOnMainSync {
                host.ask({
                    check(it === node)
                    callback!!(Change.ARRIVED)
                    callback!!(Change.OFFER)
                }) { if (it.isSuccess && Looper.myLooper() == Looper.getMainLooper()) answer.countDown() }
            }
            check(answer.await(5, TimeUnit.SECONDS))
            awaitState { manager.activeNotifications.any { it.id == 8 } }
            val message = manager.activeNotifications.single { it.id == 8 }.notification
            check(message.channelId == "messages" && message.extras.getCharSequence(Notification.EXTRA_TEXT) == null)
            if (bluetooth) {
                try {
                    bluetooth("disable")
                    awaitState { host.radio == Host.Radio.BLUETOOTH_OFF && host.participating }
                } finally { bluetooth("enable") }
                awaitState { host.radio == Host.Radio.ON }
            }
            val radios = if (bluetooth) listOf("radio BLUETOOTH_OFF", "radio ON") else listOf("radio UNSUPPORTED")
            val report = CountDownLatch(1)
            test.runOnMainSync {
                host.report {
                    if ("calls=3" in it && radios.all(it::contains)) report.countDown()
                }
            }
            check(report.await(5, TimeUnit.SECONDS))
            for (success in listOf(true, false)) {
                val complete = CountDownLatch(1)
                var closed = false
                test.runOnMainSync {
                    host.import({
                        check(Looper.myLooper() != Looper.getMainLooper())
                        object : ByteArrayInputStream(byteArrayOf(if (success) 1 else 0)) {
                            override fun close() { closed = true }
                        }
                    }) { result ->
                        val expected = if (success) result.getOrNull()?.stored == 2 && result.getOrNull()?.known == 1
                            else result.exceptionOrNull() is java.io.IOException
                        if (closed && expected && Looper.myLooper() == Looper.getMainLooper()) complete.countDown()
                    }
                }
                check(complete.await(5, TimeUnit.SECONDS))
            }
            test.runOnMainSync {
                host.denied()
                check(host.participating && host.background)
                check(app.getSharedPreferences("node", 0).getBoolean("backgroundWanted", false))
                host.participate(true, true)
            }
            awaitState { host.radio == working }
            val action = manager.activeNotifications.single { it.id == 7 }.notification.actions.single()
            // Stand in for a scan registration even on an emulator without a Bluetooth adapter.
            checkNotNull(ScanReceiver.token(app, 0))
            val jobs = app.getSystemService(JobScheduler::class.java)
            check(jobs.getPendingJob(ScanJob.JOB) == null)
            if (Build.VERSION.SDK_INT >= 31) {
                // A match could already be waiting for quota when the user presses Stop.
                val deferred = JobInfo.Builder(ScanJob.JOB, ComponentName(app, ScanJob::class.java))
                    .setMinimumLatency(60_000).build()
                check(jobs.schedule(deferred) == JobScheduler.RESULT_SUCCESS)
            } else check(!ScanJob.schedule(app))
            action.actionIntent.send()
            awaitState { host.radio == Host.Radio.OFF && !host.participating && manager.activeNotifications.none { it.id == 7 } }
            awaitState {
                ScanReceiver.token(app, PendingIntent.FLAG_NO_CREATE) == null &&
                    jobs.getPendingJob(ScanJob.JOB) == null && manager.activeNotifications.none { it.id == ScanJob.JOB }
            }
            val first = IdentityStore.loadOrCreate(app).public
            val old = app.getDatabasePath("dropnet-old.sqlite")
            old.createNewFile()
            val abandoned = File(app.cacheDir, "documents/${Files.NAME}")
            abandoned.parentFile!!.mkdirs()
            abandoned.writeText("interrupted import")
            val erased = CountDownLatch(1)
            test.runOnMainSync {
                host.autostart = true
                host.eraseEverything { if (it && !host.autostart) erased.countDown() }
            }
            check(erased.await(10, TimeUnit.SECONDS))
            check(!old.exists() && !abandoned.exists() && IdentityStore.loadOrCreate(app).public != first)
        } finally {
            test.runOnMainSync { host.participate(false, false) }
            manager.cancel(8)
        }
    }
}
