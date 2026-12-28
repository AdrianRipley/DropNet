// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.annotation.SuppressLint
import android.app.AlertDialog
import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.drawable.Drawable
import android.os.Build
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.TextPaint
import android.text.style.MetricAffectingSpan
import android.text.style.RelativeSizeSpan
import android.text.style.ReplacementSpan
import android.text.style.TextAppearanceSpan
import android.util.AttributeSet
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.CompoundButton
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.ScrollView
import android.widget.Space
import android.widget.Switch
import android.widget.TextView
import kotlin.math.max
import kotlin.math.roundToInt

fun Context.dp(value: Int): Int = (value * resources.displayMetrics.density + 0.5f).toInt()

/** Lines longer than this are tiring to read on a tablet. */
private const val MAX_WIDTH_DP = 640

/** Keeps the content in the middle of a wide window; the sides still scroll. */
private fun View.limitWidth(widthSpec: Int, margin: Int) {
    val side = margin + max(0, (View.MeasureSpec.getSize(widthSpec) - context.dp(MAX_WIDTH_DP)) / 2)
    if (paddingLeft != side) setPadding(side, paddingTop, side, paddingBottom)
}

@SuppressLint("ViewConstructor")
class WideScroll(context: Context) : ScrollView(context) {
    init {
        clipToPadding = false
        scrollBarStyle = SCROLLBARS_OUTSIDE_OVERLAY
        isFillViewport = true
        // With a keyboard the system would lay its colour over the whole page and its words.
        defaultFocusHighlightEnabled = false
    }
    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        limitWidth(widthMeasureSpec, context.dp(20))
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
    }
}

@SuppressLint("ViewConstructor")
class WideList(context: Context) : ListView(context) {
    init {
        clipToPadding = false
        scrollBarStyle = SCROLLBARS_OUTSIDE_OVERLAY
        divider = null
        setSelector(R.drawable.pressable)
        defaultFocusHighlightEnabled = false // The row has its own sign.
        setHeaderDividersEnabled(false)
    }

    /** What is inside keeps its words. The frame itself has none, and Android 10 would present it as a row without a name. */
    override fun addHeaderView(v: View, data: Any?, isSelectable: Boolean) {
        v.importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        super.addHeaderView(v, data, isSelectable)
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        limitWidth(widthMeasureSpec, 0)
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
    }
}

/** For the parts above and below a list, to stay in line with it. */
class WideFrame(context: Context, attrs: AttributeSet? = null) : FrameLayout(context, attrs) {
    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        limitWidth(widthMeasureSpec, 0)
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
    }
}

/** Title of a screen, with the way back and a few buttons. */
@SuppressLint("ViewConstructor")
class Bar(private val ui: ScreenActivity, name: CharSequence, back: Boolean) : LinearLayout(ui) {
    val title = TextView(ui, null, 0, 0).apply {
        setTextAppearance(if (back) R.style.Words_Title else R.style.Words_Large)
        text = name
        maxLines = 2
        heading(this)
    }

    init {
        gravity = Gravity.CENTER_VERTICAL
        minimumHeight = ui.dp(if (back) 56 else 64)
        setPadding(ui.dp(if (back) 4 else 20), ui.dp(4), ui.dp(4), ui.dp(4))
        if (back) button(R.drawable.ic_back, R.string.back) { ui.goBack() }
        addView(title, LayoutParams(0, WRAP_CONTENT, 1f).apply { marginStart = if (back) ui.dp(4) else 0 })
    }

    fun button(icon: Int, label: Int, click: () -> Unit) = ImageButton(ui, null, 0, R.style.IconButton).apply {
        setImageResource(icon)
        contentDescription = ui.getString(label)
        tooltipText = contentDescription
        setOnClickListener { click() }
        this@Bar.addView(this, LayoutParams(ui.dp(48), ui.dp(48)))
    }
}

fun heading(view: View) { if (Build.VERSION.SDK_INT >= 28) view.isAccessibilityHeading = true }

