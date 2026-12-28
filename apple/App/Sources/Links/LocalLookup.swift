// SPDX-License-Identifier: GPL-3.0-or-later
import dnssd
import DropNetLinks
import Foundation
import Network

/// Where an announced neighbour is, asked only with multicast DNS on one interface: names outside `local.` are never
/// looked up. Network.framework would do this inside the connection, without showing the address before calling it.
/// Used on one queue only; the owner keeps it until `done` or `cancel`.
final class LocalLookup {
    struct Place {
        let address: [UInt8]
        let port: UInt16
        /// Number of the interface where it was found.
        let interface: UInt32
    }

    private let queue: DispatchQueue
    private let accept: ([UInt8], UInt32) -> Bool
    private var done: ((Place?) -> Void)?
    private var service: DNSServiceRef?
    private var requestedInterface: UInt32 = 0
    private var port: UInt16 = 0

    /// `accept` tells whether an address on an interface may be called: the first one that may is the answer.
    init(queue: DispatchQueue, accept: @escaping ([UInt8], UInt32) -> Bool, done: @escaping (Place?) -> Void) {
        self.queue = queue; self.accept = accept; self.done = done
    }

    deinit { stop() }

    func start(name: String, type: String, interface: UInt32) {
        requestedInterface = interface
        var service: DNSServiceRef?
        let context = Unmanaged.passUnretained(self).toOpaque()
        let error = DNSServiceResolve(&service, 0, interface, name, type, "local.", { _, _, interface, error, _, host, port, _, _, context in
            guard let context else { return }
            let lookup = Unmanaged<LocalLookup>.fromOpaque(context).takeUnretainedValue()
            lookup.resolved(error == 0 ? host.map { String(cString: $0) } : nil, UInt16(bigEndian: port), interface)
        }, context)
        run(service, error)
    }

    /// Nothing is answered after this.
    func cancel() {
        done = nil
        stop()
    }

    private func resolved(_ host: String?, _ port: UInt16, _ interface: UInt32) {
        stop()
        guard let host, localTarget(host), interface != 0, interface == requestedInterface, port >= 1_024 else {
            finish(nil)
            return
        }
        self.port = port
        var service: DNSServiceRef?
        let both = DNSServiceProtocol(kDNSServiceProtocol_IPv4 | kDNSServiceProtocol_IPv6)
        let context = Unmanaged.passUnretained(self).toOpaque()
        let flags = DNSServiceFlags(kDNSServiceFlagsForceMulticast)
        let error = DNSServiceGetAddrInfo(&service, flags, interface, both, host, { _, flags, interface, error, _, address, _, context in
            guard let context, error == 0, flags & DNSServiceFlags(kDNSServiceFlagsAdd) != 0, let address,
                  let bytes = addressBytes(address) else { return }
            Unmanaged<LocalLookup>.fromOpaque(context).takeUnretainedValue().found(bytes, interface)
        }, context)
        run(service, error)
    }

    private func found(_ address: [UInt8], _ interface: UInt32) {
        if accept(address, interface) { finish(Place(address: address, port: port, interface: interface)) }
    }

    private func run(_ service: DNSServiceRef?, _ error: DNSServiceErrorType) {
        guard error == 0, let service else { finish(nil); return }
        self.service = service
        guard DNSServiceSetDispatchQueue(service, queue) == 0 else { finish(nil); return }
    }

    private func finish(_ place: Place?) {
        stop()
        let done = done
        self.done = nil
        done?(place)
    }

    private func stop() {
        if let service { DNSServiceRefDeallocate(service) }
        service = nil
    }
}
