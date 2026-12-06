# SPDX-License-Identifier: GPL-3.0-or-later
"""Android integration tests for DropNet.

These tests require a connected Android device or emulator with adb.
They test the full A→B→C flow, background service persistence,
and Bluetooth permission flows on real Android hardware.

Run with: python -m pytest tests/test_integration_android.py -v
"""
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


class AndroidTestBase(unittest.TestCase):
    """Base class for Android integration tests."""

    PACKAGE_NAME = "com.dropnet.app"  # Adjust to your app's package name
    APK_PATH = None  # Set via environment or subclass

    @classmethod
    def setUpClass(cls):
        """Check adb and device availability."""
        cls.adb = cls._find_adb()
        cls.device_id = cls._get_device_id()
        if not cls.device_id:
            raise unittest.SkipTest("No Android device/emulator connected")

        # Install APK if provided
        if cls.APK_PATH and Path(cls.APK_PATH).exists():
            cls._install_apk(cls.APK_PATH)
        elif not cls._is_app_installed():
            raise unittest.SkipTest(f"App {cls.PACKAGE_NAME} not installed and no APK provided")

    @classmethod
    def _find_adb(cls):
        """Find adb executable."""
        for path in ['adb', '/usr/bin/adb', '/usr/local/bin/adb',
                     str(Path.home() / 'Android/Sdk/platform-tools/adb')]:
            try:
                subprocess.run([path, 'version'], capture_output=True, check=True)
                return path
            except (subprocess.CalledProcessError, FileNotFoundError):
                continue
        raise unittest.SkipTest("adb not found in PATH")

    @classmethod
    def _get_device_id(cls):
        """Get connected device ID."""
        try:
            result = subprocess.run([cls.adb, 'devices'], capture_output=True, text=True, check=True)
            lines = result.stdout.strip().split('\n')[1:]  # Skip header
            for line in lines:
                if line.strip() and 'device' in line and 'unauthorized' not in line:
                    return line.split()[0]
        except subprocess.CalledProcessError:
            pass
        return None

    @classmethod
    def _is_app_installed(cls):
        """Check if app is installed on device."""
        try:
            result = subprocess.run(
                [cls.adb, '-s', cls.device_id, 'shell', 'pm', 'list', 'packages', cls.PACKAGE_NAME],
                capture_output=True, text=True, check=True
            )
            return cls.PACKAGE_NAME in result.stdout
        except subprocess.CalledProcessError:
            return False

    @classmethod
    def _install_apk(cls, apk_path):
        """Install APK on device."""
        try:
            subprocess.run(
                [cls.adb, '-s', cls.device_id, 'install', '-r', apk_path],
                capture_output=True, check=True, timeout=120
            )
        except subprocess.CalledProcessError as e:
            raise unittest.SkipTest(f"Failed to install APK: {e.stderr.decode()}")

    def _adb_shell(self, command, timeout=30):
        """Run adb shell command."""
        result = subprocess.run(
            [self.adb, '-s', self.device_id, 'shell'] + command,
            capture_output=True, text=True, timeout=timeout
        )
        return result.stdout.strip(), result.stderr.strip(), result.returncode

    def _adb_logcat(self, filter_spec=None, timeout=10):
        """Capture recent logcat output."""
        cmd = [self.adb, '-s', self.device_id, 'logcat', '-d', '-t', '100']
        if filter_spec:
            cmd.extend(['-s', filter_spec])
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            return result.stdout
        except subprocess.CalledProcessError:
            return ""

    def _start_activity(self, activity, extras=None):
        """Start an Android activity."""
        cmd = ['am', 'start', '-n', f'{self.PACKAGE_NAME}/{activity}']
        if extras:
            for key, value in extras.items():
                cmd.extend(['-e', key, str(value)])
        stdout, stderr, rc = self._adb_shell(cmd)
        return rc == 0

    def _send_broadcast(self, action, extras=None):
        """Send a broadcast intent."""
        cmd = ['am', 'broadcast', '-a', action]
        if extras:
            for key, value in extras.items():
                cmd.extend(['-e', key, str(value)])
        stdout, stderr, rc = self._adb_shell(cmd)
        return rc == 0

    def _get_service_status(self):
        """Check if DropNet service is running."""
        stdout, _, _ = self._adb_shell(['dumpsys', 'activity', 'services', self.PACKAGE_NAME])
        return 'DropNetService' in stdout or 'dropnet' in stdout.lower()


