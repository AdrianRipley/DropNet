// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.io.DataInputStream
import java.io.File
import java.io.IOException
import java.io.PrintStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.SecureRandom
import java.util.Base64
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.thread
import kotlin.concurrent.withLock

/**
 * The program of protocol/interop/README.md: one node with the limits of a phone, driven by JSON lines on standard
 * input and met over TCP on this computer. It lives among the tests, so it is not in the app.
 */
fun main(args: Array<String>) {
    val program = InteropNode(File(args[0]))
    val out = PrintStream(System.out, false, "US-ASCII")
    for (line in System.`in`.bufferedReader(Charsets.UTF_8).lineSequence()) {
        val answer = try {
            @Suppress("UNCHECKED_CAST") program.answer(Json(line).value() as Map<String, Any?>)
        } catch (e: Exception) {
            mapOf("error" to e.toString())
        }
        out.println(json(answer))
        out.flush()
    }
    program.close()
}

/** Private keys as files of the folder: enough for a program that only meets other test programs. */
private class FileVault(private val folder: File) : KeyVault {
    init { folder.mkdirs() }
    override fun save(name: String, secret: ByteArray) = File(folder, name).writeBytes(secret)
    override fun load(name: String) = File(folder, name).takeIf { it.isFile }?.readBytes()
    override fun delete(name: String) { File(folder, name).delete() }
}

private class InteropNode(folder: File) {
    private var advance = 0L
    private var shift = 0L
    private val identity = File(folder, "identity").let { file ->
        if (file.isFile) LocalIdentity.import(file.readBytes()) else LocalIdentity.generate().also { file.writeBytes(it.export()) }
    }
    private val node = Node(JdbcDb(File(folder, "node.db").path), identity, FileVault(File(folder, "vault")),
        { System.currentTimeMillis() + advance + shift }, { System.nanoTime() / 1_000_000 + advance })

    // The node runs on one thread at a time: whoever holds the lock.
    private val lock = ReentrantLock()

    /** The orders are over: what the node still has in memory is written. */
    fun close() = lock.withLock { node.close() }
    private val idle = lock.newCondition()
    private var links = 0
    private var server: ServerSocket? = null
    private val random = SecureRandom()

    fun answer(order: Map<String, Any?>): Map<String, Any?> = when (order["do"]) {
        "connect" -> {
            val (closed, outcome) = encounter(Socket(InetAddress.getLoopbackAddress(), order.int("port")), true)
                ?: throw IllegalStateException("the node does not want a link now")
            mapOf("closed" to closed, "outcome" to outcome.name.lowercase())
        }
        "settle" -> lock.withLock {
            while (links > 0) idle.await()
            emptyMap()
        }
        else -> lock.withLock { command(order) }
    }

    private fun Map<String, Any?>.int(name: String) = (getValue(name) as Number).toInt()
    private fun Map<String, Any?>.long(name: String) = (getValue(name) as Number).toLong()

    private fun command(order: Map<String, Any?>): Map<String, Any?> = when (val what = order["do"]) {
        "code" -> mapOf("code" to identity.public.contactCode(), "safety" to identity.public.safetyNumber())
        "add" -> node.addContact(order["name"] as String, order["code"] as String, order["in_person"] as Boolean).let { added ->
            mapOf("result" to added.result.name.lowercase()) + (added.contact?.let { mapOf("contact" to it.id) } ?: emptyMap())
        }
        "verify" -> mapOf("ok" to (node.contacts().firstOrNull { it.id == order.long("contact") }?.let { node.verify(it.id, it.shownKey) } ?: false))
        "remove" -> emptyMap<String, Any?>().also { node.removeContact(order.long("contact")) }
        // The interop API follows the Python node, which raises errors for these two failures.
        "send" -> when (val result = node.send(order.long("contact"), order["text"] as String, order.int("days"))) {
            SendResult.KEY_UNAVAILABLE -> mapOf("error" to "no room for a current receive key")
            SendResult.SAVE_FAILED -> mapOf("error" to "could not save message")
            else -> mapOf("result" to result.name.lowercase())
        }
        "messages" -> mapOf("messages" to node.messages(order.long("contact"), 1_000).map {
            mapOf("id" to it.id, "text" to it.text, "created" to it.created, "expires" to it.expires, "state" to it.state.name.lowercase(),
                "taken_by" to it.takenBy)
        })
        "cancel" -> mapOf("ok" to node.cancel(order.long("message")))
        "delete" -> mapOf("ok" to node.delete(order.long("message")))
        "receipts" -> emptyMap<String, Any?>().also { node.receipts = order["on"] as Boolean }
        "overview" -> node.overview().let {
            mapOf("carried" to it.carried, "waiting" to it.waiting, "travelling" to it.travelling, "unread" to it.unread, "held_back" to it.heldBack,
                "clock_suspect" to it.clockSuspect)
        }
        "counters" -> node.counters()
        "advance" -> emptyMap<String, Any?>().also { advance += order.long("ms") }
        "wall" -> emptyMap<String, Any?>().also { shift += order.long("ms") }
        "maintain" -> mapOf("next" to node.maintain())
        "listen" -> mapOf("port" to listen(), "parallel" to true)
        "export" -> java.io.ByteArrayOutputStream().let { out ->
            val items = node.export(out)
            mapOf("data" to Base64.getEncoder().encodeToString(out.toByteArray()), "items" to items)
        }
        "import" -> node.import(Base64.getDecoder().decode(order["data"] as String).inputStream()).let {
            mapOf("stored" to it.stored, "known" to it.known, "refused" to it.refused, "damaged" to it.damaged)
        }
        else -> throw IllegalArgumentException("unknown order $what")
    }

