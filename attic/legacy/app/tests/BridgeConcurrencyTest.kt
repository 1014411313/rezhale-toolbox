package com.hyperos.xj.runtime

import java.io.File
import java.io.FileNotFoundException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking

object ConcurrencyFixture {
    private val rootReads = AtomicInteger()
    private val currentRoot = AtomicReference(statusJson(82))
    private val firstRootStarted = CountDownLatch(1)
    private val firstRootRelease = CountDownLatch(1)
    private val saveStarted = CountDownLatch(1)
    private val saveRelease = CountDownLatch(1)
    private val snapshotStarted = CountDownLatch(1)
    private val snapshotRelease = CountDownLatch(1)
    private val currentSnapshot = AtomicReference(snapshotJson(9, System.currentTimeMillis() / 1000))
    @Volatile var blockFirstRoot = false
    @Volatile var blockSave = false
    @Volatile var freshSnapshot = false
    @Volatile var blockFirstSnapshot = false
    @Volatile var snapshotReads = 0

    fun reset(rootSoc: Int, blockRoot: Boolean = false, blockCommand: Boolean = false, snapshot: Boolean = false, blockSnapshot: Boolean = false) {
        rootReads.set(0)
        currentRoot.set(statusJson(rootSoc))
        blockFirstRoot = blockRoot
        blockSave = blockCommand
        freshSnapshot = snapshot
        blockFirstSnapshot = blockSnapshot
        currentSnapshot.set(snapshotJson(9, System.currentTimeMillis() / 1000))
        snapshotReads = 0
    }

    fun updateRoot(soc: Int) {
        currentRoot.set(statusJson(soc))
    }

    fun updateSnapshot(soc: Int) {
        currentSnapshot.set(snapshotJson(soc, System.currentTimeMillis() / 1000 + 2))
    }

    fun read(file: File): String {
        if (file.path.endsWith("status.json")) {
            snapshotReads++
            if (freshSnapshot) {
                val snapshot = currentSnapshot.get()
                if (blockFirstSnapshot && snapshotReads == 1) {
                    snapshotStarted.countDown()
                    check(snapshotRelease.await(5, TimeUnit.SECONDS)) { "snapshot barrier timed out" }
                }
                return snapshot
            }
            throw FileNotFoundException("ENOENT")
        }
        throw FileNotFoundException("EACCES (Permission denied)")
    }

    suspend fun readRootStatus(command: String): ExecResult {
        if (command == Engine.readLive()) return ExecResult("", 1)
        val read = rootReads.incrementAndGet()
        if (blockFirstRoot && read == 1) {
            firstRootStarted.countDown()
            check(firstRootRelease.await(5, TimeUnit.SECONDS)) { "root barrier timed out" }
            return ExecResult(statusJson(33), 0)
        }
        return ExecResult(currentRoot.get(), 0)
    }

    suspend fun runCommand(command: String): ExecResult {
        if (command == "save") {
            saveStarted.countDown()
            if (blockSave) check(saveRelease.await(5, TimeUnit.SECONDS)) { "save barrier timed out" }
        }
        return ExecResult("saved", 0)
    }

    fun awaitFirstRoot() = check(firstRootStarted.await(5, TimeUnit.SECONDS)) { "first root read did not start" }
    fun releaseFirstRoot() = firstRootRelease.countDown()
    fun awaitSave() = check(saveStarted.await(5, TimeUnit.SECONDS)) { "save command did not start" }
    fun releaseSave() = saveRelease.countDown()
    fun awaitSnapshot() = check(snapshotStarted.await(5, TimeUnit.SECONDS)) { "snapshot read did not start" }
    fun releaseSnapshot() = snapshotRelease.countDown()
    fun rootReadCount() = rootReads.get()

    private fun statusJson(soc: Int) =
        "{\"cap\":\"$soc\",\"status\":\"Discharging\",\"temp\":\"300\",\"volt\":\"4000000\",\"curr\":\"0\",\"module_version\":\"test\"}"

    private fun snapshotJson(soc: Int, ts: Long) =
        "{\"cap\":\"$soc\",\"status\":\"Discharging\",\"temp\":\"300\",\"volt\":\"4000000\",\"curr\":\"0\",\"ts\":\"$ts\"}"
}

object AppVisibility {
    object visible { @Volatile var value = true }
    object statusRevision { @Volatile var intValue = 0 }
}

private fun checkStatus(condition: Boolean, message: String) {
    check(condition) { message }
    println("PASS $message")
}

fun main() = runBlocking {
    concurrentSourceCacheAccess()
    oldRootResponseCannotOverwriteSavedState()
    oldSnapshotResponseCannotOverwriteSavedState()
    readDuringSaveWaitsForCommittedState()
    cancelledSaveStillPublishesStatusRevisionAndDirtyState()
    println("ALL PASS bridge concurrency")
}

