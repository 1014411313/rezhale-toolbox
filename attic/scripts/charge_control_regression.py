#!/usr/bin/env python3
"""隔离回归：APL 游标、inf/APL 电流控制和 charge_control_limit 节点边界。

所有节点、状态和命令均由临时目录桩提供，不访问真实 /sys、/data、/storage，
也不执行设备命令。
"""

import ast
import hashlib
import json
import os
import posixpath
import re
import stat
import sys
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = ROOT
APL = ROOT / "engine/lib/apl.sh"
POWER = ROOT / "engine/lib/power.sh"
THERMAL = ROOT / "engine/lib/thermal.sh"
PRIVATE_PATH = None
NULL_DEVICE = None
SANDBOX_ROOT = None
FIXTURE_WRITE_VERIFIED = False
EXTERNAL_SENTINEL = None
EXTERNAL_SENTINEL_ID = None
SHELL = "/usr/bin/dash"
STRACE = "/usr/bin/strace"
TRUSTED_PATH = "/usr/bin:/bin"
EVIDENCE_ROOT = None
TRACE_CASE = "startup"
TRACE_COUNTER = 0
TRACE_TOTALS = {}
TRACE_SUMMARIES = []
SAFE_TMP_ROOTS = {}
TRACED_TMP_ROOTS = {}
LAST_TRACE_SUMMARY = None


_PATH_ROOT_CANDIDATES = ("/system_dlkm", "/system_ext", "/system", "/vendor_dlkm", "/vendor", "/odm_dlkm", "/odm", "/sys", "/proc", "/data", "/storage", "/dev", "/mnt", "/product", "/my_product", "/apex", "/linkerconfig", "/sdcard", "/cache", "/metadata", "/persist", "/tmp")
_PATH_ROOTS = _PATH_ROOT_CANDIDATES
_ABSOLUTE_LITERAL = re.compile(r"(?<![A-Za-z0-9_./])(/(?:[A-Za-z0-9_.-]+)(?:/[A-Za-z0-9_.-]+)*)")
_COMMANDS = (
    "awk", "basename", "cat", "chattr", "chcon", "chmod", "chown", "cksum", "cmp",
    "cp", "cut", "date", "dirname", "find", "grep", "head", "ls", "md5sum", "mkdir",
    "mktemp", "mv", "od", "pgrep", "readlink", "rm", "rmdir", "sed", "sha256sum",
    "sort", "stat", "tail", "tr", "wc", "sh", "touch", "uname",
)
_COMMAND_STUBS = ("am", "dumpsys", "flock", "getprop", "mount", "nsenter", "pm", "reboot", "resetprop", "restart", "setprop", "settings", "start", "stop", "svc", "umount")


def _fixture_path(root, prefix):
    name = prefix.lstrip("/").replace("/", "_")
    return root / "fs" / name


def _discover_path_roots():
    global _PATH_ROOTS, _HOST_PATH
    discovered = set()
    for path in (ROOT / "engine").rglob("*.sh"):
        if path.is_symlink() or not path.is_file():
            raise AssertionError(f"unsafe engine shell source: {path}")
        text = path.read_text(encoding="utf-8")
        for match in _ABSOLUTE_LITERAL.finditer(text):
            root = "/" + match[1].split("/", 2)[1]
            if root in _PATH_ROOT_CANDIDATES:
                discovered.add(root)
    required = {"/sys", "/proc", "/data", "/storage", "/dev", "/system", "/system_ext",
                "/vendor", "/odm", "/mnt", "/my_product", "/product", "/vendor_dlkm", "/tmp"}
    if not required <= set(_PATH_ROOT_CANDIDATES):
        raise AssertionError(f"required host roots are not mapped: {sorted(required - set(_PATH_ROOT_CANDIDATES))}")
    _PATH_ROOTS = tuple(sorted(set(_PATH_ROOT_CANDIDATES) | discovered, key=lambda item: (-len(item), item)))
    _HOST_PATH = re.compile(r"(?<![A-Za-z0-9_./])(" + "|".join(map(re.escape, _PATH_ROOTS)) + r")(?=$|[^A-Za-z0-9_.-])")
    print("engine literal path roots: " + json.dumps(sorted(discovered), separators=(",", ":")), flush=True)
    print("mapped host roots: " + json.dumps(list(_PATH_ROOTS), separators=(",", ":")), flush=True)


_HOST_PATH = re.compile(r"(?<![A-Za-z0-9_./])(" + "|".join(map(re.escape, _PATH_ROOTS)) + r")(?=$|[^A-Za-z0-9_.-])")
_HOST_TMP = re.compile(r"(?<![A-Za-z0-9_./])/tmp(?=$|/|[^A-Za-z0-9_.-])")


def _rewrite_path_text(text, fixture_root):
    marker = "\x00XJ_SANDBOX_ROOT\x00"
    root = os.fspath(fixture_root)
    protected = text.replace(root, marker) if root else text
    rewritten = _HOST_PATH.sub(lambda match: str(_fixture_path(fixture_root, match[0])), protected)
    return rewritten.replace(marker, root) if root else rewritten


def _assert_no_host_paths(text):
    root = os.fspath(SANDBOX_ROOT or "")
    protected = text.replace(root, "\x00XJ_SANDBOX_ROOT\x00") if root else text
    for pattern in (_HOST_PATH,):
        if match := pattern.search(protected):
            raise AssertionError(f"unmapped host path at {match.start()}: {match[0]}")


def _rewrite_isolated_paths(path, fixture_root):
    text = _rewrite_path_text(path.read_text(encoding="utf-8"), fixture_root)
    _assert_no_host_paths(text)
    fixture_write(path, text)


def _assert_private_tree(root):
    root = Path(root)
    root_stat = root.lstat()
    if (not stat.S_ISDIR(root_stat.st_mode) or root_stat.st_nlink < 2 or
            root_stat.st_uid != os.geteuid() or stat.S_IMODE(root_stat.st_mode) != 0o700):
        raise AssertionError(f"unsafe fixture root: {root}")
    for base, dirs, files in os.walk(root, followlinks=False):
        base_path = Path(base)
        for name in dirs:
            item = base_path / name
            info = item.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise AssertionError(f"unsafe fixture directory: {item}")
        for name in files:
            item = base_path / name
            info = item.lstat()
            if (stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                    info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
                raise AssertionError(f"unsafe fixture file: {item}")


def _secure_tmp_root(prefix):
    root = Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp"))
    info = root.lstat()
    if (root.parent != Path("/tmp") or stat.S_IMODE(info.st_mode) != 0o700 or
            not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink < 2):
        raise AssertionError(f"unsafe temporary root: {root}")
    SAFE_TMP_ROOTS[root] = (info.st_dev, info.st_ino)
    return root


def _register_tmp_root(root):
    root = Path(root)
    if root.parent != Path("/tmp") or root.name in ("", ".", ".."):
        raise AssertionError("temporary root must be an immediate /tmp child")
    tmp_fd = os.open("/tmp", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(root.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=tmp_fd)
    finally:
        os.close(tmp_fd)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or
                stat.S_IMODE(info.st_mode) != 0o700 or (root.lstat().st_dev, root.lstat().st_ino) != (info.st_dev, info.st_ino)):
            raise AssertionError(f"unsafe or replaced temporary root: {root}")
        SAFE_TMP_ROOTS[root] = (info.st_dev, info.st_ino)
        TRACED_TMP_ROOTS[root] = (info.st_dev, info.st_ino)
        return root
    finally:
        os.close(fd)


def _open_tmp_root(root):
    root = Path(root)
    if root.parent != Path("/tmp") or root.name in ("", ".", ".."):
        raise AssertionError("temporary root must be an immediate /tmp child")
    tmp_fd = os.open("/tmp", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        root_fd = os.open(root.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=tmp_fd)
    finally:
        os.close(tmp_fd)
    info = os.fstat(root_fd)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or
            stat.S_IMODE(info.st_mode) != 0o700 or
            SAFE_TMP_ROOTS.get(root) != (info.st_dev, info.st_ino)):
        os.close(root_fd)
        raise AssertionError(f"unsafe or replaced temporary root: {root}")
    return root_fd


def _fixture_root_fd():
    if SANDBOX_ROOT is None:
        raise AssertionError("fixture sandbox is not initialized")
    return _open_tmp_root(SANDBOX_ROOT)


def _read_fixture_file(path):
    parent_fd, name = _fixture_parent_fd(path)
    fd = None
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink not in (1, 2) or info.st_uid != os.geteuid():
            raise AssertionError(f"unsafe fixture read: {path}")
        chunks = []
        while chunk := os.read(fd, 1024 * 1024):
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        if fd is not None:
            os.close(fd)
        os.close(parent_fd)


def _read_peer_tmp_file(root, name):
    root_fd = _open_tmp_root(root)
    fd = None
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
        info = os.fstat(fd)
        expected = SAFE_TMP_ROOTS[Path(root)]
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink not in (1, 2) or info.st_uid != os.geteuid() or
                (info.st_dev, info.st_ino) == expected or stat.S_IMODE(info.st_mode) != 0o600):
            raise AssertionError(f"unsafe peer fixture read: {root}/{name}")
        chunks = []
        while chunk := os.read(fd, 1024 * 1024):
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        if fd is not None:
            os.close(fd)
        os.close(root_fd)


def _validate_fixture_directory(fd, path):
    info = os.fstat(fd)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or
            stat.S_IMODE(info.st_mode) & 0o077):
        raise AssertionError(f"unsafe fixture directory: {path}")
    return info


def _fixture_relative(path):
    raw = os.fspath(path)
    root_text = os.fspath(SANDBOX_ROOT)
    if not raw.startswith(root_text + os.sep):
        raise AssertionError(f"fixture path escapes sandbox: {raw}")
    components = raw[len(root_text) + 1:].split(os.sep)
    if not components or any(part in ("", ".", "..") for part in components):
        raise AssertionError(f"unsafe fixture path: {raw}")
    return Path(*components)


def _fixture_parent_fd(path):
    relative = _fixture_relative(path)
    path = Path(path)
    parent_fd = _fixture_root_fd()
    try:
        current = SANDBOX_ROOT
        for component in relative.parts[:-1]:
            current = current / component
            next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
            _validate_fixture_directory(next_fd, current)
            os.close(parent_fd)
            parent_fd = next_fd
        return parent_fd, relative.name
    except BaseException:
        os.close(parent_fd)
        raise


def fixture_write(path, content, mode=None, *, new=False):
    parent_fd, name = _fixture_parent_fd(path)
    fd = None
    try:
        flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            fd = os.open(name, flags | os.O_CREAT | os.O_EXCL, mode if mode is not None else 0o600, dir_fd=parent_fd)
        except FileExistsError:
            if new:
                raise
            fd = os.open(name, flags, dir_fd=parent_fd)
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()):
            raise AssertionError(f"unsafe fixture file: {path}")
        if mode is not None:
            os.fchmod(fd, mode)
        os.ftruncate(fd, 0)
        with os.fdopen(fd, "wb") as stream:
            fd = None
            stream.write(content if isinstance(content, bytes) else content.encode("utf-8"))
    finally:
        if fd is not None:
            os.close(fd)
        os.close(parent_fd)
    return Path(path)


def _safe_new_file(path, content, mode=0o600):
    return fixture_write(path, content, mode, new=True)


def fixture_mkdir(path, mode=0o700, parents=False, exist_ok=False):
    relative = _fixture_relative(path)
    path = Path(path)
    parent_fd = _fixture_root_fd()
    try:
        for index, component in enumerate(relative.parts):
            is_target = index == len(relative.parts) - 1
            try:
                os.mkdir(component, mode if is_target else 0o700, dir_fd=parent_fd)
            except FileExistsError:
                if is_target and not exist_ok:
                    raise
            next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
            info = _validate_fixture_directory(next_fd, path)
            os.close(parent_fd)
            parent_fd = next_fd
    finally:
        os.close(parent_fd)
    return path


def fixture_unlink(path, missing_ok=False):
    parent_fd, name = _fixture_parent_fd(path)
    try:
        try:
            os.unlink(name, dir_fd=parent_fd)
        except FileNotFoundError:
            if not missing_ok:
                raise
    finally:
        os.close(parent_fd)


def fixture_rmdir(path):
    parent_fd, name = _fixture_parent_fd(path)
    try:
        os.rmdir(name, dir_fd=parent_fd)
    finally:
        os.close(parent_fd)


def fixture_link(target, path, *, symbolic=False, directory=False):
    path_parent_fd, path_name = _fixture_parent_fd(path)
    target_parent_fd = None
    try:
        target_text = os.fspath(target)
        external_tmp = EXTERNAL_SENTINEL is not None and target_text == os.fspath(EXTERNAL_SENTINEL)
        target_root = Path(target_text).parent
        if external_tmp and target_root in SAFE_TMP_ROOTS and target_root != SANDBOX_ROOT:
            target_parent_fd = _open_tmp_root(target_root)
            target_name = Path(target_text).name
        else:
            target_parent_fd, target_name = _fixture_parent_fd(target)
        target_fd = os.open(target_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK |
                            (os.O_DIRECTORY if directory else 0), dir_fd=target_parent_fd)
        try:
            info = os.fstat(target_fd)
            expected = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
            if external_tmp and (EXTERNAL_SENTINEL_ID != (info.st_dev, info.st_ino) or
                                 info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600):
                raise AssertionError("external link target is not the private selftest sentinel")
            if not expected or (not directory and info.st_nlink != 1):
                raise AssertionError(f"unsafe fixture link target: {target}")
        finally:
            os.close(target_fd)
        if symbolic:
            os.symlink(target_text, path_name, target_is_directory=directory, dir_fd=path_parent_fd)
        elif directory:
            raise AssertionError("directory hard links are forbidden")
        else:
            os.link(target_name, path_name, src_dir_fd=target_parent_fd, dst_dir_fd=path_parent_fd,
                    follow_symlinks=False)
    finally:
        if target_parent_fd is not None:
            os.close(target_parent_fd)
        os.close(path_parent_fd)


def fixture_unlink_external_tmp(path):
    path = Path(path)
    if (path != EXTERNAL_SENTINEL or path.parent not in SAFE_TMP_ROOTS or
            path.parent == SANDBOX_ROOT):
        raise AssertionError(f"external unlink is restricted to the peer sentinel: {path}")
    parent_fd = _open_tmp_root(path.parent)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        try:
            info = os.fstat(fd)
            if ((info.st_dev, info.st_ino) != EXTERNAL_SENTINEL_ID or
                    not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                    stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.geteuid()):
                raise AssertionError("external sentinel changed before unlink")
        finally:
            os.close(fd)
        os.unlink(path.name, dir_fd=parent_fd)
    finally:
        os.close(parent_fd)


