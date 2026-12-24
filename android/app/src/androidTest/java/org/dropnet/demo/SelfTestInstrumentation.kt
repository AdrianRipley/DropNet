// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.app.Activity
import android.app.Instrumentation
import android.os.Bundle

/**
 * Invoke with adb shell am instrument -w -r org.dropnet.demo.test/org.dropnet.demo.SelfTestInstrumentation; -r exposes
 * the status field. `-e only node|platform|screens` runs one group;
 * `-e part "first start"` only that part of the screens, to look into a failure. Add `-e disposable true` only on an emulator: the
 * checks may then destroy and replace the identity and the data of this installation.
 */
class SelfTestInstrumentation : Instrumentation() {
    private var only: String? = null
    var part: String? = null
        private set
    var disposable = false
        private set

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        only = arguments?.getString("only")
        part = arguments?.getString("part")
        disposable = arguments?.getString("disposable") == "true"
        start()
    }

    override fun onStart() {
        val result = Bundle()
        val groups = linkedMapOf<String, (SelfTestInstrumentation) -> Unit>(
            "node" to NodeCheck::run, "platform" to PlatformCheck::run, "screens" to ScreenCheck::run)
        var current = ""
        try {
            for ((name, run) in groups) if (only == null || only == name) { current = name; run(this) }
            result.putString("stream", "PASS\n")
            result.putString("dropnet_status", "passed")
            finish(Activity.RESULT_OK, result)
        } catch (failure: Throwable) {
            result.putString("stream", "FAIL in $current: ${failure.stackTraceToString().take(2000)}\n")
            result.putString("dropnet_status", "failed")
            finish(Activity.RESULT_CANCELED, result)
        }
    }
}
