pluginManagement {
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android.*")
                includeGroupByRegex("com\\.google.*")
                includeGroupByRegex("androidx.*")
            }
        }
        mavenCentral()
        gradlePluginPortal()
    }
}

plugins {
    id("org.gradle.toolchains.foojay-resolver-convention") version "1.0.0"
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

// 壳架构（v4）：唯一运行模块 = 纯 Java 的 WebView 壳 :androidApp。
// 旧 Compose/KMP 层（原 :app / :backdrop）已移入 ../legacy，不再参与构建。
rootProject.name = "热炸了工具箱"

include(":androidApp")
include(":xposed-stubs")