/** [bar] above, [body] in the rest, [footer] at the lower edge. */
fun stacked(bar: Bar, body: View, footer: View? = null): View = LinearLayout(bar.context).apply {
    orientation = LinearLayout.VERTICAL
    if (Build.VERSION.SDK_INT >= 28) accessibilityPaneTitle = bar.title.text
    addView(bar, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
    addView(body, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
    footer?.let { addView(it, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT)) }
}

/** Words in another typeface, also before Android 9. */
private class Face(private val face: Typeface) : MetricAffectingSpan() {
    override fun updateMeasureState(paint: TextPaint) { paint.typeface = face }
    override fun updateDrawState(paint: TextPaint) { paint.typeface = face }
}

/** A sign as tall as a line of a state, in the colour of the words and growing with them. */
private class SignSpan(private val sign: Drawable) : ReplacementSpan() {
    private fun size(paint: Paint) = (paint.textSize * 18 / 14).roundToInt()

    override fun getSize(paint: Paint, text: CharSequence?, start: Int, end: Int, metrics: Paint.FontMetricsInt?): Int {
        val size = size(paint)
        if (metrics != null) {
            paint.getFontMetricsInt(metrics)
            val more = max(0, size - (metrics.descent - metrics.ascent) + 1) / 2
            metrics.ascent -= more
            metrics.descent += more
            metrics.top = minOf(metrics.top, metrics.ascent)
            metrics.bottom = max(metrics.bottom, metrics.descent)
        }
        return size
    }

    override fun draw(canvas: Canvas, text: CharSequence?, start: Int, end: Int, x: Float, top: Int, y: Int, bottom: Int, paint: Paint) {
        val size = size(paint)
        val metrics = paint.fontMetrics
        canvas.save()
        canvas.translate(x, y + (metrics.ascent + metrics.descent - size) / 2)
        sign.setBounds(0, 0, size, size)
        sign.setTint(paint.color)
        sign.draw(canvas)
        canvas.restore()
    }
}

/** What became of a message or how sure a contact is: a sign and its words, never apart; before them, if any, the time. */
fun Context.state(sign: Int, words: CharSequence, time: CharSequence? = null): CharSequence = SpannableStringBuilder().apply {
    if (time != null) {
        append(time).append("\u00A0· ")
        setSpan(RelativeSizeSpan(13f / 14), 0, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        setSpan(TextAppearanceSpan(null, 0, 0, getColorStateList(R.color.row_detail), null), 0, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        setSpan(Face(resources.getFont(R.font.figures)), 0, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
    }
    val start = length
    // No line ends between the sign and its words, nor inside the count that may follow them.
    val name = words.toString().substringBefore(" · ")
    append("\u00A0\u00A0").append(name).append(words.substring(name.length).replace(' ', '\u00A0').replaceFirst("·\u00A0", "· "))
    setSpan(SignSpan(getDrawable(sign)!!.mutate()), start, start + 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
}

/** A title and, below, what it means: one view, so that a screen reader says both together. */
fun Context.titled(title: CharSequence, detail: CharSequence?): CharSequence =
    if (detail.isNullOrEmpty()) title else SpannableStringBuilder(title).append('\n').apply {
        val start = length
        setSpan(Face(resources.getFont(R.font.title)), 0, start, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        append(detail)
        setSpan(RelativeSizeSpan(15f / 17), start, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        val ink = TextAppearanceSpan(null, 0, 0, getColorStateList(R.color.row_detail), null)
        setSpan(ink, start, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
    }

/** The pieces most screens are made of, one below the other. */
@SuppressLint("ViewConstructor")
class Column(context: Context) : LinearLayout(context) {
    init { orientation = VERTICAL }

    fun <V : View> put(view: V, above: Int = 0): V {
        addView(view, LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = context.dp(above) })
        return view
    }

    fun words(text: CharSequence?, style: Int = R.style.Words, above: Int = 8): TextView = put(TextView(context).apply {
        setTextAppearance(style)
        this.text = text
    }, above)

    fun words(text: Int, style: Int = R.style.Words, above: Int = 8): TextView = words(context.getText(text), style, above)

    fun section(text: Int, above: Int = 28): TextView = words(text, R.style.Words_Section, above).also(::heading)

    fun space(height: Int) = put(Space(context).apply { minimumHeight = context.dp(height) })

    fun button(label: Int, style: Int = R.style.Action, icon: Int = 0, above: Int = 12, click: () -> Unit): Button =
        put(Button(context, null, 0, style).apply {
            setText(label)
            setCompoundDrawablesRelativeWithIntrinsicBounds(icon, 0, 0, 0)
            setOnClickListener { click() }
        }, above)

    /** A sentence with a sign in front. */
    fun point(icon: Int, text: CharSequence, style: Int = R.style.Words, above: Int = 12): TextView =
        words(text, style, above).apply {
            sign(icon, R.color.rain_link)
            gravity = Gravity.CENTER_VERTICAL
            minimumHeight = context.dp(28)
        }

    /** Something to tap that leads elsewhere or does something. */
    fun row(icon: Int, title: Int, detail: Int = 0, color: Int = R.color.icon_button, click: () -> Unit): TextView =
        words(context.titled(context.getText(title), if (detail == 0) null else context.getText(detail)), above = 0).apply {
            sign(icon, color)
            if (color != R.color.icon_button) setTextColor(context.getColorStateList(color))
            minimumHeight = context.dp(56)
            pressable()
            setOnClickListener { click() }
        }

    @SuppressLint("UseSwitchCompatOrMaterialCode") // They are part of AndroidX and Material.
    fun switch(title: Int, detail: Int, change: (Boolean) -> Unit): Switch = put(Switch(context).apply {
        setTextAppearance(R.style.Words)
        text = context.titled(context.getText(title), context.getText(detail))
        setTrackResource(R.drawable.switch_track)
        setThumbResource(R.drawable.switch_thumb)
        switchMinWidth = context.dp(52)
        switchPadding = context.dp(16)
        minimumHeight = context.dp(56)
        pressable()
        setOnCheckedChangeListener { view, on -> if (view.tag == null) change(on) }
    })

    private fun TextView.pressable() {
        gravity = Gravity.CENTER_VERTICAL
        setPaddingRelative(0, context.dp(10), 0, context.dp(10))
        setBackgroundResource(R.drawable.pressable)
    }
}

/** Shows a value that did not come from the finger of the user. */
fun CompoundButton.show(on: Boolean) {
    tag = this
    isChecked = on
    tag = null
}

/** A small picture before the text; the text says the same, so it needs no description. */
fun TextView.sign(icon: Int, color: Int, gap: Int = 16) {
    setCompoundDrawablesRelativeWithIntrinsicBounds(icon, 0, 0, 0)
    compoundDrawablePadding = context.dp(gap)
    compoundDrawableTintList = context.getColorStateList(color)
}

/** The state of the network, or something that keeps it from working together with the button that helps. */
@SuppressLint("ViewConstructor")
class StatusLine(context: Context) : LinearLayout(context) {
    private val words = TextView(context)
    private val button = Button(context, null, 0, R.style.Action_Notice)

    init {
        addView(words)
        addView(button)
        words.accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_POLITE
    }

    /** With large letters or many words the button does not fit beside the text. */
    private fun arrange(below: Boolean) {
        orientation = if (below) VERTICAL else HORIZONTAL
        gravity = if (below) Gravity.START else Gravity.CENTER_VERTICAL
        words.layoutParams = if (below) LayoutParams(MATCH_PARENT, WRAP_CONTENT) else LayoutParams(0, WRAP_CONTENT, 1f)
        button.layoutParams = LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply {
            if (below) topMargin = context.dp(8) else marginStart = context.dp(12)
        }
    }

    fun show(status: Status) {
        val problem = status.problem
        arrange(resources.configuration.fontScale > 1.3f || status.text.length > 70)
        words.setTextAppearance(if (problem) R.style.Words_Warning else R.style.Words_Soft)
        words.sign(status.icon, if (problem) R.color.rain_on_notice else R.color.rain_link, if (problem) 12 else 16)
        words.gravity = Gravity.CENTER_VERTICAL
        if (words.text.toString() != status.text) words.text = status.text
        button.visibility = if (status.action == 0) GONE else VISIBLE
        if (status.action != 0) button.setText(status.action)
        button.setOnClickListener { status.fix() }
        background = if (problem) context.getDrawable(R.drawable.panel_warning) else null
        val side = context.dp(if (problem) 14 else 0)
        setPadding(side, context.dp(10), side, context.dp(10))
    }
}

/** A page that scrolls as a whole. */
fun Context.page(fill: Column.() -> Unit): WideScroll = WideScroll(this).apply {
    id = R.id.page
    setPadding(0, 0, 0, dp(24))
    addView(Column(context).apply(fill))
}

/** The title of the system shortens a long question with large letters: this one always shows all of it. */
class Question(context: Context) : AlertDialog.Builder(context) {
    private var title: CharSequence = ""

    override fun setTitle(title: Int): AlertDialog.Builder = setTitle(context.getText(title))

    override fun setTitle(title: CharSequence): AlertDialog.Builder {
        this.title = title
        return setCustomTitle(TextView(context).apply {
            setTextAppearance(R.style.Words_Question)
            text = title
            setPadding(context.dp(24), context.dp(20), context.dp(24), 0)
            heading(this)
        })
    }

    override fun create(): AlertDialog = super.create().also { it.window?.setTitle(title) }
}
