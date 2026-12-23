buildscript {
    // Patched versions of libraries that the Android Gradle plugin and lint still bring in vulnerable versions of.
    // Build tools only, never the app. Delete this list and both uses once a stable Android Gradle plugin has them.
    val patchedBuildTools by extra(
        listOf(
            "org.bouncycastle:bcprov-jdk18on:1.86",
            "org.bouncycastle:bcpkix-jdk18on:1.86",
            "org.bouncycastle:bcutil-jdk18on:1.86",
            "com.google.guava:guava:33.7.2-jre",
            "org.bitbucket.b_c:jose4j:0.9.6",
            "org.jdom:jdom2:2.0.6.1",
            "org.apache.commons:commons-lang3:3.18.0",
            "org.apache.httpcomponents:httpclient:4.5.14",
        ),
    )
    dependencies.constraints { patchedBuildTools.forEach { add("classpath", it) } }
}

plugins {
    alias(libs.plugins.android.application) apply false
    alias(libs.plugins.kotlin.android) apply false
    alias(libs.plugins.kotlin.serialization) apply false
    alias(libs.plugins.kotlin.multiplatform) apply false
    alias(libs.plugins.android.library) apply false
}

// Lint resolves its own copy of these libraries, separately from the build classpath.
val patchedBuildTools: List<String> by extra
subprojects {
    configurations.matching { it.name == "androidLintTool" }.configureEach {
        patchedBuildTools.forEach { dependencyConstraints.add(project.dependencies.constraints.create(it)) }
    }
}