private suspend fun concurrentSourceCacheAccess() {
    val cache = StatusSourceCache(clock = { 10_000L }, readText = { file ->
        if (file.name == "capacity") "0" else "{\"ts\":\"10\"}"
    })
    val ready = CountDownLatch(12)
    val start = CountDownLatch(1)
    val done = CountDownLatch(12)
    val failure = AtomicReference<Throwable?>()
    repeat(12) { worker ->
        Thread {
            ready.countDown()
            try {
                check(start.await(5, TimeUnit.SECONDS)) { "cache start barrier timed out" }
                repeat(500) { index ->
                    val path = "/sys/class/power_supply/$worker/$index"
                    cache.cooledDown(path)
                    cache.markUnreadable(path, 10L)
                    cache.cooledDown(path)
                    cache.markReadable(path)
                    check(cache.readNode(File("/sys/class/power_supply/battery/capacity"), 20L, 5L) == "0")
                    check(cache.readSnapshot(
                        listOf(File("snapshot-a"), File("snapshot-b")), 5_000L, 20L, 5L,
                    ) { mapOf("ts" to "10") }?.get("ts") == "10")
                }
            } catch (t: Throwable) {
                failure.compareAndSet(null, t)
            } finally {
                done.countDown()
            }
        }.start()
    }
    check(ready.await(5, TimeUnit.SECONDS)) { "cache workers did not become ready" }
    start.countDown()
    check(done.await(10, TimeUnit.SECONDS)) { "cache workers did not finish" }
    failure.get()?.let { throw AssertionError("concurrent source cache access failed", it) }
    checkStatus(true, "12 concurrent readers safely share source cooldown maps")
}

private suspend fun oldRootResponseCannotOverwriteSavedState() {
    ConcurrencyFixture.reset(rootSoc = 82, blockRoot = true)
    val bridge = createToolboxBridge()
    val read = kotlinx.coroutines.CoroutineScope(Dispatchers.Default).async { bridge.readStatus() }
    ConcurrencyFixture.awaitFirstRoot()
    ConcurrencyFixture.updateRoot(82)
    val save = bridge.exec("save")
    checkStatus(save == "saved", "save finishes while a previous root response is blocked")
    ConcurrencyFixture.releaseFirstRoot()
    val status = read.await()
    checkStatus(status.soc == 82, "late pre-save RootBase response cannot replace saved value")
    checkStatus(ConcurrencyFixture.rootReadCount() >= 2, "stale RootBase is discarded and refreshed")
}

private suspend fun oldSnapshotResponseCannotOverwriteSavedState() {
    ConcurrencyFixture.reset(rootSoc = 82, snapshot = true, blockSnapshot = true)
    val bridge = createToolboxBridge()
    val read = kotlinx.coroutines.CoroutineScope(Dispatchers.Default).async { bridge.readStatus() }
    ConcurrencyFixture.awaitSnapshot()
    ConcurrencyFixture.updateRoot(77)
    ConcurrencyFixture.updateSnapshot(77)
    checkStatus(bridge.exec("save") == "saved", "save finishes while an old snapshot response is blocked")
    ConcurrencyFixture.releaseSnapshot()
    val status = read.await()
    checkStatus(status.soc == 77, "late pre-save timestamped snapshot cannot replace saved value")
}

private suspend fun readDuringSaveWaitsForCommittedState() {
    ConcurrencyFixture.reset(rootSoc = 68, blockCommand = true, snapshot = true)
    val bridge = createToolboxBridge()
    val scope = kotlinx.coroutines.CoroutineScope(Dispatchers.Default)
    val save = scope.launch { bridge.exec("save") }
    ConcurrencyFixture.awaitSave()
    val read = scope.async { bridge.readStatus() }
    kotlinx.coroutines.delay(50L)
    checkStatus(ConcurrencyFixture.snapshotReads == 0, "status read waits while a state-changing command is in flight")
    ConcurrencyFixture.updateRoot(68)
    ConcurrencyFixture.releaseSave()
    save.join()
    checkStatus(read.await().soc == 68, "overlapping status read observes committed root value")
}

private suspend fun cancelledSaveStillPublishesStatusRevisionAndDirtyState() {
    ConcurrencyFixture.reset(rootSoc = 91, blockCommand = true, snapshot = true)
    AppVisibility.statusRevision.intValue = 0
    val bridge = createToolboxBridge()
    val scope = kotlinx.coroutines.CoroutineScope(Dispatchers.Default)
    val save = scope.launch { bridge.exec("save") }
    ConcurrencyFixture.awaitSave()
    save.cancel()
    ConcurrencyFixture.releaseSave()
    save.cancelAndJoin()
    checkStatus(AppVisibility.statusRevision.intValue == 1, "cancelled save still increments statusRevision")
    val status = bridge.readStatus()
    checkStatus(ConcurrencyFixture.snapshotReads > 0, "post-save status read sees a fresh snapshot candidate")
    checkStatus(status.soc == 91, "cancelled save keeps statusDirty and returns refreshed RootBase")
}
