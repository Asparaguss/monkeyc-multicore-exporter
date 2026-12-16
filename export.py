"""Compile a Garmin Connect IQ app for multiple hardware targets in parallel on Windows."""
import argparse
import ctypes
import hashlib
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple

SDK_HASH = "f88ba0c640e4180d52187dadcaa3125a497632a8124cde5d5a55c03ebd837b0f"
MIB = 2**20


def check(ok, why):
    if not ok:
        raise ValueError(why)


TESTED = (9, 3, 0)


def sdk_base():
    return Path(os.environ["APPDATA"]) / "Garmin/ConnectIQ"


def active_sdk():
    cfg = sdk_base() / "current-sdk.cfg"
    if not cfg.is_file():
        return None
    path = Path(cfg.read_text(encoding="utf-8-sig").strip())
    return path if path.is_absolute() else None


def sdk_version(path):
    try:
        version = (path / "bin/version.txt").read_text(encoding="utf-8-sig").strip()
        match = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    except OSError:
        match = None
    if not match:
        match = re.search(r"connectiq-sdk-win-(\d+)\.(\d+)\.(\d+)", path.name)
    return tuple(map(int, match.groups())) if match else ()


def sdk_label(path):
    return ".".join(map(str, sdk_version(path))) or path.name


def installed_sdks():
    paths = set((sdk_base() / "Sdks").glob("*"))
    active = active_sdk()
    if active:
        paths.add(active)
    return sorted((p for p in paths if (p / "bin/monkeybrains.jar").is_file()),
                  key=lambda p: (sdk_version(p), str(p)), reverse=True)


def select_sdk(choice="auto"):
    if choice.lower() == "auto":
        sdk = active_sdk()
        check(sdk, "Select an active SDK in Garmin SDK Manager or choose an SDK folder.")
    elif re.fullmatch(r"\d+\.\d+\.\d+", choice):
        hits = [p for p in installed_sdks() if sdk_label(p) == choice]
        check(len(hits) == 1, "SDK version missing or ambiguous. Use --list-sdks and specify the full path.")
        sdk = hits[0]
    else:
        sdk = Path(choice).resolve()
    check((sdk / "bin/monkeybrains.jar").is_file(), "Choose a Garmin SDK folder containing bin/monkeybrains.jar.")
    return sdk


def describe_sdk(sdk):
    jar = sdk / "bin/monkeybrains.jar"
    verified = hashlib.sha256(jar.read_bytes()).hexdigest() == SDK_HASH
    note = " (newer SDK, untested)" if sdk_version(sdk) > TESTED else " (verified compiler)" if verified else ""
    return f"SDK {sdk_label(sdk)}{note}"


class MemoryStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
        (name, ctypes.c_uint64) for name in (
            "physical", "available_physical", "commit_limit", "available_commit",
            "virtual", "available_virtual", "extended_virtual")]


class ProcessMemory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("page_faults", ctypes.c_uint32)] + [
        (name, ctypes.c_size_t) for name in (
            "peak_rss", "rss", "peak_paged_pool", "paged_pool", "peak_nonpaged_pool",
            "nonpaged_pool", "commit", "peak_commit")]


def available_mib():
    status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
    check(ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)), "Cannot read available RAM")
    return status.available_physical // MIB, status.available_commit // MIB


def process_usage(child):
    # Windows retains peaks and CPU time until the subprocess handle is closed.
    handle = ctypes.c_void_p(int(child._handle))
    times = (ctypes.c_ulonglong * 4)()
    ok = ctypes.windll.kernel32.GetProcessTimes(handle, *(ctypes.byref(times, i * 8) for i in range(4)))
    cpu = sum(times[2:]) / 10**7 if ok else None
    memory = ProcessMemory(length=ctypes.sizeof(ProcessMemory))
    if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.length):
        return cpu, memory.peak_rss / MIB, memory.peak_commit / MIB
    return cpu, None, None


