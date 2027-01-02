plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.zeroproxy.android"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.zeroproxy.android"
        minSdk = 24
        targetSdk = 35
        versionCode = 1
        versionName = "0.1.0"
        ndk {
            abiFilters += listOf("arm64-v8a")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    // 本地 spike 可使用已核验的 AAR；CI 与其他机器回落到 JitPack coordinate。
    val libboxAar = file("../.tools/libbox-1.14.10.aar")
    if (libboxAar.exists()) {
        implementation(files(libboxAar))
    } else {
        implementation("com.github.singbox-libbox:libbox-android:1.14.10")
    }
}