    private fun listen(): Int = (server ?: ServerSocket(0, 50, InetAddress.getLoopbackAddress()).also { made ->
        server = made
        thread(isDaemon = true) {
            while (true) {
                val socket = try { made.accept() } catch (_: IOException) { break }
                lock.withLock { links++ }
                thread(isDaemon = true) {
                    try { encounter(socket, false) } finally {
                        lock.withLock {
                            links--
                            idle.signalAll()
                        }
                    }
                }
            }
        }
    }).localPort

    /** One encounter over a socket, with frames as `length u16 || frame`; null if the node opens no link now. */
    private fun encounter(socket: Socket, initiator: Boolean): Pair<String?, Session.Outcome>? {
        val label = ByteArray(8).also(random::nextBytes).let(::hex)
        val session = lock.withLock { node.open(initiator, label, LinkKind.NETWORK) }
        if (session == null) {
            socket.close()
            return null
        }
        val arrived = LinkedBlockingQueue<ByteArray>()
        thread(isDaemon = true) {
            try {
                val input = DataInputStream(socket.getInputStream())
                while (true) arrived.put(ByteArray(input.readUnsignedShort()).also(input::readFully))
            } catch (_: IOException) {
            }
            arrived.put(GONE)
        }
        var closed: String? = null
        try {
            val output = socket.getOutputStream()
            lock.withLock { session.start() }
            while (closed == null) {
                val leaving = ArrayList<ByteArray>()
                closed = lock.withLock {
                    while (true) leaving += session.poll() ?: break
                    session.closed
                }
                for (frame in leaving) output.write(bytesOf(frame.size.toLong(), 2) + frame)
                output.flush()
                if (closed != null) break
                val frame = arrived.poll(200, TimeUnit.MILLISECONDS)
                if (frame === GONE) break
                lock.withLock {
                    if (frame != null) session.received(frame)
                    session.tick()
                }
            }
        } catch (_: IOException) {
        } finally {
            socket.close()
        }
        return closed to lock.withLock { session.end() }
    }

    private companion object {
        val GONE = ByteArray(0)
    }
}

/** As much of JSON as the orders need. */
private class Json(private val text: String) {
    private var at = 0

    fun value(): Any? {
        skip()
        return when (text[at]) {
            '{' -> LinkedHashMap<String, Any?>().also { map ->
                members('}') {
                    val key = string()
                    skip()
                    require(text[at++] == ':') { "JSON" }
                    map[key] = value()
                }
            }
            '[' -> ArrayList<Any?>().also { list -> members(']') { list += value() } }
            '"' -> string()
            't' -> true.also { at += 4 }
            'f' -> false.also { at += 5 }
            'n' -> null.also { at += 4 }
            else -> {
                val start = at
                while (at < text.length && text[at] in "+-0123456789.eE") at++
                text.substring(start, at).let { it.toLongOrNull() ?: it.toDouble() }
            }
        }
    }

    private fun skip() {
        while (at < text.length && text[at].isWhitespace()) at++
    }

    private fun members(end: Char, member: () -> Unit) {
        at++
        skip()
        if (text[at] == end) {
            at++
            return
        }
        while (true) {
            skip()
            member()
            skip()
            val next = text[at++]
            if (next == end) return
            require(next == ',') { "JSON" }
        }
    }

    private fun string(): String {
        require(text[at++] == '"') { "JSON" }
        val out = StringBuilder()
        while (true) {
            when (val c = text[at++]) {
                '"' -> return out.toString()
                '\\' -> when (val escaped = text[at++]) {
                    'u' -> out.append(text.substring(at, at + 4).toInt(16).toChar()).also { at += 4 }
                    'n' -> out.append('\n')
                    't' -> out.append('\t')
                    'r' -> out.append('\r')
                    'b' -> out.append('\b')
                    'f' -> out.append('\u000c')
                    else -> out.append(escaped)
                }
                else -> out.append(c)
            }
        }
    }
}

private fun json(value: Any?): String = when (value) {
    null -> "null"
    is Boolean, is Number -> value.toString()
    is String -> buildString {
        append('"')
        for (c in value) if (c == '"' || c == '\\') append('\\').append(c) else if (c < ' ' || c > '~') append("\\u%04x".format(c.code)) else append(c)
        append('"')
    }
    is Map<*, *> -> value.entries.joinToString(",", "{", "}") { json(it.key.toString()) + ":" + json(it.value) }
    is Iterable<*> -> value.joinToString(",", "[", "]") { json(it) }
    else -> throw IllegalArgumentException("JSON")
}
