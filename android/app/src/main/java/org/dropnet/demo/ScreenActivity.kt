// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.animation.ValueAnimator
import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Rect
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PersistableBundle
import android.provider.Settings
import android.view.View
import android.view.WindowInsets
import android.view.inputmethod.InputMethodManager
import android.widget.FrameLayout
import android.widget.TextView
import android.widget.Toast
import android.window.BackEvent
import android.window.OnBackAnimationCallback
import android.window.OnBackInvokedCallback
import android.window.OnBackInvokedDispatcher

/** A stack of [Screen]s in one window: insets, back, saved state, dialogs and answers of other apps. */
abstract class ScreenActivity : Activity() {
    lateinit var host: Host
        private set
    private lateinit var frame: FrameLayout
    private val stack = ArrayList<Screen>()
    private val edges = Rect()
    private var dialog: AlertDialog? = null
    private var backCallback: Any? = null
    private var started = false

    /** Screens and unsent texts of an installation that was erased must not come back, whichever activity kept them. */
    private lateinit var installation: String
    private val changed: () -> Unit = { top.refresh() }
    private val news: () -> Unit = { deliver() }

    protected val top: Screen get() = stack.last()

    /** Whether [screen] is what the user sees now. */
    fun shows(screen: Screen): Boolean = started && top === screen

    /** The screens to begin with, the lowest first. */
    protected abstract fun first(intent: Intent): List<Screen>

    /** Leads to the conversation with a contact, from wherever we are. */
    abstract fun showChat(contact: Long)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        host = Host.of(this)
        installation = Choices.installation(this)
        // Older versions may show the last screen. FLAG_SECURE would also disable intentional screenshots.
        if (Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(false)
        @Suppress("DEPRECATION") // From Android 15 the content always reaches the edges.
        if (Build.VERSION.SDK_INT in 30..34) window.setDecorFitsSystemWindows(false)
        if (Build.VERSION.SDK_INT >= 29) window.isNavigationBarContrastEnforced = false
        frame = FrameLayout(this)
        frame.setOnApplyWindowInsetsListener { _, insets -> keepClearOf(insets); insets }
        setContentView(frame)
        val state = savedInstanceState?.takeIf { it.getString(INSTALLATION) == installation }
        val saved = state?.let { bundles(it) }
        if (saved.isNullOrEmpty()) stack += first(if (savedInstanceState == null) intent else Intent()) else {
            saved.mapTo(stack) { Place.valueOf(it.getString(PLACE)!!).make(this, it) }
            // Still there after a rotation; gone if the system had ended the process meanwhile.
            state.getBundle(DRAFTS)?.let { old ->
                for (key in old.keySet()) Memory.drafts.putIfAbsent(key.toLong(), old.getString(key)!!)
            }
        }
        showTop()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putParcelableArrayList(STACK, stack.mapTo(ArrayList()) { it.save() })
        outState.putString(INSTALLATION, installation)
        outState.putBundle(DRAFTS, draftsToKeep())
    }

    /** The system ends an app that wants to keep too much. The longest texts are left out: they stay only in memory. */
    private fun draftsToKeep() = Bundle().apply {
        var room = DRAFT_ROOM
        for ((contact, text) in Memory.drafts.entries.sortedBy { it.value.length }) {
            room -= text.length
            if (room < 0) return@apply
            putString(contact.toString(), text)
        }
    }

    override fun onStart() {
        super.onStart()
        started = true
        host.observe(changed)
        Memory.listener = news
        deliver()
    }

    override fun onStop() {
        super.onStop()
        started = false
        host.unobserve(changed)
        if (Memory.listener === news) Memory.listener = null
    }

    override fun onDestroy() {
        dialog?.dismiss()
        super.onDestroy()
    }

    // Stack

    fun has(screen: Screen): Boolean = !isDestroyed && stack.any { it === screen || it is HomeScreen && it.contains(screen) }

    fun make(place: Place, args: Bundle = Bundle()): Screen =
        place.make(this, args.apply { putString(PLACE, place.name) })

    fun open(place: Place, args: Bundle = Bundle()) {
        stack += make(place, args)
        showTop()
    }

