"""Install the fixed site's rendered controls with a lease-bound rollback journal."""
import contextlib
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import stat
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
OP: Path  # Set by install_controls.transact after validating the window ID.
HOLD = Path("/home/admin/spark-hold.json")
OWNER = "attention-1214-controls"
SERVICE = "deepseek-1214-attention"
POLICY = "/etc/ai-cluster/services/" + SERVICE + ".json"
BACKEND = "/usr/local/libexec/ai-cluster/services/deepseek-model-control.py"
TARGETS = frozenset([
    BACKEND, "/etc/ai-cluster/services/deepseek-1214-attention.json",
    "/usr/local/libexec/ai-cluster/cluster-shutdown.py", "/etc/ai-cluster/cluster-power.json",
    "/etc/ai-cluster/engine-control.json", "/etc/sudoers.d/93-sparkdash-deepseek",
    "/var/lib/spark-monitor/sparkdash-launchers/deepseek-1214-attention/start.sh",
    "/var/lib/spark-monitor/sparkdash-launchers/deepseek-1214-attention/stop.sh",
    "/srv/ai-cluster/config/sparkdash/state/llm-launchers.json",
])
INPUTS = TARGETS | {"/usr/local/libexec/ai-cluster/" + n for n in
                    ("engine-control.py", "engine-power.py", "model-control.py")}
LOCKS = [Path("/var/lib/ai-cluster/engine-control") / f"lock-spark{n:02}-gpu0" for n in range(1, 5)]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def file_state(path):
    path = Path(path)
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise RuntimeError("A control input is not a regular file: " + str(path))
    return dict(sha256=sha(path), mode=stat.S_IMODE(st.st_mode), uid=st.st_uid, gid=st.st_gid)


def atomic(path, data, mode, uid, gid):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data); out.flush(); os.fsync(out.fileno())
        os.chown(temporary, uid, gid)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def journal(record):
    record["updated_at"] = time.time()
    atomic(OP / "control-adoption.json", (json.dumps(record, indent=2) + "\n").encode(),
           0o644, os.geteuid(), os.getegid())


def lease(window, recovering=False):
    hold = json.loads(HOLD.read_text())
    if hold.get("holder") != OWNER or hold.get("window_id") != window:
        raise RuntimeError("Another window owns the site")
    if not recovering and (hold.get("boot_id") != Path("/proc/sys/kernel/random/boot_id").read_text().strip() or
                           hold["phase"] in ("recovering", "recovery_failed") or
                           time.monotonic() - hold["beat_monotonic"] >= 900):
        raise RuntimeError("Recovery has priority")


@contextlib.contextmanager
def locks():
    with contextlib.ExitStack() as stack:
        for path in LOCKS:
            file = stack.enter_context(path.open("a"))
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def reject_retired(document):
    """Do not reinstate a retired service through an alias, mode or dashboard row."""
    text = json.dumps(document, sort_keys=True)
    if re.search(r"(?i)(?:deepseek|ds41f)[^\"/]{0,60}?(?<![0-9])(?:1017|1022|1126)(?![0-9])", text):
        raise RuntimeError("Remove retired DeepSeek controls in a separate reviewed migration")


def validate_controls(root):
    """Never save, install or restore an older runtime through this transaction."""
    contents = json.loads((root / POLICY.lstrip("/")).read_bytes())
    reject_retired(contents)
    if (contents.get("schema_version") != 2
            or contents.get("api_port") != 8000
            or contents.get("operator_version") != "attn-writer-project-bf16-rank-order-v1"
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", contents.get("image_id", ""))
            or not re.fullmatch(r"[0-9a-f]{40}", contents.get("revision", ""))
            or set(contents.get("ranks", {})) != {"1", "2", "3", "4"}
            or contents.get("repository_files", {}).get("config/attention-1214.json") != contents["config_sha256"]
            or not re.fullmatch(r"[0-9a-f]{64}", contents["config_sha256"])
            or contents.get("baseline") != "2026-12-14-spark-ds41f-1214"
            or contents.get("cluster_config") != "config/attention-1214.json"
            or contents.get("container") != "ds41f-1214-attention"
            or contents.get("container_profile_path") != "/profiles/ressl-1214-attn-v1.safetensors"
            or contents.get("profile_sha256") != "83ff3364c8f9fdbeb0064339fc6048bc0c91d781e4fb3af80f2e48a82bf0880f"):
        raise RuntimeError("The control journal requires an existing 1214 Attention installation")
    registry = json.loads((root / "etc/ai-cluster/engine-control.json").read_bytes())
    reject_retired(registry)
    launchers = json.loads((root / "srv/ai-cluster/config/sparkdash/state/llm-launchers.json").read_bytes())
    reject_retired(launchers)
    service = registry["services"][SERVICE]
    launcher = "~/sparkdash-launchers/" + SERVICE
    if (service["launcher"]["dir"] != launcher or
            sum(row["dir"] == launcher for row in launchers["launchers"]["spark01"]) != 1):
        raise RuntimeError("The registry and dashboard must point to the same 1214 service")
    if (registry["modes"]["deepseek-1214"]["services"] != [SERVICE]
            or service["backend"]["pinned_files"][POLICY] != sha(root / POLICY.lstrip("/"))
            or service["backend"]["pinned_files"][BACKEND] != sha(root / BACKEND.lstrip("/"))):
        raise RuntimeError("The registry does not pin the 1214 backend and policy")
    for action in ("start", "stop", "probe"):
        if service["backend"][action] != [BACKEND, action]:
            raise RuntimeError("Unexpected service control command")