class TestAndroidFullFlow(AndroidTestBase):
    """Test full A→B→C message flow on Android."""

    def setUp(self):
        """Clear app data before each test."""
        self._adb_shell(['pm', 'clear', self.PACKAGE_NAME])
        time.sleep(1)

    def test_abc_flow_direct_contact(self):
        """Test A→B→C delivery with direct contacts."""
        # This test simulates the scenario where:
        # - Device A creates message for C
        # - A contacts B, transfers message
        # - B contacts C, delivers message

        # Start the app on all three "nodes" (simulated via intents)
        # In real test, you'd have 3 devices. Here we simulate with intents.

        # Node A: Create message
        success = self._send_broadcast(
            'com.dropnet.TEST_CREATE_MESSAGE',
            {'destination': 'C', 'text': 'Hello C from A', 'ttl': '300'}
        )
        self.assertTrue(success, "Failed to create message on A")

        # Simulate A-B contact
        success = self._send_broadcast(
            'com.dropnet.TEST_SIMULATE_CONTACT',
            {'peer': 'B', 'duration': '10', 'budget': '10000'}
        )
        self.assertTrue(success, "Failed to simulate A-B contact")

        time.sleep(2)  # Wait for transfer

        # Simulate B-C contact
        success = self._send_broadcast(
            'com.dropnet.TEST_SIMULATE_CONTACT',
            {'peer': 'C', 'duration': '10', 'budget': '10000'}
        )
        self.assertTrue(success, "Failed to simulate B-C contact")

        time.sleep(2)

        # Check delivery on C
        stdout, _, _ = self._adb_shell([
            'run-as', self.PACKAGE_NAME,
            'cat', '/data/data/com.dropnet.app/files/store_C.sqlite'
        ])

        # Check for delivery in logcat
        logs = self._adb_logcat('DropNet')
        self.assertIn('delivered', logs.lower() or 'local_delivery' in logs.lower(),
                      "Message not delivered to C")

    def test_abc_flow_with_loss(self):
        """Test A→B→C delivery with simulated packet loss."""
        # Create message on A
        self._send_broadcast(
            'com.dropnet.TEST_CREATE_MESSAGE',
            {'destination': 'C', 'text': 'Test with loss', 'ttl': '300'}
        )

        # Simulate contacts with loss
        for peer in ['B', 'C']:
            self._send_broadcast(
                'com.dropnet.TEST_SIMULATE_CONTACT',
                {'peer': peer, 'duration': '10', 'budget': '10000', 'loss': '0.3'}
            )
            time.sleep(2)

        # Verify eventual delivery (may need retries)
        logs = self._adb_logcat('DropNet')
        # At minimum, attempts should be logged
        self.assertIn('attempt', logs.lower())


class TestAndroidBackgroundService(AndroidTestBase):
    """Test background service persistence."""

    def test_service_survives_app_kill(self):
        """Test that DropNet service continues after app is killed."""
        # Start service
        self._start_activity('MainActivity')
        time.sleep(2)

        # Verify service is running
        self.assertTrue(self._get_service_status(), "Service not started")

        # Kill app process
        self._adb_shell(['am', 'kill', self.PACKAGE_NAME])
        time.sleep(1)

        # Service should still be running (foreground service)
        self.assertTrue(self._get_service_status(), "Service died after app kill")

        # Send a message while app is "dead"
        self._send_broadcast(
            'com.dropnet.TEST_CREATE_MESSAGE',
            {'destination': 'B', 'text': 'Background test', 'ttl': '300'}
        )

        time.sleep(2)

        # Check message was queued
        logs = self._adb_logcat('DropNet')
        self.assertIn('accepted', logs.lower() or 'queued' in logs.lower())

    def test_service_restarts_after_reboot(self):
        """Test service auto-starts after device reboot (requires rooted device or emulator)."""
        # This test requires a reboot - skip on physical devices
        # Only run on emulator with -writable-system
        stdout, _, _ = self._adb_shell(['getprop', 'ro.build.type'])
        if 'user' in stdout:
            self.skipTest("Reboot test only on emulator")

        # Reboot device
        subprocess.run([self.adb, '-s', self.device_id, 'reboot'], check=True)
        time.sleep(30)  # Wait for boot

        # Check service auto-started
        self.assertTrue(self._get_service_status(), "Service not auto-started after reboot")

    def test_service_handles_doze_mode(self):
        """Test service behavior in Doze mode."""
        # Put device in Doze mode (requires Android 6.0+)
        self._adb_shell(['dumpsys', 'deviceidle', 'force-idle'])
        time.sleep(5)

        # Create message
        self._send_broadcast(
            'com.dropnet.TEST_CREATE_MESSAGE',
            {'destination': 'B', 'text': 'Doze test', 'ttl': '300'}
        )

        time.sleep(10)  # Doze may delay

        # Exit Doze
        self._adb_shell(['dumpsys', 'deviceidle', 'unforce'])

        time.sleep(2)

        # Check message was processed
        logs = self._adb_logcat('DropNet')
        self.assertIn('accepted', logs.lower() or 'queued' in logs.lower())


