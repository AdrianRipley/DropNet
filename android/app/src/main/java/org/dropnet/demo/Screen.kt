// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Intent
import android.graphics.Rect
import android.os.Build
import android.os.Bundle
import android.os.Parcelable
import android.util.SparseArray
import android.view.View
import android.view.ViewGroup
import org.dropnet.core.NodeApi

/** Names of the screens in the saved state. */
enum class Place(val make: (ScreenActivity, Bundle) -> Screen) {
    WELCOME(::WelcomeScreen), HOME(::HomeScreen), CHAT(::ChatScreen), CONTACT(::ContactScreen), ADD(::AddScreen),
    MY_CODE(::MyCodeScreen), PICK(::PickScreen), IDENTITY(::IdentityScreen), REPORT(::ReportScreen),
    ERASE(::EraseScreen), HOW(::HowScreen), ABOUT(::AboutScreen), LICENCE(::LicenceScreen), IMPORT(::ImportScreen),
}

/**
 * One screen of the stack in [ScreenActivity]. [args] says what it shows and is saved with it, so whatever must
 * survive a rotation goes there. The view is made once and only hidden while other screens are above it.
 */
abstract class Screen(protected val ui: ScreenActivity, val args: Bundle) {
    var view: View? = null
        private set
    private var pending: SparseArray<Parcelable>? = args.views()
    private var loading = false
    private var again = false

    protected abstract fun create(): View

    /** Asks for the data again and shows it. Called when the screen appears and whenever something has changed. */
    abstract fun refresh()

    /** Whether [back] has something to do before the screen is closed. */
    open val handlesBack: Boolean get() = false
    open fun back() = Unit

    /** Answer of an activity started with [ScreenActivity.start]; [data] is null if the user gave up. */
    open fun result(request: Int, data: Intent?) = Unit
    open fun permissionsAnswered(denied: List<String>) = ui.explainDenied(denied)
    open fun noticeClosed() = Unit

    /** The part at the lower edge: its background goes on under the system bar. Null: the whole view stays above it. */
    protected open val lowerEdge: View? = null
    private var lowerPadding = 0

    fun attach(parent: ViewGroup, edges: Rect): View = view ?: create().also {
        view = it
        // The state of the views is saved here, not by the activity: it can only be restored once the data is shown.
        it.isSaveFromParentEnabled = false
        lowerPadding = lowerEdge?.paddingBottom ?: 0
        parent.addView(it, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        inset(edges)
    }

    /** Before the view exists there is nothing to do: [attach] calls this again. */
    open fun inset(edges: Rect) {
        val view = view ?: return
        val lower = lowerEdge
        view.setPadding(edges.left, edges.top, edges.right, if (lower == null) edges.bottom else 0)
        lower?.setPadding(lower.paddingLeft, lower.paddingTop, lower.paddingRight, lowerPadding + edges.bottom)
    }

    open fun save(): Bundle {
        val states = pending ?: view?.let { v -> SparseArray<Parcelable>().also(v::saveHierarchyState) }
        if (states != null) args.putSparseParcelableArray(VIEWS, states)
        return args
    }

    /** To be called after the first data is on the screen: scroll positions and fields come back. */
    protected fun shown() {
        pending?.let { view?.restoreHierarchyState(it) }
        pending = null
    }

    /** [ScreenActivity.host] on the node's thread and back, unless the screen is gone by then. */
    protected fun <T> ask(work: (NodeApi) -> T, done: (T) -> Unit) = ui.host.ask(work) { answer ->
        if (ui.has(this)) answer.fold(done) { ui.say(R.string.error_node) }
    }

    /** For [refresh]: changes that arrive while the data is being read lead to one more reading, not to many. */
    protected fun <T> load(work: (NodeApi) -> T, show: (T) -> Unit) {
        if (loading) { again = true; return }
        loading = true
        ui.host.ask(work) { answer ->
            loading = false
            if (ui.has(this)) {
                answer.fold({ show(it); shown() }) { ui.say(R.string.error_node) }
                if (again) { again = false; load(work, show) }
            }
        }
    }

    protected fun text(id: Int, vararg values: Any): String = ui.getString(id, *values)

    private companion object {
        const val VIEWS = "views"

        @Suppress("DEPRECATION") // The typed variant exists only from Android 13.
        fun Bundle.views(): SparseArray<Parcelable>? =
            if (Build.VERSION.SDK_INT >= 33) getSparseParcelableArray(VIEWS, Parcelable::class.java)
            else getSparseParcelableArray(VIEWS)
    }
}
