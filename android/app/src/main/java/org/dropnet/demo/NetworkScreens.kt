// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.text.format.DateUtils
import android.text.format.Formatter
import android.view.View
import android.widget.Button
import android.widget.CheckBox
import android.widget.ImageView
import android.widget.Switch
import android.widget.TextView
import org.dropnet.core.MessageState
import org.dropnet.core.Overview

/** Taking part, what this phone carries, files and everything that is rarely needed. */
class NetworkTab(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private lateinit var page: WideScroll
    private val status = StatusLine(ui)
    private val clock = StatusLine(ui)
    private lateinit var taking: Switch
    private lateinit var background: Switch
    private lateinit var restart: Switch
    private lateinit var receipts: Switch
    private lateinit var met: TextView
    private lateinit var carried: TextView
    private lateinit var waiting: TextView
    private lateinit var travelling: TextView
    private lateinit var space: TextView
    private lateinit var held: TextView
    private lateinit var import: View
    private lateinit var export: View
    override val lowerEdge: View get() = page

    override fun create(): View {
        page = ui.page {
            put(status)
            put(clock, 8).visibility = View.GONE
            taking = switch(R.string.take_part, R.string.take_part_detail) { on ->
                ui.host.participate(on, ui.host.background)
                if (on) ui.askForParticipation()
                refresh()
            }
            this@NetworkTab.background = switch(R.string.background, R.string.background_detail) { on ->
                ui.host.participate(ui.host.participating, on)
                if (on) ui.askForParticipation()
                refresh()
            }
            restart = switch(R.string.autostart, R.string.autostart_detail) { on -> ui.host.autostart = on; refresh() }

            section(R.string.now_title)
            met = point(R.drawable.ic_network, "")
            carried = point(R.drawable.ic_envelope, "")
            waiting = point(R.drawable.ic_clock, "")
            travelling = point(R.drawable.ic_send, "")
            space = point(R.drawable.ic_phone, "")
            held = point(R.drawable.ic_lock, "")

            section(R.string.files_title)
            words(R.string.files_text, R.style.Words_Soft)
            import = row(R.drawable.ic_import, R.string.import_row, R.string.import_detail) { ui.start(Files.choose(), IMPORT) }
            export = row(R.drawable.ic_export, R.string.export_row, R.string.export_detail) { ui.start(Files.create(), EXPORT) }

            section(R.string.more_title)
            receipts = switch(R.string.receipts, R.string.receipts_detail) { on -> ask({ it.receipts = on }) { refresh() } }
            ShareApp.intent(ui)?.let { send -> row(R.drawable.ic_share, R.string.share_app, R.string.share_app_detail) { ui.start(send) } }
            row(R.drawable.ic_info, R.string.how_title, R.string.how_detail) { ui.open(Place.HOW) }
            row(R.drawable.ic_report, R.string.report_title, R.string.report_detail) { ui.open(Place.REPORT) }
            row(R.drawable.ic_verified, R.string.about_title, R.string.about_detail) { ui.open(Place.ABOUT) }
            row(R.drawable.ic_trash, R.string.erase_title, R.string.erase_detail, R.color.alert_text) { ui.open(Place.ERASE) }
        }
        return stacked(Bar(ui, ui.getText(R.string.tab_network), false), page)
    }

    override fun refresh() {
        val host = ui.host
        taking.show(host.participating)
        background.show(host.background)
        background.isEnabled = host.participating
        restart.show(host.autostart)
        restart.isEnabled = host.participating && host.background
        for (file in listOf(import, export)) file.isEnabled = !Memory.busy
        load({ it.overview() to it.receipts }) { (overview, confirms) -> receipts.show(confirms); show(overview) }
    }

    private fun show(overview: Overview) {
        val numbers = ui.resources
        status.show(Status.of(ui, overview))
        Status.clock(ui, overview).let { clock.visibility = if (it == null) View.GONE else View.VISIBLE; it?.let(clock::show) }
        val last = overview.lastEncounter
        val alone = overview.encounters == 0
        // As long as something is missing on this phone, the line above says what.
        val check = alone && ui.host.participating && ui.host.radio == Host.Radio.ON
        met.text = ui.titled(
            if (alone) text(R.string.met_none) else numbers.getQuantityString(R.plurals.met, overview.encounters, overview.encounters),
            listOfNotNull(last?.let { text(R.string.met_last, DateUtils.getRelativeTimeSpanString(it, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS)) },
                if (check) text(R.string.met_none_check) else null).joinToString("\n").ifEmpty { null })
        carried.text = numbers.getQuantityString(R.plurals.carried, overview.carried, overview.carried)
        waiting.text = numbers.getQuantityString(R.plurals.waiting_count, overview.waiting, overview.waiting)
        travelling.text = numbers.getQuantityString(R.plurals.travelling, overview.travelling, overview.travelling)
        space.text = text(R.string.space_used, Formatter.formatShortFileSize(ui, overview.bytes))
        held.visibility = if (overview.heldBack == 0) View.GONE else View.VISIBLE
        held.text = numbers.getQuantityString(R.plurals.held_back, overview.heldBack, overview.heldBack)
    }

    override fun result(request: Int, data: Intent?) {
        val uri = data?.data ?: return
        if (request == IMPORT) Files.import(ui, uri) else if (request == EXPORT) Files.export(ui, uri)
    }

    private companion object { const val IMPORT = 20; const val EXPORT = 21 }
}