def fixture_write_selftest(root, external_root):
    global SANDBOX_ROOT, FIXTURE_WRITE_VERIFIED, EXTERNAL_SENTINEL, EXTERNAL_SENTINEL_ID
    root = Path(root)
    SANDBOX_ROOT = root
    FIXTURE_WRITE_VERIFIED = False
    _open_tmp_root(root)
    _assert_private_tree(root)
    probe = root / "probe"
    root_fd = _fixture_root_fd()
    try:
        os.mkdir("probe", 0o700, dir_fd=root_fd)
    finally:
        os.close(root_fd)
    probe_fd = os.open("probe", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=_fixture_root_fd())
    try:
        info = os.fstat(probe_fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise AssertionError("unsafe writer-test probe directory")
        sentinel_fd = os.open("sentinel", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                              0o600, dir_fd=probe_fd)
        try:
            info = os.fstat(sentinel_fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
                raise AssertionError("unsafe writer-test sentinel")
            os.write(sentinel_fd, b"private fixture sentinel\x00\n")
        finally:
            os.close(sentinel_fd)
    finally:
        os.close(probe_fd)
    sentinel = probe / "sentinel"
    original = b"private fixture sentinel\x00\n"
    if _read_fixture_file(sentinel) != original:
        raise AssertionError("writer-test sentinel seed mismatch")
    rejected = 0

    def reject(path, writer):
        nonlocal rejected
        try:
            writer(path, b"must not be written\n")
        except (AssertionError, OSError):
            rejected += 1
        else:
            raise AssertionError(f"fixture writer accepted an unsafe path: {path}")
        if _read_fixture_file(sentinel) != original:
            raise AssertionError("fixture writer changed sentinel bytes")

    for kind in ("symlink", "hardlink"):
        alias = probe / kind
        fixture_link(sentinel, alias, symbolic=kind == "symlink")
        for writer in (_safe_new_file, fixture_write, write_exe):
            reject(alias, writer)
        fixture_unlink(alias)
    alias = probe / "directory-link"
    fixture_link(probe, alias, symbolic=True, directory=True)
    for writer in (_safe_new_file, fixture_write, write_exe):
        reject(str(alias) + "/sentinel", writer)
    fixture_unlink(alias)
    for writer in (_safe_new_file, fixture_write, write_exe):
        reject(str(probe) + "/../escaped", writer)
        reject(str(probe) + "/./escaped", writer)
        reject(Path("/tmp") / f"{root.name}-escape", writer)
    external_root = Path(external_root)
    if external_root not in SAFE_TMP_ROOTS or external_root == root:
        raise AssertionError("external sentinel must use the other registered mkdtemp root")
    outside_name = "external-sentinel"
    EXTERNAL_SENTINEL = external_root / outside_name
    EXTERNAL_SENTINEL_ID = None
    peer_fd = _open_tmp_root(external_root)
    outside_file = None
    try:
        outside_file = os.open(outside_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                               0o600, dir_fd=peer_fd)
        info = os.fstat(outside_file)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600):
            raise AssertionError("unsafe external sentinel")
        EXTERNAL_SENTINEL_ID = (info.st_dev, info.st_ino)
        os.write(outside_file, original)
    finally:
        if outside_file is not None:
            os.close(outside_file)
        os.close(peer_fd)
    outside = EXTERNAL_SENTINEL
    outside_before = hashlib.sha256(_read_peer_tmp_file(external_root, outside_name)).digest()
    for link_type in ("symlink", "hardlink"):
        alias = probe / f"outside-{link_type}"
        fixture_link(outside, alias, symbolic=link_type == "symlink")
        for writer in (_safe_new_file, fixture_write, write_exe):
            try:
                writer(alias, b"escape attempt")
            except (AssertionError, OSError):
                rejected += 1
            else:
                raise AssertionError("fixture writer followed an external link")
            assert hashlib.sha256(_read_peer_tmp_file(external_root, outside_name)).digest() == outside_before
        fixture_unlink(alias)
    fixture_unlink_external_tmp(outside)
    ordinary = probe / "ordinary"
    _safe_new_file(ordinary, b"first")
    fixture_write(ordinary, b"second")
    write_exe(ordinary, "#!/usr/bin/sh\nexit 0\n")
    assert ordinary.read_bytes() == b"#!/usr/bin/sh\nexit 0\n"
    assert stat.S_IMODE(ordinary.stat().st_mode) == 0o700
    for prefix in _PATH_ROOTS:
        for suffix in ("", "/node", '"', "'", " ", "}", "/*"):
            text = prefix + suffix
            mapped = str(_fixture_path(root, prefix)) + suffix
            assert _rewrite_path_text(text, root) == mapped, text
            assert _rewrite_path_text(mapped, root) == mapped, mapped
        assert _rewrite_path_text('${NODE:-' + prefix + '}', root) == '${NODE:-' + str(_fixture_path(root, prefix)) + '}'
    overlap = "/data/tmp/cache /tmp/probe/../node /data"
    expected = (str(_fixture_path(root, "/data")) + "/tmp/cache " +
                str(_fixture_path(root, "/tmp")) + "/probe/../node " +
                str(_fixture_path(root, "/data")))
    assert _rewrite_path_text(overlap, root) == expected
    mapped_root = os.fspath(root)
    already_mapped = mapped_root + "/fs/_tmp/" + root.name + "/fs/sys " + mapped_root + "/fs/_data"
    assert _rewrite_path_text(already_mapped, root) == already_mapped
    _assert_private_tree(root)
    FIXTURE_WRITE_VERIFIED = True
    print(f"fixture write selftest: PASS ({rejected} unsafe writes rejected; sentinel bytes unchanged; sha256={hashlib.sha256(original).hexdigest()})", flush=True)
    print("path rewrite selftest: PASS (all sensitive roots, shell boundaries and idempotence)", flush=True)


def _ensure_fixture_roots(root):
    for prefix in _PATH_ROOTS:
        fixture_mkdir(_fixture_path(root, prefix), parents=True, exist_ok=True)
    fixture_mkdir(_fixture_path(root, "/tmp"), parents=True, exist_ok=True)


def _make_private_path(root):
    global PRIVATE_PATH
    PRIVATE_PATH = root / "private-path"
    fixture_mkdir(PRIVATE_PATH)
    denied_paths = [path + suffix for path in _PATH_ROOTS for suffix in ("", "/*")]
    deny = "\n".join(("for arg do", '  case "$arg" in',
                        f"    {os.fspath(root)}|{os.fspath(root)}/*) continue ;;",
                        "    " + "|".join(denied_paths) + ")",
                        "      echo 'blocked host path' >&2; exit 97 ;;",
                        "  esac", "done", ""))
    copied = []
    source_fd = os.open("/usr/bin", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in _COMMANDS:
            try:
                resolved = Path("/usr/bin/dash") if name == "sh" else (Path("/usr/bin") / name).resolve(strict=True)
            except FileNotFoundError:
                continue
            if resolved.parent != Path("/usr/bin"):
                continue
            try:
                info = os.stat(resolved.name, dir_fd=source_fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_mode & 0o111:
                continue
            binary_fd = os.open(resolved.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=source_fd)
            try:
                opened = os.fstat(binary_fd)
                if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or
                        (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino)):
                    raise AssertionError(f"unsafe trusted command binary: {resolved}")
                chunks = []
                while chunk := os.read(binary_fd, 1024 * 1024):
                    chunks.append(chunk)
                fixture_write(PRIVATE_PATH / (name + ".bin"), b"".join(chunks), 0o700, new=True)
            finally:
                os.close(binary_fd)
            binary = os.fspath(PRIVATE_PATH / (name + ".bin"))
            write_exe(PRIVATE_PATH / name, "#!/usr/bin/dash\n" + deny + f'exec "{binary}" "$@"\n')
            copied.append(name)
    finally:
        os.close(source_fd)
    for name in _COMMAND_STUBS:
        write_exe(PRIVATE_PATH / name, "#!/usr/bin/dash\nexit 127\n")
    if any(path.is_symlink() for path in PRIVATE_PATH.iterdir()):
        raise AssertionError("private PATH contains a symlink")
    print("trusted command shims: " + json.dumps(copied, separators=(",", ":")), flush=True)


def _open_source_dir(path):
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for component in Path(path).parts[1:]:
            next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            info = os.fstat(next_fd)
            if not stat.S_ISDIR(info.st_mode):
                os.close(next_fd)
                raise AssertionError(f"unsafe source directory: {path}")
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def _copy_source_tree(source_fd, source, destination):
    for name in sorted(os.listdir(source_fd)):
        if name in ("", ".", "..") or "/" in name:
            raise AssertionError(f"unsafe source name under {source}")
        info = os.stat(name, dir_fd=source_fd, follow_symlinks=False)
        item = source / name
        target = destination / name
        if stat.S_ISDIR(info.st_mode):
            child_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=source_fd)
            try:
                child_info = os.fstat(child_fd)
                if (not stat.S_ISDIR(child_info.st_mode) or child_info.st_dev != info.st_dev or
                        child_info.st_ino != info.st_ino):
                    raise AssertionError(f"source directory changed during copy: {item}")
                fixture_mkdir(target, exist_ok=False)
                _copy_source_tree(child_fd, item, target)
            finally:
                os.close(child_fd)
        elif stat.S_ISREG(info.st_mode):
            file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=source_fd)
            try:
                file_info = os.fstat(file_fd)
                if (not stat.S_ISREG(file_info.st_mode) or file_info.st_nlink != 1 or
                        (file_info.st_dev, file_info.st_ino) != (info.st_dev, info.st_ino)):
                    raise AssertionError(f"unsafe or changed source file: {item}")
                chunks = []
                while chunk := os.read(file_fd, 1024 * 1024):
                    chunks.append(chunk)
                mode = 0o700 if file_info.st_mode & 0o111 else 0o600
                fixture_write(target, b"".join(chunks), mode, new=True)
            finally:
                os.close(file_fd)
        else:
            raise AssertionError(f"unsafe source entry: {item}")


def _safe_copy_tree(source, destination):
    source = Path(source)
    destination = Path(destination)
    if not source.is_absolute() or source == Path("/"):
        raise AssertionError(f"unsafe source root: {source}")
    fixture_mkdir(destination)
    source_fd = _open_source_dir(source)
    try:
        source_info = os.fstat(source_fd)
        if not stat.S_ISDIR(source_info.st_mode):
            raise AssertionError(f"unsafe source root: {source}")
        _copy_source_tree(source_fd, source, destination)
    finally:
        os.close(source_fd)


def prepare_isolated_snapshot(root):
    global ROOT, APL, POWER, THERMAL, NULL_DEVICE
    if not FIXTURE_WRITE_VERIFIED or root != SANDBOX_ROOT:
        raise AssertionError("fixture write safety gate has not passed")
    source_root = ROOT
    source_engine = source_root / "engine"
    source_dist_engine = source_root / "dist/HyperOS_XJ_New/engine"
    snapshot = root / "snapshot"
    fixture_mkdir(snapshot)
    _safe_copy_tree(source_engine, snapshot / "engine")
    fixture_mkdir(snapshot / "dist/HyperOS_XJ_New", parents=True)
    _safe_copy_tree(source_dist_engine, snapshot / "dist/HyperOS_XJ_New/engine")
    _ensure_fixture_roots(root)
    NULL_DEVICE = _fixture_path(root, "/dev") / "null"
    _safe_new_file(NULL_DEVICE, b"")
    _assert_private_tree(snapshot)
    for path in snapshot.rglob("*.sh"):
        _rewrite_isolated_paths(path, root)
    if not (snapshot / "engine/boot.sh").is_file():
        raise AssertionError("isolated engine snapshot is missing boot.sh")
    if not (snapshot / "dist/HyperOS_XJ_New/engine/boot.sh").is_file():
        raise AssertionError("isolated dist engine snapshot is missing boot.sh")
    ROOT = snapshot
    APL = ROOT / "engine/lib/apl.sh"
    POWER = ROOT / "engine/lib/power.sh"
    THERMAL = ROOT / "engine/lib/thermal.sh"
    _make_private_path(root)
    _assert_private_tree(root)


def isolated_env(env):
    denied = {"BASH_ENV", "BASHOPTS", "CDPATH", "ENV", "LD_LIBRARY_PATH", "LD_PRELOAD",
              "PYTHONHOME", "PYTHONPATH", "SHELLOPTS", "PATH", "TMPDIR", "TEMP", "TMP",
              "XJ_TEST_EXTRA_PATH"}
    isolated = {"PATH": TRUSTED_PATH}
    extra = env.get("XJ_TEST_EXTRA_PATH", "")
    for directory in extra.split(":") if extra else ():
        try:
            Path(directory).relative_to(SANDBOX_ROOT)
        except ValueError as error:
            raise AssertionError(f"extra PATH escapes sandbox: {directory}") from error
        _assert_private_tree(Path(directory))
    isolated.update(_map_fixture_env({key: value for key, value in env.items()
                                      if key not in denied and not key.startswith("BASH_FUNC_")}))
    isolated["PATH"] = (extra + ":" if extra else "") + str(PRIVATE_PATH)
    isolated["TMPDIR"] = str(_fixture_path(SANDBOX_ROOT, "/tmp"))
    isolated["TEMP"] = isolated["TMPDIR"]
    isolated["TMP"] = isolated["TMPDIR"]
    return isolated


def _map_fixture_env(env):
    mapped = {}
    for key, value in env.items():
        if isinstance(value, str):
            value = _rewrite_path_text(value, SANDBOX_ROOT)
            _assert_no_host_paths(value)
        mapped[key] = value
    return mapped


def run(script, env, timeout=10):
    p = run_isolated_process(script, env, timeout)
    if p.returncode != 0:
        raise AssertionError("shell failed (%d):\n%s\n%s" %
                             (p.returncode, p.stdout, p.stderr))
    return p.stdout


def run_isolated_process(script, env, timeout=10, *, audit=False):
    global TRACE_COUNTER
    if not FIXTURE_WRITE_VERIFIED or NULL_DEVICE is None or SHELL != "/usr/bin/dash":
        raise AssertionError("isolated shell safety gate has not passed")
    script = _rewrite_path_text(script, SANDBOX_ROOT)
    _assert_no_host_paths(script)
    TRACE_COUNTER += 1
    label = re.sub(r"[^A-Za-z0-9_.-]+", "_", TRACE_CASE)[:48]
    trace_path = EVIDENCE_ROOT / f"{TRACE_COUNTER:03d}-{label}.trace"
    command = [SHELL, "-c", script]
    trace_cmd = [STRACE, "-f", "-qq", "-s", "4096", "-yy", "-e", "trace=%file,clone,clone3,fork,vfork", "-o", str(trace_path), *command]
    proc = subprocess.run(trace_cmd, env=isolated_env(_map_fixture_env(env)), cwd=SANDBOX_ROOT,
                          text=True, capture_output=True, timeout=timeout)
    if proc.returncode < 0 or not trace_path.is_file() or trace_path.stat().st_size == 0:
        raise AssertionError(f"strace failed to capture {TRACE_CASE}: rc={proc.returncode}")
    trace = trace_path.read_text(encoding="utf-8", errors="replace")
    summary = _assert_no_unmapped_host_access(trace, SANDBOX_ROOT, initial_cwd=SANDBOX_ROOT)
    summary["case"] = TRACE_CASE
    summary["trace"] = trace_path.name
    summary["trace_sha256"] = hashlib.sha256(trace_path.read_bytes()).hexdigest()
    summary["returncode"] = proc.returncode
    summary["stdout"] = proc.stdout
    summary["stderr"] = proc.stderr
    summary["stdout_sha256"] = hashlib.sha256(proc.stdout.encode("utf-8")).hexdigest()
    summary["stderr_sha256"] = hashlib.sha256(proc.stderr.encode("utf-8")).hexdigest()
    TRACE_TOTALS[TRACE_CASE] = TRACE_TOTALS.get(TRACE_CASE, 0) + summary["file_syscalls"]
    TRACE_SUMMARIES.append(summary)
    global LAST_TRACE_SUMMARY
    LAST_TRACE_SUMMARY = summary
    if audit:
        if summary["mapped_fixture_paths"] == 0 or summary["mapped_sys_paths"] == 0 or summary["mapped_data_paths"] == 0:
            raise AssertionError(f"strace did not observe fixture path/read/glob/write evidence: {summary}")
        print("strace selftest summary: " + json.dumps(summary, sort_keys=True, separators=(",", ":")), flush=True)
    return proc


_TRACE_HEAD = re.compile(r"^\s*(\d+)\s+([A-Za-z_][A-Za-z0-9_]*)\(")
_QUOTED = re.compile(r'"(?:\\.|[^"\\])*"')
_PATH_ARG_INDEXES = {
    "open": (0,), "creat": (0,), "stat": (0,), "stat64": (0,), "lstat": (0,), "lstat64": (0,),
    "access": (0,), "readlink": (0,), "execve": (0,), "statx": (1,), "newfstatat": (1,),
    "fstatat64": (1,), "faccessat": (1,), "faccessat2": (1,), "openat": (1,), "openat2": (1,),
    "mkdir": (0,), "mkdirat": (1,), "unlink": (0,), "unlinkat": (1,), "rmdir": (0,),
    "chdir": (0,), "chroot": (0,), "truncate": (0,), "chmod": (0,), "chown": (0,), "lchown": (0,),
    "mknod": (0,), "mknodat": (1,), "statfs": (0,), "statfs64": (0,), "ustat": (0,),
    "readlinkat": (1,), "execveat": (1,), "fchmodat": (1,), "fchmodat2": (1,), "fchownat": (1,),
    "utimensat": (1,), "name_to_handle_at": (0,), "open_by_handle_at": (0,),
    "rename": (0, 1), "renameat": (1, 3), "renameat2": (1, 3),
    "link": (0, 1), "linkat": (1, 3), "symlink": (0, 1), "symlinkat": (0, 2),
    "pivot_root": (0, 1), "mount": (0, 1), "umount2": (0,), "swapon": (0,), "swapoff": (0,),
    "setxattr": (0,), "lsetxattr": (0,), "getxattr": (0,), "lgetxattr": (0,),
    "listxattr": (0,), "llistxattr": (0,), "removexattr": (0,), "lremovexattr": (0,),
}
_FILE_SYSCALLS = frozenset(_PATH_ARG_INDEXES) | frozenset((
    "fstat", "fstat64", "fstatfs", "fstatfs64", "fchmod", "fchown", "ftruncate", "fchdir",
    "close", "close_range", "dup", "dup2", "dup3", "fcntl", "getdents", "getdents64",
    "getcwd", "umask", "lseek", "flock", "sync", "syncfs", "clone", "clone3", "fork", "vfork",
))
_SENSITIVE_ROOTS = frozenset(("/sys", "/proc", "/data", "/storage", "/dev", "/system", "/system_ext",
                              "/vendor", "/odm", "/mnt", "/product", "/my_product", "/vendor_dlkm",
                              "/odm_dlkm", "/system_dlkm", "/apex", "/sdcard", "/cache", "/metadata", "/persist"))
_ROOTFS_PATH = re.compile(r"^/data/user/[^/]+/com\.aicode/files/rootfs_custom-[^/]+$")
_TAWCROOT_PATH = re.compile(r"^/data/user/[^/]+/com\.aicode/files/tawcroot(?:/(?:link|work|tmp|version|intent))?$")
_PROJECT_CWD = re.compile(r"^/data/user/[^/]+/com\.aicode/files/projects/[^/]+$")
_PROJECT_TREE = re.compile(r"^/data/user/[^/]+/com\.aicode/files/projects/[^/]+/HyperOS_XJ(?:/.*)?$")
_AICODE_HOME = re.compile(r"^/data/user/[^/]+/com\.aicode/files/aicode$")


