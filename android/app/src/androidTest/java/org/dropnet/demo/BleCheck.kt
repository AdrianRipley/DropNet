// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.PowerManager
import android.os.SystemClock
import org.dropnet.core.*
import java.lang.reflect.Proxy
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** No protocol state here. The other end can be replaced independently. */
internal object BleCheck {
    private val frames = listOf(1, 501, 1013, 1024).map { size -> ByteArray(size) { it.toByte() } }

    private fun pauses() {
        val history = BlePauses()
        fun expect(label: String, until: Long) {
            check(history.blocked(label, until - 1) && !history.blocked(label, until))
        }
        history.Encounter("a", false).ended(0, Session.Outcome.IDLE, true, 0)
        check(!history.blocked("a", 0))
        history.Encounter("a", true).ended(10, Session.Outcome.IDLE, true, 2000)
        history.Encounter("a", false).ended(15, Session.Outcome.MOVED, false, 0)
        expect("a", 902_010)
        history.Encounter("b", true).ended(30, Session.Outcome.IDLE, false, 0)
        expect("b", 300_030)
        val active = history.Encounter("c", true)
        history.offered()
        active.ended(40, Session.Outcome.IDLE, true, 500)
        expect("c", 10_540)
        history.Encounter("d", true).ended(50, Session.Outcome.MOVED, true, 0)
        expect("d", 10_050)
        var now = 60L
        for (pause in listOf(10, 20, 40, 80, 160, 300, 300)) {
            history.Encounter("e", true).ended(now, Session.Outcome.FAILED, true, 0)
            history.offered()
            now += pause * 1000L
            expect("e", now)
        }
    }

    fun policy() {
        pauses()
        val waiting = BleWaiting<Int>()
        waiting.connected(1, 0)
        waiting.connected(1, 500)
        waiting.mtuChanged(1, 517)
        check(waiting.nextCheck == 15_000L)
        check(waiting.mtu(1, 14_999) == 517 && waiting.mtu(1, 15_000) == null)
        waiting.expire(15_000)
        check(waiting.nextCheck == Long.MAX_VALUE)
        repeat(33) { waiting.connected(it, 16_000) }
        check(waiting.mtu(0, 16_100) == null && waiting.mtu(1, 16_100) == 23)

        val places = BleSlots<Int>()
        check(places.subscribe(1, 0))
        check(!places.call(3, 1999))
        check(places.subscribe(2, 1999))
        check(!places.subscribe(3, 2000))
        check(!places.call(1, 2000))
        check(places.call(3, 2000))
        places.ended(1, false)
        check(!places.call(4, 5000))
        places.ended(3, true)
        check(places.call(1, 5000))
        check(places.subscribe(3, 5000))
        check(!places.subscribe(4, 5000))

        val windows = BleWindows()
        check(windows.tick(0, true, false) == 1200L && windows.mode == BleWindows.Mode.FAST)
        check(windows.tick(1199, true, false) == 1200L)
        check(windows.tick(1200, true, false) == 10_000L && windows.mode == null)
        check(windows.tick(10_000, true, false) == 11_200L)
        check(windows.tick(10_500, true, true) == Long.MAX_VALUE && windows.mode == null)
        check(windows.tick(11_000, false, true) == 431_000L)
        check(windows.tick(430_999, false, false) == 431_000L && windows.mode == BleWindows.Mode.CONTINUOUS)
        check(windows.tick(431_000, false, false) == 851_000L)
        windows.failed(431_500)
        check(windows.tick(431_501, false, false) == 441_500L && windows.mode == null)

        val quota = BleWindows()
        repeat(4) {
            quota.reset()
            quota.tick(it.toLong(), it % 2 == 0, false)
            check(quota.mode != null)
        }
        quota.reset()
        check(quota.tick(4, false, false) == 30_000L && quota.mode == null)
        val again = BleWindows(quota.checkpoint())
        check(again.tick(5, false, false) == 30_000L && again.mode == null)
        check(again.tick(30_000, false, false) == 450_000L)
        check(BleWindows("1000,2000,3000,4000").tick(0, true, false) == 1200L)

        val ads = BleAdvertising()
        ads.starting(5)
        check(ads.awaitingResult && ads.due == 10_005L)
        for (delay in listOf(10, 20, 40, 80, 160, 300, 300)) {
            ads.result(10, false)
            check(!ads.awaitingResult && ads.due == 10 + delay * 1000L)
        }
        ads.result(20, true)
        check(ads.due == 3_600_020L)
        ads.result(25, false)
        check(ads.due == 10_025L)
        check(nextWake(10, 1000, 1300, 500) == 310L)
        check(nextWake(10, 1000, 1300, 200) == 200L)
        check(nextWake(10, 1000, 900, 200) == 110L)
    }

