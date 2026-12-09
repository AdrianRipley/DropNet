// SPDX-License-Identifier: GPL-3.0-or-later
plugins {
    id("org.jetbrains.kotlin.jvm")
}

kotlin { jvmToolchain(17) }

dependencies {
    // Lightweight API only (HPKE, Ed25519, X25519); the JCA provider is never registered.
    implementation("org.bouncycastle:bcprov-jdk18on:1.87")
    testImplementation("junit:junit:4.13.2")
}

tasks.test { useJUnit() }