def _split_trace_call(line):
    head = _TRACE_HEAD.match(line)
    if not head:
        return None
    start = head.end()
    args = []
    mark = start
    parens = brackets = braces = angles = 0
    quoted = escaped = False
    for index in range(start, len(line)):
        char = line[index]
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
            continue
        if char == '"':
            quoted = True
        elif char == "<":
            angles += 1
        elif char == ">" and angles:
            angles -= 1
        elif not angles:
            if char == "(":
                parens += 1
            elif char == ")":
                if parens == brackets == braces == 0:
                    args.append(line[mark:index].strip())
                    return int(head[1]), head[2], args, line[index + 1:]
                parens -= 1
            elif char == "[":
                brackets += 1
            elif char == "]":
                brackets -= 1
            elif char == "{":
                braces += 1
            elif char == "}":
                braces -= 1
            elif char == "," and parens == brackets == braces == 0:
                args.append(line[mark:index].strip())
                mark = index + 1
    raise AssertionError(f"malformed strace syscall line: {line}")


def _merge_strace_lines(trace):
    pending = {}
    for line in trace.splitlines():
        unfinished = re.match(r"^\s*(\d+)\s+(.*)\s+<unfinished \.\.\.>$", line)
        if unfinished:
            pid = unfinished[1]
            if pid in pending:
                raise AssertionError(f"nested unfinished strace call for pid {pid}: {line}")
            call = unfinished[2]
            head = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\(", call)
            if not head:
                raise AssertionError(f"unrecognized unfinished strace call: {line}")
            pending[pid] = (head[1], call)
            continue
        resumed = re.match(r"^\s*(\d+)\s+<\.\.\. ([A-Za-z_][A-Za-z0-9_]*) resumed>(.*)$", line)
        if resumed:
            pid = resumed[1]
            saved = pending.pop(pid, None)
            if not saved or saved[0] != resumed[2]:
                raise AssertionError(f"strace resumed call without a matching start: {line}")
            yield f"{pid} {saved[1]} {resumed[3].lstrip()}"
            continue
        yield line
    if pending:
        raise AssertionError(f"strace ended with unfinished calls: {sorted(pending)}")


def _decode_trace_string(value):
    value = value.strip()
    if not value.startswith('"'):
        raise AssertionError(f"strace pathname is not a quoted string: {value}")
    try:
        decoded = ast.literal_eval(value)
    except (SyntaxError, ValueError) as error:
        raise AssertionError(f"cannot decode strace pathname: {value}") from error
    if not isinstance(decoded, str) or "\x00" in decoded:
        raise AssertionError(f"invalid strace pathname: {value}")
    return decoded


def _fd_reference(value):
    match = re.fullmatch(r"(AT_FDCWD|-?\d+)(?:<([^<>]*)>)?", value.strip())
    if not match:
        return None, None
    fd = match[1]
    return fd, match[2]


def _trace_result_fd(result):
    match = re.search(r"=\s*(-?\d+)(?:<([^<>]*)>)?", result)
    if not match or int(match[1]) < 0:
        return None, None
    return int(match[1]), match[2]


def _resolve_trace_path(path, anchor, sandbox_roots, tmp_roots):
    if not path:
        raise AssertionError("empty path in strace pathname argument")
    absolute = path.startswith("/")
    if not absolute and (not anchor or not anchor.startswith("/")):
        raise AssertionError(f"relative strace pathname has no verified directory anchor: {path}")
    resolved = posixpath.normpath(path if absolute else posixpath.join(anchor, path))
    protected = _inside_roots(anchor, sandbox_roots) if not absolute and anchor else None
    if protected and not _inside_roots(resolved, sandbox_roots):
        raise AssertionError(f"relative pathname escaped fixture root: {anchor!r} + {path!r} -> {resolved!r}")
    if anchor == "/tmp":
        allowed = set(tmp_roots) | {root + "-external-sentinel" for root in tmp_roots}
        if not any(resolved == "/tmp/" + Path(root).name for root in allowed):
            raise AssertionError(f"relative pathname escaped approved /tmp fixture roots: {path!r}")
    protected_tmp = _inside_roots(anchor, tmp_roots) if anchor else None
    if protected_tmp and not _inside_roots(resolved, tmp_roots) and not any(
            resolved == root + "-external-sentinel" for root in tmp_roots):
        raise AssertionError(f"relative pathname escaped temporary root: {anchor!r} + {path!r}")
    return resolved


def _inside_roots(path, roots):
    for root in roots:
        if path == root or path.startswith(root.rstrip("/") + "/"):
            return root
    return None


def _map_rootfs_fixture_path(path, sandbox_roots):
    if not path:
        return path
    for sandbox in sandbox_roots:
        match = re.fullmatch(
            r"(/data/user/[^/]+/com\.aicode/files/rootfs_custom-[^/]+)/tmp/" +
            re.escape(Path(sandbox).name) + r"(/.*)?", path)
        if match:
            return sandbox + (match[2] or "")
    return path


def _trace_dirfd_anchor(raw_fd, pid, cwd, fds, sandbox_roots):
    fd, annotation = _fd_reference(raw_fd)
    if fd is None:
        raise AssertionError(f"cannot parse strace dirfd: {raw_fd}")
    if annotation is not None:
        return _map_rootfs_fixture_path(annotation, sandbox_roots)
    if fd == "AT_FDCWD":
        if pid not in cwd:
            raise AssertionError(f"AT_FDCWD has no verified cwd annotation for pid {pid}")
        return cwd[pid]
    path = fds.get((pid, int(fd)))
    if not path:
        raise AssertionError(f"relative pathname uses untracked dirfd {fd} for pid {pid}")
    return path


def _classify_trace_path(path, sandbox_root, tmp_roots, syscall, line, summary, pid,
                         raw_path, dirfd_anchor, args, result):
    if not path or not path.startswith("/"):
        raise AssertionError(f"trace path was not normalized to an absolute path: {path!r}")
    fixture_root = _inside_roots(path, sandbox_root)
    if fixture_root:
        summary["mapped_fixture_paths"] += 1
        relative = path[len(fixture_root):].lstrip("/")
        if relative == "fs/sys" or relative.startswith("fs/sys/"):
            summary["mapped_sys_paths"] += 1
        if relative == "fs/data" or relative.startswith("fs/data/"):
            summary["mapped_data_paths"] += 1
        return
    tmp_root = _inside_roots(path, tmp_roots)
    if tmp_root:
        summary["tmp_root_accesses"] += 1
        return
    if (syscall == "readlinkat" and dirfd_anchor == "/" and
            raw_path in {root[1:] for root in _SENSITIVE_ROOTS | {"/tmp", "/system_dlkm", "/odm_dlkm", "/linkerconfig"}} and
            result.lstrip().startswith("= -1 EINVAL")):
        summary["rootfs_startup_probes"] += 1
        return
    if path == "/tmp" and syscall in ("open", "openat", "openat2"):
        flags_ok = ("O_PATH" in line and "O_DIRECTORY" in line) or (
            "O_RDONLY" in line and "O_DIRECTORY" in line and
            not re.search(r"O_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)", line))
        if flags_ok:
            summary["root_fd_probes"] += 1
            summary["root_probes"]["/tmp"] = summary["root_probes"].get("/tmp", 0) + 1
            return
        raise AssertionError(f"strace found a writable or non-directory /tmp open: {line}")
    if path.startswith("/tmp/"):
        if any(path == root + "-external-sentinel" for root in tmp_roots):
            summary["tmp_root_accesses"] += 1
            return
        raise AssertionError(f"strace found an unapproved host /tmp path: {line}")
    if _ROOTFS_PATH.fullmatch(path):
        if syscall in ("open", "openat", "openat2") and "O_PATH" in line and "O_DIRECTORY" in line:
            summary["rootfs_startup_probes"] += 1
            return
        raise AssertionError(f"strace found non-probe PRoot rootfs access: {line}")
    if _TAWCROOT_PATH.fullmatch(path):
        leaf = posixpath.basename(path)
        writes = re.search(r"O_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)", line)
        if (not writes and
                (syscall in ("newfstatat", "statx") or
                 syscall in ("mkdir", "mkdirat") and leaf in {"tawcroot", "link", "work", "tmp"} or
                 syscall in ("open", "openat", "openat2") and
                 ("O_PATH" in line and "O_DIRECTORY" in line or leaf in {"version", "intent"} and "O_RDONLY" in line))):
            summary["rootfs_startup_probes"] += 1
            return
        raise AssertionError(f"strace found unexpected tawcroot operation: {line}")
    if ((_PROJECT_CWD.fullmatch(path) or _AICODE_HOME.fullmatch(path)) and
            syscall in ("open", "openat", "openat2") and "O_PATH" in line and "O_DIRECTORY" in line):
        summary["rootfs_startup_probes"] += 1
        return
    if _PROJECT_TREE.fullmatch(path):
        if (syscall in ("mkdir", "mkdirat", "unlink", "unlinkat", "rmdir", "rename", "renameat", "renameat2",
                        "link", "linkat", "symlink", "symlinkat", "truncate", "chmod", "fchmodat", "fchmodat2") or
                re.search(r"O_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)", line)):
            raise AssertionError(f"strace found a write attempt against the source tree: {line}")
        summary["trusted_runtime_paths"] += 1
        return
    if (path == "/proc/self/exe" and syscall in ("open", "openat", "openat2") and
            "O_RDONLY" in line and not re.search(r"O_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)", line)):
        summary["rootfs_startup_probes"] += 1
        return
    if path.startswith("/proc/") and syscall in ("readlink", "readlinkat"):
        fd_path = re.fullmatch(r"/proc/([0-9]+)/fd(?:/[0-9]+)?", path)
        pid_match = re.match(r"^\\s*(\\d+)\\s+", line)
        if path.startswith("/proc/self/fd") or fd_path and pid_match and fd_path[1] == pid_match[1]:
            summary["proc_fd_probes"] += 1
            return
        if path == "/proc/self/exe":
            summary["rootfs_startup_probes"] += 1
            return
    root_match = _HOST_PATH.match(path)
    if root_match:
        host_root = root_match[1]
        if (path == host_root and host_root in _SENSITIVE_ROOTS and
                syscall in ("open", "openat", "openat2") and "O_PATH" in line and "O_DIRECTORY" in line):
            summary["root_fd_probes"] += 1
            summary["root_probes"][host_root] = summary["root_probes"].get(host_root, 0) + 1
            return
        raise AssertionError(f"strace found an unmapped sensitive host path: {line}")
    repo_root = os.fspath(SOURCE_ROOT)
    if path == repo_root or path.startswith(repo_root.rstrip("/") + "/"):
        summary["trusted_runtime_paths"] += 1
        return
    trusted_roots = ("/usr", "/usr/sbin", "/sbin", "/bin", "/lib", "/lib64", "/etc", "/var")
    if any(path == root or path.startswith(root + "/") for root in trusted_roots):
        mutating_syscalls = {
            "creat", "mkdir", "mkdirat", "unlink", "unlinkat", "rmdir", "rename", "renameat",
            "renameat2", "link", "linkat", "symlink", "symlinkat", "truncate", "ftruncate",
            "ftruncate64", "chmod", "fchmod", "fchmodat", "fchmodat2", "chown", "fchown",
            "lchown", "fchownat", "mknod", "mknodat", "utimensat", "setxattr", "lsetxattr",
            "fsetxattr", "removexattr", "lremovexattr", "fremovexattr", "fallocate",
        }
        if syscall in mutating_syscalls or re.search(r"O_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)", line):
            raise AssertionError(f"strace found a write attempt against a trusted runtime path: {line}")
        summary["trusted_runtime_paths"] += 1
        return
    raise AssertionError(f"strace found an unclassified absolute path: {line}")


def _assert_no_unmapped_host_access(trace, sandbox_root, tmp_roots=None, initial_cwd=None):
    sandbox_root = os.fspath(sandbox_root) if isinstance(sandbox_root, (str, os.PathLike)) else sandbox_root
    sandbox_roots = {os.fspath(root) for root in (sandbox_root if isinstance(sandbox_root, (tuple, list, set)) else (sandbox_root,))}
    tmp_roots = {os.fspath(root) for root in (tmp_roots or ())}
    summary = {"file_syscalls": 0, "mapped_fixture_paths": 0, "mapped_sys_paths": 0,
               "mapped_data_paths": 0, "tmp_root_accesses": 0, "root_fd_probes": 0,
               "root_probes": {}, "rootfs_startup_probes": 0, "proc_fd_probes": 0,
               "trusted_runtime_paths": 0, "relative_paths": 0, "fd_context_paths": 0,
               "syscalls": {}}
    cwd = {}
    fds = {}
    if initial_cwd:
        cwd_default = os.fspath(initial_cwd)
    else:
        cwd_default = None
    known_calls = _FILE_SYSCALLS
    for line in _merge_strace_lines(trace):
        parsed = _split_trace_call(line)
        if parsed is None:
            continue
        pid, syscall, args, result = parsed
        if cwd_default is not None:
            cwd.setdefault(pid, cwd_default)
        if syscall not in known_calls:
            raise AssertionError(f"strace emitted unclassified file syscall {syscall}: {line}")
        if syscall in ("clone", "clone3", "fork", "vfork"):
            child, _ = _trace_result_fd(result)
            if child is not None:
                child_cwd = cwd.get(pid, cwd_default)
                if not child_cwd:
                    raise AssertionError(f"child process has no tracked cwd: {line}")
                cwd[child] = child_cwd
                for (owner, descriptor), path in tuple(fds.items()):
                    if owner == pid:
                        fds[(child, descriptor)] = path
            continue
        summary["file_syscalls"] += 1
        summary["syscalls"][syscall] = summary["syscalls"].get(syscall, 0) + 1
        path_indexes = _PATH_ARG_INDEXES.get(syscall, ())
        fd_indexes = {
            "openat": (0,), "openat2": (0,), "mkdirat": (0,), "unlinkat": (0,),
            "newfstatat": (0,), "fstatat64": (0,), "faccessat": (0,), "faccessat2": (0,),
            "readlinkat": (0,), "execveat": (0,), "fchmodat": (0,), "fchmodat2": (0,),
            "fchownat": (0,), "utimensat": (0,), "renameat": (0, 2), "renameat2": (0, 2),
            "linkat": (0, 2), "symlinkat": (1,), "mknodat": (0,),
        }.get(syscall, ())
        anchors = {}
        for index in fd_indexes:
            if index < len(args):
                anchors[index] = _trace_dirfd_anchor(args[index], pid, cwd, fds, sandbox_roots)
        resolved_paths = []
        for index in path_indexes:
            if index >= len(args):
                raise AssertionError(f"strace syscall {syscall} has no pathname argument {index}: {line}")
            path = _decode_trace_string(args[index])
            fd_index = None
            if syscall in ("openat", "openat2", "mkdirat", "unlinkat", "newfstatat", "fstatat64",
                           "faccessat", "faccessat2", "readlinkat", "execveat", "fchmodat", "fchmodat2",
                           "fchownat", "utimensat", "mknodat"):
                fd_index = 0
            elif syscall in ("renameat", "renameat2"):
                fd_index = 0 if index == 1 else 2
            elif syscall == "linkat":
                fd_index = 0 if index == 1 else 2
            elif syscall == "symlinkat":
                fd_index = 1
            anchor = anchors.get(fd_index, cwd.get(pid))
            if syscall == "symlink":
                link_path = _decode_trace_string(args[1])
                link_location = _resolve_trace_path(link_path, cwd.get(pid), sandbox_roots, tmp_roots)
                anchor = posixpath.dirname(link_location)
            elif syscall == "symlinkat" and index == 0:
                link_path = _decode_trace_string(args[2])
                link_location = _resolve_trace_path(link_path, anchors.get(1, cwd.get(pid)), sandbox_roots, tmp_roots)
                anchor = posixpath.dirname(link_location)
            if not path.startswith("/"):
                summary["relative_paths"] += 1
                if fd_index is not None and fd_index in anchors:
                    summary["fd_context_paths"] += 1
            if syscall in ("execveat", "statx") and not path and "AT_EMPTY_PATH" in line:
                if not anchor or not anchor.startswith("/"):
                    raise AssertionError(f"AT_EMPTY_PATH syscall has no pinned descriptor path: {line}")
                resolved = anchor
            else:
                if not path:
                    raise AssertionError(f"empty strace pathname argument: {line}")
                resolved = _resolve_trace_path(path, anchor, sandbox_roots, tmp_roots)
            resolved = _map_rootfs_fixture_path(resolved, sandbox_roots)
            resolved_paths.append((index, resolved))
            dirfd_anchor = anchors.get(fd_index) if fd_index is not None else None
            _classify_trace_path(resolved, sandbox_roots, tmp_roots, syscall, line, summary, pid,
                                 path, dirfd_anchor, args, result)
        fd_mutations = {"ftruncate", "ftruncate64", "fchmod", "fchown", "fchown32", "fsetxattr",
                        "fremovexattr", "fallocate"}
        if syscall in fd_mutations:
            fd, annotation = _fd_reference(args[0]) if args else (None, None)
            fd_path = annotation or (fds.get((pid, int(fd))) if fd and fd != "AT_FDCWD" else None)
            if not fd_path:
                raise AssertionError(f"FD-only modifying syscall has no verified path: {line}")
            _classify_trace_path(fd_path, sandbox_roots, tmp_roots, syscall, line, summary, pid,
                                 fd_path, fd_path, args, result)
        if syscall in ("chdir", "fchdir") and not result.lstrip().startswith("= -"):
            if syscall == "chdir":
                cwd[pid] = resolved_paths[0][1]
            else:
                fd, annotation = _fd_reference(args[0])
                cwd[pid] = annotation or fds.get((pid, int(fd)))
                if not cwd[pid]:
                    raise AssertionError(f"fchdir has untracked cwd descriptor: {line}")
        if syscall in ("open", "creat", "openat", "openat2"):
            result_fd, annotation = _trace_result_fd(result)
            if result_fd is not None:
                if annotation:
                    fds[(pid, result_fd)] = annotation
                elif resolved_paths:
                    fds[(pid, result_fd)] = resolved_paths[0][1]
        elif syscall in ("dup", "dup2", "dup3"):
            old_fd, _ = _fd_reference(args[0])
            old_path = fds.get((pid, int(old_fd))) if old_fd and old_fd != "AT_FDCWD" else None
            result_fd, annotation = _trace_result_fd(result)
            if result_fd is not None:
                if annotation:
                    fds[(pid, result_fd)] = annotation
                elif old_path:
                    fds[(pid, result_fd)] = old_path
                else:
                    raise AssertionError(f"duplicate FD path cannot be resolved: {line}")
        elif syscall == "close" and args:
            fd, _ = _fd_reference(args[0])
            if fd and fd != "AT_FDCWD":
                fds.pop((pid, int(fd)), None)
        elif syscall == "close_range" and len(args) >= 2 and not result.lstrip().startswith("= -"):
            low, high = int(args[0], 0), int(args[1], 0)
            for key in tuple(fds):
                if key[0] == pid and low <= key[1] <= high:
                    fds.pop(key, None)
        elif syscall == "fcntl" and len(args) >= 2 and args[1].split(",", 1)[0].strip() in ("F_DUPFD", "F_DUPFD_CLOEXEC"):
            old_fd = int(args[0], 0)
            old_path = fds.get((pid, old_fd))
            result_fd, annotation = _trace_result_fd(result)
            if result_fd is not None:
                if annotation:
                    fds[(pid, result_fd)] = annotation
                elif old_path:
                    fds[(pid, result_fd)] = old_path
                else:
                    raise AssertionError(f"fcntl duplicate FD path cannot be resolved: {line}")
        elif syscall == "getcwd":
            value = next((_decode_trace_string(token) for token in _QUOTED.findall(result)
                          if _decode_trace_string(token).startswith("/")), None)
            if value:
                cwd[pid] = value
        if syscall in ("open", "openat", "openat2", "creat") and resolved_paths:
            fd_index = 0 if syscall == "openat" else None
            if fd_index is not None and fd_index in anchors and args[fd_index].strip() == "AT_FDCWD":
                cwd[pid] = anchors[fd_index]
    if summary["file_syscalls"] == 0:
        raise AssertionError("strace captured no filesystem syscalls")
    return summary


def write_exe(path, text):
    return fixture_write(path, text, 0o700)


def apl_case(sb):
    bindir = sb / "bin"
    fixture_mkdir(bindir, parents=True)
    write_exe(bindir / "dmesg", "cat \"$DMSG_FILE\"\n")
    boot = sb / "boot_id"
    fixture_write(boot, "boot-a\n")
    dmesg = sb / "dmesg.txt"
    fixture_write(dmesg, "[1.000] cp work abnormal\n")
    env = dict(os.environ)
    env.update({"XJ_TEST_EXTRA_PATH": str(bindir),
                "STATE": str(sb / "state"),
                "DMSG_FILE": str(dmesg),
                "APL_BOOT_ID_FILE": str(boot)})
    fixture_mkdir(sb / "state")
    base = ". \"%s\"\n" % APL
    first = run(base + "apl_hard_fault; printf 'first=%s\\n' \"$?\"", env).strip()
    assert first == "first=1", first
    assert not (sb / "state/apl_dmesg_mark").exists()
    mark = (sb / "state/apl_dmesg_mark.pending").read_text()
    assert mark.startswith("boot-a|1.000|"), mark
    run(base + "apl_fault_mark_commit", env)
    assert (sb / "state/apl_dmesg_mark").read_text() == mark
    assert not (sb / "state/apl_dmesg_mark.pending").exists()

    # Adapter power metadata can fluctuate without changing the negotiated voltage tier.
    profile = sb / "adapter-profile"
    fixture_mkdir(profile)
    fixture_write(profile / "profile", "adp=9000000\nseen=9999999999\n")
    apl_env = dict(env, CONFDIR=str(profile))
    apl_fp_script = """
. \"%s\"
apl_rd() { case \"$1\" in */voltage_max) echo \"${USB_VMAX:-9000000}\";; */power_max) echo \"${POWER_MAX:-90}\";; *) echo 0;; esac; }
apl_prof_get() { case \"$1\" in adp) echo \"$(sed -n 's/^adp=//p' \"$PROFILE\")\";; adpc) echo \"$(sed -n 's/^adpc=//p' \"$PROFILE\")\";; adpn) echo \"$(sed -n 's/^adpn=//p' \"$PROFILE\")\";; esac; }
apl_prof_set() { printf '%%s=%%s\\n' \"$1\" \"$2\" >> \"$PROFILE_WRITES\"; }
fp=$(apl_adp_fp)
reason=$(apl_adp_check \"$fp\")
printf '%%s|%%s|%%s\\n' \"$fp\" \"$reason\" \"$(cat \"$PROFILE_WRITES\" 2>/dev/null)\"
""" % APL
    apl_env["PROFILE"] = str(profile / "profile")
    apl_env["PROFILE_WRITES"] = str(profile / "writes")
    apl_env["USB_VMAX"] = "9000000"
    apl_env["POWER_MAX"] = "90"
    out = run(apl_fp_script, apl_env).strip()
    assert out.split("|", 2)[:2] == ["9000000", ""], out
    assert not (profile / "writes").exists(), out
    fixture_write(profile / "profile", "adp=9000000_90\nseen=9999999999\n")
    out = run(apl_fp_script, apl_env).strip()
    assert out.startswith("9000000||adp=9000000"), out
    assert "adp=9000000" in (profile / "writes").read_text(), out
    power_profile = sb / "adapter-power-profile"
    fixture_mkdir(power_profile)
    fixture_write(power_profile / "profile", "adp=9000000\nseen=9999999999\n")
    power_env = dict(apl_env, CONFDIR=str(power_profile), PROFILE=str(power_profile / "profile"),
                     PROFILE_WRITES=str(power_profile / "writes"), POWER_MAX="60")
    out = run(apl_fp_script, power_env).strip()
    assert out.split("|", 2)[:2] == ["9000000", ""], out
    assert not (power_profile / "writes").exists(), out

    fixture_write(dmesg, "[1.000] cp work abnormal\n[2.000] cp work abnormal\n")
    assert run(base + "apl_hard_fault; rc=$?; [ \"$rc\" = 2 ] || apl_fault_mark_commit; printf 'new=%s\\n' \"$rc\"", env).strip() == "new=0"
    assert run(base + "apl_hard_fault; rc=$?; [ \"$rc\" = 2 ] || apl_fault_mark_commit; printf 'repeat=%s\\n' \"$rc\"", env).strip() == "repeat=1"

    # 滚动窗口里旧事件被挤出、总命中数不变时仍识别新事件。
    fixture_write(dmesg, "[10.000] cp work abnormal\n" + "noise\n" * 299)
    run(base + "apl_hard_fault; rc=$?; [ \"$rc\" = 2 ] || apl_fault_mark_commit", env)
    fixture_write(dmesg, "noise\n" * 299 + "[11.000] cp work abnormal\n")
    assert run(base + "apl_hard_fault; rc=$?; [ \"$rc\" = 2 ] || apl_fault_mark_commit; printf 'roll=%s\\n' \"$rc\"", env).strip() == "roll=0"

    # 换启动后同一份历史日志只建立新基线，不误报；随后新增事件仍报一次。
    fixture_write(boot, "boot-b\n")
    assert run(base + "apl_hard_fault; rc=$?; [ \"$rc\" = 2 ] || apl_fault_mark_commit; printf 'reboot=%s\\n' \"$rc\"", env).strip() == "reboot=1"
    fixture_write(dmesg, dmesg.read_text() + "[12.000] cp work abnormal\n")
    assert run(base + "apl_hard_fault; rc=$?; [ \"$rc\" = 2 ] || apl_fault_mark_commit; printf 'after-reboot=%s\\n' \"$rc\"", env).strip() == "after-reboot=0"

    # dmesg 不可读时不推进游标、不制造故障。
    before = (sb / "state/apl_dmesg_mark").read_text()
    write_exe(bindir / "dmesg", "exit 1\n")
    assert run(base + "apl_hard_fault; printf 'unreadable=%s\\n' \"$?\"", env).strip() == "unreadable=2"
    assert (sb / "state/apl_dmesg_mark").read_text() == before

    # 超大内核日志在筛选前限界，保护事件仍能被增量识别。
    write_exe(bindir / "dmesg", 'cat "$DMSG_FILE"\n')
    fixture_write(dmesg, ("noise\n" * 20000) + "[20.000] cp work abnormal\n")
    assert run(base + "apl_hard_fault; printf 'large=%s\\n' \"$?\"", env).strip() == "large=0"


def app_visible_case(sb):
    daemon = (ROOT / "engine/xjdaemon.sh").read_text()
    lines = daemon.splitlines()
    start = lines.index("app_visible() {")
    end = next(i for i in range(start + 1, len(lines)) if lines[i] == "}")
    sep = "\n"
    body = sep.join(lines[start + 1:end])
    lease = sb / "missing-parent" / "files" / "visible.until"
    body = body.replace("/storage/emulated/0/Android/data/com.hyperos.xj/files/visible.until", '"$LEASE_FILE"')
    script = "app_visible() {" + sep + body + sep + "}" + sep
    script += "date() { echo 1000; }" + sep
    script += 'check() { if app_visible; then echo 1; else echo 0; fi; }' + sep
    script += 'check; check; [ ! -e "$LEASE_FILE" ] || exit 1' + sep
    script += 'mkdir -p "$LEASE_DIR"' + sep
    script += 'printf 1001 > "$LEASE_FILE"; check' + sep
    script += 'printf "1020\\n" > "$LEASE_FILE"; check' + sep
    script += 'printf 1021 > "$LEASE_FILE"; check' + sep
    script += 'printf 1000 > "$LEASE_FILE"; check' + sep
    env = dict(os.environ, LEASE_DIR=str(lease.parent), LEASE_FILE=str(lease))
    p = run_isolated_process(script, env, timeout=5)
    assert p.returncode == 0, (p.returncode, p.stdout, p.stderr)
    assert p.stdout == "0\n0\n1\n1\n0\n0\n", p.stdout
    assert p.stderr == "", p.stderr


def power_env(sb):
    nodes = sb / "nodes"
    fixture_mkdir(nodes, parents=True)
    for name, value in {
        "wired_curr": "12400000", "wired_curr2": "12400000",
        "wireless_curr": "12400", "wired_ctrl": "0", "wireless_ctrl": "0",
        "wired_th": "1", "wireless_th": "1",
    }.items():
        fixture_write(nodes / name, value)
    state = sb / "state"
    fixture_mkdir(state)
    bat = sb / "battery"
    fixture_mkdir(bat)
    fixture_write(bat / "status", "Charging")
    env = dict(os.environ)
    env.update({"STATE": str(state), "BT_STATE": str(state), "BAT": str(bat),
                "WIRED_CURR": str(nodes / "wired_curr"),
                "WIRED_CURR2": str(nodes / "wired_curr2"),
                "WIRELESS_CURR": str(nodes / "wireless_curr"),
                "WIRED_CTRL": str(nodes / "wired_ctrl"),
                "WIRELESS_CTRL": str(nodes / "wireless_ctrl"),
                "WIRED_TH": str(nodes / "wired_th"),
                "WIRELESS_TH": str(nodes / "wireless_th"), "BAT_TEMP": "400", "BAT_TEMP_VALID": "1",
                "APL_TARGET": str(state / "apl_target_ma")})
    return env, nodes, state


def apl_tick_case(sb):
    apl_source = APL.read_text()
    ceiling_start = apl_source.index("apl_ceiling_ma() {")
    ceiling_end = apl_source.index("\n}", ceiling_start) + 2
    ceiling_fn = apl_source[ceiling_start:ceiling_end]
    ceiling_script = '''
DT_CAP=20000; FCC=6000000
apl_rd() { echo "$FCC"; }
dt_curr_cap_ma() { echo "$DT_CAP"; }
cfg_get() { echo "$2"; }
''' + ceiling_fn + '''
printf 'valid=%s\\n' "$(apl_ceiling_ma)"
FCC=6000; printf 'unit_bad=%s\\n' "$(apl_ceiling_ma)"
DT_CAP=0; FCC=0; printf 'unknown=%s\\n' "$(apl_ceiling_ma)"
'''
    ceiling_out = run(ceiling_script, dict(os.environ)).splitlines()
    assert ceiling_out == ["valid=6000", "unit_bad=20000", "unknown=0"], ceiling_out
    state = sb / "state"
    fixture_mkdir(state, parents=True)
    fixture_write(state / "apl_target_ma", "3000")
    fixture_write(state / "apl_profile.test.kv", "adp=test\nseen=1000\n")
    conf = sb / "config"
    fixture_mkdir(conf)
    fixture_write(conf / "current_mode", "level_5")
    boot = sb / "boot_id"
    fixture_write(boot, "boot-a")
    env = dict(os.environ)
    env.update({"STATE": str(state), "BT_STATE": str(state), "CONFDIR": str(conf), "APL_BOOT_ID_FILE": str(boot),
                "IS_CHARGING": "1", "BAT_STATUS": "Charging", "BAT_CUR": "-3200000",
                "BAT_VOLT": "4000000", "BAT_TEMP": "400", "BAT_CAP": "20", "APL_VTERM": "4570",
                "APL_ONLINE": "1", "FAULT_RC": "0", "LOCK_UNTIL": "9999999999",
                "USB_CONNECTED": "1", "APL_TEMP_LINE": "50", "APL_CEILING": "20000", "BATTERY_MAX": "6000000"})
    script = """
. \"%s\"
date() { echo \"${TEST_NOW:-1000}\"; }
cfg_get() { case \"$1\" in apl_enable) echo 1;; dev_code) echo test;; power_limit) echo inf;; cg_min_write_gap) echo 60;; apl_max_ma) echo 20000;; *) echo \"$2\";; esac; }
json_get() { echo "${2:-}"; }
apl_num() { case \"$1\" in ''|*[!0-9]*) echo 0;; *) echo \"$1\";; esac; }
apl_rd() { case \"$1\" in *online) echo 1;; *constant_charge_current_max) echo \"${BATTERY_MAX:-0}\";; *) echo 0;; esac; }
apl_vterm_mv() { echo "${APL_VTERM:-4570}"; }
apl_ceiling_ma() {
  local c=${APL_TEST_CAP:-20000} raw
  raw=$(apl_rd /sys/class/power_supply/battery/constant_charge_current_max)
  case "$raw" in ''|*[!0-9]*) raw=0;; esac
  [ "$raw" -lt 100000 ] || [ "$raw" -gt 100000000 ] || { raw=$((raw / 1000)); [ "$raw" -ge "$c" ] || c=$raw; }
  echo "$c"
}
dt_curr_cap_ma() { echo "${APL_CEILING:-20000}"; }
apl_mode_temp_c() { apl_level_temp_c "$(cat "$CONFDIR/current_mode" 2>/dev/null)"; }
apl_level_temp_c() { case "$1" in level_1) echo 30;; level_2) echo 35;; level_3) echo 40;; level_4) echo 45;; level_5) echo 50;; *) echo '';; esac; }
apl_adp_fp() { echo test; }
apl_hard_fault() { return "$FAULT_RC"; }
blog() { :; }
apl_tick
cat \"$APL_TGT\"
""" % APL
    # 低目标硬故障不得被 cap 的 50% floor 抬高。
    env["FAULT_RC"] = "0"
    env["BATTERY_MAX"] = "100000000"
    env["LOCK_UNTIL"] = "9999999999"
    fixture_write(state / "apl_state", "1 0 9999999999 0 0 0 0 900 0 level_5 2\n")
    out = run(script, env).strip()
    assert out == "2560", out

    # 锁内温度回落时不应用温控回升斜率。
    fixture_write(state / "apl_target_ma", "3000")
    fixture_write(state / "apl_state", "1 0 1030 0 0 0 0 900 0 level_5 2\n")
    env["LOCK_UNTIL"] = "1030"
    env["FAULT_RC"] = "1"
    out = run(script, env).strip()
    assert out == "3000", out

    # 适配器档案重置不能把锁内已降目标抬回设备上限。
    fixture_write(state / "apl_target_ma", "10000")
    fixture_write(state / "apl_state", "1 0 1060 0 0 0 12000 900 0 level_5 2\n")
    env["LOCK_UNTIL"] = "1060"
    env["APL_FP"] = "changed"
    env["ADP_REASON"] = "适配器变更"
    reset_script = script.replace(
        'apl_adp_fp() { echo test; }',
        'apl_adp_fp() { echo "${APL_FP:-test}"; }').replace(
        'apl_adp_check() { :; }',
        'apl_adp_check() { [ -n "${ADP_REASON:-}" ] && echo "$ADP_REASON"; }')
    out = run(reset_script, env).strip()
    assert out == "10000", out

    # APL 提供上限，温度连续调节由 power.sh 统一处理。
    env.pop("ADP_REASON", None)
    fixture_write(conf / "current_mode", "level_1")
    env["LOCK_UNTIL"] = "0"
    env["BAT_TEMP"] = "510"
    env["BAT_CUR"] = "-2100000"
    env.update({"APL_OLD_TIER": "level_1", "APL_OLD_SEG": "2", "APL_PROFILE_B2": "2100"})
    fixture_write(state / "apl_target_ma", "2100")
    fixture_write(state / "apl_state", "1 0 0 0 0 0 2100 900 0 level_1 2\n")
    fixture_write(state / "apl_profile.test.kv", "adp=test\nseen=1000\nb2=2100\n")
    targets = [int(run(script, env).strip()) for _ in range(4)]
    assert targets == [2100] * 4, targets

    # With no learned profile and no previous target, the 6A driver cap starts at its 75% floor.
    fixture_write(state / "apl_profile.test.kv", "adp=test\nseen=1000\n")
    fixture_unlink(state / "apl_target_ma")
    fixture_write(state / "apl_state", "1 0 0 0 0 0 0 900 0 unlimited 2 0\n")
    env.update({"LOCK_UNTIL": "0", "FAULT_RC": "1", "BAT_TEMP": "450", "APL_CEILING": "20000", "APL_TEST_CAP": "6000", "BAT_CUR": "-5500000", "TEST_NOW": "1000"})
    out = run(script, env).strip()
    assert out == "4500", out

    # A real disk target above the driver cap clamps to 6A; the source apl_state_load reads this file.
    fixture_write(state / "apl_state", "1 0 0 0 0 0 5800 900 1 unlimited 2 0\n")
    fixture_write(state / "apl_target_ma", "8800")
    out = run(script, env).strip()
    assert out == "6000", out

    # A driver-reported 6A ceiling, not the 20A software ceiling, bounds APL ramp-up.
    fixture_write(state / "apl_state", "1 0 0 0 6 0 5500 900 0 unlimited 2\n")
    fixture_write(state / "apl_target_ma", "5500")
    fixture_write(state / "apl_profile.test.kv", "adp=test\nseen=1000\nb2=5500\n")
    env.update({"BAT_TEMP": "350", "BAT_CUR": "-5500000", "BAT_VOLT": "4000000"})
    env["TEST_NOW"] = "1000"
    target = int(run(script, env).strip())
    assert 5500 < target <= 6000, target

    # SOC 低时必须允许爬升；SOC达到CV阈值时让路，高SOC回落后恢复爬升资格。
    env.update({"BAT_CAP": "20", "BAT_TEMP": "350", "BAT_CUR": "-6000000", "BAT_VOLT": "4000000",
                "APL_CEILING": "20000", "APL_TEST_CAP": "20000", "LOCK_UNTIL": "0", "FAULT_RC": "1",
                "TEST_NOW": "5000"})
    fixture_write(conf / "current_mode", "unlimited")
    fixture_write(state / "apl_state", "1 0 0 0 9 0 6000 0 0 unlimited 2\n")
    fixture_write(state / "apl_target_ma", "6000")
    low_soc_targets = [int(run(script, env).strip()) for _ in range(2)]
    assert all(6000 < target <= 20000 for target in low_soc_targets), low_soc_targets

    # High SOC taper: let power.sh take over instead of treating it as a collapse.
    env.update({"BAT_CAP": "97", "BAT_TEMP": "400", "BAT_CUR": "-900000", "BAT_VOLT": "4500000",
                "LOCK_UNTIL": "0", "FAULT_RC": "1", "TEST_NOW": "2000"})
    fixture_write(conf / "current_mode", "unlimited")
    fixture_write(state / "apl_target_ma", "2000")
    let_script = script.replace('cat \"$APL_TGT\"', '[ -f \"$APL_TGT\" ] && cat \"$APL_TGT\" || echo gone')
    assert run(let_script, env).strip() == "gone"
    env["BAT_CAP"] = "50"
    out = run(let_script, env).strip()
    assert out.isdigit() and int(out) >= 1250, out


def apl_learning_ramp_case(sb):
    for cap in (6000,):
        env, nodes, state = power_env(sb / str(cap))
        conf = sb / str(cap) / "config"
        fixture_mkdir(conf)
        fixture_write(conf / "current_mode", "unlimited")
        fixture_write(state / "apl_state", "1 0 0 0 0 0 0 0 0 unlimited 2\n")
        fixture_write(state / "apl_profile.test.kv", "adp=test\nseen=1000\n")
        fixture_write(Path(env["BAT"]) / "constant_charge_current_max", str(cap * 1000))
        for name in ("wired_curr", "wired_curr2"):
            fixture_write(nodes / name, str(cap * 1000))
        boot = sb / str(cap) / "boot_id"
        fixture_write(boot, "test-boot")
        env.update(CONFDIR=str(conf), DIR=str(ROOT / "engine"), BOOT=str(boot),
                   BAT_CAP="20", BAT_VOLT="4000000", BAT_TEMP="300", BAT_TEMP_VALID="1",
                   USB_CONNECTED="1", IS_CHARGING="1", CAP=str(cap))
        script = r'''
cat() {
  case "$1" in
    /proc/sys/kernel/random/boot_id) command cat "$BOOT"; return ;;
    /sys/*|/proc/*|/data/*|/storage/*) echo "unexpected read: $1" >&2; return 99 ;;
  esac
  command cat "$@"
}
. "__APL__"
. "__POWER__"
cfg_get() {
  case "$1" in
    apl_enable) echo 1 ;; dev_code) echo test ;; power_limit) echo inf ;;
    apl_max_ma) echo 20000 ;; cg_min_write_gap) echo 60 ;; *) echo "${2:-}" ;;
  esac
}
json_get() { echo "${2:-}"; }
norm_power() { echo "$1"; }
date() { echo "$NOW"; }
dt_curr_cap_ma() { echo "$CAP"; }
apl_rd() { case "$1" in */online) echo 1 ;; */constant_charge_current_max) echo "$((CAP * 1000))" ;; *) echo 0 ;; esac; }
apl_vterm_mv() { echo 4570; }
ffc_temp_high_c() { echo 55; }
apl_adp_fp() { echo test; }
apl_hard_fault() { return 1; }
getprop() { echo unexpected_getprop >&2; return 99; }
blog() { :; }
log() { :; }
tick=0
while [ "$tick" -lt 61 ]; do
  NOW=$((1000 + tick * 60))
  BAT_CUR="-$(cat "$WIRED_CURR")"
  apl_tick || exit 91
  power_apply inf || exit 92
  printf '%s %s %s %s %s %s\n' "$tick" "$NOW" "$(cat "$APL_TGT")" \
    "$(cat "$WIRED_CURR")" "$(cat "$WIRED_CURR2")" "$(cat "$BT_STATE/cg_last_write_ts")"
  tick=$((tick + 1))
done
'''.replace("__APL__", str(APL)).replace("__POWER__", str(POWER))
        rows = [tuple(map(int, row.split())) for row in run(script, env, timeout=180).splitlines()]
        assert len(rows) == 61 and rows[0][2] == cap * 75 // 100, rows[:2]
        previous_target = rows[0][2]
        write_events = []
        target_tick = node_tick = None
        last_clock = rows[0][5]
        for tick, now, actual_target, current, current2, clock in rows:
            assert previous_target <= actual_target <= cap, (cap, tick, now, previous_target, actual_target)
            assert current == current2 and current <= cap * 1000, (cap, tick, current, current2)
            assert current == actual_target * 1000, (cap, tick, actual_target, current, current2)
            if actual_target == cap and target_tick is None:
                target_tick = tick
            if current == current2 == cap * 1000 and node_tick is None:
                node_tick = tick
            if clock != last_clock:
                write_events.append((tick, now, clock))
                assert clock == now and (len(write_events) == 1 or now - write_events[-2][1] >= 60), (cap, write_events)
                last_clock = clock
            previous_target = actual_target
        assert target_tick is not None and node_tick is not None and rows[-1][3:5] == (cap * 1000, cap * 1000), (cap, target_tick, node_tick, rows[-1])
        assert node_tick >= target_tick and write_events, (cap, target_tick, node_tick, write_events)
        print(f"APL ramp cap={cap}mA: target tick={target_tick} accelerated_clock={target_tick * 60}s; dual-node tick={node_tick} accelerated_clock={node_tick * 60}s; writes={write_events}")


def wireless_untouched_case(sb):
    env, nodes, state = power_env(sb)
    sentinel = sb / "wireless-writes"
    env["WIRELESS_WRITE_LOG"] = str(sentinel)
    fixture_write(state / "power_orig_curr", "12400000")
    fixture_write(state / "power_orig_wless", "5")
    fixture_write(state / "power_orig_wireless_ctrl", "4")
    fixture_write(state / "power_orig_wireless_th", "0")
    script = """
wnode() {
  case "$1" in *wireless*) printf '%%s=%%s\\n' "$1" "$2" >> "$WIRELESS_WRITE_LOG";; esac
  printf '%%s' "$2" > "$1"
}
cfg_get() { case "$1" in apl_enable) echo 0;; cg_min_write_gap) echo 60;; thermal_ceil) echo 580;; thermal_ceil_hyst) echo 30;; *) echo "$2";; esac; }
norm_power() { printf '%%s' "$1"; }
apl_ceiling_ma() { echo 20000; }
ctrl_level() { echo 4; }
tier_watt() { echo 20; }
read_voltage_uv() { echo 4000000; }
watt_to_ma() { echo 5000; }
power_closed_loop_ma() { echo "$2"; }
cg_gap_ok() { return 0; }
cg_note_write() { :; }
log() { :; }
. "%s"
power_apply level_3
restore_gate
restore_current
""" % POWER
    run(script, env)
    assert not sentinel.exists() or sentinel.read_text() == "", sentinel.read_text()
    assert (nodes / "wireless_curr").read_text() == "12400"
    assert (nodes / "wireless_ctrl").read_text() == "0"
    assert (nodes / "wireless_th").read_text() == "1"
    run(f'. "{POWER}"\npower_restore', env)
    assert not sentinel.exists() or sentinel.read_text() == "", sentinel.read_text()
    assert (nodes / "wireless_curr").read_text() == "12400"
    assert (nodes / "wireless_ctrl").read_text() == "0"
    assert (nodes / "wireless_th").read_text() == "1"


def wireless_restore_case(sb):
    env, nodes, state = power_env(sb)
    fixture_write(state / "power_orig_curr", "12400000")
    fixture_write(nodes / "wireless_curr", "5")
    fixture_write(nodes / "wired_ctrl", "4")
    fixture_write(nodes / "wired_th", "1")
    fixture_write(nodes / "wireless_th", "0")
    run(f'. "{POWER}"\nsave_orig_current\nsave_orig_gate', env)
    assert not (state / "power_orig_wless").exists()
    for name in ("wireless_ctrl", "wireless_th"):
        fixture_write(nodes / name, "12")
    fixture_write(nodes / "wireless_curr", "20")
    fixture_write(nodes / "wireless_ctrl", "12")
    fixture_write(nodes / "wireless_th", "0")
    run(f'. "{POWER}"\nrestore_current\nrestore_gate', env)
    assert (nodes / "wireless_curr").read_text().strip() == "20"
    assert (nodes / "wireless_ctrl").read_text().strip() == "12"
    assert (nodes / "wireless_th").read_text().strip() == "0"


def power_urgent_rollback_case(sb):
    env, nodes, state = power_env(sb)
    fixture_write(state / "apl_target_ma", "7800")
    fixture_write(state / "apl_urgent", "1")
    fixture_write(state / "cg_last_write_ts", "40")
    script = """
norm_power() { echo "$1"; }
cfg_get() { case "$1" in apl_enable) echo 1;; cg_min_write_gap) echo 60;; *) echo "$2";; esac; }
apl_ceiling_ma() { echo 20000; }
apl_target_ma() { APL_TARGET_ACTIVE=1; cat "$STATE/apl_target_ma"; }
log() { :; }
date() { echo "$NOW"; }
. "%s"
wnode() {
  if [ "$1" = "$WIRED_CURR2" ] && [ ! -f "$FAIL_ONCE" ]; then : > "$FAIL_ONCE"; return 1; fi
  printf '%%s' "$2" > "$1"
}
power_apply inf || :
printf 'first=%%s urgent=%%s ts=%%s\\n' "$(cat "$BT_STATE/power_apply_state")" \\
  "$([ -f "$BT_STATE/apl_urgent" ] && echo yes || echo no)" "$(cat "$BT_STATE/cg_last_write_ts")"
power_apply inf
printf 'second=%%s urgent=%%s ts=%%s\\n' "$(cat "$BT_STATE/power_apply_state")" \\
  "$([ -f "$BT_STATE/apl_urgent" ] && echo yes || echo no)" "$(cat "$BT_STATE/cg_last_write_ts")"
""" % POWER
    env["NOW"] = "100"
    env["FAIL_ONCE"] = str(sb / "urgent-fail-once")
    out = run(script, env).strip().splitlines()
    assert out == ["first=failed urgent=yes ts=40", "second=applied urgent=no ts=100"], out
    for name in ("wired_curr", "wired_curr2"):
        assert (nodes / name).read_text() == "7800000", name


def power_case(sb):
    env, nodes, state = power_env(sb)
    env["POWER_CFG"] = ""
    cap_node = Path(env["BAT"]) / "constant_charge_current_max"
    fixture_write(cap_node, "20000000")
    src = """
norm_power() { printf '%%s' \"$1\"; }
cfg_get() { case \"$1\" in apl_enable) [ \"$APL_OFF\" = 1 ] && echo 0 || echo 1;; cg_min_write_gap) echo 60;; thermal_ceil) echo 580;; thermal_ceil_hyst) echo 30;; *) echo \"$2\";; esac; }
apl_ceiling_ma() { echo 20000; }
apl_target_ma() { APL_TARGET_ACTIVE=1; cat \"$STATE/apl_target_ma\"; }
device_current_cap_ma() {
  _cap=$(cat \"$BAT/constant_charge_current_max\" 2>/dev/null)
  case \"$_cap\" in ''|*[!0-9]*) echo \"$1\";; *) _cap=$((_cap / 1000)); [ \"$1\" -le \"$_cap\" ] && echo \"$1\" || echo \"$_cap\";; esac
}
log() { :; }
. \"%s\"
if [ \"$DO_APPLY\" = 1 ]; then power_apply inf; cat \"$WIRED_CURR\"; else printf 'loaded\\n'; fi
""" % POWER
    env["DO_APPLY"] = "1"

    fixture_write(cap_node, "20000000")
    fixture_write(state / "apl_target_ma", "12000")
    assert run(src, env).strip().endswith("12000000")
    fixture_write(state / "apl_target_ma", "7800")
    # 目标变化遵守最小间隔，不能每 tick 重协商。
    assert run(src, env).strip().endswith("12000000")
    fixture_write(state / "apl_urgent", "1")
    assert run(src, env).strip().endswith("7800000")
    assert not (state / "apl_urgent").exists()
    # APL 退出后清除旧安顿标记，切回无 APL 要重新走一次安顿。
    fixture_write(state / "inf_settled", "1")
    fixture_write(state / "inf_node_capped", "1")
    env_no_apl = dict(env)
    env_no_apl["APL_OFF"] = "1"
    fixture_unlink(state / "cg_last_write_ts", missing_ok=True)
    switched = run(src, env_no_apl).strip()
    assert switched.endswith("20000000"), switched
    assert (state / "inf_settled").exists()
    assert not (state / "inf_node_capped").exists()
    # 同一 APL 目标、节点已符合时不重复写；清除上一场景时钟只为隔离该断言。
    fixture_unlink(state / "cg_last_write_ts", missing_ok=True)
    assert run(src, env).strip().endswith("7800000")
    fixture_write(state / "power_write_ts", "sentinel")
    assert run(src, env).strip().endswith("7800000")
    assert (state / "power_write_ts").read_text() == "sentinel"

    # Finite watt limits remain below the device-reported current cap.
    fixture_unlink(state / "power_sig", missing_ok=True)
    fixture_write(cap_node, "6000000")
    fixture_unlink(state / "apl_target_ma", missing_ok=True)
    finite_script = src.replace("power_apply inf;", "power_apply 38;")
    finite_out = run(finite_script, env).strip()
    assert finite_out.endswith("6000000"), finite_out

    # A 5W request is 1250mA at 4V; a driver clamp to 3000mA remains pending, not applied.
    env_clamped, nodes_clamped, state_clamped = power_env(sb / "clamped")
    fixture_write(Path(env_clamped["BAT"]) / "constant_charge_current_max", "20000000")
    clamped_script = """
norm_power() { echo "$1"; }
cfg_get() { case "$1" in apl_enable) echo 0;; cg_min_write_gap) echo 60;; *) echo "$2";; esac; }
apl_ceiling_ma() { echo 20000; }
log() { :; }
. "%s"
wnode() {
  case "$1" in *wired_curr*)
    echo "$1" >> "$CLAMP_WRITES"
    [ "$2" -ge 3000000 ] || set -- "$1" 3000000
    ;;
  esac
  printf '%%s' "$2" > "$1"
}
power_apply 5
printf 'target=%%s state=%%s applied=%%s readback=%%s\\n' \\
  "$(cat "$BT_STATE/power_target_ma")" "$(cat "$BT_STATE/power_apply_state")" \\
  "$(cat "$BT_STATE/power_applied" 2>/dev/null)" "$(cat "$WIRED_CURR")"
power_apply 5
printf 'state=%%s writes=%%s\\n' "$(cat "$BT_STATE/power_apply_state")" "$(wc -l < "$CLAMP_WRITES")"
""" % POWER
    env_clamped["CLAMP_WRITES"] = str(sb / "clamp-writes")
    clamped_out = run(clamped_script, env_clamped).strip().splitlines()
    assert clamped_out == ["target=1250 state=pending applied= readback=3000000", "state=pending writes=2"], clamped_out

    # A failed node read is detected before any power-node write.
    env_read, nodes_read, state_read = power_env(sb / "read_fault")
    read_fault_script = """
norm_power() { echo "$1"; }
cfg_get() { case "$1" in apl_enable) echo 0;; cg_min_write_gap) echo 60;; *) echo "$2";; esac; }
apl_ceiling_ma() { echo 20000; }
log() { :; }
. "%s"
cat() { [ "$1" = "$WIRED_CTRL" ] && return 1; command cat "$@"; }
wnode() { echo "$1=$2" >> "$WRITE_LOG"; printf '%%s' "$2" > "$1"; }
power_apply 38
printf 'state=%%s' "$(cat "$BT_STATE/power_apply_state")"
""" % POWER
    env_read["WRITE_LOG"] = str(sb / "read_fault.log")
    assert run(read_fault_script, env_read).strip() == "state=pending"
    assert not (sb / "read_fault.log").exists()
    assert (nodes_read / "wired_curr").read_text() == "12400000"
    assert (nodes_read / "wired_ctrl").read_text() == "0"
    assert (nodes_read / "wired_th").read_text() == "1"

    # A partial node write failure restores every touched node to its snapshot.
    env_rollback, nodes_rollback, state_rollback = power_env(sb / "rollback")
    rollback_script = """
norm_power() { echo "$1"; }
cfg_get() { case "$1" in apl_enable) echo 0;; cg_min_write_gap) echo 60;; *) echo "$2";; esac; }
apl_ceiling_ma() { echo 20000; }
log() { :; }
. "%s"
wnode() {
  if [ "$1" = "$WIRED_CURR2" ] && [ ! -f "$FAIL_ONCE" ]; then : > "$FAIL_ONCE"; return 1; fi
  printf '%%s' "$2" > "$1"
}
power_apply 38 || :
printf 'state=%%s' "$(cat "$BT_STATE/power_apply_state")"
""" % POWER
    env_rollback["FAIL_ONCE"] = str(sb / "fail-once")
    assert run(rollback_script, env_rollback).strip() == "state=failed"
    for name, original in (("wired_curr", "12400000"), ("wired_curr2", "12400000"),
                           ("wired_ctrl", "0"), ("wired_th", "1")):
        assert (nodes_rollback / name).read_text() == original, name

    # 无 APL 时保持一次性安顿，不因每拍调用再次写电流节点。
    env2, nodes2, state2 = power_env(sb / "no_apl")
    src2 = """
norm_power() { printf '%%s' \"$1\"; }
cfg_get() { case \"$1\" in apl_enable) echo 0;; cg_min_write_gap) echo 60;; thermal_ceil) echo 580;; thermal_ceil_hyst) echo 30;; *) echo \"$2\";; esac; }
apl_ceiling_ma() { echo 20000; }
log() { :; }
. \"%s\"
power_apply inf
cat \"$WIRED_CURR\"
""" % POWER
    fixture_unlink(state2 / "inf_settled", missing_ok=True)
    assert run(src2, env2).strip().endswith("20000000")
    before2 = (nodes2 / "wired_curr").stat().st_mtime_ns
    assert run(src2, env2).strip().endswith("20000000")
    assert (nodes2 / "wired_curr").stat().st_mtime_ns == before2

    # 高温交还 DT 温控时，APL 不应继续写电流节点。
    env_hot, nodes_hot, state_hot = power_env(sb / "hot")
    fixture_write(state_hot / "apl_target_ma", "7800")
    env_hot["BAT_TEMP"] = "600"
    hot_script = """
norm_power() { printf '%%s' \"$1\"; }
cfg_get() { case \"$1\" in apl_enable) echo 1;; cg_min_write_gap) echo 60;; thermal_ceil) echo 580;; thermal_ceil_hyst) echo 30;; *) echo \"$2\";; esac; }
apl_ceiling_ma() { echo 20000; }
log() { :; }
. \"%s\"
power_apply inf
cat \"$WIRED_CURR\"
""" % POWER
    assert run(hot_script, env_hot).strip() == "12400000"
    assert (nodes_hot / "wired_th").read_text().strip() == "0"

    # 写命令成功但节点不跟随时，连续计数增长、日志限频，后续仍会重试。
    env_fail, nodes_fail, state_fail = power_env(sb / "readback_fail")
    fixture_write(state_fail / "apl_target_ma", "7800")
    logs = sb / "power.log"
    failure_script = """
norm_power() { printf '%%s' \"$1\"; }
cfg_get() { case \"$1\" in apl_enable) echo 1;; cg_min_write_gap) echo 60;; thermal_ceil) echo 580;; thermal_ceil_hyst) echo 30;; *) echo \"$2\";; esac; }
apl_ceiling_ma() { echo 20000; }
. \"%s\"
log() { printf '%%s\\n' \"$*\" >> \"$TEST_LOG\"; }
wnode() { [ \"$1\" = \"$WIRED_CURR\" ] && return 0; printf '%%s' \"$2\" > \"$1\"; }
date() { echo 1000; }
power_apply inf
printf 0 > \"$BT_STATE/cg_last_write_ts\"
power_apply inf
printf 0 > \"$BT_STATE/cg_last_write_ts\"
power_apply inf
cat \"$BT_STATE/apl_target_fail_count\"
""" % POWER
    env_fail["TEST_LOG"] = str(logs)
    assert run(failure_script, env_fail).strip() == "3"
    assert logs.read_text().count("回读未生效") == 1
    assert (nodes_fail / "wired_curr").read_text() == "12400000"

    # 缺 wired current 节点不应被 nodes_ok 当作已生效。
    missing = sb / "missing"
    env3, nodes3, state3 = power_env(sb / "missing_curr")
    fixture_unlink(nodes3 / "wired_curr")
    env3["WIRED_CURR"] = str(missing)
    missing_script = """
norm_power() { printf '%%s' \"$1\"; }
cfg_get() { case \"$1\" in apl_enable) echo 0;; cg_min_write_gap) echo 60;; thermal_ceil) echo 580;; thermal_ceil_hyst) echo 30;; *) echo \"$2\";; esac; }
apl_ceiling_ma() { echo 20000; }
log() { :; }
. \"%s\"
power_apply inf
test ! -f \"$BT_STATE/inf_settled\"
""" % POWER
    assert run(missing_script, env3).strip() == ""


def power_thermal_active_case(sb):
    env, nodes, state = power_env(sb)
    fixture_write(Path(env["BAT"]) / "constant_charge_current_max", "20000000")
    script = """
norm_power() { echo "$1"; }
cfg_get() { case "$1" in apl_enable) echo 0;; cg_min_write_gap) echo 60;; *) echo "$2";; esac; }
apl_ceiling_ma() { echo 20000; }
log() { :; }
. "%s"
read_voltage_uv() { echo 4000000; }
max_ma() { echo 20000; }
power_closed_loop_ma() { echo "$2"; }
power_thermal_limit_ma() { echo "$(( $1 - 1 ))"; }
power_apply 38
printf 'active=%%s state=%%s\\n' "$(cat "$BT_STATE/power_thermal_active")" "$(cat "$BT_STATE/power_apply_state")"
power_thermal_limit_ma() { echo "$1"; }
power_apply 38
printf 'active=%%s state=%%s\\n' "$(cat "$BT_STATE/power_thermal_active" 2>/dev/null)" "$(cat "$BT_STATE/power_apply_state")"
power_thermal_limit_ma() { echo "$(( $1 - 1 ))"; }
power_apply 38
power_restore
printf 'restored=%%s\\n' "$([ -e "$BT_STATE/power_thermal_active" ] && echo no || echo yes)"
""" % POWER
    out = run(script, env).strip().splitlines()
    assert out == ["active=1 state=applied", "active= state=applied", "restored=yes"], out


def thermal_guard_handback_case(sb):
    conf = sb / "conf"
    mod = sb / "mod"
    profile = mod / "profiles"
    state = sb / "state"
    for directory in (conf, profile, state):
        fixture_mkdir(directory, parents=True)
    fixture_write(profile / "default.conf", "enable_guard=1\ntemp_guard=480\n")
    fixture_write(conf / ".thermal_handback", "")
    env = dict(os.environ, CONFDIR=str(conf), MODDIR=str(mod), BT_STATE=str(state),
               STATE=str(state), DATA_DIR=str(sb))
    script = """
mod_version() { echo test; }
. "%s"
BAT_TEMP_VALID=1; BAT_TEMP=490
test "$(guard_apply default)" = default
test -f "$CONFDIR/.thermal_handback"
test "$(guard_apply level_4)" = level_4
rm -f "$CONFDIR/.thermal_handback"
BAT_TEMP=430
test "$(guard_apply level_4)" = level_4
""" % THERMAL
    run(script, env)


def daemon_thermal_handback_case(sb):
    conf = sb / "conf"
    mod = sb / "mod"
    state = sb / "state"
    for directory in (conf, mod, state):
        fixture_mkdir(directory, parents=True)
    mode_file = conf / "current_mode"
    fixture_write(mode_file, "default")
    profile = mod / "profiles"
    fixture_mkdir(profile)
    fixture_write(profile / "default.conf", "enable_guard=1\ntemp_guard=480\n")
    mode_src = mod / "thermal" / "4" / "thermal-scene.conf"
    fixture_mkdir(mode_src.parent, parents=True)
    fixture_write(mode_src, "x" * 600)
    daemon = (ROOT / "engine/xjdaemon.sh").read_text()
    tick = "run_tick() {" + daemon.split("run_tick() {", 1)[1].split(chr(10) + "}" + chr(10) + chr(10) + "TICK_N=0", 1)[0] + chr(10) + "}"
    script = '''
THERMAL_DAEMON=test; THERMAL_PATH="$CONFDIR"; MODDIR="$TEST_MODDIR"
TICK_N=0; POLL_INTERVAL=5; CHARGE_INTERVAL=1; BAT_TEMP=490; BAT_TEMP_VALID=1
mod_version() { echo test; }
profile_get() { case "$1" in enable_guard) echo 1;; temp_guard) echo 480;; *) echo "${2:-}";; esac; }
. "%s"
THERMAL_DAEMON=test; THERMAL_PATH="$CONFDIR"
log() { :; }
apply_default() { echo default >> "$TEST_APPLIED"; printf default > "$CONFDIR/current_mode"; }
apply_conf_mode() { echo "$1" >> "$TEST_APPLIED"; printf '%%s' "$1" > "$CONFDIR/current_mode"; }
src_for_mode() { echo "$MODDIR/thermal/4/thermal-scene.conf"; }
apl_level_temp_c() { [ "$1" = level_4 ] && echo 45; }
runtime_now() { XJ_NOW=100; }
runtime_config_refresh() { XJ_CONFIG_CHANGED=1; }
sample() { IS_CHARGING=0; BAT_TEMP=${TEST_TEMP:-490}; BAT_TEMP_VALID=1; BAT_CAP=50; BAT_STATUS=Discharging; BAT_CUR=0; BAT_VOLT=4000000; }
connection_read() { USB_CONNECTED=0; WIRELESS_CONNECTED=0; XJ_CONNECTION_CHANGED=0; }
json_get() { case "$1" in enabled|charge_mode) echo true;; default_mode) echo level_4;; game_mode|power_plan_on) echo false;; game_apps) echo '';; *) echo "${2:-}";; esac; }
cfg_get() { echo "${2:-}"; }
date() { case "$1" in +%%H) echo 12;; +%%s) echo 100;; *) echo 2026-11-27;; esac; }
screen_on() { return 1; }
bypass_decide() { echo 0; }
apply_fps() { :; }
effective_tier() { echo inf; }
power_apply() { :; }
release_charge() { :; }
retention_tick() { :; }
battery_guard_tick() { :; }
publish_tick() { :; }
write_status_json() { :; }
update_status() { :; }
diag_charge_tick() { :; }
diag_scene_tick() { :; }
apl_tick() { :; }
power_restore() { :; }
hitemp_guard() { :; }
hyperos_keepalive() { :; }
''' % THERMAL + tick + '''
run_tick
test "$(cat "$CONFDIR/current_mode")" = default
test -f "$CONFDIR/.thermal_handback"
TEST_TEMP=430 run_tick
test "$(cat "$CONFDIR/current_mode")" = level_4
test ! -f "$CONFDIR/.thermal_handback"
cat "$TEST_APPLIED"
'''
    env = dict(os.environ, CONFDIR=str(conf), TEST_MODDIR=str(mod), MODDIR=str(mod),
               BT_STATE=str(state), STATE=str(state), LOGDIR=str(state),
               TEST_APPLIED=str(sb / "applied"))
    out = run(script, env).strip().splitlines()
    assert out == ["default", "level_4"], out


def bypass_profile_case(sb):
    import hashlib

    conf = sb / "conf"
    mod = sb / "mod"
    state = sb / "state"
    live = sb / "thermal"
    vendor = sb / "vendor"
    for directory in (conf, mod, state, live, vendor):
        fixture_mkdir(directory, parents=True)
    normal = live / "thermal-normal.conf"
    fixture_write(normal, "original profile")
    maps = conf / ".maps"
    fixture_write(maps, "original maps\n")
    map_name = "thermal-demo-map.conf"
    fixture_write(mod / "thermal_list", map_name + "\n")
    fixture_write(mod / "t_bypass_0", "bypass profile")
    fixture_write(mod / "t_map", "bypass map")
    fixture_write(vendor / map_name, "source map")
    fixture_write(live / map_name, "original map")
    env = dict(os.environ, CONFDIR=str(conf), MODDIR=str(mod), STATE=str(state),
               BT_STATE=str(state), DATA_DIR=str(sb), THERMAL_PATH=str(live),
               VENDOR_DIR=str(vendor), NODE=str(sb / "charge-node"))
    fixture_write(sb / "charge-node", "1234567")
    no_node = """
mod_version() { echo test; }
. "%s"
detect_charge_node() { return 1; }
power_publish_target() { printf '%%s' "$2" > "$BT_STATE/power_apply_state"; }
factory_backup() { echo unexpected_backup >&2; return 1; }
apply_bypass || rc=$?
printf 'rc=%%s state=%%s\\n' "${rc:-0}" "$(cat "$BT_STATE/power_apply_state")"
""" % THERMAL
    before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
              for path in (normal, maps, live / map_name)}
    out = run(no_node, env).strip()
    assert out == "rc=1 state=pending", out
    assert before == {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                      for path in (normal, maps, live / map_name)}
    assert not (state / "bypass_current_saved").exists()

    fixture_write(conf / "bypass_active", "1")
    rollback = """
mod_version() { echo test; }
. "%s"
detect_charge_node() { echo "$NODE"; }
charge_node_supported() { [ "$1" = "$NODE" ]; }
power_publish_target() { printf '%%s' "$2" > "$BT_STATE/power_apply_state"; }
factory_backup() { return 0; }
ensure_thermal_dir() { :; }
scan_thermal_dir() { echo "$VENDOR_DIR"; }
unlock_files() { :; }
lock_files() { :; }
restart_daemon() { echo restart >> "$RESTART_LOG"; }
write_map_files() {
  printf '%%s\\n' "$MAP_NAME" > "$CONFDIR/.maps"
  cp "$MODDIR/t_map" "$THERMAL_PATH/$MAP_NAME"
}
set_charge_current() { return 1; }
apply_bypass || rc=$?
printf 'rc=%%s state=%%s active=%%s\\n' "${rc:-0}" \\
  "$(cat "$BT_STATE/power_apply_state")" "$([ -f "$CONFDIR/bypass_active" ] && echo yes || echo no)"
""" % THERMAL
    env["MAP_NAME"] = map_name
    env["RESTART_LOG"] = str(sb / "restart.log")
    before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
              for path in (normal, maps, live / map_name)}
    out = run(rollback, env).strip()
    assert out == "rc=1 state=pending active=no", out
    assert before == {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                      for path in (normal, maps, live / map_name)}
    assert (state / "bypass_profile_pending").read_text() == "rolled_back"
    assert (state / "bypass_current_saved").exists()
    assert (sb / "charge-node").read_text() == "1234567"
    assert (sb / "restart.log").read_text().splitlines() == ["restart", "restart"]

    file_failure = rollback.replace(
        '  cp "$MODDIR/t_map" "$THERMAL_PATH/$MAP_NAME"',
        '  cp "$MODDIR/t_map" "$THERMAL_PATH/$MAP_NAME"; return 1').replace(
        'set_charge_current() { return 1; }', 'set_charge_current() { return 0; }')
    before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
              for path in (normal, maps, live / map_name)}
    out = run(file_failure, env).strip()
    assert out == "rc=1 state=pending active=no", out
    assert before == {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                      for path in (normal, maps, live / map_name)}
    assert (state / "bypass_profile_pending").read_text() == "rolled_back"
    assert (sb / "restart.log").read_text().splitlines() == ["restart"] * 3


