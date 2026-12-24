// SPDX-License-Identifier: GPL-3.0-or-later
plugins {
    id("org.jetbrains.kotlin.jvm")
}

kotlin { jvmToolchain(17) }

dependencies {
    // Lightweight API only (HPKE, Ed25519, X25519); the JCA provider is never registered.
    implementation("org.bouncycastle:bcprov-jdk18on:1.87")
    testImplementation("junit:junit:4.13.2")
    // Runs the node on a real SQLite in the tests; it is not in the app. Apache-2.0.
    testImplementation("org.xerial:sqlite-jdbc:3.55.0.0")
}

// The test vectors shared by all implementations.
val vectors = rootDir.resolve("../protocol/vectors")

tasks.test {
    useJUnit()
    systemProperty("dropnet.vectors", vectors.path)
    inputs.dir(vectors)
}

// For protocol/interop: after this task, `java -cp "$(cat core/build/interop.classpath)" org.dropnet.core.InteropNodeKt FOLDER`
// starts the program that lives among the tests, without Gradle.
tasks.register("interopClasspath") {
    val classpath = sourceSets.test.get().runtimeClasspath
    val target = layout.buildDirectory.file("interop.classpath")
    dependsOn(tasks.testClasses)
    inputs.files(classpath)
    outputs.file(target)
    doLast { target.get().asFile.writeText(classpath.asPath) }
}