    /** Closes [screen], which may already have others above it; the last one closes the activity. */
    fun close(screen: Screen = top) {
        if (stack.size == 1) return finish()
        if (stack.remove(screen)) frame.removeView(screen.view)
        showTop()
    }

    fun replace(screen: Screen, place: Place, args: Bundle = Bundle()) {
        if (stack.remove(screen)) frame.removeView(screen.view)
        open(place, args)
    }

    /** Goes back to a screen that is still open below. False if there is none. */
    protected fun backTo(wanted: (Screen) -> Boolean): Boolean {
        val index = stack.indexOfLast(wanted)
        if (index < 0) return false
        // A question belongs to the screen it was asked on; news wait until they are read.
        if (Memory.notice == null) dialog?.dismiss()
        while (stack.lastIndex > index) frame.removeView(stack.removeAt(stack.lastIndex).view)
        showTop()
        return true
    }

    protected fun restart(screens: List<Screen>) {
        frame.removeAllViews()
        stack.clear()
        stack += screens
        showTop()
    }

    private fun showTop() {
        hideKeyboard()
        val view = top.attach(frame, edges)
        for (screen in stack) screen.view?.visibility = if (screen === top) View.VISIBLE else View.GONE
        view.requestApplyInsets()
        backChanged()
        if (started) top.refresh()
    }

    private fun hideKeyboard() {
        val focused = currentFocus ?: return
        focused.clearFocus()
        getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(frame.windowToken, 0)
    }

    // Edges

    private fun keepClearOf(insets: WindowInsets) {
        val now = if (Build.VERSION.SDK_INT >= 30) insets.getInsets(
            WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime(),
        ).let { Rect(it.left, it.top, it.right, it.bottom) }
        // Before Android 11 the system itself keeps the content clear, and nothing is left here.
        else @Suppress("DEPRECATION") Rect(insets.systemWindowInsetLeft, insets.systemWindowInsetTop,
            insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
        edges.set(now)
        for (screen in stack) if (screen.view != null) screen.inset(edges)
    }

    // Back

    /** From Android 13 the system wants to know beforehand whether "back" stays in the app, to show where it leads. */
    fun backChanged() {
        if (Build.VERSION.SDK_INT < 33) return
        val wanted = stack.size > 1 || top.handlesBack
        val old = backCallback as OnBackInvokedCallback?
        if (wanted && old == null) {
            val callback = if (Build.VERSION.SDK_INT >= 34) Peek() else OnBackInvokedCallback(::goBack)
            onBackInvokedDispatcher.registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, callback)
            backCallback = callback
        } else if (!wanted && old != null) {
            onBackInvokedDispatcher.unregisterOnBackInvokedCallback(old)
            backCallback = null
        }
    }

    fun goBack() = if (top.handlesBack) top.back() else close()

    @Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
    @SuppressLint("GestureBackNavigation") // For the versions of Android that do not call the callback above.
    override fun onBackPressed() {
        if (stack.size > 1 || top.handlesBack) goBack() else super.onBackPressed()
    }

    /** The screen shrinks a little while the finger is still deciding. */
    @SuppressLint("NewApi") // Made only from Android 14.
    private inner class Peek : OnBackAnimationCallback {
        override fun onBackProgressed(backEvent: BackEvent) {
            if (!ValueAnimator.areAnimatorsEnabled()) return
            val scale = 1 - backEvent.progress * 0.06f
            top.view?.let { it.scaleX = scale; it.scaleY = scale }
        }
        override fun onBackCancelled() { top.view?.let { it.scaleX = 1f; it.scaleY = 1f } }
        override fun onBackInvoked() { onBackCancelled(); goBack() }
    }

    // Dialogs and short messages

    /** One dialog at a time; it closes with the activity. */
    fun ask(fill: AlertDialog.Builder.() -> Unit): AlertDialog {
        dialog?.dismiss()
        return Question(this).apply(fill).show().also {
            dialog = it
            // The dialog of the system gives its message the typeface of the system.
            it.findViewById<TextView>(android.R.id.message)?.typeface = resources.getFont(R.font.body)
        }
    }