def thermal_case(sb):
    conf = sb / "conf"
    fixture_mkdir(conf, parents=True)
    fixture_write(conf / "rt_thermal_daemon", "fake-daemon")
    fixture_write(conf / "rt_thermal_path", str(sb))
    isolated_node = str(_fixture_path(SANDBOX_ROOT, "/sys") / "class/power_supply/battery/charge_control_limit")
    fixture_write(conf / "rt_charge_node", isolated_node)
    fixture_write(conf / "rt_charge_orig", "7")
    env = dict(os.environ)
    env.update({"CONFDIR": str(conf), "MODDIR": str(sb), "STATE": str(sb / "state"),
                "DATA_DIR": str(sb), "BT_STATE": str(sb / "state")})
    fixture_mkdir(sb / "state")
    src = ". \"%s\"\ncharge_node_supported /sys/class/power_supply/battery/charge_control_limit; printf 'bad=%%s\\n' \"$?\"\nbootstrap; printf 'node=%%s\\n' \"$CHARGE_NODE\"" % THERMAL
    out = run(src, env)
    assert "bad=1" in out
    assert "node=" in out
    assert not (conf / "rt_charge_node").exists()
    assert not (conf / "rt_charge_orig").exists()

    fixture_write(conf / "rt_charge_node", "")
    fixture_write(conf / "rt_charge_orig", "1234567")
    run(src, env)
    assert (conf / "rt_charge_node").exists()
    assert (conf / "rt_charge_node").read_text() == ""
    assert (conf / "rt_charge_orig").read_text() == "1234567"

    fixture_write(conf / "rt_charge_node", str(_fixture_path(SANDBOX_ROOT, "/sys") / "class/power_supply/battery/unknown_current"))
    run(src, env)
    assert not (conf / "rt_charge_node").exists()
    assert (conf / "rt_charge_orig").read_text() == "1234567"