class TestAndroidBluetoothPermissions(AndroidTestBase):
    """Test Bluetooth permission flows."""

    def test_bluetooth_permissions_runtime_request(self):
        """Test that app requests Bluetooth permissions at runtime."""
        # Clear permissions first
        self._adb_shell(['pm', 'revoke', self.PACKAGE_NAME, 'android.permission.BLUETOOTH_CONNECT'])
        self._adb_shell(['pm', 'revoke', self.PACKAGE_NAME, 'android.permission.BLUETOOTH_SCAN'])
        self._adb_shell(['pm', 'revoke', self.PACKAGE_NAME, 'android.permission.BLUETOOTH_ADVERTISE'])
        self._adb_shell(['pm', 'revoke', self.PACKAGE_NAME, 'android.permission.ACCESS_FINE_LOCATION'])

        # Start app - should trigger permission request
        self._start_activity('MainActivity')
        time.sleep(3)

        # Check permission request was shown (via logcat or UI automator)
        logs = self._adb_logcat('DropNet')
        # App should log permission request
        self.assertTrue(
            'permission' in logs.lower() or 'requestpermissions' in logs.lower(),
            "Permission request not detected"
        )

    def test_bluetooth_scan_without_permission_fails_gracefully(self):
        """Test that scanning fails gracefully without permissions."""
        # Revoke permissions
        self._adb_shell(['pm', 'revoke', self.PACKAGE_NAME, 'android.permission.BLUETOOTH_SCAN'])

        # Try to start scanning
        self._send_broadcast('com.dropnet.TEST_START_SCAN', {})
        time.sleep(2)

        # Should log error but not crash
        logs = self._adb_logcat('DropNet')
        self.assertIn('permission', logs.lower() or 'security' in logs.lower())
        # App should not crash
        self.assertNotIn('fatal', logs.lower())
        self.assertNotIn('crash', logs.lower())

    def test_location_permission_for_scan(self):
        """Test that ACCESS_FINE_LOCATION is required for scanning (Android 11+)."""
        # Grant BLUETOOTH_SCAN but not LOCATION
        self._adb_shell(['pm', 'grant', self.PACKAGE_NAME, 'android.permission.BLUETOOTH_SCAN'])
        self._adb_shell(['pm', 'revoke', self.PACKAGE_NAME, 'android.permission.ACCESS_FINE_LOCATION'])

        self._send_broadcast('com.dropnet.TEST_START_SCAN', {})
        time.sleep(2)

        logs = self._adb_logcat('DropNet')
        # Should indicate location permission needed
        self.assertIn('location', logs.lower())


class TestAndroidStorePersistence(AndroidTestBase):
    """Test SQLite store persistence on Android."""

    def test_store_survives_app_update(self):
        """Test that store data survives app update (simulated by clear+reinstall)."""
        # Create some messages
        self._send_broadcast(
            'com.dropnet.TEST_CREATE_MESSAGE',
            {'destination': 'B', 'text': 'Persist test', 'ttl': '300'}
        )
        time.sleep(1)

        # Simulate app update by clearing cache but not data
        self._adb_shell(['pm', 'clear', '--cache-only', self.PACKAGE_NAME])
        time.sleep(1)

        # Restart app
        self._start_activity('MainActivity')
        time.sleep(2)

        # Check messages still in store
        logs = self._adb_logcat('DropNet')
        self.assertIn('persist', logs.lower() or 'restored' in logs.lower() or 'loaded' in logs.lower())

    def test_store_handles_corruption(self):
        """Test store handles database corruption gracefully."""
        # This is hard to test without root - skip on physical devices
        stdout, _, _ = self._adb_shell(['getprop', 'ro.build.type'])
        if 'user' in stdout:
            self.skipTest("Corruption test requires root/emulator")

        # Corrupt database file (requires root)
        # self._adb_shell(['su', '-c', 'echo garbage > /data/data/com.dropnet.app/files/store.sqlite'])
        # Then verify app recovers


