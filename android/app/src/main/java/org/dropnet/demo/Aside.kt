// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.os.Handler
import android.os.Looper
import java.util.concurrent.Executors

/** Small work of the screens that needs neither the node nor the main thread, such as drawing a code or reading a licence. */
object Aside {
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    /** [done] gets null if [work] failed. */
    fun <T> run(work: () -> T, done: (T?) -> Unit) {
        worker.execute {
            val answer = runCatching(work).getOrNull()
            main.post { done(answer) }
        }
    }
}
