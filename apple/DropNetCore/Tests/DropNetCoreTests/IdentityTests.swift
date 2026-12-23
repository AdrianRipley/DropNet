// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
@testable import DropNetCore

func hex(_ string: String) -> Data {
    let b = Array(string.utf8)
    func digit(_ x: UInt8) -> UInt8 { x < 58 ? x-48 : x-87 }
    return Data(stride(from: 0,to: b.count,by: 2).map { digit(b[$0])*16 + digit(b[$0+1]) })
}

struct Vector {
    let name: String
    var entries: [(String,String)] = []
    subscript(_ key: String) -> String { entries.first { $0.0 == key }!.1 }
    func data(_ key: String) -> Data { hex(self[key]) }
    func values(_ key: String) -> [Data] { entries.filter { $0.0 == key }.map { hex($0.1) } }
}

let vectors = URL(fileURLWithPath:#filePath).deletingLastPathComponent().deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    .appendingPathComponent("protocol/vectors")

func lines(_ name: String) throws -> [String] {
    try String(contentsOf:vectors.appendingPathComponent(name+".txt"),encoding:.utf8)
        .split(separator:"\n").filter { !$0.hasPrefix("#") }.map(String.init)
}

func cases(_ file: String, _ count: Int) throws -> [Vector] {
    var list: [Vector] = []
    for line in try lines(file) {
        if line.first == "[" { list.append(Vector(name:String(line.dropFirst().dropLast()))) }
        else {
            let pair = line.split(separator:"=",maxSplits:1,omittingEmptySubsequences:false)
            list[list.count-1].entries.append((String(pair[0]),String(pair[1])))
        }
    }
    XCTAssertEqual(list.count,count,file)
    XCTAssertEqual(Set(list.map { $0.name }).count,count,file)
    return list
}

final class IdentityTests: XCTestCase {
    func testManifest() throws {
        let names = try FileManager.default.contentsOfDirectory(atPath:vectors.path)
        let all = ["invalid_codes","key_verdicts","deliveries","hpke","identities","invalid_public_keys","envelopes","unsupported_envelopes","invalid_envelopes",
                   "frames","invalid_frames","values","invalid_values","encounters","invalid_encounters","files"]
        XCTAssertEqual(Set(names),Set(all.map { $0+".txt" } + ["README.md"]))
    }

    func testOfficialHPKE() throws {
        for v in try cases("hpke",1) {
            XCTAssertEqual(try decrypt(v.data("recipient_private"),v.data("info"),v.data("enc"),
                                       v.data("ciphertext"),aad:v.data("aad")),v.data("plaintext"))
        }
    }

    func testIdentitiesAndSlices() throws {
        for v in try cases("identities",3) {
            let raw = v.data("ed_seed") + v.data("x_private")
            let identity = try LocalIdentity(imported:(Data([0])+raw).dropFirst())
            XCTAssertEqual(identity.export(),raw)
            let key = identity.publicIdentity
            XCTAssertEqual(key.ed,v.data("ed_public"))
            XCTAssertEqual(key.x,v.data("x_public"))
            XCTAssertEqual(key.fingerprint,v.data("fingerprint"))
            XCTAssertEqual(key.id,v.data("contact_id"))
            XCTAssertEqual(key.safetyNumber,v["safety_number"])
            XCTAssertEqual(key.code,v["code"])
            XCTAssertEqual(try PublicIdentity(code:key.code),key)
            XCTAssertThrowsError(try PublicIdentity(code:key.code+"="))
            XCTAssertThrowsError(try PublicIdentity(code:String(key.code.dropLast())+"B"))
        }
    }

    func testKeyVerdictsAndCodes() throws {
        for v in try cases("key_verdicts",2) {
            XCTAssertTrue(["ed25519","x25519"].contains(v.name))
            XCTAssertEqual(v["count"],"400")
            let expected = try bits(v.data("valid"),400)
            for i in 0..<400 {
                let key = sha256(Data("DropNet key test ".utf8)+be(Int64(i)))
                XCTAssertEqual(v.name == "ed25519" ? validEd(key) : validX(key),expected[i],"\(v.name) \(i)")
            }
        }
        let node = try Time().node()
        for v in try cases("invalid_codes",15) {
            let code = try XCTUnwrap(String(validating:v.data("code"),as:UTF8.self))
            XCTAssertThrowsError(try PublicIdentity(code:code),v.name)
            XCTAssertEqual(try node.addContact(name:"a",code:code,inPerson:true).0,.invalidCode,v.name)
        }
    }

    func testCanonicalSignatureBounds() throws {
        let r = try LocalIdentity().publicIdentity.ed
        let l = hex("edd3f55c1a631258d69cf7a2def9de1400000000000000000000000000000010")
        var below = l
        below[0] -= 1
        XCTAssertTrue(canonicalSignature(r+below))
        XCTAssertFalse(canonicalSignature(r+l))
        XCTAssertFalse(canonicalSignature(Data([1])+Data(repeating:0,count:31)+below))
    }

    func testBadKeys() throws {
        let key = try LocalIdentity().publicIdentity
        let rows = try lines("invalid_public_keys")
        XCTAssertEqual(rows.count,26)
        for line in rows {
            let parts = line.split(separator:" ",maxSplits:2)
            let raw = hex(String(parts[1]))
            let ed = parts[0] == "ed25519"
            XCTAssertTrue(ed || parts[0] == "x25519")
            XCTAssertThrowsError(try PublicIdentity(ed:ed ? raw : key.ed,x:ed ? key.x : raw),String(parts[2]))
        }
    }

    func testSealed() throws {
        var people: [String:LocalIdentity] = [:]
        for v in try cases("identities",3) {
            people[v.name] = try LocalIdentity(imported:v.data("ed_seed")+v.data("x_private"))
        }
        let bob = people["bob"]!, alice = people["alice"]!
        func pinned(_ id: Data) -> PublicIdentity? {
            [alice,bob].first { $0.publicIdentity.id == id }?.publicIdentity
        }
        for v in try cases("envelopes",28) {
            let e = try Item((Data([1])+v.data("envelope")).dropFirst())
            XCTAssertEqual(e.id,v.data("id"))
            XCTAssertEqual(e.bodyHash,v.data("body_hash"))
            XCTAssertEqual(e.expires,Int64(v["expires"]))
            let receipt = try e.receipt(v.data("secret"))
            XCTAssertEqual(receipt.raw,v.data("receipt"))
            XCTAssertEqual(receipt.id,e.id)
            let extra = v.values("receive_private")
            let m = try e.open(bob,extra:extra,contact:pinned)
            XCTAssertEqual(m.kind,1)
            XCTAssertEqual(m.created,Int64(v["created"]))
            XCTAssertEqual(m.sender,people[v["from"]]?.publicIdentity.id)
            XCTAssertEqual(Data(m.text.utf8),v.data("text"))
            XCTAssertEqual(m.token,v.data("token"))
            var fields: [UInt8:Data] = [:]
            for (k,x) in v.entries where k.hasPrefix("ext_") { fields[UInt8(k.dropFirst(4))!] = hex(x) }
            XCTAssertEqual(m.fields,fields)
            XCTAssertEqual(m.weekly,v.entries.contains { $0 == ("receive_key_counts","1") } ? fields[1] : nil)
            for person in [alice,people["carol"]!] {
                XCTAssertThrowsError(try e.open(person,extra:[],contact:pinned))
            }
            if !extra.isEmpty { XCTAssertThrowsError(try e.open(bob,extra:[],contact:pinned)) }
        }
        for v in try cases("unsupported_envelopes",3) {
            let e = try Item(v.data("envelope"))
            XCTAssertEqual(e.id,v.data("id"))
            let m = try e.open(bob,extra:[],contact:pinned)
            XCTAssertEqual(m.kind,UInt8(v["type"]))
            XCTAssertEqual(m.text,"")
            XCTAssertEqual(m.token,v.data("token"))
            XCTAssertFalse(m.wantsReceipt)
        }
        for v in try cases("invalid_envelopes",41) {
            let e = try Item(v.data("envelope"))
            XCTAssertThrowsError(try e.open(bob,extra:[],contact:pinned),v.name) {
                XCTAssertEqual(($0 as? Rejection)?.rawValue,v["reason"],v.name)
            }
        }
    }

    func testFramesAndFiles() throws {
        for v in try cases("frames",18) {
            let frame = try Frame.decode((Data([0])+v.data("frame")).dropFirst())
            XCTAssertEqual(frame.encode(),v.values("same_as").first ?? v.data("frame"),v.name)
        }
        for v in try cases("invalid_frames",32) { XCTAssertThrowsError(try Frame.decode(v.data("frame")),v.name) }
        for v in try cases("files",11) {
            var items: [Item] = []
            var file = FileReader((Data([0])+v.data("file")).dropFirst())
            while !file.finished { if let raw = file.next() { items.append(try Item(raw)) } }
            XCTAssertEqual(file.damaged,v["damaged"]=="1",v.name)
            XCTAssertEqual(items.map { $0.id },v["items"].split(separator:" ").map { hex(String($0)) })
            if v.name == "envelopes and receipts" { XCTAssertEqual(writeFile(items),v.data("file")) }
        }
    }

    // Validate the shared GATT fixtures against the frame boundary here. DropNetLinks owns the codec.
    func testValueFixtures() throws {
        for invalid in [false,true] {
            for v in try cases(invalid ? "invalid_values" : "values",invalid ? 8 : 3) {
                let values = v.values("value")
                var bytes = Data(), frames: [Data] = [], errors: [Int] = []
                XCTAssertFalse(values.isEmpty)
                for (i,value) in values.enumerated() {
                    guard (2...512).contains(value.count), Int(value[0]&127) == i%128,
                          bytes.count+value.count-1 <= 1024 else { errors.append(i); break }
                    bytes += value.dropFirst()
                    if value[0]&128 != 0 { frames.append(bytes); bytes = Data() }
                }
                if invalid { XCTAssertEqual(errors,[values.count-1],v.name) }
                else {
                    XCTAssertTrue(errors.isEmpty && bytes.isEmpty)
                    XCTAssertEqual(frames,[v.data("frame_1"),v.data("frame_2")])
                    let size = Int(v.name.split(separator:" ")[2])!
                    XCTAssertTrue(values.allSatisfy { $0.count == size || ($0[0]&128 != 0 && $0.count <= size) })
                    for frame in frames { XCTAssertEqual(try Frame.decode(frame).encode(),frame) }
                }
            }
        }
    }
}
