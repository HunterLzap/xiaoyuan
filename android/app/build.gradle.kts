plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
}

android {
    namespace = "com.ryan406.xiaoyuan"
    compileSdk = 35
    // 锁定构建工具版本，避免 AGP 自动下载默认的 34.0.0，保持精简工具链
    buildToolsVersion = "35.0.0"

    defaultConfig {
        applicationId = "com.ryan406.xiaoyuan"
        minSdk = 26
        targetSdk = 35
        val resolvedVersionName = (project.findProperty("appVersionName") as? String)
            ?.trim()
            ?.removePrefix("v")
            ?.takeIf { it.isNotEmpty() }
            ?: run {
                val versionFile = rootProject.file("../desktop_app/version.py")
                val match = if (versionFile.exists()) {
                    Regex("""APP_VERSION\s*=\s*["']([^"']+)["']""").find(versionFile.readText())
                } else {
                    null
                }
                match?.groupValues?.getOrNull(1)?.trim()?.removePrefix("v") ?: "0.1.2"
            }
        val semverParts = resolvedVersionName.substringBefore("-").split(".").mapNotNull { it.toIntOrNull() }
        val major = semverParts.getOrElse(0) { 0 }
        val minor = semverParts.getOrElse(1) { 1 }
        val patch = semverParts.getOrElse(2) { 0 }
        versionCode = maxOf(1, major * 10000 + minor * 100 + patch)
        versionName = resolvedVersionName
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        compose = true
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
}

dependencies {
    // Compose BOM 统一管理 Compose 版本
    implementation(platform("androidx.compose:compose-bom:2024.10.01"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")

    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.navigation:navigation-compose:2.8.3")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.6")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.6")
    implementation("androidx.datastore:datastore-preferences:1.1.1")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.9.0")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")

    debugImplementation("androidx.compose.ui:ui-tooling")
}