def voltage_shutdown_case(sb):
    bat = sb / "battery"
    fixture_mkdir(bat, parents=True)
    for name, value in {"temp": "250", "current_now": "0", "capacity": "50",
                        "status": "Discharging"}.items():
        fixture_write(bat / name, value)
    state = sb / "state"
    logdir = sb / "log"
    module = sb / "module"
    for d in (state, logdir, module):
        fixture_mkdir(d, parents=True, exist_ok=True)
    script = '''
BT_STATE="%s"; BAT_STATE="%s"; LOGDIR="%s"; MODDIR="%s"; XJ_READONLY=0
. "%s"
. "%s"
log() { :; }
cfg_get() {
  case "$1" in
    term_v) echo 3400 ;;
    unlock|pss_disable|cloud_guard) echo 0 ;;
    pss_low_soc) echo 0 ;;
    pss_low_hyst) echo 5 ;;
    shutdown_check_soc) echo 20 ;;
    shutdown_exit_soc) echo 25 ;;
    shutdown_check_interval) echo 2 ;;
    cycle_fake) echo "" ;;
    *) echo "${2:-}" ;;
  esac
}
cloud_tick() { :; }
baa_state() { echo active; }
reboot() { echo shutdown_requested; }
svc() { echo shutdown_requested; }
sample
XJ_NOW=0 XJ_CONFIG_CHANGED=1 XJ_CONNECTION_CHANGED=0 battery_guard_tick
''' % (state, state, logdir, module, ROOT / "engine/lib/data.sh",
       ROOT / "engine/lib/battery.sh")
    env = dict(os.environ, BAT=str(bat), BT_STATE=str(state),
               BAT_STATE=str(state), LOGDIR=str(logdir), MODDIR=str(module),
               XJ_READONLY="0")
    cases = [(None, 50, False), ("bad", 50, False), ("0", 50, False),
             ("3300000", 50, False), ("3300000", 20, True)]
    for voltage, soc, shutdown in cases:
        fixture_write(bat / "capacity", str(soc))
        node = bat / "voltage_now"
        if voltage is None:
            fixture_unlink(node, missing_ok=True)
        else:
            fixture_write(node, voltage)
        env["BAT_CAP"] = str(soc)
        out = run(script, env)
        assert ("shutdown_requested" in out) == shutdown, (voltage, soc, out)