/** The optional notice is useful in background mode, once the radio can run. */
internal fun participationPermissions(on: Boolean, background: Boolean, radio: List<String>, notice: String?) = when {
    !on -> emptyList()
    radio.isNotEmpty() -> radio
    background && notice != null -> listOf(notice)
    else -> emptyList()
}

internal fun ScreenActivity.askForParticipation() {
    val notice = if (Build.VERSION.SDK_INT >= 33 && !Choices.askedNotifications(this) &&
        checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
        Manifest.permission.POST_NOTIFICATIONS else null
    val names = participationPermissions(host.participating, host.background, host.missingPermissions(), notice)
    if (notice != null && notice in names) Choices.setAskedNotifications(this)
    askPermissions(names)
}

/** No permission prompt or participation until the person chooses a mode. */
class WelcomeScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private lateinit var page: WideScroll
    override val lowerEdge: View get() = page

    override fun create(): View {
        page = ui.page {
            if (ui.resources.configuration.screenHeightDp > 480) put(ImageView(ui).apply { setImageResource(R.drawable.journey) }, 8)
            point(R.drawable.ic_lock, ui.getText(R.string.welcome_1))
            point(R.drawable.ic_emergency, ui.getText(R.string.welcome_2))
            point(R.drawable.ic_bluetooth, ui.getText(R.string.permission_bluetooth))
            if (Build.VERSION.SDK_INT < 31) point(R.drawable.ic_place, ui.getText(R.string.permission_location))
            point(R.drawable.ic_bell, ui.getText(R.string.welcome_3))
            words(R.string.permissions_later, R.style.Words_Soft, 12)
            button(R.string.only_open, above = 16) { choose(true, false) }
            button(R.string.also_background, R.style.Action_Quiet) { choose(true, true) }
            button(R.string.not_now, R.style.Action_Quiet) { choose(false, false) }
        }
        return stacked(Bar(ui, ui.getText(R.string.welcome_title), false), page)
    }

    override fun refresh() = shown()

    private fun choose(on: Boolean, background: Boolean) {
        ui.host.participate(on, background)
        Choices.setWelcomed(ui)
        ui.close(this)
        if (on) ui.askForParticipation()
    }
}

