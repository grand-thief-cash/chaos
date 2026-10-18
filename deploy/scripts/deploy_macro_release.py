"""Deploy a committed macro release from 142; preserve other staged work.

CHAOS_DEPLOY_PASSWORD is supplied by the operator, never written to Git.
The application host is 72; its mounted configs select PostgreSQL/Redis on 35.
"""

from pathlib import Path
import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import tarfile
import time

import paramiko
import requests
import yaml

ROOT = Path(__file__).resolve().parents[2]
NODE_BIN = "/home/machine/.nvm/versions/node/v18.18.0/bin"
VERSIONS = {"phoenixa": "1.50.0", "artemis": "0.66.0", "aegis": "0.10.0"}


def local(args, cwd=ROOT, env=None):
    subprocess.run(args, cwd=cwd, env=env, check=True)


def build(commit):
    destination = (
        ROOT
        / "logs"
        / ("macro-release-" + commit[:12] + "-" + time.strftime("%Y%m%d-%H%M%S"))
    )
    destination.mkdir(mode=0o700)
    source = destination / "source"
    source.mkdir()
    archive = destination / "source.tar"
    with archive.open("wb") as out:
        subprocess.run(
            ["git", "archive", commit, "app"], cwd=ROOT, stdout=out, check=True
        )
    with tarfile.open(archive) as bundle:
        for item in bundle.getmembers():
            if not (source / item.name).resolve().is_relative_to(source.resolve()):
                raise RuntimeError("Invalid archive path")
        bundle.extractall(source)
    python_env = {
        **os.environ,
        "PYTHONPATH": ":".join(
            str(source / ("app/projects/" + n)) for n in ["aegis", "artemis"]
        ),
    }
    local(
        [
            str(ROOT / "venv/bin/python"),
            "-m",
            "pytest",
            "app/projects/aegis/tests",
            "app/projects/artemis/tests/test_macro_sources.py",
            "app/projects/artemis/tests/test_risk_data_tasks.py",
            "-q",
        ],
        source,
        python_env,
    )
    go_env = {**os.environ, "CGO_ENABLED": "0", "GOTOOLCHAIN": "local"}
    go_root = source / "app/projects/phoenixA"
    # This repository intentionally excludes module metadata/vendor. Snapshot the
    # tested build dependencies separately from committed application code.
    dependency_root = ROOT / "app/projects/phoenixA"
    dependency_hashes = {}
    for name in ("go.mod", "go.sum"):
        if (
            name == "go.mod"
            and (go_root / name).exists()
            and (go_root / name).read_bytes() != (dependency_root / name).read_bytes()
        ):
            raise RuntimeError(
                "Working module specification differs from committed go.mod"
            )
        shutil.copy2(dependency_root / name, go_root / name)
        dependency_hashes[name] = hashlib.sha256(
            (go_root / name).read_bytes()
        ).hexdigest()
    shutil.copytree(dependency_root / "vendor", go_root / "vendor")
    tree_digest = hashlib.sha256()
    for dependency in sorted((go_root / "vendor").rglob("*")):
        if dependency.is_file():
            tree_digest.update(str(dependency.relative_to(go_root)).encode())
            tree_digest.update(dependency.read_bytes())
    dependency_hashes["vendor"] = tree_digest.hexdigest()
    (destination / "dependency-hashes.json").write_text(
        json.dumps(dependency_hashes, indent=2)
    )
    go_env["GOFLAGS"] = "-mod=vendor"
    local(["/usr/local/go/bin/go", "test", "./..."], go_root, go_env)
    binary = destination / "phoenixa"
    local(
        [
            "/usr/local/go/bin/go",
            "build",
            "-buildvcs=false",
            "-o",
            str(binary),
            "./cmd",
        ],
        go_root,
        go_env,
    )
    frontend = source / "app/projects/cthulhu"
    (frontend / "node_modules").symlink_to(
        ROOT / "app/projects/cthulhu/node_modules", target_is_directory=True
    )
    node_env = {**os.environ, "PATH": NODE_BIN + ":/usr/local/bin:/usr/bin:/bin"}
    local(["npm", "run", "build:prod"], frontend, node_env)
    payload = destination / "payload"
    payload.mkdir()
    shutil.copy2(binary, payload / "phoenixa")
    shutil.copytree(go_root / "migrations", payload / "migrations")
    shutil.copytree(
        source / "app/projects/artemis/artemis",
        payload / "artemis",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copy2(
        source / "app/projects/artemis/config/task.yaml", payload / "task.yaml"
    )
    shutil.copytree(
        source / "app/projects/aegis/aegis",
        payload / "aegis",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copy2(
        source / "app/projects/aegis/config/config.yaml", payload / "aegis-config.yaml"
    )
    shutil.copytree(frontend / "dist/cthulhu/browser", payload / "browser")
    frontend_hash = hashlib.sha256(
        (payload / "browser/index.html").read_bytes()
    ).hexdigest()
    for service, base, instructions in [
        (
            "phoenixa",
            "phoenixa:v1.49.4",
            "COPY phoenixa /app/phoenixa\nCOPY migrations /app/migrations\n",
        ),
        (
            "artemis",
            "artemis:v0.65.0",
            "COPY artemis /app/artemis\nCOPY task.yaml /app/config/task.yaml\n",
        ),
        (
            "aegis",
            "artemis:v0.65.0",
            'COPY aegis /app/aegis\nCOPY aegis-config.yaml /app/aegis-config.yaml\nHEALTHCHECK --interval=30s CMD python -c "import urllib.request; urllib.request.urlopen(\'http://127.0.0.1:8087/health\')"\nCMD ["python","-m","aegis.main","-c","/app/aegis-config.yaml","-e","production"]\n',
        ),
    ]:
        (payload / ("Dockerfile." + service)).write_text(
            f'FROM {base}\nLABEL org.opencontainers.image.revision="{commit}"\n'
            + instructions
        )
    package = destination / "payload.tar.gz"
    with tarfile.open(package, "w:gz") as bundle:
        for path in payload.iterdir():
            bundle.add(path, arcname=path.name)
    print("BUILD_COMPLETE", commit, frontend_hash, flush=True)
    return destination, package, frontend_hash


class Remote:
    def __init__(self, password):
        self.password = password
        self.ssh = paramiko.SSHClient()
        self.ssh.load_system_host_keys()
        self.ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.ssh.connect(
            "192.168.31.72", username="machine", password=password, timeout=15
        )
        self.sftp = self.ssh.open_sftp()

    def shell(self, command):
        _, stdout, stderr = self.ssh.exec_command(command, timeout=900)
        output = stdout.read().decode()
        error = stderr.read().decode()
        status = stdout.channel.recv_exit_status()
        stdout.channel.close()
        if status:
            raise RuntimeError(
                (command + "\n" + error[-1600:] + output[-1600:]).replace(
                    self.password, "<redacted>"
                )
            )
        return output

    def run(self, args):
        return self.shell(shlex.join([str(x) for x in args]))

    def write(self, path, content, mode=0o600):
        with self.sftp.open(path, "w") as stream:
            stream.write(content)
        self.sftp.chmod(path, mode)

    def read(self, path):
        with self.sftp.open(path) as stream:
            return stream.read().decode()

    def inspect(self, name):
        return json.loads(self.run(["docker", "inspect", name]))[0]


def wait_api(port, path, duration=50):
    deadline = time.monotonic() + duration
    while time.monotonic() < deadline:
        try:
            response = requests.get(f"http://192.168.31.72:{port}{path}", timeout=3)
            if response.status_code == 200:
                return response.json()
        except requests.RequestException:
            pass
        time.sleep(1)
    raise RuntimeError(f"Service not ready: {port}{path}")


def deploy(commit, destination, package, frontend_hash, password):
    host = Remote(password)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = "/home/machine/docker_deploy/macro-risk-" + stamp
    host.run(["mkdir", "-m", "700", folder])
    baseline = {n: host.inspect(n) for n in ["phoenixa", "artemis"]}
    host.write(folder + "/baseline.json", json.dumps(baseline))
    plans = {}
    for name, state in baseline.items():
        labels = state["Config"]["Labels"]
        original = labels["com.docker.compose.project.config_files"]
        if "," in original:
            raise RuntimeError("Multiple compose files require explicit review")
        project = labels["com.docker.compose.project"]
        working = labels["com.docker.compose.project.working_dir"]
        service = labels["com.docker.compose.service"]
        text = host.read(original)
        host.write(folder + "/" + name + "-original.yaml", text)
        configuration = yaml.safe_load(text)
        runtime_env = dict(
            value.split("=", 1) for value in state["Config"]["Env"] if "=" in value
        )
        if name == "artemis":
            runtime_env["ARTEMIS_REDIS_PASSWORD"] = (
                runtime_env.get("ARTEMIS_REDIS_PASSWORD") or password
            )
        configuration["services"][service]["environment"] = runtime_env
        configuration["services"][service]["image"] = f"{name}:v{VERSIONS[name]}"
        filename = folder + "/" + name + ".yaml"
        host.write(filename, yaml.safe_dump(configuration, sort_keys=False))
        args = [
            "docker",
            "compose",
            "-p",
            project,
            "--project-directory",
            working,
            "-f",
            filename,
        ]
        resolved = json.loads(host.run(args + ["config", "--format", "json"]))
        mounts = {
            v["target"]: v.get("source")
            for v in resolved["services"][service].get("volumes", [])
        }
        for mount in state["Mounts"]:
            if (
                mount["Type"] == "bind"
                and mounts.get(mount["Destination"]) != mount["Source"]
            ):
                raise RuntimeError(
                    "Compose mount changed: " + name + mount["Destination"]
                )
        plans[name] = dict(args=args, service=service, original=original)
    # No active downloader is interrupted during replacement.
    active = requests.get(
        "http://192.168.31.72:8082/api/v1/runs/active?limit=200", timeout=10
    ).json()["items"]
    if any(
        x["status"] in ("RUNNING", "DISPATCHING", "WAIT_CALLBACK")
        and not x.get("end_time")
        for x in active
    ):
        raise RuntimeError("Download still active; retry deployment after it finishes")
    host.sftp.put(str(package), folder + "/payload.tar.gz")
    host.run(["tar", "-xzf", folder + "/payload.tar.gz", "-C", folder])
    for name in VERSIONS:
        print("BUILD_IMAGE", name, flush=True)
        host.run(
            [
                "docker",
                "build",
                "-f",
                folder + "/Dockerfile." + name,
                "-t",
                f"{name}:v{VERSIONS[name]}",
                folder,
            ]
        )
    # Keep the private config byte-for-byte except the service's Redis DB number.
    config = "/home/machine/data_volume/artemis/config/config.yaml"
    original_config = host.read(config)
    host.write(folder + "/artemis-production-config.backup", original_config)
    lines = original_config.splitlines(keepends=True)
    inside = False
    changed = False
    import re

    for index, line in enumerate(lines):
        if line.startswith("redis:"):
            inside = True
        elif inside and line.strip() and not line.startswith((" ", "#")):
            inside = False
        if inside and line.strip().startswith("db:"):
            lines[index] = re.sub(r"^(\s*db:\s*)\d+", r"\g<1>3", line)
            changed = True
    if not changed:
        raise RuntimeError("Production Redis block not found")
    task_path = "/home/machine/data_volume/artemis/config/task.yaml"
    task_original = host.read(task_path)
    host.write(folder + "/artemis-task-config.backup", task_original)
    task_new = task_original
    if "  MACRO_RISK_REFRESH:" not in task_new:
        task_new = re.sub(
            r"^tasks:\r?\n",
            "tasks:\n  MACRO_RISK_REFRESH:\n    variants:\n      - match: {}\n        config:\n          scope: quotes\n",
            task_new,
            count=1,
            flags=re.M,
        )
    if "  MACRO_RISK_REFRESH:" not in task_new:
        raise RuntimeError("Task configuration root not found")
    rolled = []
    frontend_backup = (
        "/home/machine/data_volume/nginx/html/browser.backup-macro-" + stamp
    )
    active_frontend = "/home/machine/data_volume/nginx/html/browser"
    aegis_started = False
    frontend_switched = False
    paused = []
    task_api = "http://192.168.31.72:8082/api/v1/tasks"
    try:
        # Briefly pause new dispatches; running work is allowed to finish, never canceled.
        tasks = requests.get(task_api + "/?limit=200", timeout=10).json()["items"]
        for task in tasks:
            if task["target_service"] == "artemis" and task["status"] == "ENABLED":
                response = requests.patch(
                    f'{task_api}/{task["id"]}/disable', timeout=10
                )
                response.raise_for_status()
                paused.append(task["id"])
        host.write(folder + "/paused-task-ids.json", json.dumps(paused))
        print("DISPATCH_PAUSED", len(paused), flush=True)
        deadline = time.monotonic() + 60
        while True:
            active = requests.get(
                "http://192.168.31.72:8082/api/v1/runs/active?limit=200", timeout=10
            ).json()["items"]
            if not any(
                x["status"] in ("RUNNING", "DISPATCHING", "WAIT_CALLBACK")
                and not x.get("end_time")
                for x in active
            ):
                break
            if time.monotonic() > deadline:
                raise RuntimeError(
                    "Active work has not drained; no service was replaced"
                )
            time.sleep(2)
        host.write(config, "".join(lines))
        host.write(task_path, task_new)
        for name, port, path in [
            ("phoenixa", 8085, "/api/v2/macro-risk/observations"),
            ("artemis", 8084, "/openapi.json"),
        ]:
            print("DEPLOY_SERVICE", name, flush=True)
            plan = plans[name]
            rolled.append(name)
            host.run(
                plan["args"] + ["up", "-d", "--no-deps", "--no-build", plan["service"]]
            )
            wait_api(port, path)
        # Aegis is newly introduced in production; do not replace an unrelated listener/container.
        names = host.run(["docker", "ps", "-a", "--format", "{{.Names}}"]).splitlines()
        if "aegis" in names:
            raise RuntimeError(
                "An existing Aegis container requires explicit upgrade review"
            )
        aegis_started = True
        host.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                "aegis",
                "--network",
                "host",
                "--restart",
                "unless-stopped",
                "--memory",
                "512m",
                "-e",
                "AEGIS_MACRO_ENABLED=true",
                "-e",
                "AEGIS_MACRO_PHOENIXA_URL=http://127.0.0.1:8085",
                f'aegis:v{VERSIONS["aegis"]}',
            ]
        )
        wait_api(8087, "/health")
        from configure_macro_risk_tasks import configure

        configure("192.168.31.72", trigger=True)
        deadline = time.monotonic() + 180
        while True:
            result = wait_api(8087, "/api/v1/risk/macro/overview", duration=5)
            if len(result.get("factors", [])) == 3 and all(
                x["value"] is not None for x in result["factors"]
            ):
                break
            if time.monotonic() > deadline:
                raise RuntimeError("Production macro inputs did not initialize")
            time.sleep(2)
        print(
            "PRODUCTION_DATA_VERIFIED",
            [(f["code"], f["value"]) for f in result["factors"]],
            flush=True,
        )
        # Keep old hashed bundles for already-open tabs; swap only the application's directory.
        host.shell(
            "cp -n "
            + shlex.quote(active_frontend)
            + "/*.js "
            + shlex.quote(folder + "/browser/")
            + " 2>/dev/null || true"
        )
        host.run(["mv", active_frontend, frontend_backup])
        frontend_switched = True
        host.run(["mv", folder + "/browser", active_frontend])
        actual = host.run(
            [
                "docker",
                "exec",
                "nginx",
                "sha256sum",
                "/usr/share/nginx/html/browser/index.html",
            ]
        ).split()[0]
        if actual != frontend_hash:
            raise RuntimeError("Nginx frontend hash mismatch")
        host.run(["docker", "exec", "nginx", "nginx", "-t"])
        configure("192.168.31.72", enable=True)
        state = dict(
            commit=commit,
            deployed_at=stamp,
            app_host="192.168.31.72",
            data_host="192.168.31.35",
            images={n: f"{n}:v{v}" for n, v in VERSIONS.items()},
            backups=folder,
            frontend_backup=frontend_backup,
            frontend_sha256=frontend_hash,
        )
        (destination / "deployment.json").write_text(json.dumps(state, indent=2))
        print("DEPLOYED", json.dumps(state), flush=True)
        return state
    except Exception:
        print("ROLLBACK_STARTED", flush=True)
        if frontend_switched:
            host.shell(
                "if test -d "
                + shlex.quote(active_frontend)
                + "; then mv "
                + shlex.quote(active_frontend)
                + " "
                + shlex.quote(active_frontend + ".failed-" + stamp)
                + "; fi"
            )
            host.run(["mv", frontend_backup, active_frontend])
        if aegis_started:
            names = host.run(
                ["docker", "ps", "-a", "--format", "{{.Names}}"]
            ).splitlines()
            if (
                "aegis" in names
                and host.inspect("aegis")["Config"]["Labels"].get(
                    "org.opencontainers.image.revision"
                )
                == commit
            ):
                host.run(["docker", "rm", "-f", "aegis"])
        host.write(config, original_config)
        host.write(task_path, task_original)
        for name in reversed(rolled):
            plan = plans[name]
            args = plan["args"][:-1] + [plan["original"]]
            host.run(args + ["up", "-d", "--no-deps", "--no-build", plan["service"]])
        print("ROLLBACK_COMPLETE", flush=True)
        raise
    finally:
        resume_errors = []
        for identity in paused:
            try:
                response = requests.patch(f"{task_api}/{identity}/enable", timeout=10)
                response.raise_for_status()
            except Exception:
                resume_errors.append(identity)
        if paused:
            print("DISPATCH_RESUMED", len(paused) - len(resume_errors), flush=True)
        host.sftp.close()
        host.ssh.close()
        if resume_errors:
            raise RuntimeError("Task resumption needs retry: " + str(resume_errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", required=True)
    parser.add_argument("--deploy", action="store_true")
    args = parser.parse_args()
    commit = subprocess.check_output(
        ["git", "rev-parse", args.commit], cwd=ROOT, text=True
    ).strip()
    location, package, frontend_hash = build(commit)
    if args.deploy:
        deploy(
            commit,
            location,
            package,
            frontend_hash,
            os.environ["CHAOS_DEPLOY_PASSWORD"],
        )
