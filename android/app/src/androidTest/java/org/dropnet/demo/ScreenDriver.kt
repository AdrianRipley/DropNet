// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.AccessibilityServiceInfo
import android.app.Activity
import android.app.Application
import android.app.UiAutomation
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Matrix
import android.graphics.Rect
import android.os.Bundle
import android.os.Parcel
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.view.WindowInsets
import android.view.accessibility.AccessibilityNodeInfo
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import com.google.zxing.BinaryBitmap
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import java.io.File

/** Uses the screens as a screen reader does: it finds things by their words and taps them through accessibility. */
class ScreenDriver(val test: SelfTestInstrumentation) {
    val context = test.targetContext
    private val phone: UiAutomation = test.uiAutomation
    private val activities = ArrayList<Activity>()

    /** Pictures are saved only if this folder exists: `run-as org.dropnet.demo mkdir files/shots`. */
    private val pictures = File(context.filesDir, "shots")

    init {
        // Without this, Android 8 does not say which window is in front after a dialog has been closed.
        phone.serviceInfo = phone.serviceInfo.apply { flags = flags or AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS }
        (context.applicationContext as Application).registerActivityLifecycleCallbacks(object : Application.ActivityLifecycleCallbacks {
            override fun onActivityCreated(activity: Activity, state: Bundle?) { activities += activity }
            override fun onActivityDestroyed(activity: Activity) { activities -= activity }
            override fun onActivityStarted(activity: Activity) = Unit
            override fun onActivityResumed(activity: Activity) = Unit
            override fun onActivityPaused(activity: Activity) = Unit
            override fun onActivityStopped(activity: Activity) = Unit
            override fun onActivitySaveInstanceState(activity: Activity, state: Bundle) = Unit
        })
    }

    /** Activities follow the language chosen for this app; the context of the application may still have the phone's. */
    val speaking: android.content.Context get() = activities.lastOrNull() ?: context

    fun words(id: Int, vararg values: Any): String = speaking.getString(id, *values)

    fun open(intent: Intent = Intent(context, MainActivity::class.java)) {
        context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        until("something is open") { activities.isNotEmpty() }
    }

    fun closeAll() {
        test.runOnMainSync { activities.toList().forEach { it.finishAndRemoveTask() } }
        until("the activities are closed", 25) { activities.isEmpty() } // the system may wait 10 seconds
    }

    fun until(what: String, seconds: Int = 10, condition: () -> Boolean) {
        val end = SystemClock.uptimeMillis() + seconds * 1000L
        while (true) {
            if (runCatching(condition).getOrDefault(false)) return
            check(SystemClock.uptimeMillis() < end) { "Waited in vain: $what. On the screen:\n${all().mapNotNull { label(it) }.joinToString("\n") { "  $it" }}" }
            SystemClock.sleep(50)
        }
    }

    // Finding

    private fun all(): List<AccessibilityNodeInfo> {
        val found = ArrayList<AccessibilityNodeInfo>()
        fun walk(node: AccessibilityNodeInfo?) {
            node ?: return
            found += node
            for (i in 0 until node.childCount) walk(node.getChild(i))
        }
        walk(phone.rootInActiveWindow)
        return found
    }

    private fun label(node: AccessibilityNodeInfo) = (node.contentDescription ?: node.text)?.toString()

    private fun matches(node: AccessibilityNodeInfo, words: String) =
        listOf(node.text, node.contentDescription).any { it != null && (it.toString() == words || it.startsWith(words + "\n")) }

    fun find(words: String) = all().firstOrNull { matches(it, words) }
    fun finds(part: String) = all().any { it.text?.contains(part) == true || it.contentDescription?.contains(part) == true }

    fun top(part: String): Int? = all().firstOrNull { it.text?.contains(part) == true }?.let { node -> Rect().also(node::getBoundsInScreen).top }

    fun see(id: Int, vararg values: Any) = seeText(words(id, *values))
    fun seeText(words: String) = until("see \"$words\"") { find(words) != null }
    fun seePart(part: String) = until("see part \"$part\"") { finds(part) }
    /** Like [seeText] for something that may be further down. */
    fun reach(words: String) = until("reach \"$words\"") { find(words) != null || run { scroll(); false } }
    fun gone(id: Int) = words(id).let { until("\"$it\" is gone") { all().isNotEmpty() && find(it) == null } }
    fun enabled(id: Int): Boolean = find(words(id))?.isEnabled == true
    fun checked(id: Int): Boolean = find(words(id))?.isChecked == true

    // Doing

    fun tap(id: Int, vararg values: Any) = tapText(words(id, *values))
    fun tapText(words: String) = until("tap \"$words\"") {
        var node = find(words)
        while (node != null && !node.isClickable) node = node.parent
        node != null && node.isEnabled && node.performAction(AccessibilityNodeInfo.ACTION_CLICK)
    }

