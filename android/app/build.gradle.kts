// SPDX-License-Identifier: GPL-3.0-or-later
plugins { id("com.android.application") }

android {
    namespace = "org.dropnet.demo"
    compileSdk { version = release(36) { minorApiLevel = 1 } }
    buildToolsVersion = "36.1.0"
    defaultConfig {
        applicationId = "org.dropnet.demo"
        minSdk = 26
        targetSdk = 36
        versionCode = 2
        versionName = "0.5.0-demo"
        testInstrumentationRunner = "org.dropnet.demo.SelfTestInstrumentation"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }
}
dependencies {
    implementation(project(":core"))
    // QR encoder only (no camera, no AndroidX). Apache-2.0.
    implementation("com.google.zxing:core:3.5.4")
}
