plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.zeroproxy.android"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.zeroproxy.android"
        // java.util.Base64 在 Android 8.0 (API 26) 起可用；面板卡片同样标注 Android 8+。
        minSdk = 26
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
    // ensure_libbox.sh 在本地与 CI 中校验同一个锁定 AAR，避免 exists() 改变依赖来源。
    val libboxAar = file("../.tools/libbox-1.14.10.aar")
    require(libboxAar.isFile()) { "Missing libbox AAR; run bash ensure_libbox.sh first" }
    implementation(files(libboxAar))
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("net.i2p.crypto:eddsa:0.3.0")
    implementation("androidx.core:core:1.13.1")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}
