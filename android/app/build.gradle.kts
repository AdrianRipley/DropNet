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
        versionCode = 4
        versionName = "0.7.0-dev"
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
    testImplementation("junit:junit:4.13.2")
    implementation(project(":core"))
    // QR codes, writing and reading. Apache-2.0.
    implementation("com.google.zxing:core:3.5.4")
}

// The offline Android checks run lintDebug. Include the app's local policy tests there.
tasks.matching { it.name == "lintDebug" }.configureEach { dependsOn("testDebugUnitTest") }
