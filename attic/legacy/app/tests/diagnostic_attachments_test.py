#!/usr/bin/env python3
"""Source-contract checks only; this does not exercise the Android picker runtime."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
about = (ROOT / "ToolboxApp/app/src/commonMain/kotlin/com/hyperos/xj/pages/AboutPage.kt").read_text()
images = (ROOT / "ToolboxApp/app/src/androidMain/kotlin/com/hyperos/xj/runtime/ProblemImages.android.kt").read_text()
common = (ROOT / "ToolboxApp/app/src/commonMain/kotlin/com/hyperos/xj/runtime/ProblemImages.kt").read_text()
desktop = (ROOT / "ToolboxApp/app/src/desktopMain/kotlin/com/hyperos/xj/runtime/ProblemImages.desktop.kt").read_text()

checks = {
    "picker cancellation is distinct from a successful empty result":
        "List<String>?" in common and "List<String>? = null" in desktop and "if (uris.isEmpty()) return null" in images,
    "cancelled picker leaves attachment count unchanged":
        "if (!picked.isNullOrEmpty())" in about and "else if (picked != null)" in about,
    "picker callback state rejects overlapping requests and drains each result once":
        "private val pendingLock = Any()" in images
        and "private var pickerInFlight = false" in images
        and "if (pickerInFlight) return false" in images
        and "pickerInFlight = false" in images
        and "pending.also { pending = null }" in images
        and "callback?.invoke(uris)" in images,
    "cancelled picker coroutine releases only its own pending callback":
        "fun cancel(onResult: (List<Uri>) -> Unit)" in images
        and "if (pending === onResult) pending = null" in images
        and "cont.invokeOnCancellation { AndroidProblemImages.cancel(onResult) }" in images,
    "overlapping picker request resolves empty without replacing the active request":
        "val launched = AndroidProblemImages.launch(onResult)" in images
        and "if (!launched && cont.isActive) cont.resume(emptyList())" in images
        and "if (launched && !cont.isActive) AndroidProblemImages.cancel(onResult)" in images,
    "new images are staged before the existing set is replaced":
        'val staged = File(ctx.filesDir, ".$DIR_NAME.pending_' in images
        and "if (saved.isEmpty()) return emptyList()" in images
        and "if (out.exists()) check(out.renameTo(backup))" in images
        and "if (!staged.renameTo(out))" in images,
    "discarding the feedback draft clears note and pending images":
        'diagNote = ""' in about and "feedbackNote = diagNote" in about
        and 'writeDiagNote("")' in about and "clearProblemImages()" in about,
    "retry uploads the original package instead of rebuilding":
        "LaunchedEffect(runKey, retryKey)" in about
        and "if (packedRunKey != runKey)" in about
        and "uploadDiagnosticPackage(localPath, note, device)" in about
        and ".clickable { retryKey += 1 }" in about,
    "generation checks the real exit code before trusting the exported path":
        'bridge.execResult(Engine.build("diag", "pack"))' in about
        and "if (result?.success != true)" in about
        and "result?.exitCode" in about
        and about.index("if (result?.success != true)") < about.index('val path = Regex("已导出:'),
    "successful packing clears only the persisted draft after capturing it":
        "val note = diagNote" in about and "FeedbackPage(backdrop, bridge, feedbackNote" in about
        and "packedRunKey = runKey" in about and "clearProblemImages()" in about,
    "stale image state is restored if committing the staged set fails":
        "if (!out.exists() && backup.exists()) check(backup.renameTo(out))" in images
        and "if (out.exists()) backup.deleteRecursively()" in images,
}

failed = [name for name, ok in checks.items() if not ok]
for name, ok in checks.items():
    print(f"{'PASS' if ok else 'FAIL'} {name}")
if failed:
    raise SystemExit(1)