    /** The newest is what matters: it does not wait for the ones before. */
    fun say(text: Int) {
        Memory.said?.cancel()
        Memory.said = Toast.makeText(applicationContext, getText(text), Toast.LENGTH_LONG).also { it.show() }
    }

    private fun deliver() {
        val now = Choices.installation(this)
        if (now != installation) {
            installation = now
            restart(first(Intent()))
        }
        top.refresh()
        val notice = Memory.notice ?: return
        fun read() { Memory.noticeRead(); top.noticeClosed() }
        ask {
            setTitle(notice.title)
            setMessage(notice.text)
            setPositiveButton(R.string.ok) { _, _ -> read() }
            setOnCancelListener { read() }
            if (notice.share != null) setNeutralButton(R.string.share) { _, _ -> read(); Files.share(this@ScreenActivity, notice.share) }
        }
    }

    // Other apps and the system

    /** The answer goes to [Screen.result] of the screen that is then on top. */
    fun start(intent: Intent, request: Int) = tryTo {
        @Suppress("DEPRECATION") // The replacement is part of AndroidX.
        startActivityForResult(intent, request)
    }

    fun start(intent: Intent) = tryTo { startActivity(intent) }

    private fun tryTo(action: () -> Unit) {
        try { action() } catch (_: ActivityNotFoundException) { say(R.string.error_no_app) }
        catch (_: SecurityException) { say(R.string.error_no_app) }
    }

    fun shareText(text: String) = start(Intent.createChooser(
        Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text), null))

    /** [private]: the system does not show the text while it says that something was copied. */
    fun copy(text: String, private: Boolean = false) {
        val clip = ClipData.newPlainText(getString(R.string.app_name), text)
        if (private && Build.VERSION.SDK_INT >= 33)
            clip.description.extras = PersistableBundle().apply { putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true) }
        getSystemService(ClipboardManager::class.java).setPrimaryClip(clip)
        // From Android 13 the system shows what was copied.
        if (Build.VERSION.SDK_INT < 33) say(R.string.copied)
    }

    fun askPermissions(names: List<String>) {
        if (names.isEmpty()) return
        val notice = Build.VERSION.SDK_INT >= 33 && android.Manifest.permission.POST_NOTIFICATIONS in names
        requestPermissions(names.toTypedArray(), if (notice) REQUEST_NOTIFICATIONS else REQUEST_PERMISSIONS)
    }

    private fun explainDenied(notifications: Boolean) {
        ask {
            setTitle(R.string.denied_title)
            setMessage(if (notifications) R.string.permission_notifications else R.string.denied_text)
            setPositiveButton(R.string.open_settings) { _, _ ->
                start(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)))
            }
            setNegativeButton(R.string.not_now, null)
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<String>, grantResults: IntArray) {
        if (!host.participating || (requestCode != REQUEST_PERMISSIONS && requestCode != REQUEST_NOTIFICATIONS)) return
        // Android may return two empty arrays when a prompt was interrupted.
        val notification = requestCode == REQUEST_NOTIFICATIONS
        if (!notification) host.participate(true, host.background)
        val refused = grantResults.isEmpty() || grantResults.any { it != PackageManager.PERMISSION_GRANTED }
        if (refused || host.missingPermissions().isNotEmpty()) explainDenied(notification)
        else if (!notification) askForParticipation()
    }

    @Deprecated("The replacement is part of AndroidX.")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) =
        top.result(requestCode, data.takeIf { resultCode == RESULT_OK })

    private companion object {
        const val PLACE = "place"
        const val STACK = "stack"
        const val DRAFTS = "drafts"
        const val INSTALLATION = "installation"

        /** Characters; the state of all activities of an app has to fit in about a megabyte. */
        const val DRAFT_ROOM = 64_000
        const val REQUEST_PERMISSIONS = 1
        const val REQUEST_NOTIFICATIONS = 2

        @Suppress("DEPRECATION") // The typed variant exists only from Android 13.
        fun bundles(state: Bundle): List<Bundle>? =
            if (Build.VERSION.SDK_INT >= 33) state.getParcelableArrayList(STACK, Bundle::class.java)
            else state.getParcelableArrayList(STACK)
    }
}