class CoreInfo(ctypes.Structure):
    # SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX, RelationProcessorCore with one group.
    _fields_ = [
        ("relationship", ctypes.c_uint32), ("size", ctypes.c_uint32),
        ("flags", ctypes.c_uint8), ("efficiency", ctypes.c_uint8),
        ("reserved", ctypes.c_uint8 * 20), ("groups", ctypes.c_uint16),
        ("mask", ctypes.c_size_t), ("group", ctypes.c_uint16), ("padding", ctypes.c_uint16 * 3)]


class CpuLayout(NamedTuple):
    available: int
    worker_limit: int
    worker_mask: int
    fast_mask: int


def physical_cores(mask):
    """Return the allowed hardware threads on each core, fastest class first."""
    query = ctypes.windll.kernel32.GetLogicalProcessorInformationEx
    length = ctypes.c_uint32()
    query(0, None, ctypes.byref(length))
    data = ctypes.create_string_buffer(length.value)
    if not query(0, data, ctypes.byref(length)):
        return []
    cores = []
    offset = 0
    while offset + ctypes.sizeof(CoreInfo) <= length.value:
        core = CoreInfo.from_buffer(data, offset)
        if core.groups != 1 or core.group != 0 or core.size < ctypes.sizeof(CoreInfo):
            return []
        allowed = core.mask & mask
        if allowed:
            cores.append((core.efficiency, allowed))
        offset += core.size
    if offset != length.value:
        return []
    return sorted(cores, reverse=True)


def cpu_layout(reserve_cores, affinity):
    mask = ctypes.c_size_t()
    system = ctypes.c_size_t()
    ok = ctypes.windll.kernel32.GetProcessAffinityMask(
        ctypes.c_void_p(-1), ctypes.byref(mask), ctypes.byref(system))
    if not ok or not mask.value:
        available = os.cpu_count() or 1
        return CpuLayout(available, max(1, available - reserve_cores), 0, 0)

    cores = physical_cores(mask.value)
    if not cores:
        # Without single-group topology we can only limit the worker count.
        available = mask.value.bit_count()
        return CpuLayout(available, max(1, available - reserve_cores), 0, 0)
    # Leave all siblings of a performance core available for interactive work.
    usable = cores[min(reserve_cores, len(cores) - 1):]
    worker_mask = 0
    fast_mask = 0
    for speed, threads in usable:
        worker_mask |= threads
        if speed == usable[0][0]:
            fast_mask |= threads
    if fast_mask == worker_mask:
        fast_mask = 0
    return CpuLayout(mask.value.bit_count(), worker_mask.bit_count(), worker_mask,
                     fast_mask if affinity == "auto" else 0)


def worker_count(parts, cpu_limit, options, free, commit):
    budget = min(free, commit) - options.reserve_mib
    slots = budget // (options.heap_mib + 384)
    check(slots >= 1, "Too little available RAM or commit headroom to start a worker")
    return min(parts, cpu_limit, slots, options.jobs or cpu_limit)


def input_state(paths):
    """Detect edits to resolved inputs and additions/removals in their folders."""
    state = {}
    for path in paths:
        info = path.stat()
        state[path] = info.st_size, info.st_mtime_ns
    return state


