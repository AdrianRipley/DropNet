// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation
import DropNetCore
#if os(Linux)
import Glibc
let stream = Int32(SOCK_STREAM.rawValue)
#else
import Darwin
let stream = SOCK_STREAM
#endif

enum Failure: Error { case input, io, busy }

final class Files: KeyVault {
    let directory: URL
    init(_ url: URL) { directory = url }
    func save(name: String, secret: Data) throws {
        try secret.write(to: directory.appendingPathComponent(name), options: .atomic)
    }
    func load(name: String) throws -> Data? {
        let path = directory.appendingPathComponent(name)
        guard FileManager.default.fileExists(atPath: path.path) else { return nil }
        let file = try FileHandle(forReadingFrom: path)
        defer { try? file.close() }
        return try file.read(upToCount: 65)
    }
    func delete(name: String) throws {
        let path = directory.appendingPathComponent(name)
        if FileManager.default.fileExists(atPath: path.path) { try FileManager.default.removeItem(at: path) }
    }
}

func socketAt(_ port: UInt16) throws -> (Int32,Int) {
    let fd = socket(AF_INET,stream,0)
    guard fd >= 0 else { throw Failure.io }
    var addr = sockaddr_in()
    addr.sin_family = sa_family_t(AF_INET)
    addr.sin_port = port.bigEndian
    addr.sin_addr.s_addr = inet_addr("127.0.0.1")
    var length = socklen_t(MemoryLayout<sockaddr_in>.size)
    let ok = withUnsafeMutablePointer(to: &addr) { p in
        p.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            if port != 0 { return connect(fd,$0,length) == 0 }
            return bind(fd,$0,length) == 0 && listen(fd,3) == 0 && getsockname(fd,$0,&length) == 0
        }
    }
    guard ok else { close(fd); throw Failure.io }
    return (fd,Int(UInt16(bigEndian: addr.sin_port)))
}

func writeAll(_ data: Data, _ fd: Int32) throws {
    try data.withUnsafeBytes { bytes in
        var sent = 0
        while sent < bytes.count {
            let n = write(fd,bytes.baseAddress?.advanced(by: sent),bytes.count-sent)
            guard n > 0 else { throw Failure.io }
            sent += n
        }
    }
}

typealias JSON = [String:Any]
final class Driver {
    let node: NodeAPI
    var listener: (Int32,Int)?
    // Socket I/O can overlap. All calls to the node and its sessions share one queue.
    private let queue = DispatchQueue(label: "interop.node")
    private let guests = DispatchGroup()

    init(_ directory: URL) throws {
        let files = Files(directory)
        let identity: LocalIdentity
        if let stored = try files.load(name: "identity") { identity = try LocalIdentity(imported: stored) }
        else {
            identity = try LocalIdentity()
            try files.save(name: "identity",secret: identity.export())
        }
        let clock = Clock()
        self.clock = clock
        node = try Node.open(database: directory.appendingPathComponent("node.sqlite").path, identity: identity,
                             vault: files,wall: { Int64(Date().timeIntervalSince1970*1000)+clock.wall },
                             elapsed: { Int64(DispatchTime.now().uptimeNanoseconds/1000000)+clock.elapsed })
        _ = try node.maintain()
    }

    private final class Clock { var wall: Int64 = 0, elapsed: Int64 = 0 }
    private let clock: Clock

    private func begin(_ fd: Int32, initiator: Bool) throws -> Session {
        do {
            return try queue.sync {
                guard let session = try node.open(initiator: initiator, neighbour: UUID().uuidString, link: .network)
                else { throw Failure.busy }
                session.start()
                return session
            }
        } catch { close(fd); throw error }
    }