/** The network and the states of a message, explained once more for whoever wants to read about them. */
class HowScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private lateinit var page: WideScroll
    override val lowerEdge: View get() = page

    override fun create(): View {
        page = ui.page {
            put(ImageView(ui).apply { setImageResource(R.drawable.journey) }, 8)
            for (text in listOf(R.string.how_1, R.string.how_2, R.string.how_3)) words(text, above = 16)
            section(R.string.how_states)
            for (state in MessageState.entries) if (state != MessageState.RECEIVED)
                words(ui.titled(ui.getText(Words.stateName(state)), ui.getText(Words.stateMeaning(state))), above = 12)
            section(R.string.limits_title)
            for ((icon, text) in listOf(R.drawable.ic_info to R.string.limits_1, R.drawable.ic_emergency to R.string.limits_2,
                R.drawable.ic_clock to R.string.limits_3, R.drawable.ic_phone to R.string.limits_4)) point(icon, ui.getText(text))
        }
        return stacked(Bar(ui, ui.getText(R.string.how_title), true), page)
    }

    override fun refresh() = shown()
}

/** The report is shown as it is before it can be passed on. */
class ReportScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private lateinit var page: WideScroll
    private lateinit var report: TextView
    private lateinit var share: Button
    private lateinit var copy: Button
    private var asked = false
    override val lowerEdge: View get() = page

    override fun create(): View {
        page = ui.page {
            words(R.string.report_text)
            report = words(R.string.report_loading, R.style.Words_Soft, 20).apply {
                typeface = resources.getFont(R.font.figures)
                setTextIsSelectable(true)
                setBackgroundResource(R.drawable.panel)
                highlightColor = ui.getColor(R.color.rain_canvas)
                setPadding(ui.dp(16), ui.dp(12), ui.dp(16), ui.dp(12))
            }
            share = button(R.string.report_share, icon = R.drawable.ic_share, above = 16) { ui.shareText(report.text.toString()) }
            copy = button(R.string.copy, R.style.Action_Quiet, R.drawable.ic_copy) { ui.copy(report.text.toString()) }
        }
        return stacked(Bar(ui, ui.getText(R.string.report_title), true), page)
    }

    /** Asked once: what is shared is what was read. */
    override fun refresh() {
        if (asked) return
        asked = true
        share.isEnabled = false
        copy.isEnabled = false
        ui.host.report { text ->
            if (!ui.has(this)) return@report
            report.text = text
            share.isEnabled = true
            copy.isEnabled = true
            shown()
        }
    }
}

/** Erasing takes a page of its own, a tick and a button: it cannot happen by mistake. */
class EraseScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private lateinit var page: WideScroll
    private lateinit var understood: CheckBox
    private lateinit var erase: Button
    private var erasing = false
    override val lowerEdge: View get() = page

    override fun create(): View {
        page = ui.page {
            words(R.string.erase_what)
            for ((icon, text) in listOf(R.drawable.ic_chats to R.string.erase_1, R.drawable.ic_contacts to R.string.erase_2,
                R.drawable.ic_lock to R.string.erase_3, R.drawable.ic_envelope to R.string.erase_4)) point(icon, ui.getText(text))
            words(R.string.erase_after, above = 20)
            understood = put(CheckBox(ui).apply {
                id = R.id.understood
                buttonTintList = ui.getColorStateList(R.color.icon_button)
                setBackgroundResource(R.drawable.pressable)
                setTextAppearance(R.style.Words)
                setText(R.string.erase_understood)
                minimumHeight = ui.dp(56)
                setOnCheckedChangeListener { _, _ -> refresh() }
            }, 20)
            erase = button(R.string.erase_button, R.style.Action_Danger, R.drawable.ic_trash, 16) { erase() }
        }
        return stacked(Bar(ui, ui.getText(R.string.erase_title), true), page)
    }

    override fun refresh() {
        erase.isEnabled = understood.isChecked && !erasing
        understood.isEnabled = !erasing
    }

    private fun erase() {
        erasing = true
        refresh()
        val context = ui.applicationContext
        val failed = Notice(text(R.string.erase_failed_title), text(R.string.erase_failed))
        ui.host.eraseEverything { done ->
            erasing = false
            if (ui.has(this)) refresh()
            if (done) {
                Memory.clear()
                Choices.clear(context)
                Memory.listener?.invoke()
            } else Memory.tell(failed)
        }
    }
}

class AboutScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private lateinit var page: WideScroll
    override val lowerEdge: View get() = page

    override fun create(): View {
        page = ui.page {
            val version = ui.packageManager.getPackageInfo(ui.packageName, 0).versionName.orEmpty()
            words(text(R.string.about_version, version), R.style.Words_Title)
            words(R.string.about_text)
            section(R.string.licences_title)
            row(R.drawable.ic_report, R.string.licence_dropnet, R.string.licence_dropnet_detail) { open("LICENSE", R.string.licence_dropnet) }
            row(R.drawable.ic_report, R.string.licence_bouncy, R.string.licence_bouncy_detail) { open("BouncyCastle-LICENSE.txt", R.string.licence_bouncy) }
            row(R.drawable.ic_report, R.string.licence_zxing, R.string.licence_zxing_detail) { open("Apache-2.0.txt", R.string.licence_zxing) }
            row(R.drawable.ic_report, R.string.licence_kotlin, R.string.licence_kotlin_detail) { open("Apache-2.0.txt", R.string.licence_kotlin) }
            row(R.drawable.ic_report, R.string.licence_rethink, R.string.licence_font_detail) { open("OFL-RethinkSans.txt", R.string.licence_rethink) }
            row(R.drawable.ic_report, R.string.licence_spline, R.string.licence_font_detail) { open("OFL-SplineSansMono.txt", R.string.licence_spline) }
        }
        return stacked(Bar(ui, ui.getText(R.string.about_title), true), page)
    }

    private fun open(file: String, title: Int) = ui.open(Place.LICENCE, LicenceScreen.args(file, text(title)))
    override fun refresh() = shown()
}

/** The text of a licence as it came with the software, not translated. */
class LicenceScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private lateinit var page: WideScroll
    private lateinit var licence: TextView
    override val lowerEdge: View get() = page

    override fun create(): View {
        page = ui.page { licence = words("", R.style.Words_Soft) }
        val assets = ui.applicationContext.assets
        val file = args.getString(FILE)!!
        Aside.run({ assets.open(file).use { it.readBytes().toString(Charsets.UTF_8) } }) { text -> licence.text = text; shown() }
        return stacked(Bar(ui, args.getString(TITLE).orEmpty(), true), page)
    }

    override fun refresh() = Unit

    companion object {
        private const val FILE = "file"
        private const val TITLE = "title"
        fun args(file: String, title: String) = Bundle().apply { putString(FILE, file); putString(TITLE, title) }
    }
}

/** A .dropnet file from another app: what it is, and a question before anything is read. */
class ImportScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private lateinit var page: WideScroll
    private lateinit var go: Button
    override val lowerEdge: View get() = page
    @Suppress("DEPRECATION") // The typed variant exists only from Android 13.
    private val file: Uri? =
        if (Build.VERSION.SDK_INT >= 33) args.getParcelable(FILE, Uri::class.java) else args.getParcelable(FILE)

    override fun create(): View {
        page = ui.page {
            words(if (file == null) R.string.import_nothing else R.string.import_question)
            go = button(R.string.import_button, icon = R.drawable.ic_import, above = 24) { file?.let { Files.import(ui, it) } }
            go.visibility = if (file == null) View.GONE else View.VISIBLE
            button(if (file == null) R.string.close else R.string.not_now, R.style.Action_Quiet) { ui.close(this@ImportScreen) }
        }
        return stacked(Bar(ui, ui.getText(R.string.import_title), true), page)
    }

    override fun refresh() {
        go.isEnabled = !Memory.busy
        go.setText(if (Memory.busy) R.string.import_running else R.string.import_button)
        shown()
    }

    override fun noticeClosed() = ui.close(this)

    companion object {
        private const val FILE = "file"
        fun args(file: Uri) = Bundle().apply { putParcelable(FILE, file) }
    }
}
