// SPDX-License-Identifier: GPL-3.0-or-later
@file:Suppress("DEPRECATION")
package org.dropnet.demo

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.ImageFormat
import android.graphics.Matrix
import android.graphics.SurfaceTexture
import android.hardware.camera2.*
import android.media.Image
import android.media.ImageReader
import android.net.Uri
import android.provider.Settings
import android.os.*
import android.util.Size
import android.view.*
import android.widget.LinearLayout
import android.widget.Toast
import com.google.zxing.BinaryBitmap
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.ReaderException
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import kotlin.math.abs

class ScanActivity : Activity(), TextureView.SurfaceTextureListener {
    private lateinit var preview: TextureView
    private val main = Handler(Looper.getMainLooper())
    private var decoder: Handler? = null
    private var camera: CameraDevice? = null
    private var session: CameraCaptureSession? = null
    private var reader: ImageReader? = null
    private var surface: Surface? = null
    private var generation = 0
    private var resumed = false
    private var warningUntil = 0L
    private var failed = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setResult(RESULT_CANCELED)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        preview = TextureView(this).apply {
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            surfaceTextureListener = this@ScanActivity
        }
        val controls = Column(this).apply {
            setPadding(dp(20), 0, dp(20), dp(8))
            words(R.string.scan_preview)
            val actions = put(Column(context)).apply { orientation = LinearLayout.HORIZONTAL }
            val back = actions.button(R.string.back, R.style.Action_Quiet) { close(); finish() }
            val paste = actions.button(R.string.paste, R.style.Action_Quiet, R.drawable.ic_paste) {
                pasteCode({ code ->
                    close()
                    setResult(RESULT_OK, Intent().putExtra(EXTRA_TEXT, code).putExtra(PASTED, true))
                    finish()
                }, { Toast.makeText(context, it, Toast.LENGTH_SHORT).show() })
            }
            for (action in listOf(back, paste))
                action.layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        setContentView(Column(this).apply {
            fitsSystemWindows = true
            addView(preview, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
            put(controls)
        })
        if (!permitted()) requestPermissions(arrayOf(Manifest.permission.CAMERA), 1)
    }

    private fun permitted() = checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, permissions, results)
        if (code == 1) {
            if (permitted()) start() else fail(R.string.scan_denied)
        }
    }

    override fun onResume() {
        super.onResume()
        resumed = true
        start()
    }

    override fun onPause() {
        resumed = false
        close()
        super.onPause()
    }

    override fun onSurfaceTextureAvailable(texture: SurfaceTexture, width: Int, height: Int) = start()
    override fun onSurfaceTextureUpdated(texture: SurfaceTexture) = Unit
    override fun onSurfaceTextureSizeChanged(texture: SurfaceTexture, width: Int, height: Int) {
        close()
        start()
    }
    override fun onSurfaceTextureDestroyed(texture: SurfaceTexture): Boolean {
        close()
        return true
    }

    private fun fail(message: Int = R.string.scan_unavailable) {
        close()
        if (failed || isFinishing || isDestroyed) return
        failed = true
        val dialog = AlertDialog.Builder(this).setMessage(message).setPositiveButton(android.R.string.ok, null)
        if (message == R.string.scan_denied) dialog.setNeutralButton(R.string.open_settings) { _, _ ->
            val settings = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null))
            try { startActivity(settings) } catch (_: android.content.ActivityNotFoundException) { }
        }
        dialog.setOnDismissListener { finish() }.show()
    }

    private fun close() {
        generation++
        session?.close()
        session = null
        camera?.close()
        camera = null
        surface?.release()
        surface = null
        val old = reader
        reader = null
        old?.setOnImageAvailableListener(null, null)
        // Let any decode already reading the Y plane finish before closing its reader.
        decoder?.let { handler ->
            handler.post { old?.close() }
            handler.looper.quitSafely()
        }
        decoder = null
    }

    private fun start() {
        if (!resumed || failed || isFinishing || decoder != null || !preview.isAvailable || !permitted()) return
        val token = ++generation
        try {
            val manager = getSystemService(CameraManager::class.java)
            val (id, info) = manager.cameraIdList.map { it to manager.getCameraCharacteristics(it) }
                .sortedByDescending { it.second[CameraCharacteristics.LENS_FACING] == CameraCharacteristics.LENS_FACING_BACK }
                .first { it.second[CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP] != null }
            val sizes = checkNotNull(info[CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP])
            val outputs = sizes.getOutputSizes(SurfaceTexture::class.java).toSet()
            val size = sizes.getOutputSizes(ImageFormat.YUV_420_888).filter { it in outputs }
                .minBy { abs(it.width * it.height - 640 * 480) }
            val texture = checkNotNull(preview.surfaceTexture)
            texture.setDefaultBufferSize(size.width, size.height)
            transform(info, size)
            val screen = Surface(texture).also { surface = it }
            val handler = Handler(HandlerThread("QR").apply { start() }.looper).also { decoder = it }
            val images = ImageReader.newInstance(size.width, size.height, ImageFormat.YUV_420_888, 2).also { reader = it }
            val qr = QRCodeReader()
            images.setOnImageAvailableListener({ source ->
                val text = source.acquireLatestImage()?.use { decode(qr, it) }
                if (text != null) main.post { if (generation == token) found(text) }
            }, handler)
            if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED)
                return fail(R.string.scan_denied)
            manager.openCamera(id, object : CameraDevice.StateCallback() {
                override fun onOpened(device: CameraDevice) {
                    if (generation != token) return device.close()
                    camera = device
                    configure(device, listOf(screen, images.surface), token)
                }
                override fun onError(device: CameraDevice, error: Int) = onDisconnected(device)
                override fun onDisconnected(device: CameraDevice) {
                    device.close()
                    if (generation == token) fail()
                }
            }, main)
        } catch (_: Exception) { fail() }
    }

    private fun configure(device: CameraDevice, targets: List<Surface>, token: Int) {
        try {
            device.createCaptureSession(targets, object : CameraCaptureSession.StateCallback() {
                override fun onConfigured(capture: CameraCaptureSession) {
                    if (token != generation) return capture.close()
                    session = capture
                    try {
                        val request = device.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW)
                        targets.forEach { request.addTarget(it) }
                        capture.setRepeatingRequest(request.build(), null, main)
                    } catch (_: Exception) { fail() }
                }
                override fun onConfigureFailed(capture: CameraCaptureSession) {
                    capture.close()
                    if (token == generation) fail()
                }
            }, main)
        } catch (_: Exception) { fail() }
    }

    /** Undo TextureView stretching, rotate around the centre and fill without changing aspect ratio. */
    private fun transform(info: CameraCharacteristics, size: Size) {
        val front = info[CameraCharacteristics.LENS_FACING] == CameraCharacteristics.LENS_FACING_FRONT
        val display = windowManager.defaultDisplay.rotation * 90
        val rotation = ((info[CameraCharacteristics.SENSOR_ORIENTATION] ?: 0) + (if (front) display else -display) + 360) % 360
        val w = preview.width.toFloat()
        val h = preview.height.toFloat()
        val scale = if (rotation % 180 == 0) maxOf(w / size.width, h / size.height)
            else maxOf(w / size.height, h / size.width)
        preview.setTransform(Matrix().apply {
            postTranslate(-w / 2, -h / 2)
            postScale(size.width * scale / w, size.height * scale / h)
            postRotate(rotation.toFloat())
            if (front) postScale(-1f, 1f)
            postTranslate(w / 2, h / 2)
        })
    }

    private fun decode(qr: QRCodeReader, image: Image): String? {
        val y = image.planes[0]
        val w = image.width
        val h = image.height
        val bytes = ByteArray(w * h)
        val buffer = y.buffer
        for (row in 0 until h) {
            buffer.position(row * y.rowStride)
            buffer.get(bytes, row * w, w)
        }
        return decodeQr(qr, bytes, w, h)
    }

    private fun found(text: String) {
        if (isContactCode(text)) {
            close()
            setResult(RESULT_OK, Intent().putExtra(EXTRA_TEXT, text))
            finish()
        } else if (SystemClock.elapsedRealtime() >= warningUntil) {
            warningUntil = SystemClock.elapsedRealtime() + 3000
            Toast.makeText(this, R.string.scan_not_contact, Toast.LENGTH_SHORT).show()
        }
    }

    companion object {
        const val EXTRA_TEXT = "org.dropnet.demo.SCANNED_TEXT"
        const val PASTED = "org.dropnet.demo.PASTED"
    }
}

internal fun isContactCode(text: String) = text.startsWith("dropnet:")

internal fun decodeQr(qr: QRCodeReader, bytes: ByteArray, width: Int, height: Int): String? {
    val source = PlanarYUVLuminanceSource(bytes, width, height, 0, 0, width, height, false)
    return try { qr.decode(BinaryBitmap(HybridBinarizer(source))).text }
    catch (_: ReaderException) { null } finally { qr.reset() }
}
