# Tutorial 3: Build and Test BLE Transport on Android

Learn how to implement and test the DropNet BLE transport on Android devices.

## Prerequisites

- Android Studio (latest)
- Android device with BLE support (API 21+)
- Basic Kotlin/Android knowledge
- Completed [Tutorial 1](01_first_message.md)

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────┐
│                    Android App                              │
├─────────────────────────────────────────────────────────────┤
│  DropNetService (Foreground Service)                        │
│  ├── BLE Advertiser (Broadcast presence)                    │
│  ├── BLE Scanner (Discover peers)                           │
│  ├── BLE GATT Server (Accept connections)                   │
│  ├── BLE GATT Client (Connect to peers)                     │
│  ├── LocalNode (Protocol logic from simulator)              │
│  └── SQLite Store (Persistent message queue)                │
├─────────────────────────────────────────────────────────────┤
│  UI: MainActivity, ChatFragment, SettingsFragment           │
└─────────────────────────────────────────────────────────────┘
```

## Step 1: Project Setup

### build.gradle.kts (Module)

```kotlin
plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("kotlin-kapt")
}

android {
    namespace = "com.dropnet.app"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.dropnet.app"
        minSdk = 24
        targetSdk = 34
        versionCode = 1
        versionName = "1.0"
    }

    buildFeatures {
        viewBinding = true
    }
}

dependencies {
    // Core
    implementation("androidx.core:core-ktx:1.12.0")
    implementation("androidx.appcompat:appcompat:1.6.1")
    implementation("com.google.android.material:material:1.11.0")
    implementation("androidx.activity:activity-ktx:1.8.2")
    implementation("androidx.fragment:fragment-ktx:1.6.2")

    // Coroutines
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.7.3")

    // Room (SQLite)
    implementation("androidx.room:room-runtime:2.6.1")
    implementation("androidx.room:room-ktx:2.6.1")
    kapt("androidx.room:room-compiler:2.6.1")

    // BLE
    implementation("androidx.bluetooth:bluetooth:1.0.0-alpha02")

    // Serialization
    implementation("com.google.code.gson:gson:2.10.1")

    // Testing
    testImplementation("junit:junit:4.13.2")
    androidTestImplementation("androidx.test.ext:junit:1.1.5")
    androidTestImplementation("androidx.test.espresso:espresso-core:3.5.1")
}
```

### AndroidManifest.xml

```xml
<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="com.dropnet.app">

    <!-- BLE Permissions -->
    <uses-permission android:name="android.permission.BLUETOOTH" />
    <uses-permission android:name="android.permission.BLUETOOTH_ADMIN" />
    <uses-permission android:name="android.permission.BLUETOOTH_ADVERTISE" />
    <uses-permission android:name="android.permission.BLUETOOTH_CONNECT" />
    <uses-permission android:name="android.permission.BLUETOOTH_SCAN" />
    <uses-permission android:name="android.permission.ACCESS_FINE_LOCATION" />
    <uses-permission android:name="android.permission.ACCESS_COARSE_LOCATION" />
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE" />
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_CONNECTED_DEVICE" />

    <!-- BLE Feature -->
    <uses-feature android:name="android.hardware.bluetooth_le" android:required="true" />

    <application
        android:name=".DropNetApplication"
        android:allowBackup="true"
        android:icon="@mipmap/ic_launcher"
        android:label="@string/app_name"
        android:theme="@style/Theme.DropNet">

        <service
            android:name=".service.DropNetService"
            android:foregroundServiceType="connectedDevice"
            android:exported="false" />

        <activity
            android:name=".ui.MainActivity"
            android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
```

## Step 2: Data Layer (Room Database)

### MessageEntity.kt

```kotlin
package com.dropnet.app.data

import androidx.room.*

@Entity(tableName = "messages",
    indices = [Index("destination"), Index("expires")])
data class MessageEntity(
    @PrimaryKey val id: String,
    val source: String,
    val destination: String,
    val created: Long,
    val expires: Long,
    val text: String,
    val hops: Int = 0,
    val hopLimit: Int = 8,
    val size: Int = 0,
    val status: String = "queued"  // queued, delivering, delivered, expired
)