    fun run(test: SelfTestInstrumentation, role: String, mtu: Int, closeTest: Boolean) {
        val done = CountDownLatch(1)
        var nodeThread: Thread? = null
        val central = role == "central"
        val localClose = if (closeTest) !central else central
        val sent = if (!closeTest) 4 else if (central) 1 else 2
        val received = if (!closeTest) 4 else if (central) 0 else 1
        var opened = 0
        var ended = 0
        val node = Proxy.newProxyInstance(NodeApi::class.java.classLoader, arrayOf(NodeApi::class.java)) { _, method, args ->
            check(Looper.myLooper() != Looper.getMainLooper())
            if (nodeThread == null) nodeThread = Thread.currentThread()
            check(nodeThread == Thread.currentThread())
            when (method.name) {
                "setOnChange" -> return@newProxyInstance null
                "maintain" -> return@newProxyInstance System.currentTimeMillis() + 60_000
                "counters" -> return@newProxyInstance emptyMap<String, Long>()
            }
            check(method.name == "open" && args[0] == central && args[2] == LinkKind.BLUETOOTH)
            check(':' !in args[1].toString())
            opened++
            object : Session {
                var count = 0
                val out = ArrayDeque<ByteArray>()
                override fun start() { if (central) out.add(frames.first()) }
                override fun tick() = Unit
                override fun received(frame: ByteArray) {
                    check(count < received && frame.contentEquals(frames[count++]))
                    if (!central) {
                        out.add(frame)
                        if (closeTest) out.add(frames[1])
                    } else if (count < received) out.add(frames[count])
                }
                override fun poll() = out.removeFirstOrNull()
                override val closed get() = if (localClose && count == received) "done" else null
                override fun end(): Session.Outcome {
                    ended++
                    done.countDown()
                    return if (count == received && out.isEmpty()) Session.Outcome.MOVED else Session.Outcome.FAILED
                }
            }
        } as NodeApi
        lateinit var host: Participation
        test.runOnMainSync {
            host = Participation.of(test.targetContext) { _, _, _ -> node }
        }
        val screenOff = central && !closeTest && mtu == 517
        try {
            if (screenOff) screen(test, false)
            test.runOnMainSync { host.participate(true, true) }
            val finished = done.await(50, TimeUnit.SECONDS)
            val read = CountDownLatch(1)
            var report = ""
            test.runOnMainSync { host.report { report = it; read.countDown() } }
            check(read.await(3, TimeUnit.SECONDS))
            val line = report.lines().firstOrNull { "ble $role mtu=$mtu sent=$sent received=$received " in it && it.endsWith("MOVED") }
            check(finished && opened == 1 && ended == 1 && line != null) { report }
            check(Regex("DropNet \\S+ build=\\d+ dex=[0-9a-f-]+ Android \\d+").matches(report.lineSequence().first())) { report }
            check("role=phone mode=BACKGROUND radio=" in report)
            check((if (central) "calls_ok=1 " else "answers_ok=1\n") in report) { report }
            if (screenOff) check("ble scan continuous" in report) { report }
            android.util.Log.i("DropNetTest", line.substringAfter(" ms "))
        } finally {
            val stopped = CountDownLatch(1)
            test.runOnMainSync {
                host.participate(false, false)
                host.ask({ Unit }) { stopped.countDown() }
            }
            if (screenOff) screen(test, true)
            check(stopped.await(5, TimeUnit.SECONDS))
        }
    }

    private fun screen(test: SelfTestInstrumentation, on: Boolean) {
        val key = if (on) "WAKEUP" else "SLEEP"
        val power = test.targetContext.getSystemService(PowerManager::class.java)
        ParcelFileDescriptor.AutoCloseInputStream(test.uiAutomation.executeShellCommand("input keyevent KEYCODE_$key"))
            .use { it.readBytes() }
        val end = SystemClock.elapsedRealtime() + 5000
        while (power.isInteractive != on && SystemClock.elapsedRealtime() < end) SystemClock.sleep(100)
        check(power.isInteractive == on)
    }
}
