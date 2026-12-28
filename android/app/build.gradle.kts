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
        versionCode = 5
        versionName = "0.7.0-dev"
        testInstrumentationRunner = "org.dropnet.demo.SelfTestInstrumentation"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    // Missing or incomplete inputs leave the release unsigned. Never reuse the debug config.
    val location = providers.environmentVariable("DROPNET_KEYSTORE").orNull
    val alias = providers.environmentVariable("DROPNET_KEY_ALIAS").orNull
    val storePass = providers.environmentVariable("DROPNET_STORE_PASSWORD").orNull
    val keyPass = providers.environmentVariable("DROPNET_KEY_PASSWORD").orNull
    val releaseKey = if (!location.isNullOrBlank() && !alias.isNullOrBlank() &&
        !storePass.isNullOrBlank() && !keyPass.isNullOrBlank()) {
        val path = File(location)
        require(path.isAbsolute && !path.canonicalFile.startsWith(rootDir.parentFile.canonicalFile)) {
            "DROPNET_KEYSTORE must be an absolute path outside the repository"
        }
        signingConfigs.create("release") {
            storeFile = path
            storePassword = storePass
            keyAlias = alias
            keyPassword = keyPass
        }
    } else null
    buildTypes {
        release {
            signingConfig = releaseKey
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
