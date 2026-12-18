plugins {
    alias(libs.plugins.android.application)
}

// 签名：沿用 state/workspace.json 里登记的证书，保证新壳与背屏 hook 同一签名，
// 覆盖安装不会变成两个应用、也不会让 LSPosed 作用域失效。
// 这里用纯字符串查找取 JSON 字符串值：构建脚本里不写正则，避免转义踩坑。
fun jsonString(raw: String, key: String, searchFrom: Int = 0): String? {
    val marker = "\"" + key + "\""
    val keyAt = raw.indexOf(marker, searchFrom)
    if (keyAt < 0) return null
    val colon = raw.indexOf(':', keyAt + marker.length)
    if (colon < 0) return null
    val start = raw.indexOf('"', colon + 1)
    if (start < 0) return null
    val end = raw.indexOf('"', start + 1)
    if (end < 0) return null
    return raw.substring(start + 1, end)
}

val workspaceJson: String? = rootProject.file("../state/workspace.json")
    .takeIf { it.isFile }
    ?.readText()

val registeredKeystorePath: File? = workspaceJson
    ?.let { raw ->
        val signingAt = raw.indexOf("\"android_signing\"")
        val keyAt = if (signingAt >= 0) jsonString(raw, "keystore", signingAt) else null
        keyAt ?: jsonString(raw, "keystore")
    }
    ?.let { path -> File(path.replaceFirst("~", System.getProperty("user.home"))).absoluteFile }

// 版本源：仓库根 app.prop（新应用独立版本线，与旧模块无关）。
val appProp: Map<String, String> = rootProject.file("../app.prop")
    .takeIf { it.isFile }
    ?.readLines()
    ?.mapNotNull { line ->
        val idx = line.indexOf('=')
        if (idx <= 0) null else line.substring(0, idx).trim() to line.substring(idx + 1).trim()
    }
    ?.toMap()
    ?: emptyMap()

android {
    namespace = "com.hyperos.xj"
    compileSdk = 37
    buildToolsVersion = "37.0.0"

    defaultConfig {
        applicationId = "com.rezhale.toolbox"
        minSdk = 23
        targetSdk = 37
        versionCode = appProp["versionCode"]?.toIntOrNull() ?: 1
        versionName = appProp["version"] ?: "0.0.0"
    }

    buildTypes {
        release {
            signingConfig = signingConfigs.create("registeredRelease") {
                storeFile = registeredKeystorePath
                storePassword = "android"
                keyAlias = "androiddebugkey"
                keyPassword = "android"
            }
            isDebuggable = false
            isMinifyEnabled = false
        }
    }

    // 壳不含 Compose / Kotlin：UI 全在 assets/ui 下，原生只负责 WebView、桥接与背屏 LSP。
    buildFeatures {
        compose = false
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_11
        targetCompatibility = JavaVersion.VERSION_11
    }

    androidResources {
        ignoreAssetsPattern = "!.svn:!.git:!.ds_store:!*.scc:!CVS:!thumbs.db:!picasa.ini:!*~"
        noCompress += "mp4"
    }

    packaging {
        resources {
            excludes += arrayOf(
                "DebugProbesKt.bin",
                "kotlin-tooling-metadata.json",
                "kotlin/**",
                "META-INF/*.version",
                "META-INF/**/LICENSE.txt"
            )
        }
    }

    lint {
        checkReleaseBuilds = false
    }
}

dependencies {
    // 只保留系统 API 与 Xposed 编译期 stub（stub 绝不可打进 APK）。
    compileOnly(project(":xposed-stubs"))
}