#!/usr/bin/env python3
"""当前审查缺陷的实际函数隔离回归；不访问设备节点。"""
import argparse
import ast
import contextlib
import hashlib
import json
import queue
import os
import re
import select
import shlex
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SOURCE_PATH = os.environ.get("PATH", "")
_STRACE = shutil.which("strace", path=_SOURCE_PATH)
_FIXTURE_ROOTS = {}
_LOG_ROOT = Path(tempfile.mkdtemp(prefix="xj-audit-log-", dir="/tmp"))
_RUN_N = 0
_CASES = []
_VIRTUAL_ROOT = _LOG_ROOT / "virtual"
_SYS_ROOT = _VIRTUAL_ROOT / "sys"
_DEVICE_ROOT = re.compile(r'(?<![A-Za-z0-9_./-])/(sys|proc|data|storage|system|system_ext|vendor|odm|mnt|dev|sdcard|product|vendor_dlkm|system_dlkm|odm_dlkm|my_product|apex|linkerconfig|cache|metadata|persist)((?:/[A-Za-z0-9_.${}*?-]+)*)')
_PROC_VAR = r'(?:[0-9]+|\$\$|\$[0-9]+|\$\{[0-9]+\}|\$[A-Za-z_][A-Za-z0-9_]*|\$\{[A-Za-z_][A-Za-z0-9_]*\})'
_PROC_IDENTITY_SOURCE = re.compile(
    r'/proc/(?:self|' + _PROC_VAR + r')/(?:stat|cmdline|fd/' + _PROC_VAR + r'|fdinfo/' + _PROC_VAR + r')$')
_PROC_IDENTITY_TRACE = re.compile(r'/proc/(?:self|[0-9]+)/(?:stat|cmdline|fd/[0-9]+|fdinfo/[0-9]+)$')
_DEVICE_ROOTS = frozenset(("sys", "proc", "data", "storage", "system", "system_ext", "vendor", "odm", "mnt", "dev", "sdcard", "product", "vendor_dlkm", "system_dlkm", "odm_dlkm", "my_product", "apex", "linkerconfig", "cache", "metadata", "persist"))
_TRACE_CLASSIFICATIONS = {}
_TRACE_SHELLS = {}
_STREAMED_OUTPUT = {}
_READY_QUEUES = {}
_READY_BUFFERS = {}
_EXECUTIONS = {}


def path_parts(path):
    raw = os.fspath(path)
    parts = raw.split("/")
    if not raw.startswith("/") or any(part in ("", ".", "..") for part in parts[1:]):
        raise AssertionError(f"invalid fixture path components: {raw}")
    return tuple(parts[1:])


