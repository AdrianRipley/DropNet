// SPDX-License-Identifier: GPL-3.0-or-later
#if canImport(Darwin)
import Darwin
#elseif canImport(Glibc)
import Glibc
#endif

/// The part of the network that an interface of this device reaches without a router. Anybody can announce any address:
/// only these are called and answered (protocol/SPEC.md, section 9).
public struct Subnet: Equatable {
    public let interface: UInt32
    public let own: [UInt8]
    private let mask: [UInt8]

    /// Nil when it does not make sense or is so wide that it is not a local network.
    public init?(interface: UInt32, address: [UInt8], mask: [UInt8]) {
        guard address.count == mask.count, let widest = [4: 8, 16: 32][address.count] else { return nil }
        let ones = mask.prefix { $0 == 0xFF }.count
        let bits = ones * 8 + (ones < mask.count ? (~mask[ones]).leadingZeroBitCount : 0)
        let regular = (0..<(mask.count * 8)).allSatisfy { index in
            let bit = UInt8(0x80) >> (index % 8)
            return (mask[index / 8] & bit != 0) == (index < bits)
        }
        guard interface != 0, regular, bits >= widest, plain(address).count == mask.count else { return nil }
        self.interface = interface
        own = plain(address)
        self.mask = mask
    }

    fileprivate func contains(_ address: [UInt8]) -> Bool {
        address.count == own.count && zip(zip(address, own), mask).allSatisfy { ($0.0 ^ $0.1) & $1 == 0 }
    }
}

/// Whether `address` can be reached directly from `interface`, or from any when it is nil, and is not this device.
public func isOnLink(_ address: [UInt8], interface: UInt32?, _ subnets: [Subnet]) -> Bool {
    let address = plain(address)
    return !subnets.contains { $0.own == address }
        && subnets.contains { (interface == nil || $0.interface == interface) && $0.contains(address) }
}

/// Use the same bytes and interface for validation and connection, even if discovery took several seconds.
public func localDestination(_ address: [UInt8], interface: UInt32, _ subnets: [Subnet]) -> [UInt8]? {
    guard interface != 0, isOnLink(address, interface: interface, subnets) else { return nil }
    return plain(address)
}

/// A DNS-SD target must end in a real local label. An escaped dot can belong to a different label.
public func localTarget(_ name: String) -> Bool {
    let suffix = ".local."
    guard name.lowercased().hasSuffix(suffix) else { return false }
    let prefix = name.dropLast(suffix.count)
    guard !prefix.isEmpty, prefix.last != "." else { return false }
    return prefix.reversed().prefix { $0 == "\\" }.count.isMultiple(of: 2)
}

/// One name for each address, whatever its form. It stays in the link, like every address.
public func addressName(_ address: [UInt8]) -> String { plain(address).map { String($0) }.joined(separator: ".") }

/// An IPv4 address inside IPv6 as IPv4; without the interface number that Apple's kernel can hide in link-local ones.
private func plain(_ address: [UInt8]) -> [UInt8] {
    guard address.count == 16 else { return address }
    if address.prefix(12) == [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xFF, 0xFF] { return Array(address.suffix(4)) }
    guard address[0] == 0xFE, address[1] & 0xC0 == 0x80 else { return address }
    return address.prefix(2) + [0, 0] + address.suffix(12)
}

/// Bytes of an IPv4 or IPv6 address, nil for anything else. A mask can be shorter than its type says, and without family.
public func addressBytes(_ address: UnsafePointer<sockaddr>, family: Int32? = nil) -> [UInt8]? {
    let family = family ?? Int32(address.pointee.sa_family)
    guard let (offset, count) = [AF_INET: (4, 4), AF_INET6: (8, 16)][family] else { return nil }
    #if canImport(Darwin)
    let length = Int(address.pointee.sa_len)
    #else
    let length = offset + count
    #endif
    let bytes = UnsafeRawPointer(address)
    return (offset..<offset + count).map { $0 < length ? bytes.load(fromByteOffset: $0, as: UInt8.self) : 0 }
}

/// Subnets of the interfaces that are up now, without tunnels, which lead elsewhere.
public func ownSubnets() -> [Subnet] {
    var first: UnsafeMutablePointer<ifaddrs>?
    guard getifaddrs(&first) == 0 else { return [] }
    defer { freeifaddrs(first) }
    var found: [Subnet] = []
    var at = first
    while let entry = at?.pointee {
        at = entry.ifa_next
        guard entry.ifa_flags & UInt32(IFF_UP) != 0, entry.ifa_flags & UInt32(IFF_LOOPBACK | IFF_POINTOPOINT) == 0,
              let address = entry.ifa_addr, let netmask = entry.ifa_netmask, let own = addressBytes(address),
              let mask = addressBytes(netmask, family: Int32(address.pointee.sa_family)),
              let subnet = Subnet(interface: if_nametoindex(entry.ifa_name), address: own, mask: mask) else { continue }
        found.append(subnet)
    }
    return found
}