@Dao
interface MessageDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insert(message: MessageEntity)

    @Query("SELECT * FROM messages WHERE destination = :node AND expires > :now ORDER BY created")
    suspend fun getQueuedFor(node: String, now: Long): List<MessageEntity>

    @Query("SELECT * FROM messages WHERE id = :id")
    suspend fun getById(id: String): MessageEntity?

    @Query("DELETE FROM messages WHERE expires <= :now")
    suspend fun deleteExpired(now: Long)

    @Query("UPDATE messages SET status = :status WHERE id = :id")
    suspend fun updateStatus(id: String, status: String)

    @Query("SELECT * FROM messages WHERE status = 'delivered' ORDER BY created DESC LIMIT 100")
    suspend fun getDelivered(): List<MessageEntity>
}

@Database(entities = [MessageEntity::class], version = 1)
abstract class MessageDatabase : RoomDatabase() {
    abstract fun messageDao(): MessageDao
}
```

### SeenDao.kt (Deduplication)

```kotlin
package com.dropnet.app.data

import androidx.room.*

@Entity(tableName = "seen", primaryKeys = ["id"])
data class SeenEntity(
    val id: String,
    val expires: Long,
    val ordinal: Long
)

@Dao
interface SeenDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insert(seen: SeenEntity)

    @Query("SELECT 1 FROM seen WHERE id = :id")
    suspend fun exists(id: String): Boolean

    @Query("DELETE FROM seen WHERE expires <= :now")
    suspend fun deleteExpired(now: Long)

    @Query("DELETE FROM seen WHERE id IN (SELECT id FROM seen ORDER BY ordinal LIMIT :count)")
    suspend fun trimOldest(count: Int)

    @Query("SELECT COUNT(*) FROM seen")
    suspend fun count(): Int
}
```

## Step 3: BLE Transport Layer

### BleTransport.kt

```kotlin
package com.dropnet.app.transport

import android.bluetooth.*
import android.bluetooth.le.*
import android.content.Context
import android.os.Build
import android.os.ParcelUuid
import androidx.lifecycle.LifecycleOwner
import kotlinx.coroutines.*
import java.util.UUID

/**
 * DropNet BLE Transport using Android's Bluetooth LE APIs.
 * Implements the same protocol as the simulator's LocalNode.
 */