def register_fixture_root(root):
    root = Path(root)
    parts = path_parts(root)
    if len(parts) != 2 or parts[0] != "tmp":
        raise AssertionError(f"fixture root must be a private /tmp child: {root}")
    parent = os.open("/tmp", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    finally:
        os.close(parent)
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        os.close(fd)
        raise AssertionError(f"fixture root is not private: {root}")
    _FIXTURE_ROOTS[root] = fd


def _remove_fixture_contents(fd):
    for name in os.listdir(fd):
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            try:
                opened = os.fstat(child)
                if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                    raise AssertionError(f"fixture directory changed during cleanup: {name}")
                _remove_fixture_contents(child)
            finally:
                os.close(child)
            current = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if (not stat.S_ISDIR(current.st_mode) or
                    (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino)):
                raise AssertionError(f"refusing replaced fixture directory during cleanup: {name}")
            os.rmdir(name, dir_fd=fd)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            os.unlink(name, dir_fd=fd)
        else:
            raise AssertionError(f"refusing unsafe fixture cleanup entry: {name}")


@contextlib.contextmanager
def fixture_temporary_directory(prefix):
    path = Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp"))
    register_fixture_root(path)
    root_fd = _FIXTURE_ROOTS[path]
    try:
        yield path
    finally:
        actual, expected = path.lstat(), os.fstat(root_fd)
        if not stat.S_ISDIR(actual.st_mode) or (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino):
            raise AssertionError(f"refusing fixture cleanup after root identity changed: {path}")
        _remove_fixture_contents(root_fd)
        parent = os.open("/tmp", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            if (not stat.S_ISDIR(current.st_mode) or
                    (current.st_dev, current.st_ino) != (expected.st_dev, expected.st_ino)):
                raise AssertionError(f"refusing replaced fixture root during cleanup: {path}")
            os.rmdir(path.name, dir_fd=parent)
        finally:
            os.close(parent)
            os.close(root_fd)
            del _FIXTURE_ROOTS[path]


def fixture_parent(path):
    parts = path_parts(path)
    for root, root_fd in _FIXTURE_ROOTS.items():
        prefix = path_parts(root)
        if parts[:len(prefix)] != prefix or len(parts) <= len(prefix):
            continue
        current = os.dup(root_fd)
        try:
            for part in parts[len(prefix):-1]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
                os.close(current)
                current = child
            return current, parts[-1]
        except BaseException:
            os.close(current)
            raise
    raise AssertionError(f"fixture write outside registered temporary roots: {path}")


def fixture_mkdir(path, *, parents=False, exist_ok=False):
    parts = path_parts(path)
    for root, root_fd in _FIXTURE_ROOTS.items():
        prefix = path_parts(root)
        if parts[:len(prefix)] != prefix or len(parts) < len(prefix):
            continue
        current = os.dup(root_fd)
        try:
            for index, part in enumerate(parts[len(prefix):]):
                last = index == len(parts[len(prefix):]) - 1
                if last and not parents:
                    try:
                        os.mkdir(part, 0o700, dir_fd=current)
                    except FileExistsError:
                        if not exist_ok:
                            raise
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
                    info = os.fstat(child)
                    if info.st_uid != os.getuid():
                        os.close(child)
                        raise AssertionError(f"fixture directory owner mismatch: {path}")
                else:
                    try:
                        child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
                    except FileNotFoundError:
                        os.mkdir(part, 0o700, dir_fd=current)
                        child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
                os.close(current)
                current = child
            result = Path(path)
            os.close(current)
            current = -1
            return result
        except BaseException:
            if current >= 0:
                os.close(current)
                current = -1
            raise
        finally:
            if current >= 0:
                os.close(current)
    raise AssertionError(f"fixture mkdir outside registered temporary roots: {path}")


def fixture_open(path, *, overwrite=False, mode=0o600):
    parent, name = fixture_parent(path)
    try:
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         mode, dir_fd=parent)
        except FileExistsError:
            if not overwrite:
                raise
            fd = os.open(name, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise AssertionError(f"fixture target is not a private regular file: {path}")
            if overwrite:
                os.ftruncate(fd, 0)
            return fd
        except BaseException:
            os.close(fd)
            raise
    finally:
        os.close(parent)


def guarded_write_text(path, data, encoding=None, errors=None, newline=None):
    fd = fixture_open(path, overwrite=True)
    with os.fdopen(fd, "w", encoding=encoding, errors=errors, newline=newline) as stream:
        return stream.write(data)


def write_fixture(path, data, mode=0o600):
    fd = fixture_open(path, mode=mode)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data if isinstance(data, bytes) else data.encode())
    return Path(path)


def copy_regular(source, target, mode=None):
    source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(source_fd)
        if not stat.S_ISREG(info.st_mode):
            raise AssertionError(f"source is not a regular file: {source}")
        target_fd = fixture_open(target, mode=0o700 if mode is None else mode)
        with os.fdopen(target_fd, "wb") as dst, os.fdopen(os.dup(source_fd), "rb") as src:
            shutil.copyfileobj(src, dst)
    finally:
        os.close(source_fd)
    return Path(target)


def fixture_path(root):
    path = root / "path-bin"
    fixture_mkdir(path)
    commands = "sh cat date grep readlink tr cut sed awk wc cp mv rm mkdir sleep head tail sort dirname basename find stat chmod cmp mktemp sha256sum md5sum rmdir flock ls".split()
    for name in commands:
        source = shutil.which(name, path=_SOURCE_PATH)
        if source is None:
            raise AssertionError(f"required fixture command missing: {name}")
        copy_regular(Path(source).resolve(strict=True), path / name)
    return path


Path.write_text = guarded_write_text
register_fixture_root(_LOG_ROOT)
_PATH_BIN = fixture_path(_LOG_ROOT)
os.environ["PATH"] = str(_PATH_BIN)
for _name in _DEVICE_ROOTS:
    fixture_mkdir(_VIRTUAL_ROOT / _name, parents=True, exist_ok=True)
(_VIRTUAL_ROOT / "dev/null").write_text("")


def function(path, name):
    text = (ROOT / path).read_text()
    found = re.search(rf"^{re.escape(name)}\(\) \{{\n.*?^\}}", text, re.M | re.S)
    assert found, name
    return found.group(0)


def assert_fixture_safe():
    for root, fd in _FIXTURE_ROOTS.items():
        actual, expected = root.lstat(), os.fstat(fd)
        if not stat.S_ISDIR(actual.st_mode) or (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino):
            raise AssertionError(f"fixture root identity changed: {root}")
        for current, dirs, files in os.walk(root, followlinks=False):
            for name in dirs + files:
                path = Path(current) / name
                info = path.lstat()
                if stat.S_ISDIR(info.st_mode):
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise AssertionError(f"unsafe fixture entry: {path}")


def mapped_source(text):
    def replace(match):
        root, suffix = match.group(1), match.group(2)
        raw = match.group(0)
        if text[:match.start()].endswith(str(_VIRTUAL_ROOT)):
            return raw
        if root == "proc" and _PROC_IDENTITY_SOURCE.fullmatch(raw):
            return raw
        return str(_VIRTUAL_ROOT / root) + suffix
    return _DEVICE_ROOT.sub(replace, text)


def check_script(script):
    assert_fixture_safe()
    for match in _DEVICE_ROOT.finditer(script):
        if script[:match.start()].endswith(str(_VIRTUAL_ROOT)):
            continue
        raw = match.group(0)
        assert match.group(1) == "proc" and _PROC_IDENTITY_SOURCE.fullmatch(raw), (
            'unmapped host device path', raw)

def traced_argv(script, prefix, env):
    assert _STRACE is not None, 'strace is required for isolation evidence'
    shell = str(Path(env['PATH'].split(os.pathsep)[0]) / 'sh')
    trace = Path(prefix).with_suffix('.trace')
    _TRACE_SHELLS[trace] = os.path.normpath(shell)
    return [_STRACE, '-f', '-q', '-yy', '-s', '4096', '-e', 'trace=%file,%process',
            '-o', str(trace), shell, '-c', script], trace


def trace_arguments(text):
    parts, start, depth, quoted, escaped = [], 0, 0, False, False
    for index, char in enumerate(text):
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{(<':
            depth += 1
        elif char in ']})>':
            if char == ')' and depth == 0:
                parts.append(text[start:index].strip())
                return parts
            depth -= 1
        elif char == ',' and depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    raise AssertionError(('incomplete syscall arguments', text))


def trace_paths(syscall, args, cwd=None):
    at = {'openat', 'openat2', 'readlinkat', 'newfstatat', 'statx', 'unlinkat',
          'mkdirat', 'mknodat', 'faccessat', 'faccessat2', 'fchmodat', 'fchmodat2',
          'fchownat', 'utimensat', 'futimesat', 'execveat', 'mount_setattr',
          'open_tree', 'fspick'}
    single = {'open', 'creat', 'readlink', 'execve', 'stat', 'stat64', 'lstat',
              'lstat64', 'access', 'unlink', 'rmdir', 'mkdir', 'mknod', 'chmod',
              'chown', 'lchown', 'truncate', 'chdir', 'chroot', 'statfs',
              'statfs64', 'utime', 'utimes', 'lutimes', 'umount2', 'swapon',
              'swapoff', 'inotify_add_watch'}
    pairs = {'rename': (0, 1), 'link': (0, 1), 'mount': (0, 1),
             'pivot_root': (0, 1), 'renameat': (1, 3), 'renameat2': (1, 3),
             'linkat': (1, 3), 'move_mount': (1, 3)}
    if syscall in single:
        positions = [(0, None)]
    elif syscall in pairs and syscall not in ('renameat', 'renameat2', 'linkat', 'move_mount'):
        positions = [(index, None) for index in pairs[syscall]]
    elif syscall in ('renameat', 'renameat2', 'linkat'):
        positions = [(1, 0), (3, 2)]
    elif syscall == 'move_mount':
        positions = [(1, 0), (3, 2)]
    elif syscall == 'name_to_handle_at':
        positions = [(1, 0)]
    elif syscall == 'fanotify_mark':
        positions = [(4, 3)]
    elif syscall == 'symlink':
        positions = [(1, None)]
    elif syscall == 'symlinkat':
        positions = [(2, 1)]
    elif syscall == 'fchdir':
        positions = []
        if not args:
            raise AssertionError(('missing fchdir descriptor', args))
        fd = re.search(r'<(/[^>]*)>', args[0])
        if not fd:
            raise AssertionError(('unresolved fchdir descriptor', args[0]))
        yield os.path.normpath(fd.group(1))
    elif syscall in at:
        positions = [(1, 0)]
    elif syscall == 'quotactl':
        positions = [(1, None)]
    elif syscall == 'getcwd':
        positions = []
    else:
        suspicious = []
        for token in args:
            if not token.startswith('"') or not token.endswith('"'):
                continue
            suspicious.append(ast.literal_eval(token))
        if suspicious:
            raise AssertionError(('unknown syscall contains string/path argument', syscall, suspicious))
        positions = []
    for index, directory in positions:
        if index >= len(args):
            continue
        token = args[index]
        if not (len(token) >= 2 and token.startswith('"') and token.endswith('"')):
            assert not token.startswith('"'), ('truncated pathname', syscall, token)
            continue
        path = ast.literal_eval(token)
        if not path:
            if syscall == 'execveat' and 'AT_EMPTY_PATH' in ','.join(args):
                fd = re.search(r'<(/[^>]*)>', args[0]) if args else None
                if not fd:
                    raise AssertionError(('unresolved execveat descriptor', args))
                yield os.path.normpath(fd.group(1))
            continue
        if not path.startswith('/'):
            base = args[directory] if directory is not None else ''
            fd = re.search(r'<(/[^>]*)>', base)
            if fd:
                base_path = fd.group(1)
            elif directory is not None and base.startswith('AT_FDCWD') and cwd:
                base_path = cwd
            elif directory is None and cwd:
                base_path = cwd
            else:
                raise AssertionError(('unresolved relative pathname', syscall, token, base, cwd))
            path = os.path.join(base_path, path)
        yield os.path.normpath(path)


def startup_path_window(pid, index, exec_indices, root_indices, end_indices):
    return pid in exec_indices and pid in root_indices and pid in end_indices and exec_indices[pid] <= index <= end_indices[pid]


def startup_root_probe(path, syscall, flags, pid, index, exec_indices, root_indices, end_indices):
    name = path[1:] if path.startswith('/') and path.count('/') == 1 else None
    return (name in (_DEVICE_ROOTS - {'sys'}) and startup_path_window(pid, index, exec_indices, root_indices, end_indices) and
            syscall in ('open', 'openat', 'openat2') and 'O_PATH' in flags and
            'O_DIRECTORY' in flags and not re.search(r'\bO_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)\b', flags))


def readonly_proc_self_maps(path, syscall, flags, pid, line):
    owner = str(pid)
    if path not in ('/proc/self/maps', f'/proc/{owner}/maps'):
        return False
    if syscall not in ('open', 'openat', 'openat2') or 'O_RDONLY' not in flags or re.search(
            r'\bO_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)\b', flags):
        return False
    result = re.search(r'=\s+([^\s]+)', line)
    return bool(result and (result.group(1) == '-1' or
                            re.search(r'=\s+\d+</proc/' + re.escape(owner) + r'/maps>', line)))


def startup_pre_root_self_exe(path, syscall, flags, pid, index, exec_indices, root_indices):
    writing = bool(re.search(r'\bO_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)\b', flags))
    return (path == '/proc/self/exe' and syscall in ('open', 'openat', 'openat2') and
            'O_RDONLY' in flags and not writing and pid in exec_indices and pid in root_indices and
            exec_indices[pid] <= index < root_indices[pid])


def startup_metadata_path(path, syscall, flags, pid, index, exec_indices, root_indices, end_indices):
    workspace = '/data/user/0/com.aicode/files/projects/default/HyperOS_XJ'
    if (path == workspace and '"."' in flags and f'AT_FDCWD<{workspace}>' in flags and
            syscall in ('open', 'openat', 'openat2', 'newfstatat') and
            not re.search(r'\bO_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)\b', flags) and
            (syscall == 'newfstatat' or 'O_RDONLY' in flags)):
        return 'proot_workspace_metadata'
    if not startup_path_window(pid, index, exec_indices, root_indices, end_indices):
        return None
    writing = bool(re.search(r'\bO_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)\b', flags))
    if path == '/proc/self/exe' and syscall in ('readlink', 'readlinkat') and not writing:
        return 'proc_self_exe'
    if path in ('/data/user/0/com.aicode/files/projects/default',
                '/data/user/0/com.aicode/files/projects/default/HyperOS_XJ'):
        if syscall in ('open', 'openat', 'openat2') and 'O_PATH' in flags and 'O_DIRECTORY' in flags and not writing:
            return 'proot_runtime'
        if syscall == 'newfstatat' and '"."' in flags and f'AT_FDCWD<{path}>' in flags:
            return 'proot_runtime'
        return None
    if re.fullmatch(r'/data/user/0/com\.aicode/files/rootfs_custom-[0-9]+', path):
        return 'proot_runtime' if syscall in ('open', 'openat', 'openat2') and 'O_PATH' in flags and 'O_DIRECTORY' in flags and not writing else None
    if path in ('/data/user/0/com.aicode/files/aicode', '/data/user/0/com.aicode/files/tawcroot'):
        return 'proot_runtime' if syscall in ('open', 'openat', 'openat2') and 'O_PATH' in flags and 'O_DIRECTORY' in flags and not writing or syscall == 'newfstatat' else None
    if path in ('/data/user/0/com.aicode/files/tawcroot/link',
                '/data/user/0/com.aicode/files/tawcroot/work',
                '/data/user/0/com.aicode/files/tawcroot/tmp'):
        if syscall == 'mkdirat':
            return 'proot_runtime'
        return 'proot_runtime' if syscall in ('openat', 'openat2') and 'O_PATH' in flags and 'O_DIRECTORY' in flags and not writing else None
    if path == '/data/user/0/com.aicode/files/tawcroot/version':
        return 'proot_runtime' if syscall in ('openat', 'openat2') and 'O_RDONLY' in flags and not writing else None
    if path == '/data/user/0/com.aicode/files/tawcroot/intent':
        return 'proot_runtime' if syscall == 'newfstatat' else None
    return None


def trace_parser_selfcheck():
    linked = list(trace_paths('linkat', ['AT_FDCWD</tmp>', '"source"',
                                         'AT_FDCWD</tmp>', '"/dev/null"', '0']))
    assert linked == ['/tmp/source', '/dev/null'], linked
    assert list(trace_paths('link', ['"/tmp/a"', '"/sys/class/target"', '0'])) == [
        '/tmp/a', '/sys/class/target']
    assert list(trace_paths('rename', ['"/data/user/0/source"', '"/dev/target"'])) == [
        '/data/user/0/source', '/dev/target']
    renamed = list(trace_paths('renameat', ['AT_FDCWD</tmp>', '"old"',
                                             'AT_FDCWD</tmp>', '"/sys/class/sentinel"', '0']))
    assert renamed == ['/tmp/old', '/sys/class/sentinel'], renamed
    executed = list(trace_paths('execve', ['"/bin/sh"', '["/sys/class/not-a-path"]', '0']))
    assert executed == ['/bin/sh'], executed
    pending = {'p1': ('openat', 'AT_FDCWD, "/sys/class/a"')}
    pid, syscall, raw = 'p1', 'openat', 'AT_FDCWD, "/sys/class/a"'
    resumed = re.match(r'^<\.\.\. (\w+) resumed>(.*)', '<... openat resumed>) = 3')
    assert resumed and resumed.group(1) == pending[pid][0]
    assert trace_arguments(pending.pop(pid)[1] + resumed.group(2)) == [
        'AT_FDCWD', '"/sys/class/a"']
    pending = {'p1': ('openat', 'AT_FDCWD, "/sys/class/a"')}
    resumed_line = '[pid 10] <... openat resumed>) = 3'
    assert resumed_line.startswith('[pid 10] <... openat resumed>') and resumed_line.endswith(') = 3')
    assert list(trace_paths('getcwd', ['"/data/user/0/ignored"', '4096'])) == []
    relative = list(trace_paths('newfstatat', ['AT_FDCWD</sys/class/power_supply>', '"temp"', '0x0', '0']))
    assert relative == ['/sys/class/power_supply/temp'], relative
    cwd_relative = list(trace_paths('openat', ['AT_FDCWD', '"sys/class/power_supply/temp"', 'O_RDONLY'],
                                    '/tmp'))
    assert cwd_relative == ['/tmp/sys/class/power_supply/temp'], cwd_relative
    chdir = list(trace_paths('chdir', ['"/sys/class/power_supply"'], '/tmp'))
    assert chdir == ['/sys/class/power_supply'], chdir
    fchdir = list(trace_paths('fchdir', ['3</sys/class/power_supply>']))
    assert fchdir == ['/sys/class/power_supply'], fchdir
    assert not startup_root_probe('/sys', 'openat', 'O_PATH|O_DIRECTORY', 'p1', 4,
                                  {'p1': 1}, {'p1': 4}, {'p1': 8})
    assert startup_root_probe('/system', 'openat', 'O_PATH|O_DIRECTORY', 'p1', 4,
                              {'p1': 1}, {'p1': 4}, {'p1': 8})
    assert not startup_root_probe('/sys/class/power_supply', 'openat', 'O_PATH|O_DIRECTORY', 'p1', 4,
                                  {'p1': 1}, {'p1': 4}, {'p1': 8})
    assert not startup_root_probe('/sys', 'openat', 'O_PATH|O_DIRECTORY', 'p1', 25,
                                  {'p1': 1}, {'p1': 4}, {'p1': 8})
    assert not startup_root_probe('/sys', 'openat', 'O_PATH|O_DIRECTORY', 'p2', 4,
                                  {'p1': 1}, {'p1': 4}, {'p1': 8})
    assert startup_pre_root_self_exe('/proc/self/exe', 'openat', 'O_RDONLY', 'p1', 3,
                                     {'p1': 1}, {'p1': 4})
    assert not startup_pre_root_self_exe('/proc/self/exe', 'openat', 'O_WRONLY', 'p1', 3,
                                         {'p1': 1}, {'p1': 4})
    assert not startup_pre_root_self_exe('/proc/self/exe', 'openat', 'O_RDONLY', 'p2', 3,
                                         {'p1': 1}, {'p1': 4})
    assert not startup_pre_root_self_exe('/proc/self/exe', 'openat', 'O_RDONLY', 'p1', 4,
                                         {'p1': 1}, {'p1': 4})
    assert readonly_proc_self_maps('/proc/self/maps', 'openat', 'O_RDONLY', '123',
                                   '123 openat(...) = 3</proc/123/maps>')
    assert readonly_proc_self_maps('/proc/self/maps', 'openat', 'O_RDONLY', '123',
                                   '123 openat(...) = -1 ENETDOWN')
    assert not readonly_proc_self_maps('/proc/self/maps', 'openat', 'O_WRONLY', '123',
                                       '123 openat(...) = 3</proc/123/maps>')
    assert not readonly_proc_self_maps('/proc/124/maps', 'openat', 'O_RDONLY', '123',
                                       '123 openat(...) = 3</proc/124/maps>')
    assert startup_metadata_path('/data/user/0/com.aicode/files/projects/default',
                                 'openat', 'O_PATH|O_DIRECTORY', 'p1', 4, {'p1': 1}, {'p1': 4}, {'p1': 8}) == 'proot_runtime'
    assert startup_metadata_path('/proc/self/exe', 'readlinkat', '', 'p1', 4,
                                 {'p1': 1}, {'p1': 4}, {'p1': 8}) == 'proc_self_exe'
    assert startup_metadata_path('/data/user/0/com.aicode/files/projects/default/HyperOS_XJ',
                                 'newfstatat', 'AT_FDCWD</data/user/0/com.aicode/files/projects/default/HyperOS_XJ>, "."',
                                 'p1', 25, {'p1': 1}, {'p1': 4}, {'p1': 8}) == 'proot_workspace_metadata'
    assert startup_metadata_path('/data/user/0/com.aicode/files/projects/default',
                                 'openat', 'O_WRONLY|O_PATH|O_DIRECTORY', 'p1', 4,
                                 {'p1': 1}, {'p1': 4}, {'p1': 8}) is None
    assert startup_metadata_path('/data/user/0/com.aicode/files/projects/default',
                                 'openat', 'O_PATH|O_DIRECTORY', 'p1', 25,
                                 {'p1': 1}, {'p1': 4}, {'p1': 8}) is None
    assert startup_metadata_path('/data/user/0/com.aicode/files/projects/default',
                                 'openat', 'O_PATH|O_DIRECTORY', 'p2', 4,
                                 {'p1': 1}, {'p1': 4}, {'p1': 8}) is None
    try:
        list(trace_paths('unknownfs', ['"/sys/class/power_supply/temp"']))
    except AssertionError as error:
        assert error.args[0][0] == 'unknown syscall contains string/path argument', error
    else:
        raise AssertionError('unknown string/path syscall accepted')
    try:
        list(trace_paths('newfstatat', ['7', '"temp"', '0x0', '0']))
    except AssertionError as error:
        assert error.args[0][0] == 'unresolved relative pathname', error
    else:
        raise AssertionError('unannotated dirfd pathname accepted')


def verify_trace(trace):
    text = trace.read_text(errors='replace')
    assert text and ('execve(' in text or 'execveat(' in text), f'empty or incomplete trace: {trace}'
    expected_shell = _TRACE_SHELLS.pop(trace, None)
    assert expected_shell, ('missing expected shell identity', trace)
    bad, sys_nodes, root_probes, startup_pids = [], [], {}, set()
    counts = dict(readonly_proc_identity=0, readonly_proc_maps=0, selinux_statfs=0, proc_self_exe=0,
                  proot_runtime=0, proot_workspace_metadata=0,
                  proot_startup_root_fd_probes=0, proot_bootstrap_self_exe=0,
                  host_sys_path_syscalls=0)
    pending, events = {}, []
    call_re = re.compile(r'^(?:\[pid\s+)?(\d+)\]?\s+(\w+)\((.*)')
    resumed_re = re.compile(r'^(?:\[pid\s+)?(\d+)\]?\s+<\.\.\. (\w+) resumed>(.*)')
    for line in text.splitlines():
        call = call_re.match(line)
        if '<unfinished ...>' in line and call:
            pending[call.group(1)] = (call.group(2), call.group(3).replace('<unfinished ...>', ''))
            continue
        resumed = resumed_re.match(line)
        if resumed:
            pid, syscall, tail = resumed.groups()
            assert pid in pending, ('unmatched resumed syscall', line)
            old_syscall, raw = pending.pop(pid)
            assert syscall == old_syscall, ('resumed syscall mismatch', old_syscall, syscall)
            events.append((pid, syscall, raw + tail, f'{pid} {syscall}({raw}{tail}'))
            continue
        resumed_nopid = re.match(r'^<\.\.\. (\w+) resumed>(.*)', line)
        if resumed_nopid:
            owner = next(iter(pending)) if len(pending) == 1 else None
            assert owner is not None, ('ambiguous pid-less resumed syscall', line, pending)
            syscall, tail = resumed_nopid.groups()
            old_syscall, raw = pending.pop(owner)
            assert syscall == old_syscall, ('resumed syscall mismatch', old_syscall, syscall)
            events.append((owner, syscall, raw + tail, f'{owner} {syscall}({raw}{tail}'))
        elif call:
            events.append((call.group(1), call.group(2), call.group(3), line))
    assert not pending, ('unfinished trace syscalls', pending)
    parsed = []
    launches = []
    for pid, syscall, raw, line in events:
        args = trace_arguments(raw)
        parsed.append((pid, syscall, raw, args, line))
        if syscall == 'execve' and args and ast.literal_eval(args[0]) == expected_shell:
            launches.append((pid, len(parsed) - 1))
    assert len(launches) == 1, ('traced shell launch mismatch', expected_shell, launches)
    shell_pid, launch_index = launches[0]
    runtime_execs = {}
    path_bin = os.path.dirname(expected_shell) + os.sep
    for index, (pid, syscall, raw, args, _) in enumerate(parsed):
        if syscall == 'execve' and args and ast.literal_eval(args[0]).startswith(path_bin):
            runtime_execs[pid] = index
    startup_root_indices = {}
    startup_exec_indices = {}
    startup_end_indices = {}
    for pid, exec_index in runtime_execs.items():
        marker = next((index for index in range(exec_index + 1, len(parsed))
                       if parsed[index][0] == pid and parsed[index][1] in ('open', 'openat', 'openat2') and
                       'O_PATH' in parsed[index][2] and 'O_DIRECTORY' in parsed[index][2] and
                       not re.search(r'\bO_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)\b', parsed[index][2]) and
                       any(re.fullmatch(r'/data/user/0/com\.aicode/files/rootfs_custom-[0-9]+', path)
                           for path in trace_paths(parsed[index][1], parsed[index][3]))), None)
        if marker is not None:
            startup_pids.add(pid)
            startup_root_indices[pid] = marker
            startup_exec_indices[pid] = exec_index
            startup_end = next((index for index in range(marker + 1, len(parsed))
                                if parsed[index][0] == pid and parsed[index][1] in ('readlink', 'readlinkat') and
                                len(parsed[index][3]) > 1 and
                                ast.literal_eval(parsed[index][3][1]) == '/proc/self/exe'), None)
            if startup_end is None:
                raise AssertionError(('missing PRoot self-exe startup terminator', pid, marker))
            startup_end_indices[pid] = startup_end
    assert shell_pid in startup_pids, ('shell lacks PRoot rootfs startup marker', shell_pid)
    cwd_by_pid = {}
    for index, (pid, syscall, raw, args, line) in enumerate(parsed):
        if syscall in ('clone', 'clone3', 'fork', 'vfork'):
            result = re.search(r'=\s+(\d+)(?:\s|$)', raw.rsplit(') =', 1)[-1])
            if result and pid in cwd_by_pid:
                cwd_by_pid[result.group(1)] = cwd_by_pid[pid]
            continue
        if syscall == 'getcwd':
            returned = re.search(r'=\s+("(?:\\.|[^"\\])*")', line)
            if returned:
                cwd_by_pid[pid] = os.path.normpath(ast.literal_eval(returned.group(1)))
            continue
        paths = list(trace_paths(syscall, args, cwd_by_pid.get(pid)))
        if syscall in ('chdir', 'fchdir') and paths:
            cwd_by_pid[pid] = paths[0]
        for path in paths:
            if path == '/':
                continue
            name = path.split('/')[1]
            if name not in _DEVICE_ROOTS:
                continue
            counts['host_sys_path_syscalls'] += name == 'sys'
            opening = syscall in ('open', 'openat', 'openat2')
            writing = bool(re.search(r'\bO_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)\b', raw))
            startup_root_index = startup_root_indices.get(pid, -1000)
            startup_window = startup_path_window(
                pid, index, startup_exec_indices, startup_root_indices, startup_end_indices)
            is_startup_root_probe = startup_root_probe(
                path, syscall, raw, pid, index, startup_exec_indices, startup_root_indices,
                startup_end_indices)
            if startup_pre_root_self_exe(path, syscall, raw, pid, index,
                                         startup_exec_indices, startup_root_indices):
                counts['proot_bootstrap_self_exe'] += 1
                continue
            if is_startup_root_probe:
                root_probes[name] = root_probes.get(name, 0) + 1
                counts['proot_startup_root_fd_probes'] += 1
                continue
            translated_selinux = re.fullmatch(r'/proc/(?:self|[0-9]+)/fd/[0-9]+/fs/selinux', path)
            if (path == '/sys/fs/selinux' or translated_selinux) and syscall in ('statfs', 'statfs64') and not writing:
                counts['selinux_statfs'] += 1
                continue
            startup_metadata = startup_metadata_path(
                path, syscall, raw, pid, index, startup_exec_indices, startup_root_indices,
                startup_end_indices)
            if startup_metadata:
                counts[startup_metadata] += 1
                continue
            if readonly_proc_self_maps(path, syscall, raw, pid, line):
                counts['readonly_proc_maps'] += 1
                continue
            if _PROC_IDENTITY_TRACE.fullmatch(path):
                proc_fd_link = '/fd/' in path and '/fdinfo/' not in path and syscall in ('readlink', 'readlinkat')
                proc_open = (opening and 'O_RDONLY' in raw and not writing and
                             ('/fd/' not in path or '/fdinfo/' in path))
                proc_stat = syscall in ('stat', 'stat64', 'lstat', 'lstat64', 'newfstatat', 'statx')
                if proc_fd_link or proc_open or proc_stat:
                    counts['readonly_proc_identity'] += 1
                    continue
            project_path = path in ('/data/user/0/com.aicode/files/projects/default',
                                    '/data/user/0/com.aicode/files/projects/default/HyperOS_XJ')
            runtime_path = bool(re.fullmatch(
                r'/data/user/0/com\.aicode/files/(?:rootfs_custom-[0-9]+|aicode|tawcroot(?:/(?:link|work|tmp|version|intent))?)',
                path))
            readonly = (syscall in ('open', 'openat', 'openat2', 'stat', 'stat64', 'lstat',
                                    'lstat64', 'newfstatat', 'statx', 'access', 'faccessat',
                                    'faccessat2', 'readlink', 'readlinkat', 'statfs', 'statfs64')
                        and not writing)
            if syscall == 'mkdirat' and runtime_path and startup_window:
                counts['proot_runtime'] += 1
                continue
            (sys_nodes if name == 'sys' else bad).append(line)
    summary = dict(counts, host_device_accesses=len(bad) + len(sys_nodes),
                   business_sys_nodes=len(sys_nodes), root_fd_probes=root_probes, trace=str(trace),
                   traced_shell_pid=int(shell_pid), proot_startup_pids=sorted(map(int, startup_pids)))
    trace.with_suffix('.syscheck.json').write_text(json.dumps(summary, sort_keys=True) + '\n')
    for key in counts:
        _TRACE_CLASSIFICATIONS[key] = _TRACE_CLASSIFICATIONS.get(key, 0) + counts[key]
    totals = _TRACE_CLASSIFICATIONS.setdefault('root_fd_probes', {})
    for name, count in root_probes.items():
        totals[name] = totals.get(name, 0) + count
    assert not bad and not sys_nodes, f'host device path access observed in {trace}: ' + '\n'.join(bad + sys_nodes)
    assert 'exit_group(127)' not in text and 'exited with 127' not in text, f'command exit 127 in {trace}'
    return summary


def prepare_execution(script, env, label):
    global _RUN_N
    script = mapped_source(script)
    check_script(script)
    _RUN_N += 1
    prefix = _LOG_ROOT / f'{_RUN_N:03d}-{label}'
    prefix.with_suffix('.sh').write_text(script)
    run_env = dict(os.environ if env is None else env)
    argv, trace = traced_argv(script, prefix, run_env)
    return prefix, argv, trace, run_env


def record_execution(prefix, trace, result):
    prefix.with_suffix('.stdout').write_text(result.stdout or '')
    prefix.with_suffix('.stderr').write_text(result.stderr or '')
    prefix.with_suffix('.rc').write_text(str(result.returncode) + '\n')
    verify_trace(trace)
    assert 'not found' not in (result.stderr or ''), (prefix, result.stderr)


def record_spawn_failure(prefix, trace, error):
    prefix.with_suffix('.stdout').write_text('')
    prefix.with_suffix('.stderr').write_text(repr(error) + '\n')
    prefix.with_suffix('.rc').write_text('spawn-error\n')
    if not trace.exists():
        write_fixture(trace, '')


def execute(script, env=None, timeout=30, label='shell'):
    prefix, argv, trace, run_env = prepare_execution(script, env, label)
    try:
        result = subprocess.run(argv, env=run_env, text=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        partial = subprocess.CompletedProcess(argv, 'timeout', error.stdout or '', error.stderr or '')
        record_execution(prefix, trace, partial)
        raise
    except OSError as error:
        record_spawn_failure(prefix, trace, error)
        raise
    record_execution(prefix, trace, result)
    return result


def drain_stream(process, name, stream):
    chunks = _STREAMED_OUTPUT[process.pid][name]
    ready = _READY_QUEUES.get(process.pid)
    while True:
        chunk = stream.readline()
        if not chunk:
            break
        chunks.append(chunk)
        if name == 'stdout' and ready is not None:
            ready.put(chunk)


def start_execution(script, env=None, label='shell'):
    prefix, argv, trace, run_env = prepare_execution(script, env, label)
    try:
        process = subprocess.Popen(argv, env=run_env, text=True, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=1,
                                   start_new_session=True)
    except OSError as error:
        record_spawn_failure(prefix, trace, error)
        raise
    _EXECUTIONS[process.pid] = (prefix, trace)
    _STREAMED_OUTPUT[process.pid] = {'stdout': [], 'stderr': []}
    _READY_QUEUES[process.pid] = queue.Queue()
    _READY_BUFFERS[process.pid] = ''
    process._output_threads = [
        threading.Thread(target=drain_stream, args=(process, name, stream), daemon=True)
        for name, stream in (('stdout', process.stdout), ('stderr', process.stderr))]
    for thread in process._output_threads:
        thread.start()
    return process, prefix, trace


def persist_process_output(process, prefix):
    for thread in process._output_threads:
        thread.join()
    chunks = _STREAMED_OUTPUT.pop(process.pid, {'stdout': [], 'stderr': []})
    prefix.with_suffix('.stdout').write_text(''.join(chunks['stdout']))
    prefix.with_suffix('.stderr').write_text(''.join(chunks['stderr']))
    ready = _READY_QUEUES.pop(process.pid, None)
    _READY_BUFFERS.pop(process.pid, None)
    return ready


def terminate_execution(process):
    prefix, trace = _EXECUTIONS.pop(process.pid)
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()
    persist_process_output(process, prefix)
    result = subprocess.CompletedProcess(process.args, 'timeout',
                                         prefix.with_suffix('.stdout').read_text(),
                                         prefix.with_suffix('.stderr').read_text())
    record_execution(prefix, trace, result)
    return result


def finish_execution(handle, timeout=30, input=None):
    process, prefix, trace = handle
    try:
        if input is not None:
            process.stdin.write(input)
            process.stdin.flush()
        process.stdin.close()
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        terminate_execution(process)
        raise error
    _EXECUTIONS.pop(process.pid, None)
    persist_process_output(process, prefix)
    result = subprocess.CompletedProcess(process.args, process.returncode,
                                         prefix.with_suffix('.stdout').read_text(),
                                         prefix.with_suffix('.stderr').read_text())
    verify_trace(trace)
    assert 'not found' not in result.stderr, (prefix, result.stderr)
    assert result.returncode == 0, (prefix, result.returncode, result.stdout, result.stderr)
    return result


def passed(label):
    _CASES.append(label)
    print(f'PASS {len(_CASES):02d} {label}', flush=True)


def run(script, label='shell'):
    result = execute(script, label=label)
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)
    return result.stdout.strip()


def ready_line(process, timeout=12):
    output = _READY_QUEUES[process.pid]
    try:
        raw = output.get(timeout=timeout)
    except queue.Empty:
        if process.poll() is None:
            terminate_execution(process)
            raise AssertionError('fixture readiness timed out; process group killed and logs/trace persisted')
        raw = b''
    buffer = _READY_BUFFERS[process.pid] + raw
    if '\n' in buffer:
        line, rest = buffer.split('\n', 1)
        _READY_BUFFERS[process.pid] = rest
        return line.strip()
    _READY_BUFFERS[process.pid] = buffer
    if process.poll() is None:
        return ready_line(process)
    raise AssertionError(('fixture exited before readiness', process.poll(), buffer))


def copy_regular_tree(source, target):
    source, target = Path(source), Path(target)
    fixture_mkdir(target)
    for current, dirs, files in os.walk(source, followlinks=False):
        current = Path(current)
        relative = current.relative_to(source)
        out_dir = target / relative
        for name in dirs:
            src = current / name
            if src.is_symlink():
                raise AssertionError(f"source tree contains symlink: {src}")
            fixture_mkdir(out_dir / name)
        for name in files:
            src = current / name
            copy_regular(src, out_dir / name)
    assert_fixture_safe()
    return target


def wait_for_file(path, timeout=8):
    deadline = time.monotonic() + timeout
    path = Path(path)
    while time.monotonic() < deadline:
        try:
            info = path.lstat()
        except FileNotFoundError:
            time.sleep(0.02)
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise AssertionError(f'unsafe fixture marker: {path}')
        return
    raise AssertionError(f'fixture marker timed out: {path}')


def safety_selfcheck():
    safe = _LOG_ROOT / 'safety'
    fixture_mkdir(safe)
    sentinel = safe / 'sentinel'
    sentinel.write_text('sentinel-unchanged\n')
    original = sentinel.read_bytes()
    for name, hard in (('softlink', False), ('hardlink', True)):
        target = safe / name
        os.link(sentinel, target) if hard else os.symlink(sentinel, target)
        for writer in (lambda: target.write_text('bad'), lambda: write_fixture(target, 'bad'),
                       lambda: copy_regular(sentinel, target)):
            try:
                writer()
            except (OSError, AssertionError):
                pass
            else:
                raise AssertionError(f'link write unexpectedly accepted: {target}')
        assert sentinel.read_bytes() == original
        target.unlink()
        passed(f'fixture rejects {name} before sentinel write')
    parent = safe / 'parent-link'
    os.symlink(safe, parent)
    try:
        for raw in (str(parent / 'created'), str(safe) + '/../escape', str(safe) + '/./dot',
                    str(safe) + '//empty'):
            for writer in (lambda: guarded_write_text(raw, 'bad'), lambda: write_fixture(raw, 'bad')):
                try:
                    writer()
                except (OSError, AssertionError):
                    pass
                else:
                    raise AssertionError(f'unsafe path write unexpectedly accepted: {raw}')
    finally:
        parent.unlink()
    assert not (safe / 'created').exists()
    assert sentinel.read_bytes() == original
    assert_fixture_safe()
    passed('fixture rejects linked parents and empty/dot/dotdot components')
    for path in ('/sys/class/power_supply/battery/temp', '/sys/class/thermal/thermal_zone*/temp',
                 '/system/bin/example', '/system_ext/bin/example', '/data/adb/example',
                 '/storage/emulated/0/example', '/vendor/etc/example', '/odm/etc/example',
                 '/mnt/vendor/example', '/dev/null', '/proc/sys/kernel/random/boot_id',
                 '/proc/123/status'):
        mapped = mapped_source(f'P={path}')
        root = path.split('/', 2)[1]
        suffix = path[len('/' + root):]
        assert mapped == f'P={_VIRTUAL_ROOT / root}{suffix}', (path, mapped)
    for path in ('/proc/self/stat', '/proc/$$/fd/9', '/proc/${pid}/fdinfo/8'):
        assert mapped_source('P=' + path) == 'P=' + path, path
    trace_parser_selfcheck()
    passed('trace parser checks syscall pathname parameters and excludes argv/getcwd data')
    output_handle = start_execution("printf 'ready\\n'; IFS= read -r release; printf 'tail\\n'",
                                    label='pipe-output-check')
    assert ready_line(output_handle[0]) == 'ready'
    output_result = finish_execution(output_handle, timeout=5, input='release\n')
    assert output_result.stdout.splitlines() == ['ready', 'tail'], output_result.stdout
    assert output_handle[1].with_suffix('.stdout').read_text().splitlines() == ['ready', 'tail']
    passed('Popen readiness output and complete stdout/stderr are persisted')
    timeout_handle = start_execution('sleep 60', label='readiness-timeout-negative')
    timeout_process, timeout_prefix, timeout_trace = timeout_handle
    try:
        ready_line(timeout_process, timeout=0.1)
    except AssertionError as error:
        assert 'process group killed' in str(error), error
    else:
        raise AssertionError('readiness timeout was not rejected')
    assert timeout_process.poll() is not None
    assert timeout_prefix.with_suffix('.stdout').exists()
    assert timeout_prefix.with_suffix('.stderr').exists()
    assert timeout_prefix.with_suffix('.rc').read_text() == 'timeout\n'
    assert timeout_trace.is_file() and timeout_trace.stat().st_size > 0
    passed('readiness timeout kills process group and persists output, status, and trace')
    for root in sorted(_DEVICE_ROOTS - {"dev"}):
        assert (_VIRTUAL_ROOT / root).is_dir(), root
    probe = _SYS_ROOT / 'class/thermal/thermal_zone0/temp'
    fixture_mkdir(probe.parent, parents=True, exist_ok=True)
    probe.write_text('275\n')
    probe_result = execute('IFS= read -r value < /sys/class/thermal/thermal_zone0/temp; '
                           'printf "value=%s\\n" "$value"; IFS= read -r pid rest < /proc/self/stat; '
                           'printf "pid=%s\\n" "$pid"', label='safety-path-map')
    lines = probe_result.stdout.splitlines()
    assert probe_result.returncode == 0 and len(lines) == 2 and lines[0] == 'value=275', (
        probe_result.returncode, probe_result.stdout, probe_result.stderr)
    shell_pid = lines[1].removeprefix('pid=').split()[0]
    assert shell_pid.isdecimal() and int(shell_pid) > 0, lines
    trace_text = next(_LOG_ROOT.glob('*-safety-path-map.trace')).read_text()
    assert re.search(r'^\s*' + re.escape(shell_pid) + r'\s+.*(?:openat|open)\(.*"/proc/self/stat"',
                     trace_text, re.M), lines
    summary = json.loads(next(_LOG_ROOT.glob('*-safety-path-map.syscheck.json')).read_text())
    assert summary['business_sys_nodes'] == 0 and summary['host_device_accesses'] == 0, summary
    assert summary['root_fd_probes'].get('sys', 0) == 0, summary
    passed('all device roots map without probing host /sys; strace separates virtual sys node and readonly proc identity')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--safety-only', action='store_true')
    args = parser.parse_args()
    print(f'独占执行日志: {_LOG_ROOT}', flush=True)
    safety_selfcheck()
    if args.safety_only:
        print(f'AUDIT SAFETY PASS cases={len(_CASES)} shells={_RUN_N} sha256={hashlib.sha256(Path(__file__).read_bytes()).hexdigest()} logs={_LOG_ROOT}', flush=True)
        print(f'TRACE SUMMARY {json.dumps(_TRACE_CLASSIFICATIONS, sort_keys=True)}', flush=True)
        return
    cfg_load = function('engine/lib/battery.sh', 'bgu_cfg_load')
    int_or = function('engine/lib/battery.sh', 'bgu_int_or')
    for value, expected in [('2700', ''), ('2799', ''), ('bad', ''),
                            ('2800', '2800'), ('3000', '3000'),
                            ('3500', '3500'), ('3501', '')]:
        script = f'''BGU_TERM_MIN=2800; BGU_TERM_MAX=3500
cfg_get() {{ if [ "$1" = term_v ]; then printf '%s' {shlex.quote(value)}; else printf '%s' "${{2:-}}"; fi; }}
blog() {{ :; }}
{int_or}
{cfg_load}
bgu_cfg_load
printf '%s' "$BGU_CFG_TERM_V"
'''
        result = execute(script, timeout=5, label='term-v-' + value)
        assert result.returncode == 0 and result.stdout == expected, (value, result.stdout, result.stderr)
        passed(f'term_v={value!r} produces {expected!r}')
    with fixture_temporary_directory(prefix='xj-audit-repair-') as raw:
        sb = Path(raw)
        register_fixture_root(sb)
        for name in ('state', 'conf', 'bt', 'module', 'cache', 'zone'):
            fixture_mkdir(sb / name)
        header = '\n'.join(f'{key}={shlex.quote(str(sb / value))}' for key, value in
                           [('STATE', 'state'), ('CONFDIR', 'conf'), ('BT_STATE', 'bt'),
                            ('MODDIR', 'module'), ('CACHE', 'cache')]) + '\n'
        stubs = '''
THERMAL_DAEMON=valid
THERMAL_PATH=valid
TICK_N=0
XJ_PPS_OWNER=0
XJ_CONFIG_CHANGED=0
XJ_PROPERTY_AT=100
XJ_RETENTION_AT=100
XJ_NOW=100
MTK_MODE=0
BT_GUARDS_EXTERNAL=0
runtime_now() { :; }
runtime_config_refresh() { :; }
sample() { :; }
connection_read() { USB_CONNECTED=0; WIRELESS_CONNECTED=0; }
json_get() { case "$1" in enabled) echo false;; *) echo "$2";; esac; }
release_charge() { echo release; [ "${FAIL_STEP:-}" != release ] || return 3; }
battery_suspend() { echo battery; [ "${FAIL_STEP:-}" != battery ] || return 4; }
apply_fps() { echo fps; [ "${FAIL_STEP:-}" != fps ] || return 5; }
rear_stop() { echo rear; [ "${FAIL_STEP:-}" != rear ] || return 6; }
apply_default() { echo default; [ "${FAIL_STEP:-}" != default ] || return 7; }
apl_tick() { :; }
battery_guard_tick() { :; }
rear_tick() { :; }
publish_tick() { :; }
update_status() { :; }
write_status_json() { :; }
diag_scene_tick() { :; }
'''
        tick = function('engine/xjdaemon.sh', 'run_tick')
        cleanup_steps = [('release', 3), ('battery', 4), ('fps', 5), ('rear', 6), ('default', 7)]
        for failure_index, (step, failure_rc) in enumerate(cleanup_steps):
            env = dict(os.environ, FAIL_STEP=step)
            script = header + stubs + tick + '\nrun_tick; echo rc=$?'
            result = execute(script, env=env, label='cleanup-' + step)
            expected = [name for name, _ in cleanup_steps[:failure_index + 1]]
            assert result.returncode == 0 and result.stdout.strip().splitlines() == expected + ['rc=1'], (step, result.stdout, result.stderr)
            passed(f'cleanup stops at {step} failure rc={failure_rc}')
        out = run(header + stubs + tick + '''
json_get() { case "$1" in enabled) echo true;; game_mode|charge_mode) echo false;; game_apps) echo '';; default_mode) echo default;; *) echo "$2";; esac; }
connection_read() { USB_CONNECTED=0; WIRELESS_CONNECTED=0; }
sample() { IS_CHARGING=0; BAT_TEMP=300; BAT_TEMP_VALID=1; }
valid_mode() { return 0; }
apl_level_temp_c() { return 1; }
guard_apply() { echo "$1"; }
retention_tick() { :; }
apply_fps() { echo fps >> "$STATE/tail.events"; }
apply_default() { echo thermal >> "$STATE/tail.events"; }
apl_tick() { echo apl >> "$STATE/tail.events"; }
battery_guard_tick() { echo battery >> "$STATE/tail.events"; }
rear_tick() { echo rear >> "$STATE/tail.events"; }
publish_tick() { echo publish >> "$STATE/tail.events"; }
diag_scene_tick() { echo diagnostic >> "$STATE/tail.events"; }
run_tick; echo rc=$?
cat "$STATE/tail.events"
''', label='run-tick-tail')
        assert out.splitlines() == ['rc=0', 'fps', 'thermal', 'diagnostic', 'apl',
                                    'battery', 'rear', 'publish'], out
        passed('run_tick executes thermal, diagnostic, APL, guards, rear and publish tail')
        out = run(header + stubs + tick + '''
THERMAL_DAEMON=
bootstrap() { echo bootstrap; return 1; }
log() { :; }
run_tick; echo rc=$?
''', label='bootstrap-failure')
        assert out.splitlines() == ['bootstrap', 'rc=1'], out
        assert not (sb / 'conf/current_mode').exists()
        passed('run_tick exits without applying when bootstrap fails')
        thermal_dir = sb / 'thermal/config'
        fixture_mkdir(thermal_dir, parents=True)
        node = _SYS_ROOT / 'class/power_supply/battery/constant_charge_current_max'
        fixture_mkdir(node.parent, parents=True, exist_ok=True)
        node.write_text('12000000\n')
        (sb / 'conf/rt_thermal_daemon').write_text('fixture-daemon')
        (sb / 'conf/rt_thermal_path').write_text(str(thermal_dir))
        (sb / 'conf/rt_charge_node').write_text('/sys/class/power_supply/battery/charge_control_limit')
        bootstrap_helpers = '\n'.join(function('engine/lib/thermal.sh', name) for name in
                                      ('bootstrap', 'charge_node_supported', 'detect_charge_node', 'detect_voltage_node'))
        out = run(header + bootstrap_helpers + f'''
profile_get() {{ printf '%s' "$2"; }}
log() {{ :; }}
probe() {{ echo unexpected-probe; return 91; }}
bootstrap; echo rc=$?
echo charge=$CHARGE_NODE
[ ! -e "$CONFDIR/rt_charge_node" ]; echo rejected=$?
''', label='bootstrap-real-cached-node')
        assert out.splitlines() == ['rc=0', f'charge={node}', 'rejected=0'], out
        passed('real bootstrap rejects unsupported cache then probes mapped current node')
        out = run(header + stubs + tick + '''
json_get() { case "$1" in enabled) echo true;; game_mode) echo false;; game_apps) echo '';; *) echo "$2";; esac; }
connection_read() { USB_CONNECTED=1; WIRELESS_CONNECTED=0; }
sample() { IS_CHARGING=1; BAT_TEMP=300; BAT_TEMP_VALID=1; }
screen_on() { return 0; }
bypass_decide() { echo 1:manual; }
apply_bypass() { return 7; }
diag_scene_tick() { printf '%s|%s\\n' "$1" "$5"; }
run_tick; echo rc=$?
[ ! -f "$CONFDIR/bypass_active" ]; echo inactive=$?
''')
        assert out.splitlines() == ['bypass:manual+failure:apply_bypass|7', 'rc=1', 'inactive=0'], out
        passed('run_tick removes newly-owned bypass marker and preserves diagnostic rc7')
        active_marker = sb / 'conf/bypass_active'
        active_marker.write_text('1')
        out = run(header + stubs + tick + '''
json_get() { case "$1" in enabled) echo true;; game_mode) echo false;; game_apps) echo '';; *) echo "$2";; esac; }
connection_read() { USB_CONNECTED=1; WIRELESS_CONNECTED=0; }
sample() { IS_CHARGING=1; BAT_TEMP=300; BAT_TEMP_VALID=1; }
screen_on() { return 0; }
bypass_decide() { echo 1:manual; }
apply_bypass() { return 7; }
diag_scene_tick() { printf '%s|%s\\n' "$1" "$5"; }
run_tick; echo rc=$?
cat "$CONFDIR/bypass_active"
''')
        assert out.splitlines() == ['bypass:manual+failure:apply_bypass|7', 'rc=1', '1'], out
        passed('run_tick retains preexisting bypass marker on apply failure')
        assert active_marker.read_text() == '1'
        active_marker.unlink()
        (sb / 'conf/current_mode').unlink(missing_ok=True)
        (thermal_dir / 'thermal-normal.conf').write_text('factory')
        scan_dir = sb / 'scan'
        fixture_mkdir(scan_dir)
        (scan_dir / 'thermal-fixture-map.conf').write_text('factory-map')
        (thermal_dir / 'thermal-fixture-map.conf').write_text('before-map')
        (sb / 'conf/.maps').write_text('before-maps\n')
        (sb / 'module/t_bypass_0').write_text('bypass')
        (sb / 'module/t_map').write_text('bypass-map')
        (sb / 'module/thermal_list').write_text('thermal-fixture-map.conf\n')
        bypass_names = ('apply_bypass', 'apply_default', 'bypass_pending', 'bypass_profile_recover',
                        'bypass_profile_snapshot', 'bypass_profile_restore', 'bypass_profile_matches',
                        'bypass_profile_cleanup', 'charge_node_supported', 'detect_charge_node',
                        'set_charge_current', 'bypass_current', 'write_map_files', 'release_charge')
        bypass_functions = '\n'.join(function('engine/lib/thermal.sh', name) for name in bypass_names)
        bypass_functions += '\n' + function('engine/lib/power.sh', 'power_publish_target')
        bypass_functions += '\n' + function('engine/lib/power.sh', 'wnode')
        real_set = function('engine/lib/thermal.sh', 'set_charge_current').replace(
            'set_charge_current() {', 'real_set_charge_current() {', 1)
        common_bypass = header + stubs + bypass_functions + '\n' + real_set + '\n' + tick + f'''
THERMAL_PATH={shlex.quote(str(thermal_dir))}
json_get() {{ case "$1" in enabled) echo true;; game_mode) echo false;; game_apps) echo '';; bypass_current) echo 500000;; *) echo "$2";; esac; }}
connection_read() {{ USB_CONNECTED=1; WIRELESS_CONNECTED=0; }}
sample() {{ IS_CHARGING=1; BAT_TEMP=300; BAT_TEMP_VALID=1; }}
screen_on() {{ return 0; }}
bypass_decide() {{ echo 1:manual; }}
profile_get() {{ printf '%s' "$2"; }}
scan_thermal_dir() {{ printf '%s' {shlex.quote(str(scan_dir))}; }}
factory_backup() {{ :; }}
ensure_thermal_dir() {{ :; }}
unlock_files() {{ :; }}
lock_files() {{ :; }}
restart_daemon() {{ printf 'restart\\n' >> "$STATE/bypass.events"; }}
log() {{ :; }}
diag_scene_tick() {{ printf '%s|%s\\n' "$1" "$5"; }}
'''
        out = run(common_bypass + '''
set_charge_current() {
  real_set_charge_current "$1" || return $?
  [ "$(cat "$CHARGE_NODE")" = "$1" ] || return 92
  printf 'charge-write=%s\\n' "$1" >> "$STATE/bypass.events"
  return 7
}
printf default > "$CONFDIR/current_mode"
run_tick; echo rc=$?
cat "$THERMAL_PATH/thermal-normal.conf"
''', label='bypass-real-rollback')
        assert out.splitlines()[0].startswith('bypass:') and out.splitlines()[0].endswith('+failure:apply_bypass|1'), out
        assert out.splitlines()[1:] == ['rc=1', 'factory'], out
        assert node.read_text().strip() == '12000000'
        assert (thermal_dir / 'thermal-fixture-map.conf').read_text() == 'before-map'
        assert (sb / 'conf/.maps').read_text() == 'before-maps\n'
        assert (sb / 'bt/bypass_profile_pending').read_text() == 'rolled_back'
        assert (sb / 'bt/power_apply_state').read_text() == 'pending'
        assert (sb / 'conf/current_mode').read_text() == 'default'
        assert not active_marker.exists()
        assert (sb / 'state/bypass.events').read_text().splitlines() == ['restart', 'charge-write=500000', 'restart']
        assert not list((sb / 'bt').glob('bypass-profile.*'))
        passed('real bypass writes current, reaches injected rc7, rolls current/profile/maps back')
        out = run(common_bypass + '''
run_tick; echo rc=$?
cat "$CONFDIR/current_mode"
''', label='bypass-real-success')
        assert out.splitlines()[0].startswith('bypass:') and out.splitlines()[0].endswith('|0'), out
        assert out.splitlines()[1:] == ['rc=0', 'bypass'], out
        assert node.read_text().strip() == '500000'
        assert (thermal_dir / 'thermal-normal.conf').read_text() == 'bypass'
        assert (thermal_dir / 'thermal-fixture-map.conf').read_text() == 'bypass-map'
        assert active_marker.read_text() == '1'
        assert (sb / 'bt/power_apply_state').read_text() == 'idle'
        passed('real bypass helper chain succeeds with current and profile applied')
        out = run(common_bypass + '''
power_restore() { :; }
release_charge; echo release_rc=$?
''', label='bypass-real-release')
        assert out == 'release_rc=0', out
        assert node.read_text().strip() == '12000000'
        assert not active_marker.exists() and not (sb / 'bt/bypass_current_saved').exists()
        assert not (sb / 'bt/bypass_current').exists()
        passed('real release_charge restores saved current and removes owned state')
        (sb / 'conf/current_mode').unlink(missing_ok=True)
        mode_file = sb / 'module/mode'
        mode_file.write_text('x' * 600)
        guards = function('engine/lib/thermal.sh', 'guard_apply')
        out = run(header + stubs + guards + '\n' + tick + f'''
. {shlex.quote(str(ROOT / 'engine/lib/apl_temp.sh'))}
json_get() {{ case "$1" in enabled) echo true;; game_mode) echo false;; game_apps) echo '';; default_mode) echo level_2;; *) echo "$2";; esac; }}
sample() {{ IS_CHARGING=0; BAT_TEMP=580; BAT_TEMP_VALID=1; }}
ENABLE_GUARD=1
TEMP_GUARD=580
valid_mode() {{ return 0; }}
src_for_mode() {{ echo {shlex.quote(str(mode_file))}; }}
apply_conf_mode() {{ echo applied-$1; }}
battery_guard_tick() {{ :; }}
rear_tick() {{ :; }}
publish_tick() {{ :; }}
run_tick; echo rc=$?
''')
        assert out.splitlines() == ['fps', 'default', 'rc=0'], out
        passed('thermal guard returns hot level_2 to default without applying fixture mode')
        virtual_sys = _SYS_ROOT
        virtual_proc = sb / 'virtual/proc'
        rel_dirs = ('class/power_supply/battery','class/power_supply/usb','class/power_supply/bms',
                    'class/qcom-battery','class/xm_power/fg_master','class/xm_power/fg_slave',
                    'class/xm_power','class/typec/port0','class/power_supply/typec',
                    'class/thermal/thermal_zone0','class/thermal/thermal_zone1','class/thermal/thermal_zone2')
        for rel in rel_dirs:
            fixture_mkdir(virtual_sys / rel, parents=True, exist_ok=True)
        fixture_mkdir(virtual_proc / 'sys/kernel/random', parents=True)
        write_fixture(virtual_proc / 'sys/kernel/random/boot_id', b'test-boot\n')
        fixture_nodes = {
            'class/power_supply/battery': {'capacity':'51','type':'Battery','status':'Charging','temp':'300','voltage_now':'4000000','voltage_avg':'4000000','current_now':'-900000','cycle_count':'12','health':'Good','charge_full':'4000000','charge_full_design':'5000000','online':'1'},
            'class/power_supply/usb': {'online':'1','present':'1','type':'USB','real_type':'USB','usb_type':'USB','voltage_now':'9000000','input_current_now':'2000000'},
            'class/power_supply/bms': {'current_now':'-900000'},
            'class/qcom-battery': {'usb_real_type':'PD','power_max':'18000000','ibus_total':'2000','cell1_volt':'4000000','fg1_voltage':'4000000','fg2_voltage':'4000000','fg1_current':'1000000','fg2_current':'1000000','fg1_qmax':'5000000','fg2_qmax':'5000000'},
            'class/xm_power/fg_master': {'voltage_now':'4000000','current_now':'1000000','qmax':'5000000','qmax_cyclecount':'12'},
            'class/xm_power/fg_slave': {'voltage_now':'4000000','current_now':'1000000','qmax':'5000000'},
            'class/typec/port0': {'power_operation_mode':'default','power_role':'sink','usb_power_delivery_revision':'3'},
            'class/power_supply/typec': {'apdo_max':'18000000','typec_pps_ptf':'1'},
        }
        for rel, values in fixture_nodes.items():
            for name, value in values.items():
                write_fixture(virtual_sys / rel / name, value + '\n')
        for index, (kind, value) in enumerate((('conn_therm','-1'),('conn_therm','275'),('batt_therm','-1'))):
            zone = virtual_sys / f'class/thermal/thermal_zone{index}'
            write_fixture(zone / 'type', kind + '\n')
            guarded_write_text(zone / 'temp', value + '\n')
        cache_temp = virtual_sys / 'class/thermal/thermal_zone0/temp'
        stale = f"CV=59\nBAT='{virtual_sys}/class/power_supply/battery'\nUSB='{virtual_sys}/class/power_supply/usb'\nONL='{virtual_sys}/class/power_supply/usb/online'\nIBT='{virtual_sys}/class/qcom-battery/ibus_total'\nUT='{virtual_sys}/class/qcom-battery/usb_real_type'\nC1V='{virtual_sys}/class/qcom-battery/fg1_voltage'\nC2V='{virtual_sys}/class/qcom-battery/fg2_voltage'\nC1I='{virtual_sys}/class/qcom-battery/fg1_current'\nC2I='{virtual_sys}/class/qcom-battery/fg2_current'\nC1Q='{virtual_sys}/class/qcom-battery/fg1_qmax'\nC2Q='{virtual_sys}/class/qcom-battery/fg2_qmax'\nTZ='conn_therm:{cache_temp}'\n"
        write_fixture(sb / 'cache/ps.cache', stale)
        source_data = (ROOT / 'engine/lib/data.sh').read_text()
        mapped = mapped_source(source_data).replace('/proc/', str(virtual_proc) + '/')
        assert not re.search(r'(?<![A-Za-z0-9_./-])/(?:sys|proc)/', mapped), 'source path mapping incomplete'
        data = sb / 'data.sh'
        write_fixture(data, mapped)
        (sb / 'cache/detail.list').write_text('')
        result = execute(header + f'''\nXJ_READONLY=0
. {shlex.quote(str(data))}
BAT={shlex.quote(str(virtual_sys / 'class/power_supply/battery'))}
cell_uv
data_read
echo data_read_rc=$?
''', label='data-read')
        assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)
        for expected in ('cap=51','status=Charging','temp=300','volt=4000000','online=1','usb_online=1','usb_i=2000000','usb_type=PD','c1v=4000000','c2v=4000000','c1i=1000000','c2i=1000000','c1q=5000000','c2q=5000000','pmax=18000000','tz|conn_therm=275'):
            assert expected in result.stdout, (expected, result.stdout)
        rebuilt = (sb / 'cache/ps.cache').read_text()
        assert rebuilt.startswith('CV=60\n') and all(key in rebuilt for key in ('C1V=','C2V=','IBT=','UT=','ONL=','BAT=','USB=')), rebuilt
        assert 'data_read_rc=1' in result.stdout, result.stdout
        assert 'wireless_therm' not in rebuilt
        assert 'conn_therm:' in rebuilt and str(virtual_sys) in rebuilt
        passed('data_read rebuilds CV59 to real CV60, conn_therm fallback and tail-filter rc1')

        source = (ROOT / 'engine/xjdaemon.sh').read_text()
        assert 'printf \'%s\' "$_target" > "$CONFDIR/.thermal_handback_mode"' in source
        assert ': > "$CONFDIR/.thermal_handback"' in source
        handback = function('engine/xjdaemon.sh', 'run_tick')
        apl_temp = function('engine/lib/apl_temp.sh', 'apl_level_temp_c')
        guard_apply = function('engine/lib/thermal.sh', 'guard_apply')
        out = run(header + stubs + apl_temp + '\n' + guard_apply + '\n' + handback + f'''\njson_get() {{ case "$1" in enabled) echo true;; game_mode) echo false;; game_apps) echo '';; default_mode) echo level_2;; *) echo "$2";; esac; }}
sample() {{ IS_CHARGING=0; BAT_TEMP=360; BAT_TEMP_VALID=1; }}
screen_on() {{ return 1; }}
valid_mode() {{ case "$1" in default|level_1|level_2|level_3|level_4|level_5|unlimited) return 0;; *) return 1;; esac; }}
apply_fps() {{ :; }}
apply_default() {{ :; }}
ENABLE_GUARD=0
run_tick; echo rc=$?
cat "$CONFDIR/.thermal_handback_mode"; echo
[ -f "$CONFDIR/.thermal_handback" ]; echo active=$?
''', label='thermal-handback')
        assert out.splitlines()[-3:] == ['rc=0','level_2','active=0'], out
        assert 'if [ ! -f "$CONFDIR/.thermal_handback" ]; then' not in source
        passed('thermal_handback uses real run_tick threshold and current markers')

        lock_case = sb / 'lock-case'
        fixture_mkdir(lock_case)
        lock_state = lock_case / 'state'
        fixture_mkdir(lock_state)
        lock_bin = lock_case / 'bin'
        fixture_mkdir(lock_bin)
        for name in ('flock','sh','cat','readlink','grep','mkdir','rm','mv','sed','tr','sleep'):
            origin = shutil.which(name, path=_SOURCE_PATH)
            assert origin is not None, f'required lock command missing: {name}'
            copy_regular(Path(origin).resolve(strict=True), lock_bin / name)
        daemon_source = (ROOT / 'engine/xjdaemon.sh').read_text()
        lock_helpers = daemon_source[daemon_source.index('proc_starttime() {'):daemon_source.index('screen_on() {')]
        lockfile, instance = lock_case / 'writer.lock', lock_case / 'instance.lock'
        lock_script = f'''STATE={shlex.quote(str(lock_state))}
BT_STATE="$STATE"
LOCKDIR="$STATE/daemon.lock.d"
LOCKFILE={shlex.quote(str(lockfile))}
INSTANCE_LOCKFILE={shlex.quote(str(instance))}
UNINSTALLING="$STATE/uninstalling"
DIR={shlex.quote(str(ROOT / 'engine'))}
PATH={shlex.quote(str(lock_bin))}; export PATH
{lock_helpers}
'''
        out = run(lock_script + '''\nlog() { echo "$*"; }
locked_dispatch daemon; echo unowned_rc=$?
mkdir -p "$LOCKDIR"
exec 8>"$INSTANCE_LOCKFILE"; flock -n 8 || exit 70
locked_dispatch daemon; echo owned_rc=$?
''', label='lock-owner')
        assert 'flock descriptor validation failed' in out and 'unowned_rc=1' in out and 'owned_rc=0' in out, out
        assert not (lock_state / 'daemon.owner').exists(), 'EXIT cleanup left owner marker'
        owner_cmd = f'''exec 8>{shlex.quote(str(instance))}; flock -n 8 || exit 1
printf 'ready\\n'; IFS= read -r release; flock -u 8
'''
        owner_handle = start_execution(owner_cmd, env=dict(os.environ, PATH=str(lock_bin)), label='instance-owner')
        owner = owner_handle[0]
        assert ready_line(owner) == 'ready'
        contender = execute(f'''exec 8>{shlex.quote(str(instance))}; flock -n 8; echo contender_rc=$?
''', env=dict(os.environ, PATH=str(lock_bin)), label='instance-contender')
        assert contender.returncode == 0 and 'contender_rc=1' in contender.stdout, (contender.returncode, contender.stdout, contender.stderr)
        owner_result = finish_execution(owner_handle, timeout=5, input='release\n')
        assert owner_result.returncode == 0
        reacquire = execute(f'''exec 8>{shlex.quote(str(instance))}; flock -n 8; echo reacquire_rc=$?
''', env=dict(os.environ, PATH=str(lock_bin)), label='instance-reacquire')
        assert reacquire.returncode == 0 and 'reacquire_rc=0' in reacquire.stdout, (reacquire.returncode, reacquire.stdout, reacquire.stderr)
        passed('daemon lock owner validation, contention, release/reacquire and EXIT cleanup')

        (lock_state / 'uninstalling').write_text('stop\\n')
        events = lock_state / 'uninstall.events'
        retry_started = lock_state / 'retry-started'
        allow_retry = lock_state / 'allow-retry'
        sleep_shim = lock_bin / 'sleep'
        sleep_shim.write_text(f'''#!/bin/sh
: > {shlex.quote(str(retry_started))}
while [ ! -e {shlex.quote(str(allow_retry))} ]; do :; done
''')
        sleep_shim.chmod(0o700)
        lock_helpers_file = lock_case / 'lock-helpers.sh'
        lock_helpers_file.write_text(lock_script)
        inner_daemon = lock_case / 'module/engine/xjdaemon.sh'
        fixture_mkdir(inner_daemon.parent, parents=True)
        inner_daemon.write_text(f'''#!/bin/sh
. {shlex.quote(str(lock_helpers_file))}
[ "$1:$2" = --locked:uninstall ] || exit 2
locked_dispatch uninstall || exit $?
printf 'uninstall-restore\\n' >> {shlex.quote(str(events))}
''')
        drain_helpers = lock_helpers + chr(10) + function('engine/xjdaemon.sh', 'run_locked')
        drain_prefix = f'''STATE={shlex.quote(str(lock_state))}
BT_STATE="$STATE"
LOCKDIR="$STATE/daemon.lock.d"
LOCKFILE={shlex.quote(str(lockfile))}
INSTANCE_LOCKFILE={shlex.quote(str(instance))}
UNINSTALLING="$STATE/uninstalling"
DIR={shlex.quote(str(inner_daemon.parent))}
PATH={shlex.quote(str(lock_bin))}; export PATH
{drain_helpers}
'''
        holder_cmd = f'''exec 8>{shlex.quote(str(instance))}; flock -n 8 || exit 1
exec 9>{shlex.quote(str(lockfile))}; flock -n 9 || exit 2
printf 'writer-held\\n'; IFS= read -r release
flock -u 9; exec 9>&-; flock -u 8; exec 8>&-
'''
        drain_env = dict(os.environ, PATH=str(lock_bin))
        holder_handle = start_execution(holder_cmd, env=drain_env, label='uninstall-writer-holder')
        holder = holder_handle[0]
        assert ready_line(holder) == 'writer-held'
        drain_handle = start_execution(drain_prefix + '''\necho uninstall-waiting
run_locked uninstall; echo uninstall_rc=$?
''', env=drain_env, label='uninstall-drain')
        drain = drain_handle[0]
        assert ready_line(drain) == 'uninstall-waiting'
        wait_for_file(retry_started, timeout=8)
        assert not events.exists(), 'uninstall restore started before in-flight writer released locks'
        holder_result = finish_execution(holder_handle, timeout=5, input='release\n')
        assert holder_result.returncode == 0
        write_fixture(allow_retry, 'retry\n')
        drain_result = finish_execution(drain_handle, timeout=8)
        assert drain_result.stdout.splitlines() == ['uninstall_rc=0'], drain_result.stdout
        assert events.read_text().splitlines() == ['uninstall-restore']
        assert not list(lock_state.glob('uninstall.lock-acquired.*'))
        passed('real run_locked uninstall waits for writer/instance drain then restores under both locks')
        for lockpath, fd in ((lockfile, 9), (instance, 8)):
            reacquire = execute(f'''exec {fd}>{shlex.quote(str(lockpath))}; flock -n {fd}; echo reacquire_rc=$?''',
                                env=drain_env, label='uninstall-post-reacquire-' + str(fd))
            assert 'reacquire_rc=0' in reacquire.stdout, (fd, reacquire.stdout, reacquire.stderr)
        passed('uninstall releases both locks after restore')
        print(f'AUDIT PASS cases={len(_CASES)} shell_runs={_RUN_N} sha256={hashlib.sha256(Path(__file__).read_bytes()).hexdigest()} logs={_LOG_ROOT}', flush=True)
        print(f'TRACE SUMMARY {json.dumps(_TRACE_CLASSIFICATIONS, sort_keys=True)}', flush=True)


if __name__ == '__main__':
    main()
