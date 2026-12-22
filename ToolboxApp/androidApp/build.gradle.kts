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
val releaseKeystorePath: File? = System.getenv("REZHALE_RELEASE_KEYSTORE")
    ?.takeIf { it.isNotBlank() }
    ?.let { File(it.replaceFirst("~", System.getProperty("user.home"))).absoluteFile }
val releaseStorePassword = System.getenv("REZHALE_RELEASE_STORE_PASSWORD")?.takeIf { it.isNotBlank() }
val releaseKeyAlias = System.getenv("REZHALE_RELEASE_KEY_ALIAS")?.takeIf { it.isNotBlank() }
val releaseKeyPassword = System.getenv("REZHALE_RELEASE_KEY_PASSWORD")?.takeIf { it.isNotBlank() }
val allowDebugReleaseSigning = System.getenv("REZHALE_ALLOW_DEBUG_RELEASE_SIGNING") == "1"
require(releaseKeystorePath == null ||
    (releaseStorePassword != null && releaseKeyAlias != null && releaseKeyPassword != null)) {
    "配置 REZHALE_RELEASE_KEYSTORE 时必须同时配置 store password、key alias 和 key password 环境变量"
}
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

gradle.taskGraph.whenReady {
    val buildsRelease = allTasks.any {
        it.project == project && it.name.contains("Release")
    }
    require(!buildsRelease || releaseKeystorePath != null || allowDebugReleaseSigning) {
        "正式 release 构建必须配置原签名 keystore。仅本地开发可显式设置 REZHALE_ALLOW_DEBUG_RELEASE_SIGNING=1"
    }
}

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
                storeFile = releaseKeystorePath ?: registeredKeystorePath.takeIf { allowDebugReleaseSigning }
                storePassword = releaseStorePassword ?: "android".takeIf { allowDebugReleaseSigning }
                keyAlias = releaseKeyAlias ?: "androiddebugkey".takeIf { allowDebugReleaseSigning }
                keyPassword = releaseKeyPassword ?: "android".takeIf { allowDebugReleaseSigning }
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