def thermal_backup_case(sb):
    conf = sb / "control"
    live = sb / "config"
    fixture_mkdir(conf, parents=True)
    fixture_mkdir(live)
    fixture_write(live / "thermal-normal.conf", "original")
    env = dict(os.environ, CONFDIR=str(conf), MODDIR=str(sb / "module"),
               DATA_DIR=str(sb), TEST_LIVE=str(live))
    base = '. "%s"\nTHERMAL_PATH="$TEST_LIVE"\n' % THERMAL
    base += 'log() { :; }\nunlock_files() { :; }\nchown() { :; }\nchcon() { :; }\n'
    fail = 'cp() { return 1; }\n'
    out = run(base + fail + 'factory_backup; echo backup=$?\nbackup_ready; echo ready=$?\n', env)
    assert "backup=1" in out and "ready=1" in out, out
    assert not (sb / "backup/thermal-config/.done").exists()
    assert (live / "thermal-normal.conf").read_text() == "original"
    marker = sb / "backup/thermal-config/.done"
    fixture_write(marker, "legacy incomplete backup")
    partial = 'cp() { command cp "$@"; return 1; }\n'
    out = run(base + partial + 'factory_backup; echo backup=$?\nbackup_ready; echo ready=$?\n', env)
    assert "backup=1" in out and "ready=1" in out, out
    assert not marker.exists()
    # 无备份或复制失败时保留现有配置，状态不能提前切到 default。
    fixture_write(conf / "current_mode", "level_3")
    out = run(base + 'restore_factory; echo restore=$?\n', env)
    assert "restore=1" in out, out
    fixture_mkdir(sb / "module")
    fixture_write(sb / "module/t_blank", "replacement")
    out = run(base + fail + 'apply_conf_mode unlimited "$MODDIR/t_blank"; echo apply=$?\n', env)
    assert "apply=1" in out, out
    assert (live / "thermal-normal.conf").read_text() == "original"
    run(base + 'factory_backup\n', env)
    assert (sb / "backup/thermal-config/.done").is_file()
    fixture_write(live / "thermal-normal.conf", "active")
    out = run(base + fail + 'apply_default; echo apply=$?\n', env)
    assert "apply=1" in out, out
    assert (conf / "current_mode").read_text() == "level_3"
    assert (live / "thermal-normal.conf").read_text() == "active"
    out = run(base + 'chcon() { return 1; }\nrestore_factory; echo restore=$?\n', env)
    assert "restore=1" in out, out
    assert (live / "thermal-normal.conf").read_text() == "active"
    # 提交失败时回滚，之后仍能正常还原。
    mv_fail = 'mv() { case "$1" in *.previous) command mv "$@";; *.restore.*) return 1;; *) command mv "$@";; esac; }\n'
    out = run(base + mv_fail + 'restore_factory; echo restore=$?\n', env)
    assert "restore=1" in out, out
    assert (live / "thermal-normal.conf").read_text() == "active"
    out = run(base + 'restore_factory; echo restore=$?\n', env)
    assert "restore=0" in out, out
    assert (live / "thermal-normal.conf").read_text() == "original"
    assert not (live / ".done").exists()
    assert not list(sb.glob("config.restore.*"))