def prepare(window):
    lease(window)
    if (OP / "control-adoption.json").exists():
        raise RuntimeError("A control adoption journal already exists")
    validate_controls(Path("/"))
    before = {}
    for raw in sorted(INPUTS):
        path = Path(raw)
        before[raw] = file_state(path)
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != before[raw]["sha256"]:
            raise RuntimeError("A control input changed while being captured: " + raw)
        atomic(OP / "controls-input" / raw.lstrip("/"), data, 0o644, os.geteuid(), os.getegid())
        if raw in TARGETS:
            atomic(OP / "controls-backup" / raw.lstrip("/"), data, 0o600, os.geteuid(), os.getegid())
    validate_controls(OP / "controls-backup")
    record = dict(window_id=window, status="prepared", installer_sha256=sha(__file__), before=before)
    journal(record)
    return record


def record_for(window):
    lease(window, recovering=True)
    record = json.loads((OP / "control-adoption.json").read_text())
    if record.get("window_id") != window or record.get("installer_sha256") != sha(__file__):
        raise RuntimeError("Control rollback identity changed")
    if set(record["before"]) != set(INPUTS):
        raise RuntimeError("Unexpected control backup scope")
    if record.get("status") not in {"prepared", "installing", "installed", "rolling_back", "rolled_back"}:
        raise RuntimeError("Unexpected control adoption state")
    return record


def restore(record):
    # Validate the entire transaction before replacing any file. An unknown
    # subsequent edit belongs to its author and must not be overwritten.
    validate_controls(OP / "controls-backup")
    after = record.get("after", {})
    for raw, before in record["before"].items():
        current = file_state(raw)
        allowed = [before]
        if raw in after:
            allowed.append({**before, **after[raw]})
        if current not in allowed:
            raise RuntimeError("Control input changed outside this transaction: " + raw)
        if raw in TARGETS and sha(OP / "controls-backup" / raw.lstrip("/")) != before["sha256"]:
            raise RuntimeError("Control backup changed: " + raw)
    record["status"] = "rolling_back"; journal(record)
    for raw in sorted(TARGETS):
        old = record["before"][raw]
        if file_state(raw) != old:
            atomic(Path(raw), (OP / "controls-backup" / raw.lstrip("/")).read_bytes(),
                   old["mode"], old["uid"], old["gid"])
    if any(file_state(raw) != record["before"][raw] for raw in INPUTS):
        raise RuntimeError("Control rollback did not restore every input")
    record["status"] = "rolled_back"; journal(record)
    return record


def install(window):
    lease(window)
    record = record_for(window)
    if record["status"] != "prepared":
        raise RuntimeError("Control adoption is not prepared")
    stage = OP / "controls-rendered"
    validate_controls(stage)
    manifest = json.loads((stage / "install-manifest.json").read_text())
    if manifest.get("baseline") != "2026-12-14-spark-ds41f-1214":
        raise RuntimeError("Unrecognized control baseline")
    if set(manifest["files"]) != set(TARGETS) or manifest["retire_after_verification"]:
        raise RuntimeError("Unexpected control installation scope")
    revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    if json.loads((stage / POLICY.lstrip("/")).read_bytes())["revision"] != revision:
        raise RuntimeError("The staged policy belongs to a different checkout")
    if revision != manifest["revision"] or subprocess.check_output(["git", "-C", str(ROOT), "status", "--porcelain"]):
        raise RuntimeError("Publish and synchronize the exact control source first")
    for raw, before in record["before"].items():
        if file_state(raw) != before:
            raise RuntimeError("A captured host input changed: " + raw)
    for raw, entry in manifest["files"].items():
        if set(entry) != {"sha256", "mode"} or entry["mode"] not in (0o644, 0o755, 0o440):
            raise RuntimeError("Unexpected rendered control metadata: " + raw)
        if sha(stage / raw.lstrip("/")) != entry["sha256"]:
            raise RuntimeError("A rendered control file changed: " + raw)
    subprocess.run(["/usr/sbin/visudo", "-cf", str(stage / "etc/sudoers.d/93-sparkdash-deepseek")], check=True)
    lease(window)
    record.update(status="installing", revision=revision, baseline=manifest["baseline"], after=manifest["files"])
    journal(record)
    try:
        for raw, entry in sorted(manifest["files"].items()):
            old = record["before"][raw]
            atomic(Path(raw), (stage / raw.lstrip("/")).read_bytes(), entry["mode"], old["uid"], old["gid"])
        if any(file_state(raw) != {**record["before"][raw], **entry}
               for raw, entry in manifest["files"].items()):
            raise RuntimeError("Installed control identity differs")
        subprocess.run(["/usr/sbin/visudo", "-c"], check=True)
        # Installation needs root; the fixed service coordinator and its SSH
        # identity deliberately require admin, just as normal registry calls do.
        probe = json.loads(subprocess.check_output(
            ["/usr/bin/sudo", "-n", "-H", "-u", "admin", "--", BACKEND, "probe"],
            text=True, timeout=90))
        if not probe.get("ready") or probe.get("failed"):
            raise RuntimeError("The installed fixed service is not ready")
        record.update(status="installed", probe=probe); journal(record)
    except BaseException:
        restore(record)
        raise
    return record