def run_stage(label, commands, layout, target_count=0):
    """Stop only this stage's children on failure or cancellation, then clean up."""
    started = time.monotonic()
    active = {}
    finished = 0
    total_cpu = 0
    peak_rss = 0
    peak_commit = 0
    fast_mask = layout.fast_mask
    # Windows can concentrate all below-normal processes on the efficiency cores.
    # Both groups exclude the cores reserved for the rest of the system.
    fast_jobs = 0
    if fast_mask:
        fast_jobs = max(1, round(len(commands) * fast_mask.bit_count() / layout.worker_limit))
    try:
        for directory, command in commands:
            directory.mkdir(exist_ok=True)
            log = directory / (label + ".log")
            env = dict(os.environ, TEMP=str(directory), TMP=str(directory))
            with log.open("wb") as stream:
                child = subprocess.Popen(
                    command, cwd=directory, env=env, stdout=stream, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
            active[child] = (directory, log, 0)
            requested = fast_mask if len(active) <= fast_jobs else layout.worker_mask
            if requested:
                ok = ctypes.windll.kernel32.SetProcessAffinityMask(
                    ctypes.c_void_p(int(child._handle)), ctypes.c_size_t(requested))
                check(ok, f"Could not apply the CPU budget for {directory.name}")
        if target_count and fast_jobs:
            print(f"Requested performance cores for {fast_jobs} of {len(commands)} workers", flush=True)
        while active:
            for child, (directory, log, offset) in list(active.items()):
                code = child.poll()
                with log.open("rb") as stream:
                    stream.seek(offset)
                    for line in stream:
                        if code is None and not line.endswith(b"\n"):
                            break
                        offset += len(line)
                        text = line.decode(errors="replace").strip()
                        if text.startswith("Built ") and target_count:
                            finished += 1
                            print(f"[{finished}/{target_count}] {directory.name} {text}", flush=True)
                        elif text:
                            print(text, flush=True)
                if code is None:
                    active[child] = (directory, log, offset)
                    continue
                del active[child]
                if code:
                    raise RuntimeError(f"{label} failed in {directory.name} (exit {code})")
                seconds, peak, private = process_usage(child)
                if seconds is not None:
                    total_cpu += seconds
                if peak is not None:
                    peak_rss += peak
                    peak_commit += private
                if target_count and peak is not None:
                    print(f"{directory.name} finished in {time.monotonic()-started:.1f}s, "
                          f"peak {peak:.0f} MiB resident and {private:.0f} MiB committed", flush=True)
            if active:
                time.sleep(0.25)
    finally:
        for child in active:
            if child.poll() is None:
                child.kill()
            child.wait()
    elapsed = time.monotonic() - started
    if target_count:
        check(finished == target_count, f"Expected {target_count} completed targets, got {finished}")
    print(f"{label} took {elapsed:.2f}s and {total_cpu:.2f} CPU seconds "
          f"({total_cpu/elapsed:.2f} logical processors on average). "
          f"Sum of process peaks {peak_rss:.0f} MiB resident and {peak_commit:.0f} MiB committed", flush=True)


def build(options):
    timer = time.monotonic()
    check(os.name == "nt", "This exporter requires Windows")
    if options.list_sdks:
        active = active_sdk()
        for sdk in installed_sdks():
            print(describe_sdk(sdk), "[active]" if sdk == active else "", sdk)
        return
    sdk = select_sdk(options.sdk)
    print(describe_sdk(sdk), flush=True)
    jar = sdk / "bin/monkeybrains.jar"
    check((sdk / "bin/default.jungle").is_file(), "Initialize this SDK with a stock build first")
    jungles = []
    for group in options.jungle or ["monkey.jungle"]:
        for item in group.split(";"):
            path = Path(item).resolve(strict=True)
            check(path.is_file() and ";" not in str(path), f"Invalid Jungle path {path}")
            jungles.append(str(path))
    check(options.heap_mib >= 512 and options.jobs >= 0 and options.reserve_mib >= 1024
          and options.reserve_cores >= 0,
          "Require heap >= 512 MiB, reserve >= 1024 MiB and nonnegative jobs and reserved cores")
    parent = None
    if not options.plan:
        check(options.output and options.key, "Supply --output and --key or use --plan")
        key = options.key.resolve(strict=True)
        check(key.is_file(), "Signing key must be a file")
        out = options.output.absolute()
        check(out.suffix == ".iq" and not out.exists() and not out.is_reserved(),
              "Supply a fresh .iq filename")
        parent = out.parent
        check(parent.is_dir(), "Output directory must exist")
    java = shutil.which("java.exe") if options.java_home is None else options.java_home / "bin/java.exe"
    check(java, "Supply --java-home or put java on PATH")
    java = Path(java).resolve(strict=True)
    javac = java.with_name("javac.exe")
    check(javac.is_file(), "Supply a JDK with both java and javac")
    tool = Path(__file__).resolve().parent
    layout = cpu_layout(options.reserve_cores, options.affinity)
    with tempfile.TemporaryDirectory(prefix="ciq-", dir=parent) as temp:
        root = Path(temp)

        def stage(name, folder, heap, *args):
            return folder, [
                java, "-XX:-UsePerfData", "-XX:ActiveProcessorCount=2", "-XX:+UseSerialGC",
                f"-Xmx{heap}m", f"-Djava.io.tmpdir={folder}", "-cp", str(root) + os.pathsep + str(jar),
                "CompilerWorker", name, root, ";".join(jungles), *args]

        check(min(available_mib()) >= options.reserve_mib + 1024, "Insufficient free RAM or commit headroom")
        run_stage("javac", [(root, [
            javac, "-J-XX:-UsePerfData", "-J-XX:ActiveProcessorCount=2", "-J-Xmx384m",
            "-proc:none", "-cp", jar, "-d", root, tool / "CompilerWorker.java", tool / "MergeIq.java"])], layout)
        run_stage("plan", [stage("plan", root, 640)], layout)
        models, parts = map(int, (root / "count").read_text().split())
        free, commit = available_mib()
        jobs = worker_count(parts, layout.worker_limit, options, free, commit)
        print(f"{models} models, {parts} parts, {layout.worker_limit} of {layout.available} logical "
              f"processors budgeted. {free} MiB available RAM and {commit} MiB commit headroom, "
              f"reserving {options.reserve_mib} MiB. Using {jobs} worker(s) with {options.heap_mib} MiB heap each. "
              f"JDK {java.parent.parent.name}", flush=True)
        if options.plan:
            return
        inputs = {Path(p) for p in (root / "inputs.txt").read_text(encoding="utf-8").splitlines()}
        directories = {path.parent for path in inputs if path.suffix.lower() in {".mc", ".xml", ".mss"}}
        before = input_state(inputs | directories)
        workers = [stage("compile", root / f"worker-{i}", options.heap_mib, key,
                         options.typecheck, options.optimization) for i in range(jobs)]
        run_stage("compile", workers, layout, parts)
        check(input_state(before) == before, "Project changed during compilation. Run again with stable inputs.")
        check(min(available_mib()) >= options.reserve_mib + 1152, "Insufficient headroom for packaging")
        run_stage("package", [stage("package", root, 768, key, out.stem)], layout)
        # On Windows rename fails atomically if another build created the destination.
        (root / out.name).rename(out)
    print(f"Finished in {time.monotonic()-timer:.2f}s. {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", default="auto", help="auto (active SDK), installed version, or SDK root folder")
    parser.add_argument("--list-sdks", action="store_true", help="Show installed SDKs and exit")
    parser.add_argument("-f", "--jungle", action="append", help="Repeat for additional Jungle files, in SDK order")
    parser.add_argument("-y", "--key", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    parser.add_argument("-l", "--typecheck", choices=["auto", "0", "1", "2", "3"], default="auto")
    parser.add_argument("-O", "--optimization", default="auto", help="SDK optimization level, e.g. 3z")
    parser.add_argument("-j", "--jobs", type=int, default=0, help="Worker ceiling, 0 for automatic")
    parser.add_argument("--heap-mib", type=int, default=640)
    parser.add_argument("--reserve-mib", type=int, default=2304)
    parser.add_argument("--reserve-cores", type=int, default=1,
                        help="Physical cores to leave for other work, default 1")
    parser.add_argument("--affinity", choices=["auto", "system"], default="auto",
                        help="Use hybrid core placement or let Windows schedule within the CPU budget")
    parser.add_argument("--java-home", type=Path, help="Use java and javac from this JDK")
    parser.add_argument("--plan", action="store_true", help="Resolve exportable targets and report capacity only")
    try:
        build(parser.parse_args())
    except KeyboardInterrupt:
        sys.exit("Export cancelled")
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        sys.exit(str(error))