def governor_case(sb):
    state = sb / "state"
    conf = sb / "config"
    fixture_mkdir(state, parents=True)
    fixture_mkdir(conf)
    daemon = (ROOT / "engine/xjdaemon.sh").read_text()
    governor = "\nplan_in_window() { return 1; }\n"
    governor += "effective_tier() {" + daemon.split("effective_tier() {", 1)[1].split("\nbypass_decide() {", 1)[0]
    script = '''
CONFDIR="$CONF"; BT_STATE="$STATE"
json_get() { echo true; }
cfg_get() { [ "$1" = power_limit ] && echo inf || echo "${2:-}"; }
power_tier() { echo inf; }
power_rank() { case "$1" in inf) echo 999;; fast) echo 40;; mid) echo 25;; slow) echo 10;; *) echo 999;; esac; }
''' + governor + "\neffective_tier\n"
    env = dict(os.environ, CONF=str(conf), STATE=str(state), BT_STATE=str(state))
    expected = {
        (mode, temp): "inf"
        for mode in ("level_1", "level_2", "level_3", "level_4", "level_5")
        for temp in (29, 30, 35, 40, 45, 50, 55)
    }
    for (mode, temp), tier in expected.items():
        fixture_write(conf / "current_mode", mode)
        fixture_unlink(state / "charge_gov.state", missing_ok=True)
        out = run(script, dict(env, BAT_TEMP=str(temp * 10))).strip()
        assert out == tier, (mode, temp, tier, out)


def governor_scene_order_case(sb):
    daemon = (ROOT / "engine/xjdaemon.sh").read_text()
    tick = 'run_tick() {' + daemon.split('run_tick() {', 1)[1].split('\nbootstrap ||', 1)[0]
    once = daemon.split('TICK_N=0\n', 1)[1].split('# 单实例', 1)[0]
    governor = 'effective_tier() {' + daemon.split('effective_tier() {', 1)[1].split('\nbypass_decide() {', 1)[0]
    tick = "run_tick() {" + daemon.split("run_tick() {", 1)[1].split(chr(10) + "}" + chr(10) + chr(10) + "TICK_N=0", 1)[0] + chr(10) + "}"
    once = chr(10) + "TICK_N=0" + chr(10) + "run_tick" + chr(10)
    script = '''
THERMAL_DAEMON=test; THERMAL_PATH="$CONFDIR"; CHARGE_INTERVAL=1; POLL_INTERVAL=5
TICK_N=0; BAT_TEMP=320; BAT_CAP=50; BAT_STATUS=Charging; BAT_CUR=-3000000; BAT_VOLT=4000000
runtime_now() { XJ_NOW=100; }
runtime_config_refresh() { XJ_CONFIG_CHANGED=1; }
sample() { IS_CHARGING=1; }
connection_read() { USB_CONNECTED=1; WIRELESS_CONNECTED=0; XJ_CONNECTION_CHANGED=0; }
json_get() { case "$1" in charge_mode|charge_gov|enabled) echo true;; charge_level) echo level_4;; game_mode|power_plan_on) echo false;; *) echo "${2:-}";; esac; }
cfg_get() { case "$1" in power_limit) echo inf;; apl_enable) echo 0;; *) echo "${2:-}";; esac; }
power_tier() { echo inf; }
power_rank() { case "$1" in inf) echo 999;; mid) echo 25;; slow) echo 10;; *) echo 999;; esac; }
norm_power() { echo "$1"; }
plan_in_window() { return 1; }
date() { case "$1" in +%H) echo 12;; +%s) echo 100;; *) echo 2026-11-22;; esac; }
app_visible() { return 1; }
screen_on() { return 0; }
apply_default() { printf 'default' > "$CONFDIR/current_mode"; }
apply_conf_mode() { printf '%s' "$1" > "$CONFDIR/current_mode"; }
src_for_mode() { echo "$MODDIR/thermal/${1#level_}/thermal-scene.conf"; }
guard_apply() { echo "$1"; }
valid_mode() { return 0; }
apply_fps() { :; }
apply_bypass() { :; }
release_charge() { :; }
rear_tick() { :; }
rear_stop() { :; }
retention_tick() { :; }
battery_guard_tick() { :; }
publish_tick() { :; }
write_status_json() { :; }
update_status() { :; }
diag_charge_tick() { :; }
diag_scene_tick() { :; }
apl_tick() { :; }
power_apply() { echo "$1" > "$STATE/effective_tier"; echo "POWER_APPLY=$1"; }
power_restore() { :; }
hitemp_guard() { :; }
hyperos_keepalive() { :; }
''' + governor + '\n' + tick + '\nset -- --once\n' + once
    for d in ("conf", "state", "mod"):
        fixture_mkdir(sb / d, parents=True, exist_ok=True)
    for level in range(1, 6):
        path = sb / "mod" / "thermal" / str(level) / "thermal-scene.conf"
        fixture_mkdir(path.parent, parents=True, exist_ok=True)
        fixture_write(path, "x" * 600)
    fixture_write(sb / "conf" / "current_mode", "default")
    env = dict(os.environ, MODDIR=str(sb / "mod"), CONFDIR=str(sb / "conf"), STATE=str(sb / "state"), BT_STATE=str(sb / "state"), LOGDIR=str(sb / "state"))
    out = run(script, env)
    assert "POWER_APPLY=inf" in out, out
    assert (sb / "conf" / "current_mode").read_text() == "level_4", (sb / "conf" / "current_mode").read_text()
    assert (sb / "state" / "effective_tier").read_text().strip() == "inf", (sb / "state" / "effective_tier").read_text()


def charge_mode_disabled_default_case(sb):
    fixture_mkdir(sb, parents=True)
    thermal_dir = sb / "mod" / "thermal" / "3"
    fixture_mkdir(thermal_dir, parents=True)
    fixture_write(thermal_dir / "thermal-scene.conf", "x" * 600)
    conf = sb / "conf"
    fixture_mkdir(conf)
    fixture_write(conf / "current_mode", "default")
    daemon = (ROOT / "engine/xjdaemon.sh").read_text()
    tick = "run_tick() {" + daemon.split("run_tick() {", 1)[1].split(chr(10) + "}" + chr(10) + chr(10) + "TICK_N=0", 1)[0] + chr(10) + "}"
    once = chr(10) + 'run_tick' + chr(10) + 'exit $?' + chr(10)
    script = r'''
THERMAL_DAEMON=test; THERMAL_PATH="$CONFDIR"; MODDIR="$TEST_MODDIR"
TICK_N=0; POLL_INTERVAL=5; CHARGE_INTERVAL=1
runtime_now() { XJ_NOW=100; }
runtime_config_refresh() { XJ_CONFIG_CHANGED=1; }
sample() { IS_CHARGING=1; BAT_TEMP=320; BAT_TEMP_VALID=0; BAT_CAP=50; BAT_STATUS=Charging; BAT_CUR=-3000000; BAT_VOLT=4000000; }
connection_read() { USB_CONNECTED=1; WIRELESS_CONNECTED=0; XJ_CONNECTION_CHANGED=0; }
json_get() { case "$1" in enabled) echo true;; charge_mode) echo false;; default_mode) echo "$TEST_DEFAULT_MODE";; game_mode|power_plan_on) echo false;; game_apps) echo '';; *) echo "${2:-}";; esac; }
cfg_get() { echo "${2:-}"; }
date() { case "$1" in +%H) echo 12;; +%s) echo 100;; *) echo 2026-11-27;; esac; }
screen_on() { return 0; }
bypass_decide() { echo 0; }
apply_fps() { :; }
apply_default() { echo default >> "$TEST_APPLIED"; printf 'default' > "$CONFDIR/current_mode"; }
apply_conf_mode() { echo "$1" >> "$TEST_APPLIED"; printf '%s' "$1" > "$CONFDIR/current_mode"; }
src_for_mode() { echo "$MODDIR/thermal/3/thermal-scene.conf"; }
guard_apply() { echo "$1"; }
valid_mode() { return 0; }
effective_tier() { echo inf; }
power_apply() { :; }
release_charge() { :; }
rear_tick() { :; }
rear_stop() { :; }
retention_tick() { :; }
battery_guard_tick() { :; }
publish_tick() { :; }
update_status() { :; }
write_status_json() { :; }
diag_charge_tick() { :; }
diag_scene_tick() { :; }
apl_tick() { :; }
power_restore() { :; }
hitemp_guard() { :; }
hyperos_keepalive() { :; }
''' + tick + '\nset -- --once\n' + once
    env = dict(os.environ, CONFDIR=str(conf), TEST_MODDIR=str(sb / "mod"),
               TEST_DEFAULT_MODE="level_3", TEST_APPLIED=str(sb / "applied"))
    proc = run_isolated_process(script, env)
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    current = (conf / "current_mode").read_text()
    assert current == "level_3", current
    applied = (sb / "applied").read_text().splitlines()
    assert applied == ["level_3"], applied


