# SPDX-License-Identifier: GPL-3.0-or-later
# The app uses no reflection and no AndroidX. Manifest components are kept by AGP automatically.
# The instrumentation runner is referenced only from the test APK's manifest/command line.
-keep class org.dropnet.demo.SelfTestInstrumentation { *; }