class BleTransport(
    private val context: Context,
    private val nodeName: String,
    private val messageQueue: MessageQueue,
    private val scope: CoroutineScope
) {
    companion object {
        // DropNet BLE Service UUID
        val SERVICE_UUID = UUID.fromString("0000DROP-0000-1000-8000-00805F9B34FB")
        val CHARACTERISTIC_UUID = UUID.fromString("0000DROP-0000-1000-8000-00805F9B34FC")

        // Advertising interval (ms)
        private const val ADV_INTERVAL_MS = 2000
        private const val SCAN_INTERVAL_MS = 5000
    }

    private val bluetoothAdapter: BluetoothAdapter by lazy {
        val manager = context.getSystemService(Context.BLUETOOTH_MANAGER) as BluetoothManager
        manager.adapter
    }

    private val advertiser: BluetoothLeAdvertiser = bluetoothAdapter.bluetoothLeAdvertiser
    private val scanner: BluetoothLeScanner = bluetoothAdapter.bluetoothLeScanner

    private var gattServer: BluetoothGattServer? = null
    private var isAdvertising = false
    private var isScanning = false

    private val connectedDevices = mutableMapOf<String, BluetoothDevice>()
    private val pendingTransfers = mutableMap<String, Deferred<ByteArray>>()

    // Protocol constants (matching simulator)
    private val MAGIC = "DNLP".toByteArray()
    private val HEADER_SIZE = 13  // 4 magic + 8 session + 1 type

    enum class PacketType(val value: Byte) {
        SUMMARY(1), DATA(2)
    }

    fun start() {
        if (!bluetoothAdapter.isEnabled) {
            throw IllegalStateException("Bluetooth not enabled")
        }

        startGattServer()
        startAdvertising()
        startScanning()
    }

    fun stop() {
        stopAdvertising()
        stopScanning()
        gattServer?.close()
        gattServer = null
        connectedDevices.clear()
    }

    private fun startGattServer() {
        val callback = object : BluetoothGattServerCallback() {
            override fun onConnectionStateChange(device: BluetoothDevice, status: Int, newState: Int) {
                if (newState == BluetoothProfile.STATE_CONNECTED) {
                    connectedDevices[device.address] = device
                    scope.launch { onPeerConnected(device) }
                } else {
                    connectedDevices.remove(device.address)
                }
            }

            override fun onCharacteristicWriteRequest(
                device: BluetoothDevice, requestId: Int, characteristic: BluetoothGattCharacteristic,
                preparedWrite: Boolean, responseNeeded: Boolean, offset: Int, value: ByteArray
            ) {
                scope.launch { handleIncomingPacket(device, value) }
                if (responseNeeded) {
                    gattServer?.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, 0, null)
                }
            }
        }

        gattServer = bluetoothManager.openGattServer(context, callback)
        addService()
    }

    private fun addService() {
        val characteristic = BluetoothGattCharacteristic(
            CHARACTERISTIC_UUID,
            BluetoothGattCharacteristic.PROPERTY_WRITE | BluetoothGattCharacteristic.PROPERTY_NOTIFY,
            BluetoothGattCharacteristic.PERMISSION_WRITE
        )

        val service = BluetoothGattService(SERVICE_UUID, BluetoothGattService.SERVICE_TYPE_PRIMARY)
        service.addCharacteristic(characteristic)
        gattServer?.addService(service)
    }

    private fun startAdvertising() {
        val advertiseData = AdvertiseData.Builder()
            .setIncludeDeviceName(true)
            .addServiceUuid(ParcelUuid(SERVICE_UUID))
            .build()

        val settings = AdvertiseSettings.Builder()
            .setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_LATENCY)
            .setTxPowerLevel(AdvertiseSettings.ADVERTISE_TX_POWER_HIGH)
            .setConnectable(true)
            .build()

        val callback = object : AdvertiseCallback() {
            override fun onStartSuccess(settingsInEffect: AdvertiseSettings) {
                isAdvertising = true
            }
            override fun onStartFailure(errorCode: Int) {
                // Retry logic here
            }
        }

        advertiser.startAdvertising(settings, advertiseData, callback)
    }

    private fun startScanning() {
        val filter = ScanFilter.Builder()
            .setServiceUuid(ParcelUuid(SERVICE_UUID))
            .build()

        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
            .setReportDelay(0)
            .build()

        val callback = object : ScanCallback() {
            override fun onScanResult(callbackType: Int, result: ScanResult) {
                val device = result.device
                if (!connectedDevices.containsKey(device.address)) {
                    scope.launch { connectToPeer(device) }
                }
            }
        }

        scanner.startScan(listOf(filter), settings, callback)
        isScanning = true
    }

    private suspend fun connectToPeer(device: BluetoothDevice) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            val gatt = device.connectGatt(context, false, object : BluetoothGattCallback() {
                override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) {
                    if (newState == BluetoothProfile.STATE_CONNECTED) {
                        gatt.discoverServices()
                    }
                }

                override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) {
                    if (status == BluetoothGatt.GATT_SUCCESS) {
                        val service = gatt.getService(SERVICE_UUID)
                        val characteristic = service?.getCharacteristic(CHARACTERISTIC_UUID)
                        if (characteristic != null) {
                            gatt.setCharacteristicNotification(characteristic, true)
                            // Start protocol exchange
                            scope.launch { exchangeWithPeer(device, gatt, characteristic) }
                        }
                    }
                }
            }, BluetoothDevice.TRANSPORT_LE)
        }
    }

    private suspend fun exchangeWithPeer(device: BluetoothDevice, gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic) {
        // 1. Send inventory summary
        val summary = buildInventorySummary()
        sendPacket(gatt, characteristic, PacketType.SUMMARY, summary)

        // 2. Wait for peer summary (simplified - in reality use callbacks)
        delay(100)

        // 3. Send pending messages
        val messages = messageQueue.getMessagesFor(device.address)
        for (msg in messages) {
            val data = encodeMessage(msg)
            sendPacket(gatt, characteristic, PacketType.DATA, data)
            delay(50)  // Rate limiting
        }
    }

    private suspend fun onPeerConnected(device: BluetoothDevice) {
        // Peer connected as GATT client - wait for their packets
    }

    private suspend fun handleIncomingPacket(device: BluetoothDevice, data: ByteArray) {
        val packet = parsePacket(data)
        when (packet.type) {
            PacketType.SUMMARY -> {
                // Process peer inventory, request missing messages
            }
            PacketType.DATA -> {
                val message = decodeMessage(packet.payload)
                messageQueue.receiveMessage(message)
            }
        }
    }

    private fun sendPacket(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, type: PacketType, payload: ByteArray) {
        val packet = buildPacket(type, payload)
        characteristic.value = packet
        gatt.writeCharacteristic(characteristic)
    }

    private fun buildPacket(type: PacketType, payload: ByteArray): ByteArray {
        val session = System.currentTimeMillis().toLong() // Simplified
        val buffer = ByteArray(HEADER_SIZE + payload.size)
        buffer[0..3] = MAGIC
        buffer[4..11] = session.toByteArray() // Simplified
        buffer[12] = type.value
        buffer[13..12+payload.size] = payload
        return buffer
    }

    private data class ParsedPacket(val type: PacketType, val payload: ByteArray)

    private fun parsePacket(data: ByteArray): ParsedPacket {
        // Parse header
        val magic = data.copyOfRange(0, 4)
        val session = data.copyOfRange(4, 12).toLong() // Simplified
        val type = PacketType(data[12])
        val payload = data.copyOfRange(13, data.size)
        return ParsedPacket(type, payload)
    }

    private fun buildInventorySummary(): ByteArray {
        // Build compact summary of queued messages
        return ByteArray(0) // Simplified
    }

    private fun encodeMessage(message: MessageEntity): ByteArray {
        // JSON encode as in simulator
        return com.google.gson.Gson().toJson(message).toByteArray()
    }

    private fun decodeMessage(data: ByteArray): MessageEntity {
        return com.google.gson.Gson().fromJson(String(data), MessageEntity::class.java)
    }
}
```

## Step 4: Foreground Service

### DropNetService.kt

```kotlin
package com.dropnet.app.service