    private func meet(_ fd: Int32, _ session: Session) throws -> JSON {
        defer { close(fd) }
        var pending = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        var timeout = timeval(tv_sec: 20,tv_usec: 0)
        _ = setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,socklen_t(MemoryLayout<timeval>.size))
        do {
            while true {
                while let data = queue.sync(execute: { session.poll() }) {
                    let prefix = Data([UInt8(data.count >> 8),UInt8(truncatingIfNeeded: data.count)])
                    try writeAll(prefix+data,fd)
                }
                if queue.sync(execute: { session.closed != nil }) { break }
                var wait = pollfd(fd: fd,events: Int16(POLLIN),revents: 0)
                let ready = poll(&wait,1,1000)
                if ready == 0 { queue.sync { session.tick() }; continue }
                if ready < 0 { throw Failure.io }
                let n = read(fd,&buffer,buffer.count)
                if n <= 0 { break }
                pending.append(contentsOf: buffer.prefix(n))
                while pending.count >= 2 {
                    let size = Int(pending[0])*256 + Int(pending[1])
                    guard (1...1024).contains(size) else { throw Failure.input }
                    if pending.count < size+2 { break }
                    queue.sync { session.received(pending[2..<(size+2)]) }
                    pending = Data(pending.dropFirst(size+2))
                }
            }
        } catch { queue.sync { _ = session.end() }; throw error }
        return queue.sync {
            ["closed":session.closed ?? "disconnected","outcome":String(describing:session.end())]
        }
    }

    private func answer(_ input: JSON) throws -> JSON {
        switch input["do"] as? String {
        case "connect":
            guard let number = input["port"] as? Int64, let port = UInt16(exactly: number), port > 0
            else { throw Failure.input }
            let fd = try socketAt(port).0
            return try meet(fd,begin(fd,initiator: true))
        case "settle":
            guests.wait()
            return [:]
        default: return try queue.sync { try command(input) }
        }
    }

    private func command(_ input: JSON) throws -> JSON {
        func int(_ key: String) throws -> Int64 {
            guard let n = input[key] as? Int64 else { throw Failure.input }
            return n
        }
        func string(_ key: String) throws -> String {
            guard let s = input[key] as? String else { throw Failure.input }
            return s
        }
        func flag(_ key: String) throws -> Bool {
            guard let b = input[key] as? Bool else { throw Failure.input }
            return b
        }
        switch try string("do") {
        case "code":
            guard let me = node.me else { throw Failure.input }
            return ["code":me.code,"safety":me.safetyNumber]
        case "add":
            let (result,c) = try node.addContact(name: string("name"),code: string("code"),inPerson: flag("in_person"))
            let names: [AddResult:String] = [.invalidCode:"invalid_code",.keyChanged:"key_changed",.isSelf:"self",
                                             .duplicateKey:"duplicate_key",.invalidName:"invalid_name"]
            var answer: JSON = ["result":names[result] ?? String(describing:result)]
            answer["contact"] = c?.id
            return answer
        case "verify":
            let id = try int("contact")
            guard let c = try node.contacts().first(where: { $0.id == id }) else { return ["ok":false] }
            return ["ok":try node.verify(contact:id,shown:c.shownKey)]
        case "remove": try node.removeContact(int("contact"))
        case "send":
            let result = try node.send(contact:int("contact"),text:string("text"),days:Int(int("days")))
            let names: [SendResult:String] = [.notVerified:"not_verified",.noIdentity:"no_identity",.tooLong:"too_long"]
            return ["result":names[result] ?? String(describing:result)]
        case "messages":
            let list = try node.messages(contact:int("contact"),limit:1000)
            return ["messages":list.map { m -> JSON in
                ["id":m.id,"text":m.text,"created":m.created,"expires":m.expires,
                 "state":String(describing:m.state),"taken_by":m.takenBy]
            }]
        case "cancel": return ["ok":try node.cancel(message:int("message"))]
        case "delete": return ["ok":try node.delete(message:int("message"))]
        case "receipts": node.receipts = try flag("on")
        case "overview":
            let o = try node.overview()
            return ["carried":o.carried,"travelling":o.travelling,"unread":o.unread,
                    "held_back":o.heldBack,"clock_suspect":o.clockSuspect]
        case "counters": return try node.counters()
        case "advance","wall":
            let ms = try int("ms")
            guard (-1_000_000_000_000...1_000_000_000_000).contains(ms) else { throw Failure.input }
            clock.wall += ms
            if input["do"] as? String == "advance" { clock.elapsed += ms }
        case "maintain": return ["next":try node.maintain()]
        case "listen":
            if listener == nil { listener = try socketAt(0) }
            return ["port":listener?.1 ?? 0,"parallel":true]
        case "export":
            let (data,count) = try node.export()
            return ["data":data.base64EncodedString(),"items":count]
        case "import":
            guard let data = Data(base64Encoded: try string("data")) else { throw Failure.input }
            let r = try node.importFile(data)
            return ["stored":r.stored,"known":r.known,"refused":r.refused,"damaged":r.damaged]
        default: throw Failure.input
        }
        return [:]
    }

    func run() throws {
        while true {
            var fds = [pollfd(fd:0,events:Int16(POLLIN),revents:0),
                       pollfd(fd:listener?.0 ?? -1,events:Int16(POLLIN),revents:0)]
            guard poll(&fds,2,-1) > 0 else { return }
            if fds[1].revents != 0 {
                let fd = accept(fds[1].fd,nil,nil)
                // Reserve before dispatch so the node's two-responder limit also bounds workers.
                if fd >= 0, let session = try? begin(fd,initiator: false) {
                    DispatchQueue.global().async(group: guests) { [self] in _ = try? meet(fd,session) }
                }
            }
            if fds[0].revents == 0 { continue }
            guard let line = readLine() else { return }
            let reply: JSON
            do {
                guard line.utf8.count <= 9_000_000,
                      let input = try JSONSerialization.jsonObject(with: Data(line.utf8)) as? JSON else { throw Failure.input }
                reply = try answer(input)
            } catch { reply = ["error":String(describing:error)] }
            try writeAll(JSONSerialization.data(withJSONObject:reply)+Data([10]),1)
        }
    }
}

_ = signal(SIGPIPE,SIG_IGN)
_ = umask(0o077)
guard CommandLine.arguments.count == 2 else { exit(2) }
do { try Driver(URL(fileURLWithPath:CommandLine.arguments[1])).run() }
catch { FileHandle.standardError.write(Data("Interop: \(error)\n".utf8)); exit(1) }