    /** For rows that say more than the words looked for. */
    fun tapPart(part: String): Boolean {
        var node = all().firstOrNull { it.contentDescription?.contains(part) == true || it.text?.contains(part) == true }
        while (node != null && !node.isClickable) node = node.parent
        return node?.performAction(AccessibilityNodeInfo.ACTION_CLICK) == true
    }

    fun field(): AccessibilityNodeInfo? = all().firstOrNull { it.className == EditText::class.java.name }
    fun written(): String = field()?.takeIf { !it.isShowingHintText }?.text?.toString().orEmpty()
    fun type(text: String) = until("type into the field") {
        field()?.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT,
            Bundle().apply { putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text) }) == true
    }

    /**
     * Opens the keyboard on the field, also when a hardware one is attached as on the emulator, and gives back the
     * height of the screen that it leaves free; null where the keyboard covers everything with its own editor.
     */
    fun keyboard(check: (Int?) -> Unit) {
        val setting = "show_ime_with_hard_keyboard"
        val before = shell("settings get secure $setting").trim()
        shell("settings put secure $setting 1")
        try {
            until("the keyboard is open", 20) {
                keyboardOpen() || run { field()?.performAction(AccessibilityNodeInfo.ACTION_CLICK); SystemClock.sleep(500); keyboardOpen() }
            }
            settle()
            check(if (keyboardIsWhole()) null else picture().height - keyboardHeight())
            back()
            until("the keyboard is closed") { !keyboardOpen() }
        } finally {
            shell(if (before == "null") "settings delete secure $setting" else "settings put secure $setting $before")
        }
    }

    private fun keyboardOpen() = keyboardHeight() > 0 || keyboardIsWhole()
    private fun keyboardIsWhole() = activities.last().getSystemService(InputMethodManager::class.java).isFullscreenMode
    private fun keyboardHeight(): Int = activities.last().window.decorView.rootWindowInsets.getInsets(WindowInsets.Type.ime()).bottom

    private fun shell(command: String) =
        ParcelFileDescriptor.AutoCloseInputStream(phone.executeShellCommand(command)).use { it.readBytes().decodeToString() }

    fun area(part: String): Rect? = all().firstOrNull { it.text?.contains(part) == true && it.isVisibleToUser }?.let { node -> Rect().also(node::getBoundsInScreen) }

    fun scroll(forward: Boolean = true): Boolean {
        val action = if (forward) AccessibilityNodeInfo.ACTION_SCROLL_FORWARD else AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
        val moved = all().firstOrNull { it.isScrollable }?.performAction(action) == true
        settle()
        if (moved) still()
        return moved
    }

    /** Waits for the end of a scroll, which goes on for some frames after the action. */
    private fun still() {
        fun places() = all().map { node -> label(node) to Rect().also(node::getBoundsInScreen) }
        var before = places()
        repeat(20) {
            SystemClock.sleep(80)
            val now = places()
            if (now == before) return
            before = now
        }
    }

    /** A navigation check expects a specific destination. Retrying on a stale tree can skip it. */
    fun backOnce() {
        check(phone.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)) { "Back was refused" }
        settle()
    }

    /**
     * A slow phone may lose Back, or use it to close the keyboard: if nothing has changed after a while it is sent again.
     * The app may do it a little later: look for what comes next before opening something else.
     */
    fun back() {
        settle()
        fun shown() = all().mapNotNull { label(it) }
        val before = shown()
        repeat(3) {
            phone.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
            settle()
            repeat(30) { if (shown() != before) return; SystemClock.sleep(100) }
        }
    }

    /** Leaves the screen that shows these words. Back is sent again only while they are still there. */
    fun backFrom(id: Int) {
        val here = words(id)
        repeat(3) {
            phone.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
            settle()
            repeat(30) { if (all().isNotEmpty() && find(here) == null) return; SystemClock.sleep(100) }
        }
        error("Back does not leave \"$here\"")
    }

    fun away() = phone.rootInActiveWindow.let { it != null && it.packageName != context.packageName }

    /** What the notifications of the app do. */
    fun openNotification() = open()

    /** Leaves the app and comes back with its icon. */
    fun awayAndBack() { leave(); comeBack() }

    fun leave() {
        phone.performGlobalAction(AccessibilityService.GLOBAL_ACTION_HOME)
        until("the app is in the background") { away() }
        settle()
    }

    fun comeBack() {
        open(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER).setClass(context, MainActivity::class.java))
        until("the app is back") { phone.rootInActiveWindow?.packageName == context.packageName }
    }

    /** Turns the phone and back, which makes every activity again twice. */
    fun turned(check: () -> Unit) {
        val upright = context.resources.configuration.orientation
        val rotation = @Suppress("DEPRECATION") (context.getSystemService(android.view.WindowManager::class.java).defaultDisplay.rotation)
        val first = activities.lastOrNull()
        phone.setRotation(if (rotation == UiAutomation.ROTATION_FREEZE_0) UiAutomation.ROTATION_FREEZE_90 else UiAutomation.ROTATION_FREEZE_0)
        until("the phone is turned from $upright") { activities.lastOrNull().let { it != null && it !== first } }
        settle()
        check()
        val second = activities.lastOrNull()
        phone.setRotation(rotation)
        until("the phone is turned back") { activities.lastOrNull().let { it != null && it !== second } }
        settle()
        check()
    }

    /** As the system does with an activity that it had ended: a new one from the saved state. */
    fun madeAgain() {
        val old = activities.last()
        test.runOnMainSync { old.recreate() }
        until("the activity is made again") { activities.lastOrNull().let { it != null && it !== old } }
        settle()
    }

    /** The size of what the system has to keep for the open activity. */
    fun savedBytes(): Int {
        val state = Bundle()
        test.runOnMainSync { test.callActivityOnSaveInstanceState(activities.last(), state) }
        val parcel = Parcel.obtain()
        return try { parcel.writeBundle(state); parcel.dataSize() } finally { parcel.recycle() }
    }

    fun settle() = runCatching { phone.waitForIdle(150, 3000) }.let { }

    // Looking

    fun picture(): Bitmap = phone.takeScreenshot().copy(Bitmap.Config.ARGB_8888, false)

    private var looks = 0

    /** As a camera in a hand: every look is turned a little more. From one exact position about one code in a hundred cannot be read. */
    fun codeOnScreen(): String {
        val screen = picture()
        val picture = Bitmap.createBitmap(screen, 0, 0, screen.width, screen.height, Matrix().apply { setRotate(looks++ % 6 * 3f) }, true)
        val pixels = IntArray(picture.width * picture.height)
        picture.getPixels(pixels, 0, picture.width, 0, 0, picture.width, picture.height)
        return QRCodeReader().decode(BinaryBitmap(HybridBinarizer(RGBLuminanceSource(picture.width, picture.height, pixels)))).text
    }

    /** Checks what can be tapped and keeps a picture for a human eye. */
    fun look(name: String) {
        settle()
        // What is still being laid out may give an incomplete tree: only what stays wrong counts.
        repeat(10) { if (runCatching { reachable(name) }.isFailure) SystemClock.sleep(200) }
        reachable(name)
        until("something is drawn") { drawn(picture()) }
        keep(name)
    }

    /** More than the plain ground between the bars of the system, which are there also before the first drawing. */
    private fun drawn(picture: Bitmap): Boolean {
        val colours = HashSet<Int>()
        for (y in picture.height / 8 until picture.height * 7 / 8 step 5) for (x in 0 until picture.width step 5) colours += picture.getPixel(x, y)
        return colours.size > 8
    }

    fun keep(name: String) {
        if (pictures.isDirectory) File(pictures, "$name.png").outputStream().use { picture().compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    /** All the failures: the instrumentation shows only the beginning of a long message. */
    fun keepText(name: String, text: String) { if (pictures.isDirectory) File(pictures, name).writeText(text) }

    /** Everything that can be tapped has a name and is at least 48 dp large, unless it is partly scrolled away. */
    private fun reachable(where: String) {
        val least = 48 * context.resources.displayMetrics.density - 1
        val window = Rect().also { phone.rootInActiveWindow?.getBoundsInScreen(it) ?: return }
        for (node in all()) {
            if (!node.isClickable || !node.isVisibleToUser || node.packageName != context.packageName) continue
            // Android 10 calls the frame of a heading clickable. It is not enabled, and a screen reader is told to skip it.
            if (!node.isEnabled && !node.isImportantForAccessibility) continue
            fun named(part: AccessibilityNodeInfo): Boolean = !label(part).isNullOrBlank() || part.hintText != null ||
                (0 until part.childCount).any { i -> part.getChild(i)?.let(::named) == true }
            check(named(node)) { "$where: ${node.className} without a name at ${Rect().also(node::getBoundsInScreen)}" }
            val area = Rect().also(node::getBoundsInScreen)
            val limit = Rect(window)
            var above = node.parent
            while (above != null) { if (above.isScrollable) { Rect().also(above::getBoundsInScreen).let(limit::intersect) }; above = above.parent }
            val whole = area.top > limit.top && area.bottom < limit.bottom
            if (whole) check(area.height() >= least && area.width() >= least) { "$where: \"${label(node)}\" is only $area" }
        }
    }
}
