// SPDX-License-Identifier: GPL-3.0-or-later
#if os(iOS)
import UIKit

/// Hides the whole app, also what is presented above the first screen, whenever it is not in use: iOS keeps a picture
/// of it for the list of open apps.
@MainActor
final class Cover: NSObject {
    private var windows: [ObjectIdentifier: UIWindow] = [:]

    func watch() {
        let center = NotificationCenter.default
        center.addObserver(self, selector: #selector(hide(_:)), name: UIScene.willDeactivateNotification, object: nil)
        center.addObserver(self, selector: #selector(show(_:)), name: UIScene.didActivateNotification, object: nil)
        center.addObserver(self, selector: #selector(show(_:)), name: UIScene.didDisconnectNotification, object: nil)
    }

    @objc private func hide(_ note: Notification) {
        guard let scene = note.object as? UIWindowScene, windows[ObjectIdentifier(scene)] == nil else { return }
        let page = UIViewController()
        page.view.backgroundColor = UIColor(named: "RainCanvas") ?? .systemBackground
        let name = UIImageView(image: UIImage(named: "RainSignature"))
        name.tintColor = UIColor(named: "RainLink") ?? .label
        name.contentMode = .scaleAspectFit
        name.translatesAutoresizingMaskIntoConstraints = false
        page.view.addSubview(name)
        NSLayoutConstraint.activate([name.centerXAnchor.constraint(equalTo: page.view.centerXAnchor),
                                     name.centerYAnchor.constraint(equalTo: page.view.centerYAnchor)])
        let window = UIWindow(windowScene: scene)
        window.rootViewController = page
        window.windowLevel = UIWindow.Level(rawValue: UIWindow.Level.alert.rawValue + 1)
        window.isHidden = false
        windows[ObjectIdentifier(scene)] = window
    }

    @objc private func show(_ note: Notification) {
        guard let scene = note.object as? UIScene else { return }
        windows.removeValue(forKey: ObjectIdentifier(scene))?.isHidden = true
    }
}
#endif