def daemon_apply_case(sb):
    fixture_mkdir(sb, parents=True)
    fixture_write(sb / "current_mode", "level_3")
    daemon = (ROOT / "engine/xjdaemon.sh").read_text()
    tick = "run_tick() {" + daemon.split("run_tick() {", 1)[1].split(chr(10) + "}" + chr(10) + chr(10) + "TICK_N=0", 1)[0] + chr(10) + "}"
    once = chr(10) + 'run_tick' + chr(10) + 'exit $?' + chr(10)
    script = '''
THERMAL_DAEMON=test; THERMAL_PATH="$CONFDIR"
runtime_now() { XJ_NOW=100; }
runtime_config_refresh() { XJ_CONFIG_CHANGED=1; }
sample() { IS_CHARGING=0; }
connection_read() { XJ_CONNECTION_CHANGED=0; USB_CONNECTED=0; WIRELESS_CONNECTED=0; }
ensure_thermal_dir() { :; }
hitemp_guard() { :; }
hyperos_keepalive() { :; }
json_get() { echo false; }
release_charge() { :; }
battery_suspend() { :; }
apply_fps() { :; }
rear_stop() { :; }
apply_default() { return 1; }
update_status() { echo unexpected_update; }
''' + tick + '\nset -- --once\n' + once
    env = dict(os.environ, MODDIR=str(sb), CONFDIR=str(sb))
    proc = run_isolated_process(script, env)
    assert proc.returncode == 1, (proc.returncode, proc.stdout, proc.stderr)
    assert "unexpected_update" not in proc.stdout
    assert (sb / "current_mode").read_text() == "level_3"


def _trace_parser_selftest(root, tmp_roots):
    sandbox = os.fspath(root)
    subdir = root / "trace-subdir"
    fixture_mkdir(subdir)
    sandbox_set = {sandbox}
    tmp_set = {os.fspath(path) for path in tmp_roots}
    good = (
        f'41000 openat(AT_FDCWD<{sandbox}>, "fs/data/item", O_RDONLY) = 3<{sandbox}/fs/data/item>\n'
        f'41000 chdir("{subdir}") = 0\n'
        f'41000 openat(AT_FDCWD<{subdir}>, "item", O_RDONLY) = 3<{subdir}/item>\n'
        f'41000 openat(9<{subdir}>, "item", O_RDONLY) = 3<{subdir}/item>\n'
        f'41000 openat(AT_FDCWD<{sandbox}>, "fs/sys/node", O_RDONLY) = 3<{sandbox}/fs/sys/node>\n'
        f'41000 openat(AT_FDCWD<{sandbox}>, "probe/sentinel", O_RDONLY) = 4<{sandbox}/probe/sentinel>\n'
        f'41000 linkat(AT_FDCWD<{sandbox}>, "fs/data/src", AT_FDCWD<{sandbox}>, "fs/data/dst", 0) = 0\n'
        f'41000 renameat(AT_FDCWD<{sandbox}>, "fs/data/old", AT_FDCWD<{sandbox}>, "fs/data/new") = 0\n'
    )
    summary = _assert_no_unmapped_host_access(good, sandbox_set, tmp_set, initial_cwd=sandbox)
    if summary["mapped_sys_paths"] != 1 or summary["mapped_data_paths"] < 5:
        raise AssertionError(f"structured trace selftest missed expected root paths: {summary}")
    peer_sentinel = Path(tmp_roots[1]) / "probe/sentinel"
    peer_escape = posixpath.relpath(os.fspath(peer_sentinel), os.fspath(subdir))
    bad = (
        f'41001 openat(AT_FDCWD<{subdir}>, "../../etc/passwd", O_RDONLY) = 3\n',
        f'41002 openat(9<{subdir}>, "../../etc/passwd", O_RDONLY) = 3\n',
        f'41003 linkat(AT_FDCWD<{subdir}>, "src", AT_FDCWD<{subdir}>, "../../outside", 0) = 0\n',
        f'41004 renameat(AT_FDCWD<{subdir}>, "old", AT_FDCWD<{subdir}>, "{peer_escape}") = 0\n',
        f'41005 linkat(AT_FDCWD<{subdir}>, "{peer_escape}", AT_FDCWD<{subdir}>, "nested/link", 0) = 0\n',
        '41006 openat(AT_FDCWD</usr>, "fixture-write-probe", O_WRONLY|O_CREAT|O_TRUNC, 0600) = 3\n',
        '41007 unlinkat(AT_FDCWD</etc>, "fixture-write-probe", 0) = 0\n',
        '41008 openat(123, "relative", O_RDONLY) = 3\n',
        '41009 openat(AT_FDCWD</usr>, "fixture-fd-probe", O_RDONLY) = 9</usr/fixture-fd-probe>\n41009 ftruncate(9</usr/fixture-fd-probe>, 0) = 0\n',
        '41010 fchmod(19, 0600) = 0\n',
    )
    for trace in bad:
        try:
            _assert_no_unmapped_host_access(trace, sandbox_set, tmp_set, initial_cwd=sandbox)
        except AssertionError:
            continue
        raise AssertionError(f"structured trace selftest accepted unsafe path: {trace}")
    print("structured strace parser selftest: PASS (AT_FDCWD, dirfd, .. escape, linkat, renameat, unknown FD)", flush=True)


def isolation_selftest(root):
    sys_root = _fixture_path(root, "/sys")
    data_root = _fixture_path(root, "/data")
    battery = sys_root / "class/power_supply/battery"
    thermal = sys_root / "class/xm_power/charger/charger_thermal"
    voltage = battery / "voltage_now"
    current = battery / "constant_charge_current_max"
    charger_current = thermal / "wired_chg_curr"
    fixture_mkdir(battery, parents=True, exist_ok=True)
    fixture_mkdir(thermal, parents=True, exist_ok=True)
    fixture_write(voltage, "4100000")
    fixture_write(current, "6000000")
    fixture_write(battery / "online", "1")
    fixture_write(charger_current, "5000000")
    script = r'''
set -- /sys/class/power_supply/battery/*
test -f /sys/class/power_supply/battery/constant_charge_current_max
test -f /sys/class/power_supply/battery/voltage_now
[ "$#" -eq 3 ] || exit 31
read charge_cap < /sys/class/power_supply/battery/constant_charge_current_max
[ "$charge_cap" = 6000000 ] || exit 32
printf 'mapped-write' > /data/path-map-selftest
'''
    env = dict(os.environ)
    proc = run_isolated_process(script, env, audit=True)
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    assert (data_root / "path-map-selftest").read_text() == "mapped-write"
    assert LAST_TRACE_SUMMARY["mapped_sys_paths"] > 0
    assert LAST_TRACE_SUMMARY["mapped_data_paths"] > 0
    print("strace isolation audit: PASS", flush=True)

    conf = root / "bootstrap-conf"
    mod = root / "bootstrap-mod"
    profiles = mod / "profiles"
    thermal_path = data_root / "vendor/thermal/config"
    fixture_mkdir(conf)
    fixture_mkdir(profiles, parents=True)
    fixture_mkdir(thermal_path, parents=True)
    fixture_write(profiles / "default.conf", "enable_guard=1\ntemp_guard=480\n")
    fixture_write(conf / "rt_thermal_daemon", "mock-thermal-daemon")
    fixture_write(conf / "rt_thermal_path", str(thermal_path))
    fixture_write(conf / "rt_charge_node", str(current))
    fixture_write(conf / "rt_voltage_node", str(voltage))
    script = '''
mod_version() { echo fixture; }
log() { :; }
. "%s"
bootstrap
[ "$CHARGE_NODE" = "%s" ] || exit 41
[ "$VOLTAGE_NODE" = "%s" ] || exit 42
[ "$(detect_charge_node)" = "%s" ] || exit 43
[ "$(detect_voltage_node)" = "%s" ] || exit 44
printf 'bootstrap=%%s charge=%%s voltage=%%s\\n' "$THERMAL_PATH" "$CHARGE_NODE" "$VOLTAGE_NODE"
''' % (THERMAL, current, voltage, charger_current, voltage)
    env.update(CONFDIR=str(conf), MODDIR=str(mod), DATA_DIR=str(data_root), STATE=str(root / "state"),
               BT_STATE=str(root / "state"))
    fixture_mkdir(root / "state")
    out = run(script, env).strip()
    assert out == f"bootstrap={thermal_path} charge={current} voltage={voltage}", out
    print("path isolation selftest: PASS (shell test/read/glob, env paths, bootstrap and charge/voltage node detection)", flush=True)

    extra = root / "path-probe-bin"
    fixture_mkdir(extra)
    output = root / "path-probe.output"
    input_path = root / "path-probe.input"
    fixture_write(input_path, "called")
    write_exe(extra / "pathprobe", '#!/usr/bin/dash\ncat "$PATH_PROBE_INPUT" > "$PATH_PROBE_OUTPUT"\n')
    shim = PRIVATE_PATH / "cat"
    shim_bytes = shim.read_bytes()
    expected_exec = f'exec "{shim}.bin" "$@"\n'.encode()
    if not shim_bytes.startswith(b"#!/usr/bin/dash\n") or expected_exec not in shim_bytes:
        raise AssertionError("trusted PATH command wrapper does not execute its pinned private binary")
    run("pathprobe\n", {"XJ_TEST_EXTRA_PATH": str(extra), "PATH_PROBE_INPUT": str(input_path),
                          "PATH_PROBE_OUTPUT": str(output)})
    assert output.read_text() == "called"
    path_trace = (EVIDENCE_ROOT / LAST_TRACE_SUMMARY["trace"]).read_text()
    if any(str(path) not in path_trace for path in (extra / "pathprobe", shim, PRIVATE_PATH / "cat.bin")):
        raise AssertionError("PATH search did not execute fixture script and copied cat binary")
    print("PATH shim selftest: PASS (wrapper bytes valid; fixture script and copied cat binary traced)", flush=True)


def _worker_main(sb, probe_root, business):
    global EVIDENCE_ROOT, TRACE_CASE, SANDBOX_ROOT
    os.umask(0o077)
    _discover_path_roots()
    sb = _register_tmp_root(sb)
    probe_root = _register_tmp_root(probe_root)
    SANDBOX_ROOT = sb
    print(f"charge sandbox: {sb}", flush=True)
    print(f"fixture selftest root: {probe_root}", flush=True)
    fixture_write_selftest(sb, probe_root)
    fixture_write_selftest(probe_root, sb)
    SANDBOX_ROOT = sb
    EVIDENCE_ROOT = sb / "traces"
    fixture_mkdir(EVIDENCE_ROOT)
    prepare_isolated_snapshot(sb)
    _trace_parser_selftest(sb, (sb, probe_root))
    TRACE_CASE = "fixture-write-selftest"
    isolation_selftest(sb)
    print("trace evidence summary: " + json.dumps(TRACE_SUMMARIES, sort_keys=True, separators=(",", ":")), flush=True)
    print("trace totals: " + json.dumps(TRACE_TOTALS, sort_keys=True, separators=(",", ":")), flush=True)
    if not business:
        print("charge safety gate: PASS (business suite not started)", flush=True)
        return 0
    cases = (
            ("apl", apl_case, sb / "apl"),
            ("apl tick", apl_tick_case, sb / "apl_tick"),
            ("APL learning ramp", apl_learning_ramp_case, sb / "apl_learning"),
            ("wireless untouched", wireless_untouched_case, sb / "wireless_untouched"),
            ("wireless restore", wireless_restore_case, sb / "wireless_restore"),
            ("power", power_case, sb / "power"),
            ("power urgent rollback", power_urgent_rollback_case, sb / "power_urgent_rollback"),
            ("power thermal active", power_thermal_active_case, sb / "power_thermal_active"),
            ("thermal guard handback", thermal_guard_handback_case, sb / "thermal_guard_handback"),
            ("daemon thermal handback", daemon_thermal_handback_case, sb / "daemon_thermal_handback"),
            ("bypass profile", bypass_profile_case, sb / "bypass_profile"),
            ("thermal bootstrap", thermal_case, sb / "thermal"),
            ("voltage shutdown", voltage_shutdown_case, sb / "voltage"),
            ("thermal backup", thermal_backup_case, sb / "backup"),
            ("governor", governor_case, sb / "governor"),
            ("governor scene order", governor_scene_order_case, sb / "governor_scene"),
            ("daemon apply", daemon_apply_case, sb / "daemon"),
            ("charge-scene disabled default", charge_mode_disabled_default_case, sb / "charge_mode_default"),
            ("app visible lease", app_visible_case, sb / "app_visible"),
    )
    for name, case, case_root in cases:
        TRACE_CASE = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
        print(f"CASE START {name}", flush=True)
        case(case_root)
        print(f"CASE PASS {name}", flush=True)
    print("trace evidence summary: " + json.dumps(TRACE_SUMMARIES, sort_keys=True, separators=(",", ":")), flush=True)
    print("trace totals: " + json.dumps(TRACE_TOTALS, sort_keys=True, separators=(",", ":")), flush=True)
    print("charge control regression: PASS (19 cases; APL, power ceilings, scene order, disabled charge-scene fallback, visible lease, node boundaries, shutdown voltage, thermal backup/restore)")
    return 0


def _write_evidence_file(root, name, content):
    root_fd = _open_tmp_root(root)
    fd = None
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=root_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
            raise AssertionError(f"unsafe evidence file: {name}")
        with os.fdopen(fd, "wb") as stream:
            fd = None
            stream.write(content)
    finally:
        if fd is not None:
            os.close(fd)
        os.close(root_fd)


def main():
    global TRACED_TMP_ROOTS
    args = sys.argv[1:]
    if args not in ([], ["--fixture-write-selftest"]):
        raise SystemExit("usage: charge_control_regression.py [--fixture-write-selftest]")
    os.umask(0o077)
    _discover_path_roots()
    sb = _secure_tmp_root("xj-charge-regression-")
    probe_root = _secure_tmp_root("xj-charge-fixture-selftest-")
    TRACED_TMP_ROOTS = {sb: SAFE_TMP_ROOTS[sb], probe_root: SAFE_TMP_ROOTS[probe_root]}
    worker_mode = "--fixture-write-selftest-worker" if args else "--full-regression-worker"
    command = [sys.executable, "-I", "-B", os.fspath(Path(__file__).resolve()), worker_mode,
               os.fspath(sb), os.fspath(probe_root)]
    proc = subprocess.run(command, env={"PATH": TRUSTED_PATH, "LC_ALL": "C", "LANG": "C"},
                          cwd=ROOT, text=True, capture_output=True, timeout=1800)
    entry_command = [sys.executable, "-I", "-B", os.fspath(Path(__file__).resolve()), *args]
    log = ("ENTRY COMMAND " + json.dumps(entry_command, separators=(",", ":")) + "\n" +
           "WORKER COMMAND " + json.dumps(command, separators=(",", ":")) + "\n" +
           f"RC {proc.returncode}\nSTDOUT\n" + proc.stdout + "\nSTDERR\n" + proc.stderr)
    _write_evidence_file(sb, "fixture-write-selftest.log", log.encode("utf-8"))
    print(proc.stdout, end="", flush=True)
    if proc.stderr:
        print(proc.stderr, file=sys.stderr, end="", flush=True)
    traces = sorted((sb / "traces").glob("*.trace"))
    if not traces or any(not trace.is_file() or trace.stat().st_size == 0 for trace in traces):
        raise AssertionError("one or more isolated shell strace traces are missing or empty")
    trace_manifest = [{"trace": trace.name, "sha256": hashlib.sha256(trace.read_bytes()).hexdigest()}
                      for trace in traces]
    log_sha256 = hashlib.sha256((sb / "fixture-write-selftest.log").read_bytes()).hexdigest()
    print("entrypoint trace manifest: " + json.dumps(trace_manifest, sort_keys=True, separators=(",", ":")), flush=True)
    print("entrypoint log sha256: " + log_sha256, flush=True)
    print("entrypoint command: " + json.dumps(command, separators=(",", ":")), flush=True)
    print(f"entrypoint rc: {proc.returncode}", flush=True)
    print(f"entrypoint evidence: {sb}", flush=True)
    if proc.returncode:
        raise SystemExit(proc.returncode)


if __name__ == "__main__":
    worker = sys.argv[1:]
    if len(worker) == 3 and worker[0] in ("--fixture-write-selftest-worker", "--full-regression-worker"):
        _discover_path_roots()
        roots = (Path(worker[1]), Path(worker[2]))
        for root in roots:
            _register_tmp_root(root)
        raise SystemExit(_worker_main(roots[0], roots[1], worker[0] == "--full-regression-worker"))
    main()
