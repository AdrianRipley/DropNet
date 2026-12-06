// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo.observability

import android.app.Application
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Log
import com.google.gson.Gson
import com.google.gson.GsonBuilder
import java.io.OutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference
import java.util.UUID

/**
 * DropNet Observability - Android metrics, logging, and health monitoring.
 *
 * Provides Prometheus metrics export, structured logging with correlation IDs,
 * battery/network/BLE state metrics, and crash reporting hooks.
 */
object Observability {

    private const val TAG = "DropNetObservability"
    private const val METRICS_EXPORT_INTERVAL_MS = 30000L // 30 seconds
    private const val HEALTH_CHECK_INTERVAL_MS = 60000L // 1 minute

    // Metrics storage
    private val counters = ConcurrentHashMap<String, AtomicLong>()
    private val gauges = ConcurrentHashMap<String, AtomicReference<Double>>()
    private val histograms = ConcurrentHashMap<String, MutableList<Double>>()
    private val histogramLock = Any()

    // Correlation ID for request tracing
    private val correlationId = AtomicReference<String>(generateCorrelationId())

    // Background executors
    private val metricsExecutor: ScheduledExecutorService = Executors.newSingleThreadScheduledExecutor()
    private val healthExecutor: ScheduledExecutorService = Executors.newSingleThreadScheduledExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())

    // Application context
    private var applicationContext: Context? = null
    private var metricsEndpoint: String? = null
    private var isInitialized = false
    private var exportEnabled = true

    // Gson for JSON serialization
    private val gson = GsonBuilder().setPrettyPrinting().create()

    // Battery/Network monitoring
    private var batteryLevel = -1
    private var networkType = 0 // 0=none, 1=wifi, 2=cellular, 3=ble
    private var bleState = 0 // 0=off, 1=on, 2=scanning, 3=advertising, 4=connected

    /**
     * Initialize observability with application context.
     *
     * @param context Application context
     * @param metricsExportUrl Optional Prometheus pushgateway URL (e.g., "http://localhost:9091/metrics/job/dropnet")
     */
    fun initialize(context: Context, metricsExportUrl: String? = null) {
        if (isInitialized) {
            Log.w(TAG, "Observability already initialized")
            return
        }

        applicationContext = context.applicationContext
        metricsEndpoint = metricsExportUrl
        isInitialized = true

        // Start periodic metrics export
        if (exportEnabled && metricsExportUrl != null) {
            metricsExecutor.scheduleAtFixedRate(
                ::exportMetrics,
                METRICS_EXPORT_INTERVAL_MS,
                METRICS_EXPORT_INTERVAL_MS,
                TimeUnit.MILLISECONDS
            )
        }

        // Start health monitoring
        healthExecutor.scheduleAtFixedRate(
            ::collectHealthMetrics,
            HEALTH_CHECK_INTERVAL_MS,
            HEALTH_CHECK_INTERVAL_MS,
            TimeUnit.MILLISECONDS
        )

        // Register battery receiver
        registerBatteryReceiver()

        // Register network callback
        registerNetworkCallback()

        // Initial metrics collection
        collectHealthMetrics()

        Log.i(TAG, "Observability initialized", null)
    }

    /**
     * Shutdown observability and release resources.
     */
    fun shutdown() {
        if (!isInitialized) return

        metricsExecutor.shutdown()
        healthExecutor.shutdown()
        try {
            metricsExecutor.awaitTermination(5, TimeUnit.SECONDS)
            healthExecutor.awaitTermination(5, TimeUnit.SECONDS)
        } catch (e: InterruptedException) {
            Thread.currentThread().interrupt()
        }

        unregisterBatteryReceiver()
        unregisterNetworkCallback()

        isInitialized = false
        Log.i(TAG, "Observability shutdown complete")
    }

    /**
     * Enable or disable metrics export.
     */
    fun setExportEnabled(enabled: Boolean) {
        exportEnabled = enabled
    }

    // ==================== METRICS API ====================

    /**
     * Increment a counter metric.
     */
    fun incrementCounter(name: String, value: Long = 1, labels: Map<String, String> = emptyMap()) {
        val key = buildMetricKey(name, labels)
        counters.getOrPut(key) { AtomicLong() }.addAndGet(value)
    }

    /**
     * Set a gauge metric.
     */
    fun setGauge(name: String, value: Double, labels: Map<String, String> = emptyMap()) {
        val key = buildMetricKey(name, labels)
        gauges.getOrPut(key) { AtomicReference() }.set(value)
    }

    /**
     * Observe a histogram value.
     */
    fun observeHistogram(name: String, value: Double, labels: Map<String, String> = emptyMap()) {
        val key = buildMetricKey(name, labels)
        synchronized(histogramLock) {
            histograms.getOrPut(key) { mutableListOf() }.add(value)
            // Keep only last 1000 values per histogram
            val list = histograms[key]!!
            if (list.size > 1000) {
                list.removeRange(0, list.size - 1000)
            }
        }
    }

    /**
     * Record a timing in milliseconds.
     */
    fun recordTiming(name: String, durationMs: Long, labels: Map<String, String> = emptyMap()) {
        observeHistogram("${name}_duration_ms", durationMs.toDouble(), labels)
    }

    /**
     * Measure execution time of a block.
     */
    inline fun <T> measureTime(name: String, labels: Map<String, String> = emptyMap(), block: () -> T): T {
        val start = System.nanoTime()
        try {
            return block()
        } finally {
            val durationMs = (System.nanoTime() - start) / 1_000_000
            recordTiming(name, durationMs, labels)
        }
    }

    // ==================== STRUCTURED LOGGING ====================

    /**
     * Get current correlation ID.
     */
    fun getCorrelationId(): String {
        return correlationId.get()
    }

    /**
     * Set correlation ID for current context.
     */
    fun setCorrelationId(id: String?) {
        correlationId.set(id ?: generateCorrelationId())
    }

    /**
     * Generate new correlation ID.
     */
    fun newCorrelationId(): String {
        val id = generateCorrelationId()
        correlationId.set(id)
        return id
    }

    private fun generateCorrelationId(): String {
        return UUID.randomUUID().toString().substring(0, 8)
    }

    /**
     * Structured log with correlation ID and context.
     */
    fun log(level: Int, message: String, context: Map<String, Any> = emptyMap(), throwable: Throwable? = null) {
        val logEntry = mutableMapOf<String, Any>(
            "timestamp" to System.currentTimeMillis(),
            "level" to levelToString(level),
            "logger" to "dropnet.android",
            "message" to message,
            "correlation_id" to correlationId.get(),
            "service" to "dropnet-android",
        )

        // Add context
        context.forEach { (k, v) -> logEntry[k] = v }

        // Add exception
        if (throwable != null) {
            logEntry["exception"] = Log.getStackTraceString(throwable)
        }

        val json = gson.toJson(logEntry)

        // Log to Android logcat
        when (level) {
            Log.DEBUG -> Log.d(TAG, json)
            Log.INFO -> Log.i(TAG, json)
            Log.WARN -> Log.w(TAG, json)
            Log.ERROR -> Log.e(TAG, json, throwable)
            else -> Log.i(TAG, json)
        }
    }

    fun debug(message: String, context: Map<String, Any> = emptyMap()) = log(Log.DEBUG, message, context)
    fun info(message: String, context: Map<String, Any> = emptyMap()) = log(Log.INFO, message, context)
    fun warn(message: String, context: Map<String, Any> = emptyMap()) = log(Log.WARN, message, context)
    fun error(message: String, context: Map<String, Any> = emptyMap(), throwable: Throwable? = null) = log(Log.ERROR, message, context, throwable)

    /**
     * Create a scoped logger with bound context.
     */
    fun withContext(context: Map<String, Any>): ScopedLogger {
        return ScopedLogger(context)
    }

    /**
     * Scoped logger with bound context.
     */
    class ScopedLogger(private val boundContext: Map<String, Any>) {
        fun debug(message: String, context: Map<String, Any> = emptyMap()) =
            log(Log.DEBUG, message, boundContext + context)
        fun info(message: String, context: Map<String, Any> = emptyMap()) =
            log(Log.INFO, message, boundContext + context)
        fun warn(message: String, context: Map<String, Any> = emptyMap()) =
            log(Log.WARN, message, boundContext + context)
        fun error(message: String, context: Map<String, Any> = emptyMap(), throwable: Throwable? = null) =
            log(Log.ERROR, message, boundContext + context, throwable)
    }

    private fun levelToString(level: Int): String {
        return when (level) {
            Log.DEBUG -> "DEBUG"
            Log.INFO -> "INFO"
            Log.WARN -> "WARN"
            Log.ERROR -> "ERROR"
            else -> "UNKNOWN"
        }
    }

    // ==================== CRASH REPORTING ====================

    /**
     * Record a crash/error for reporting.
     */
    fun recordCrash(type: String, message: String, throwable: Throwable? = null, context: Map<String, Any> = emptyMap()) {
        incrementCounter("app_crashes_total", labels = mapOf("type" to type))
        error("Application crash: $message", context + mapOf("crash_type" to type), throwable)

        // Could integrate with custom crash storage here
        // For now, just log structured
    }

    /**
     * Set up global uncaught exception handler.
     */
    fun setupCrashHandler() {
        Thread.setDefaultUncaughtExceptionHandler { thread, throwable ->
            recordCrash("uncaught", "Uncaught exception in ${thread.name}", throwable)
            // Give time for logging
            Thread.sleep(100)
            // Re-throw to default handler
            Thread.getDefaultUncaughtExceptionHandler()?.uncaughtException(thread, throwable)
        }
    }

    // ==================== METRICS EXPORT ====================

    /**
     * Export metrics in Prometheus format.
     */
    fun exportMetrics(): String {
        val builder = StringBuilder()

        // Export counters
        counters.forEach { key, value ->
            val (name, labels) = parseMetricKey(key)
            builder.append("# TYPE $name counter\n")
            builder.append(formatMetricLine(name, value.get(), labels))
        }

        // Export gauges
        gauges.forEach { key, value ->
            val (name, labels) = parseMetricKey(key)
            val v = value.get()
            if (v != null) {
                builder.append("# TYPE $name gauge\n")
                builder.append(formatMetricLine(name, v, labels))
            }
        }

        // Export histograms (as summary)
        synchronized(histogramLock) {
            histograms.forEach { key, values ->
                if (values.isEmpty()) return@forEach
                val (name, labels) = parseMetricKey(key)
                val sorted = values.sorted()
                val count = values.size
                val sum = values.sum()
                val avg = sum / count
                val p50 = sorted[count / 2]
                val p95 = sorted[(count * 0.95).toInt()]
                val p99 = sorted[(count * 0.99).toInt()]

                builder.append("# TYPE $name summary\n")
                builder.append(formatMetricLine("${name}_count", count.toDouble(), labels))
                builder.append(formatMetricLine("${name}_sum", sum, labels))
                builder.append(formatMetricLine("${name}_avg", avg, labels))
                builder.append(formatMetricLine("${name}_p50", p50, labels))
                builder.append(formatMetricLine("${name}_p95", p95, labels))
                builder.append(formatMetricLine("${name}_p99", p99, labels))
            }
        }

        val output = builder.toString()

        // Push to endpoint if configured
        if (exportEnabled && metricsEndpoint != null) {
            pushMetrics(output)
        }

        return output
    }

    private fun pushMetrics(metrics: String) {
        metricsExecutor.execute {
            try {
                val url = URL(metricsEndpoint)
                val connection = url.openConnection() as HttpURLConnection
                connection.requestMethod = "POST"
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "text/plain; version=0.0.4")
                connection.connectTimeout = 5000
                connection.readTimeout = 10000

                connection.outputStream.use { out: OutputStream ->
                    out.write(metrics.toByteArray())
                }

                val responseCode = connection.responseCode
                if (responseCode != 200 && responseCode != 202) {
                    Log.w(TAG, "Metrics push failed with code: $responseCode")
                }
            } catch (e: Exception) {
                Log.w(TAG, "Metrics push error", e)
            }
        }
    }

    private fun buildMetricKey(name: String, labels: Map<String, String>): String {
        if (labels.isEmpty()) return name
        val labelStr = labels.toList().sortedBy { it.first }.joinToString(",") { "${it.first}=\"${it.second}\"" }
        return "$name{$labelStr}"
    }

    private fun parseMetricKey(key: String): Pair<String, Map<String, String>> {
        val braceIndex = key.indexOf('{')
        if (braceIndex == -1) return key to emptyMap()
        val name = key.substring(0, braceIndex)
        val labelStr = key.substring(braceIndex + 1, key.length - 1)
        val labels = mutableMapOf<String, String>()
        labelStr.split(",").forEach { pair ->
            val parts = pair.split("=", limit = 2)
            if (parts.size == 2) {
                val k = parts[0]
                val v = parts[1].removeSurrounding('"')
                labels[k] = v
            }
        }
        return name to labels
    }

    private fun formatMetricLine(name: String, value: Double, labels: Map<String, String>): String {
        val labelStr = if (labels.isEmpty()) "" else labels.toList().sortedBy { it.first }.joinToString(",") { "${it.first}=\"${it.second}\"" }
        return if (labelStr.isEmpty()) "$name $value\n" else "$name{$labelStr} $value\n"
    }

    // ==================== HEALTH METRICS COLLECTION ====================

    private fun collectHealthMetrics() {
        mainHandler.post {
            try {
                collectBatteryMetrics()
                collectNetworkMetrics()
                collectMemoryMetrics()
                collectStorageMetrics()
            } catch (e: Exception) {
                Log.w(TAG, "Health metrics collection error", e)
            }
        }
    }

    private fun collectBatteryMetrics() {
        val context = applicationContext ?: return
        val batteryManager = context.getSystemService(Context.BATTERY_SERVICE) as BatteryManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            batteryLevel = batteryManager.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
        } else {
            val intent = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
            val level = intent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
            val scale = intent?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
            if (level >= 0 && scale > 0) {
                batteryLevel = (level * 100 / scale)
            }
        }
        if (batteryLevel >= 0) {
            setGauge("battery_level_percent", batteryLevel.toDouble())
        }

        // Charging state
        val intent = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val status = intent?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        val isCharging = status == BatteryManager.BATTERY_STATUS_CHARGING ||
                         status == BatteryManager.BATTERY_STATUS_FULL
        setGauge("battery_charging", if (isCharging) 1.0 else 0.0)
    }

    private fun collectNetworkMetrics() {
        val context = applicationContext ?: return
        val connectivityManager = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager

        var newNetworkType = 0
        val network = connectivityManager.activeNetwork
        if (network != null) {
            val capabilities = connectivityManager.getNetworkCapabilities(network)
            if (capabilities != null) {
                if (capabilities.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) {
                    newNetworkType = 1
                } else if (capabilities.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) {
                    newNetworkType = 2
                } else if (capabilities.hasTransport(NetworkCapabilities.TRANSPORT_BLUETOOTH)) {
                    newNetworkType = 3
                }
            }
        }
        networkType = newNetworkType
        setGauge("network_type", networkType.toDouble())
    }

    private fun collectMemoryMetrics() {
        val runtime = Runtime.getRuntime()
        val totalMemory = runtime.totalMemory()
        val freeMemory = runtime.freeMemory()
        val usedMemory = totalMemory - freeMemory
        val maxMemory = runtime.maxMemory()

        setGauge("memory_used_bytes", usedMemory.toDouble())
        setGauge("memory_total_bytes", totalMemory.toDouble())
        setGauge("memory_max_bytes", maxMemory.toDouble())
        setGauge("memory_usage_percent", (usedMemory * 100.0 / maxMemory))
    }

    private fun collectStorageMetrics() {
        val context = applicationContext ?: return
        try {
            val dbFile = context.getDatabasePath("dropnet.sqlite")
            if (dbFile.exists()) {
                setGauge("sqlite_size_bytes", dbFile.length().toDouble())
            }
        } catch (e: Exception) {
            // Ignore
        }
    }

    // ==================== BLE STATE TRACKING ====================

    /**
     * Update BLE state for metrics.
     */
    fun updateBleState(state: Int) {
        // 0=off, 1=on, 2=scanning, 3=advertising, 4=connected
        bleState = state
        setGauge("ble_state", state.toDouble())
    }

    /**
     * Record BLE connection event.
     */
    fun recordBleConnection(role: String, success: Boolean) {
        incrementCounter("ble_connections_total", labels = mapOf("role" to role, "result" to if (success) "success" else "failure"))
        if (!success) {
            incrementCounter("ble_connection_failures_total", labels = mapOf("reason" to "unknown"))
        }
    }

    /**
     * Record message sent/received.
     */
    fun recordMessageSent(sizeBytes: Int) {
        incrementCounter("messages_sent_total")
        observeHistogram("message_size_bytes", sizeBytes.toDouble())
    }

    fun recordMessageReceived(sizeBytes: Int) {
        incrementCounter("messages_received_total")
        observeHistogram("message_size_bytes", sizeBytes.toDouble())
    }

    // ==================== RECEIVERS ====================

    private var batteryReceiver: BatteryBroadcastReceiver? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null

    private fun registerBatteryReceiver() {
        val context = applicationContext ?: return
        batteryReceiver = BatteryBroadcastReceiver()
        context.registerReceiver(
            batteryReceiver,
            IntentFilter(Intent.ACTION_BATTERY_CHANGED)
        )
    }

    private fun unregisterBatteryReceiver() {
        val context = applicationContext ?: return
        batteryReceiver?.let {
            try {
                context.unregisterReceiver(it)
            } catch (e: IllegalArgumentException) {
                // Already unregistered
            }
        }
        batteryReceiver = null
    }

    private fun registerNetworkCallback() {
        val context = applicationContext ?: return
        val connectivityManager = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        networkCallback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: android.net.Network) {
                collectNetworkMetrics()
            }
            override fun onLost(network: android.net.Network) {
                networkType = 0
                setGauge("network_type", 0.0)
            }
            override fun onCapabilitiesChanged(network: android.net.Network, capabilities: NetworkCapabilities) {
                collectNetworkMetrics()
            }
        }
        val request = android.net.NetworkRequest.Builder().build()
        connectivityManager.registerNetworkCallback(request, networkCallback!!)
    }

    private fun unregisterNetworkCallback() {
        val context = applicationContext ?: return
        networkCallback?.let {
            val connectivityManager = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
            try {
                connectivityManager.unregisterNetworkCallback(it)
            } catch (e: IllegalArgumentException) {
                // Already unregistered
            }
        }
        networkCallback = null
    }

    /**
     * Broadcast receiver for battery changes.
     */
    private class BatteryBroadcastReceiver : android.content.BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            collectBatteryMetrics()
        }
    }

    // ==================== HTTP ENDPOINT FOR PROMETHEUS SCRAPING ====================

    /**
     * Start HTTP server for Prometheus metrics scraping.
     * Call from a background thread.
     */
    fun startMetricsServer(port: Int = 9090) {
        metricsExecutor.execute {
            try {
                val server = com.sun.net.httpserver.HttpServer.create(java.net.InetSocketAddress(port), 0)
                server.createContext("/metrics") { exchange ->
                    val metrics = exportMetrics()
                    val response = metrics.toByteArray()
                    exchange.sendResponseHeaders(200, response.size.toLong())
                    exchange.responseBody.use { it.write(response) }
                }
                server.createContext("/health/live") { exchange ->
                    val response = """{"status":"healthy"}""".toByteArray()
                    exchange.sendResponseHeaders(200, response.size.toLong())
                    exchange.responseBody.use { it.write(response) }
                }
                server.createContext("/health/ready") { exchange ->
                    val response = """{"status":"healthy"}""".toByteArray()
                    exchange.sendResponseHeaders(200, response.size.toLong())
                    exchange.responseBody.use { it.write(response) }
                }
                server.setExecutor(null) // Use default executor
                server.start()
                Log.i(TAG, "Metrics server started on port $port")
            } catch (e: Exception) {
                Log.e(TAG, "Failed to start metrics server", e)
            }
        }
    }
}