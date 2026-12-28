// SPDX-License-Identifier: GPL-3.0-or-later
@preconcurrency import AVFoundation
import Combine
import CoreMedia
import SwiftUI
import Vision
#if os(iOS)
import UIKit
#else
import AppKit
#endif

/// Shows the camera until `found` accepts a QR code. Images stay in memory and are thrown away at once.
struct ScannerView: View {
    let found: (String) -> Bool
    @StateObject private var camera = Camera()
    @Environment(\.openURL) private var openURL

    var body: some View {
        Group {
            switch camera.state {
            case .starting: ProgressView()
            case .running:
                CameraPreview(session: camera.session)
                    .ignoresSafeArea(edges: .bottom)
                    .overlay(alignment: .bottom) {
                        Text("Point the camera at the code")
                            .rainFont(.label).multilineTextAlignment(.center)
                            .foregroundStyle(Color("RainText"))
                            .padding(16).background(Color("RainCanvas"), in: RoundedRectangle(cornerRadius: 20))
                            .padding(24)
                    }
                    .accessibilityElement()
                    .accessibilityLabel("Camera. Point it at the code.")
            case .denied:
                ContentUnavailableView {
                    Label("DropNet may not use the camera", systemImage: "video.slash")
                        .rainFont(.title)
                } description: {
                    Text("You can allow it in the settings of the system, or paste the code instead.")
                        .rainFont(.body).foregroundStyle(RainDetail())
                } actions: {
                    #if os(iOS)
                    Button("Open Settings") { if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) } }
                        .buttonStyle(RainAction())
                    #endif
                }
            case .missing:
                ContentUnavailableView {
                    Label("No camera", systemImage: "video.slash").rainFont(.title)
                } description: {
                    Text("Paste the code instead.").rainFont(.body).foregroundStyle(RainDetail())
                }
            }
        }
        .rainPage()
        .task { await camera.start() }
        .onDisappear { camera.stop() }
        .onChange(of: camera.text) { _, text in
            if let text, found(text) { camera.stop() }
        }
    }
}

@MainActor
private final class Camera: NSObject, ObservableObject {
    enum State { case starting, running, denied, missing }

    @Published private(set) var state = State.starting
    /// The last QR code seen.
    @Published private(set) var text: String?
    nonisolated(unsafe) let session = AVCaptureSession()
    /// Starting and stopping a session blocks, so it is not done on the main thread.
    private nonisolated let queue = DispatchQueue(label: "org.dropnet.camera")

    func start() async {
        #if DEBUG
        if Participation.isInvented, ProcessInfo.processInfo.arguments.contains("-camera-denied") {
            state = .denied
            return
        }
        #endif
        let allowed = await AVCaptureDevice.requestAccess(for: .video)
        // The view can be gone while the system asks.
        guard !Task.isCancelled else { return }
        guard allowed else { state = .denied; return }
        if session.inputs.isEmpty {
            let output = AVCaptureVideoDataOutput()
            guard let device = AVCaptureDevice.default(for: .video), let input = try? AVCaptureDeviceInput(device: device),
                  session.canAddInput(input), session.canAddOutput(output) else { state = .missing; return }
            output.alwaysDiscardsLateVideoFrames = true
            output.setSampleBufferDelegate(self, queue: queue)
            session.addInput(input)
            session.addOutput(output)
        }
        state = .running
        queue.async { [session] in session.startRunning() }
    }

    nonisolated func stop() { queue.async { [session] in if session.isRunning { session.stopRunning() } } }
}

extension Camera: AVCaptureVideoDataOutputSampleBufferDelegate {
    nonisolated func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer,
                                   from connection: AVCaptureConnection) {
        guard let image = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        let request = VNDetectBarcodesRequest()
        request.symbologies = [.qr]
        try? VNImageRequestHandler(cvPixelBuffer: image, options: [:]).perform([request])
        guard let text = request.results?.first?.payloadStringValue else { return }
        DispatchQueue.main.async { MainActor.assumeIsolated { if self.text != text { self.text = text } } }
    }
}

#if os(iOS)
private struct CameraPreview: UIViewRepresentable {
    let session: AVCaptureSession

    final class Preview: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
    }

    func makeUIView(context: Context) -> Preview {
        let view = Preview()
        if let layer = view.layer as? AVCaptureVideoPreviewLayer {
            layer.session = session
            layer.videoGravity = .resizeAspectFill
        }
        return view
    }

    func updateUIView(_ view: Preview, context: Context) {}
}
#else
private struct CameraPreview: NSViewRepresentable {
    let session: AVCaptureSession

    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        let layer = AVCaptureVideoPreviewLayer(session: session)
        layer.videoGravity = .resizeAspectFill
        view.layer = layer
        view.wantsLayer = true
        return view
    }

    func updateNSView(_ view: NSView, context: Context) {}
}
#endif