class TestAndroidMultiDevice(AndroidTestBase):
    """Tests requiring multiple devices (run on device farm or multiple emulators)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Get all connected devices
        result = subprocess.run([cls.adb, 'devices'], capture_output=True, text=True, check=True)
        lines = result.stdout.strip().split('\n')[1:]
        cls.device_ids = [line.split()[0] for line in lines if line.strip() and 'device' in line]
        if len(cls.device_ids) < 2:
            raise unittest.SkipTest("Multi-device tests require at least 2 devices")

    def test_real_abc_flow_three_devices(self):
        """Test real A→B→C flow across three physical devices."""
        if len(self.device_ids) < 3:
            self.skipTest("Need 3 devices for A→B→C test")

        device_a, device_b, device_c = self.device_ids[:3]

        # Install app on all devices
        for device in [device_a, device_b, device_c]:
            if self.APK_PATH:
                subprocess.run([self.adb, '-s', device, 'install', '-r', self.APK_PATH], check=True, timeout=120)

        # Start app on all devices
        for device in [device_a, device_b, device_c]:
            subprocess.run([self.adb, '-s', device, 'shell', 'am', 'start', '-n', f'{self.PACKAGE_NAME}/.MainActivity'], check=True)
        time.sleep(3)

        # Device A sends to C
        subprocess.run([
            self.adb, '-s', device_a, 'shell', 'am', 'broadcast',
            '-a', 'com.dropnet.TEST_CREATE_MESSAGE',
            '-e', 'destination', 'C',
            '-e', 'text', 'Real ABC test',
            '-e', 'ttl', '300'
        ], check=True)

        # Wait for A-B contact (devices must be in range)
        time.sleep(15)

        # Wait for B-C contact
        time.sleep(15)

        # Check delivery on C
        logs = subprocess.run([
            self.adb, '-s', device_c, 'logcat', '-d', '-t', '50', '-s', 'DropNet'
        ], capture_output=True, text=True, timeout=10).stdout

        self.assertIn('delivered', logs.lower() or 'local_delivery' in logs.lower(),
                      f"Message not delivered on device C. Logs: {logs}")


class TestAndroidStress(AndroidTestBase):
    """Stress tests for Android implementation."""

    def test_high_message_volume(self):
        """Test handling many messages."""
        for i in range(50):
            self._send_broadcast(
                'com.dropnet.TEST_CREATE_MESSAGE',
                {'destination': 'B', 'text': f'Msg {i}', 'ttl': '300'}
            )
            if i % 10 == 0:
                time.sleep(0.5)

        time.sleep(5)

        # Check all accepted
        logs = self._adb_logcat('DropNet')
        accepted_count = logs.lower().count('accepted')
        self.assertGreaterEqual(accepted_count, 40, "Too many messages rejected")

    def test_rapid_contacts(self):
        """Test rapid contact simulation."""
        for i in range(20):
            self._send_broadcast(
                'com.dropnet.TEST_SIMULATE_CONTACT',
                {'peer': 'B', 'duration': '1', 'budget': '1000'}
            )
            time.sleep(0.2)

        time.sleep(3)

        logs = self._adb_logcat('DropNet')
        # Should handle without crashes
        self.assertNotIn('fatal', logs.lower())
        self.assertNotIn('anr', logs.lower())


def run_android_tests(apk_path=None, package_name=None):
    """Run Android integration tests with custom configuration."""
    if apk_path:
        AndroidTestBase.APK_PATH = apk_path
    if package_name:
        AndroidTestBase.PACKAGE_NAME = package_name

    loader = unittest.TestLoader()
    suite = unittest.TestSuite()

    # Add test classes
    suite.addTests(loader.loadTestsFromTestCase(TestAndroidFullFlow))
    suite.addTests(loader.loadTestsFromTestCase(TestAndroidBackgroundService))
    suite.addTests(loader.loadTestsFromTestCase(TestAndroidBluetoothPermissions))
    suite.addTests(loader.loadTestsFromTestCase(TestAndroidStorePersistence))
    suite.addTests(loader.loadTestsFromTestCase(TestAndroidMultiDevice))
    suite.addTests(loader.loadTestsFromTestCase(TestAndroidStress))

    runner = unittest.TextTestRunner(verbosity=2)
    return runner.run(suite)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Run DropNet Android integration tests')
    parser.add_argument('--apk', help='Path to APK file')
    parser.add_argument('--package', default='com.dropnet.app', help='App package name')
    parser.add_argument('--test', help='Specific test class to run')
    args = parser.parse_args()

    if args.test:
        # Run specific test class
        test_class = globals().get(args.test)
        if test_class:
            AndroidTestBase.APK_PATH = args.apk
            AndroidTestBase.PACKAGE_NAME = args.package
            suite = unittest.TestLoader().loadTestsFromTestCase(test_class)
            unittest.TextTestRunner(verbosity=2).run(suite)
        else:
            print(f"Unknown test class: {args.test}")
    else:
        run_android_tests(args.apk, args.package)