import android.app.*
import android.bluetooth.BluetoothAdapter
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.lifecycle.LifecycleService
import kotlinx.coroutines.*
import com.dropnet.app.data.*
import com.dropnet.app.transport.BleTransport

class DropNetService : LifecycleService(), CoroutineScope {
    override val coroutineContext: CoroutineContext = SupervisorJob() + Dispatchers.IO

    private lateinit var messageDatabase: MessageDatabase
    private lateinit var messageQueue: MessageQueue
    private lateinit var bleTransport: BleTransport

    private val NOTIFICATION_ID = 1
    private val CHANNEL_ID = "dropnet_channel"

    override fun onCreate() {
        super.onCreate()

        messageDatabase = Room.databaseBuilder(this, MessageDatabase::class.java, "dropnet.db").build()
        messageQueue = MessageQueue(messageDatabase.messageDao(), messageDatabase.seenDao())
        bleTransport = BleTransport(this, "node-${androidId}", messageQueue, this)

        createNotificationChannel()
        startForeground(NOTIFICATION_ID, buildNotification("Starting..."))

        // Start BLE transport
        launch { bleTransport.start() }

        // Periodic cleanup
        launch {
            while (true) {
                delay(60_000) // Every minute
                cleanupExpired()
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        return START_STICKY
    }

    override fun onDestroy() {
        bleTransport.stop()
        super.onDestroy()
    }

    override fun onBind(intent: Intent): IBinder? = null

    private fun cleanupExpired() {
        launch {
            val now = System.currentTimeMillis()
            messageDatabase.messageDao().deleteExpired(now)
            messageDatabase.seenDao().deleteExpired(now)
        }
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID, "DropNet Service",
                NotificationManager.IMPORTANCE_LOW
            )
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }

    private fun buildNotification(text: String): Notification {
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("DropNet Running")
            .setContentText(text)
            .setSmallIcon(R.drawable.ic_notification)
            .setOngoing(true)
            .build()
    }

    private val androidId: String
        get() = android.provider.Settings.Secure.getString(
            contentResolver, android.provider.Settings.Secure.ANDROID_ID
        ) ?: "unknown"
}
```

### MessageQueue.kt

```kotlin
package com.dropnet.app.data

import kotlinx.coroutines.*

class MessageQueue(
    private val messageDao: MessageDao,
    private val seenDao: SeenDao
) {
    private const val CAPACITY = 65536
    private const val DEDUP_CAPACITY = 256

    suspend fun sendMessage(message: MessageEntity): String {
        val now = System.currentTimeMillis()

        // Check TTL
        if (now >= message.expires) {
            return "ttl_rejected"
        }

        // Check dedup
        if (await { seenDao.exists(message.id) }) {
            return "duplicate"
        }

        // Check capacity
        val used = await { getUsedCapacity() }
        if (used + message.size > CAPACITY) {
            return "storage_rejected"
        }

        // Store message
        await { messageDao.insert(message) }
        await { seenDao.insert(SeenEntity(message.id, message.expires, getNextOrdinal())) }
        await { trimSeenIfNeeded() }

        return "accepted"
    }

    suspend fun receiveMessage(message: MessageEntity) {
        // Similar to send but for incoming
        val now = System.currentTimeMillis()
        if (now >= message.expires) return
        if (await { seenDao.exists(message.id) }) return

        await { messageDao.insert(message.copy(status = "delivered")) }
        await { seenDao.insert(SeenEntity(message.id, message.expires, getNextOrdinal())) }
        await { trimSeenIfNeeded() }
    }

    suspend fun getMessagesFor(peerAddress: String): List<MessageEntity> {
        // In real implementation, map peer address to node name
        return messageDao.getQueuedFor("collector", System.currentTimeMillis())
    }

    private suspend fun getUsedCapacity(): Int {
        // Query total size of queued messages
        return 0 // Simplified
    }

    private suspend fun getNextOrdinal(): Long {
        // Track insertion order for dedup trimming
        return System.currentTimeMillis()
    }

    private suspend fun trimSeenIfNeeded() {
        val count = await { seenDao.count() }
        if (count > DEDUP_CAPACITY) {
            await { seenDao.trimOldest(count - DEDUP_CAPACITY) }
        }
    }
}
```

## Step 5: Testing with Two Devices

### Test Procedure

1. **Install on both devices**:
   ```bash
   ./gradlew installDebug
   ```

2. **Grant permissions**:
   - Location permission (required for BLE scanning)
   - Bluetooth permissions

3. **Start service on both**:
   - App starts foreground service automatically
   - Check notification shows "DropNet Running"

4. **Send test message**:
   - Use adb to inject test message:
   ```bash
   adb shell am broadcast -a com.dropnet.app.SEND_TEST \
     --es source "node-1" --es dest "node-2" --es text "Hello via BLE!"
   ```

5. **Verify delivery**:
   - Check logs: `adb logcat | grep DropNet`
   - Check database on receiver

### Debug Commands

```bash
# View BLE advertising
adb logcat -s BluetoothAdapter:V BluetoothLeAdvertiser:V

# View GATT operations
adb logcat -s BluetoothGatt:V

# View DropNet logs
adb logcat -s DropNetService:V BleTransport:V MessageQueue:V
```

## Common Issues

| Issue | Solution |
|-------|----------|
| Not discovering peers | Check location permission, enable GPS |
| Connection fails | Ensure both devices advertise same service UUID |
| Messages not delivered | Check TTL, capacity, dedup cache |
| High battery drain | Increase advertising interval, reduce scan duty cycle |

## Next Steps

- Implement inventory-based filtering (like simulator's `inventory` policy)
- Add compact summary exchange (Bloom filters)
- Implement PRoPHET-style probabilistic forwarding
- Add encryption (see [Tutorial 5: Security Setup](05_security_setup.md))
- See `../examples/jupyter/protocol_debug.ipynb` for protocol analysis