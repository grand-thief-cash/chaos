#!/usr/bin/env python3
"""Prepare and deploy the isolated Hermes research service from the 142 checkout.

Passwords and provider keys never enter build arguments. Host keys are verified.
Only the new Hermes service is recreated; other services retain their containers.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import tarfile
import time

import paramiko
import yaml

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = "/home/machine/docker_deploy/hermes"
DATA = "/home/machine/data_volume/hermes"
REVISION = "cf4f3a7396814ffcaef69d9af09f7cfdade3ddbe"
RUNTIME_IMAGE = "hermes-runtime:" + REVISION[:12]


def credentials():
    values = {}
    for node in ast.parse((ROOT / "deploy/scripts/deploy_artemis.py").read_text()).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {"REMOTE_HOST", "REMOTE_USER", "REMOTE_PASS"}:
                    values[target.id] = ast.literal_eval(node.value)
    return values["REMOTE_USER"], os.environ.get("CHAOS_DEPLOY_PASSWORD", values["REMOTE_PASS"])


class Remote:
    def __init__(self, host):
        user, password = credentials()
        self.ssh = paramiko.SSHClient()
        self.ssh.load_system_host_keys()
        self.ssh.set_missing_host_key_policy(paramiko.RejectPolicy())
        self.ssh.connect(host, username=user, password=password, timeout=15, allow_agent=False, look_for_keys=False)
        self.sftp = self.ssh.open_sftp()

    def command(self, args, timeout=60):
        _, out, err = self.ssh.exec_command(shlex.join(str(arg) for arg in args), timeout=timeout)
        stdout, stderr = out.read().decode(), err.read().decode()
        if out.channel.recv_exit_status():
            raise RuntimeError(stderr[-2000:] or stdout[-2000:])
        return stdout

    def read(self, path):
        with self.sftp.open(path) as stream:
            return stream.read().decode()

    def write(self, path, data, mode=0o600):
        with self.sftp.open(path, "w") as stream:
            stream.write(data)
        self.sftp.chmod(path, mode)

    def close(self):
        self.sftp.close()
        self.ssh.close()


def source_digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def start_build(remote, folder, image, log, proxy):
    args = ["docker", "build", "--build-arg", "HTTP_PROXY=" + proxy,
            "--build-arg", "HTTPS_PROXY=" + proxy, "-t", image, folder]
    program = "import subprocess,json; log=open(%r,'wb'); p=subprocess.Popen(%r,stdout=log,stderr=subprocess.STDOUT,start_new_session=True); print(json.dumps({'pid':p.pid,'image':%r,'log':%r}))" % (log, args, image, log)
    return json.loads(remote.command(["python3", "-c", program]))


def prepare_runtime(remote, archive, proxy):
    folder = DEPLOY + "/runtime-build"
    remote.command(["mkdir", "-p", folder + "/source"])
    with tarfile.open(archive) as bundle:
        if bundle.pax_headers.get("comment") != REVISION:
            raise ValueError("Hermes archive commit does not match pinned revision")
        pyproject = bundle.extractfile("pyproject.toml")
        if pyproject is None:
            raise ValueError("not a Hermes source archive")
    remote.sftp.put(str(archive), folder + "/source.tar.gz")
    remote.command(["tar", "-xzf", folder + "/source.tar.gz", "-C", folder + "/source"], timeout=120)
    remote.command(["rm", folder + "/source.tar.gz"])
    for name, destination in (("Dockerfile-hermes-runtime", "Dockerfile"), ("assemble_hermes.py", "assemble_hermes.py")):
        remote.sftp.put(str(ROOT / "deploy/docker/dockerfile" / name), folder + "/" + destination)
    remote.write(DEPLOY + "/runtime-source.json", json.dumps({"revision": REVISION, "archive_sha256": source_digest(archive)}, indent=2) + "\n")
    return start_build(remote, folder, RUNTIME_IMAGE, DEPLOY + "/runtime-build.log", proxy)


def prepare_app(remote, proxy):
    project = ROOT / "app/projects/hermes_research"
    files = [project / "requirements.txt", project / "requirements.lock", *sorted((project / "hermes_research").glob("*.py"))]
    fingerprint = hashlib.sha256()
    package = io.BytesIO()
    with tarfile.open(fileobj=package, mode="w:gz") as bundle:
        for path in files:
            relative = path.relative_to(project).as_posix()
            content = path.read_bytes()
            fingerprint.update(relative.encode() + content)
            bundle.add(path, arcname="app/" + relative)
        dockerfile = ROOT / "deploy/docker/dockerfile/Dockerfile-hermes"
        fingerprint.update(dockerfile.read_bytes())
        bundle.add(dockerfile, arcname="Dockerfile")
    module = ast.parse((project / "hermes_research/__init__.py").read_text())
    version = next((ast.literal_eval(node.value) for node in module.body
                    if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets)), None)
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("application __version__ must be an explicit semantic version")
    image = "hermes-research:v" + version + "-" + fingerprint.hexdigest()[:12]
    folder = DEPLOY + "/app-build-" + fingerprint.hexdigest()[:12]
    remote.command(["mkdir", "-p", folder])
    remote.write(folder + "/app.tar.gz", package.getvalue())
    remote.command(["tar", "-xzf", folder + "/app.tar.gz", "-C", folder])
    result = start_build(remote, folder, image, folder + "/build.log", proxy)
    remote.write(DEPLOY + "/app-build.json", json.dumps(result, indent=2) + "\n")
    return result



def enforce_research_model(hermes, model):
    # This pinned Hermes revision's config_defaults.py defines these 19 aux routes.
    tasks = ("vision", "compression", "skills_hub", "approval", "review", "mcp",
             "title_generation", "memory_query_rewrite", "tts_audio_tags", "voice_chat",
             "triage_specifier", "kanban_decomposer", "profile_describer", "goal_judge",
             "curator", "monitor", "background_review", "moa_reference", "moa_aggregator")
    auxiliary = hermes.setdefault("auxiliary", {})
    auxiliary.update(free_only=True, openrouter_model=model)
    for task in tasks:
        auxiliary.setdefault(task, {}).update(provider="openrouter", model=model,
                                               fallback_chain=[], prefer_fast_model=False)
    auxiliary["title_generation"].update(enabled=False, model_upgrade_enabled=False)
    auxiliary["background_review"]["enabled"] = False
    hermes["fallback_providers"] = []
    hermes["fallback_model"] = []
    return hermes



def enforce_research_execution(hermes):
    # Operator-owned standing grants in this container's dedicated HERMES_HOME.
    approvals = hermes.setdefault("approvals", {})
    approvals["mode"] = "smart"
    approvals["single_query_mode"] = "deny"
    approvals.setdefault("cron_mode", "deny")
    approvals.setdefault("unattended_mode", "deny")
    approvals.setdefault("deny", [])
    patterns = hermes.setdefault("command_allowlist", [])
    for pattern in ("script execution via heredoc", "script execution via -e/-c flag"):
        if pattern not in patterns:
            patterns.append(pattern)
    return hermes


def provision(remote, key_file, proxy):
    artemis = yaml.safe_load(remote.read("/home/machine/data_volume/artemis/config/config.yaml"))
    remote.command(["mkdir", "-p", DATA + "/home", DATA + "/research", DATA + "/state"])
    remote.command(["chmod", "700", DATA])
    try:
        config = json.loads(remote.read(DATA + "/config.json"))
    except FileNotFoundError:
        config = {
            "minio": dict(artemis["minio"], bucket=artemis["minio_business"]["bucket"]),
            "manifest_key": "agent_research/prompt/v1/manifest.json",
            "db_path": "/var/lib/hermes-research/research.sqlite3", "workspace": "/data/research",
            "hermes_command": ["hermes"], "model": "nvidia/nemotron-3.5-super-vl:free",
            "api_token": secrets.token_urlsafe(36), "cronjob_base_url": "http://cronjob:8082",
            "max_attempts": 2, "item_timeout_seconds": 2400, "retry_seconds": 30,
            "max_steps": 60, "verify_source_urls": True,
        }
        remote.write(DATA + "/config.json", json.dumps(config, ensure_ascii=False, indent=2) + "\n")
    # The managed installation receives only its selected research connector from Leto.
    projection = "/home/machine/data_volume/hermes-workbench/scheduled-research/connection.json"
    try:
        remote.read(projection)
        managed = True
    except FileNotFoundError:
        managed = False
    no_proxy = "localhost,127.0.0.1,hermes,cronjob,minio-server,192.168.31.72,192.168.31.142,192.168.31.35,192.168.31.0/24"
    values = {"HTTP_PROXY": proxy, "HTTPS_PROXY": proxy, "NO_PROXY": no_proxy}
    if not managed:
        keys = dict(line.split("=", 1) for line in Path(key_file).read_text().splitlines() if "=" in line)
        key = keys["OPENROUTER_API_KEY"]
        if not key.startswith("sk-or-") or any(c in key for c in "\r\n"):
            raise ValueError("invalid OpenRouter credential file")
        values["OPENROUTER_API_KEY"] = key
    remote.write(DATA + "/runtime.env", "".join(f"{name}={value}\n" for name, value in values.items()))
    if managed:
        return {"config": DATA + "/config.json", "bucket": config["minio"]["bucket"], "model_source": "leto"}
    hermes = {"model": {"default": config["model"], "provider": "openrouter", "base_url": "https://openrouter.ai/api/v1"},
              "agent": {"max_turns": config["max_steps"], "run_budget_seconds": config["item_timeout_seconds"] - 60},
              "terminal": {"backend": "local", "cwd": "."}, "display": {"interface": "cli"},
              "web": {"keyless_fallback": True, "search_backend": "ddgs", "extract_backend": "firecrawl", "extract_timeout": 90, "extract_char_limit": 18000}}
    try:
        previous_hermes = yaml.safe_load(remote.read(DATA + "/home/config.yaml")) or {}
    except FileNotFoundError:
        previous_hermes = {}
    for section, defaults in hermes.items():
        if isinstance(defaults, dict) and isinstance(previous_hermes.get(section), dict):
            previous_hermes[section].update(defaults)
        else:
            previous_hermes[section] = defaults
    hermes = enforce_research_execution(enforce_research_model(previous_hermes, config["model"]))
    remote.write(DATA + "/home/config.yaml", yaml.safe_dump(hermes, allow_unicode=True))
    return {"config": DATA + "/config.json", "bucket": config["minio"]["bucket"], "model": config["model"]}


def stage_unified_runtime(remote, release):
    remote.command(["mkdir", "-p", release + "/workbench", release + "/research"])
    for local_dir, target in (
        (ROOT / "app/projects/hermes_workbench", "workbench"),
        (ROOT / "app/projects/hermes_research/hermes_research", "research"),
    ):
        for path in local_dir.glob("*.py"):
            if not path.name.startswith(("test_", "smoke_")):
                remote.write(f"{release}/{target}/{path.name}", path.read_text(), mode=0o644)
    manifest = ROOT / "deploy/docker/docker-compose/hermes-capabilities.json"
    remote.write(release + "/workbench/" + manifest.name, manifest.read_text(), mode=0o644)


def render_unified_compose(image, release, operator_env, *, market=False):
    template = (ROOT / "deploy/docker/docker-compose/hermes.yaml").read_text()
    values = {"HERMES_IMAGE": image, "HERMES_SOURCE_DIR": release, "HERMES_OPERATOR_ENV": operator_env}
    rendered = re.sub(r"\$\{(HERMES_[A-Z_]+):\?[^}]*\}", lambda match: values[match[1]], template)
    if not market:
        return rendered
    # Preserve the existing image, runtime networks, credentials and workbench entrypoint.
    document = yaml.safe_load(rendered)
    service = document["services"]["hermes"]
    service["user"] = "0:1000"
    service["cap_add"] = ["SETUID"]
    service["stop_grace_period"] = "120s"
    service["environment"]["HOME"] = "/"
    command = service["command"]
    assert command[1:3] == ["-m","uvicorn"]
    command[2] = "hermes_research.us_io"
    directory = "/home/machine/data_volume/us-research"
    service["volumes"].extend([
        directory+"/reports:/input/reports:ro",
        directory+"/sec:/input/sec:ro",
        directory+"/agent:/state",
        DEPLOY+"/market/control:/run/us-control:ro",
        DEPLOY+"/market/store.json:/run/us-store.json:ro",
    ])
    return yaml.safe_dump(document, allow_unicode=True, sort_keys=False)


def deploy(remote, image):
    remote.command(["docker", "image", "inspect", image, "--format", "{{.Id}}"])
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    snapshot = DEPLOY + "/release-" + stamp
    remote.command(["mkdir", "-p", snapshot])
    baseline = remote.command(["docker", "ps", "--format", "{{.Names}} {{.ID}} {{.Image}}"])
    remote.write(snapshot + "/containers-before.txt", baseline)
    try:
        previous = remote.read(DEPLOY + "/dockers-compose.yml")
        remote.write(snapshot + "/previous-compose.yml", previous)
    except FileNotFoundError:
        pass
    stage_unified_runtime(remote, snapshot)
    operator_env = DEPLOY + "/operator.env"
    remote.read(operator_env)
    enabled = remote.command(["sh", "-c", "if test -f "+DEPLOY+"/market/enabled; then echo yes; fi"]).strip()=="yes"
    compose = render_unified_compose(image, snapshot, operator_env, market=enabled)
    remote.write(DEPLOY + "/dockers-compose.yml", compose, mode=0o644)
    remote.command(["docker", "compose", "-f", DEPLOY + "/dockers-compose.yml", "up", "-d", "--no-build", "hermes"], timeout=120)
    for _ in range(18):
        try:
            result = remote.command(["python3", "-c", "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8090/health/ready',timeout=4).read().decode())"])
            if enabled and json.loads(result).get("us_research",{}).get("state") in (None,"starting","error"):
                raise RuntimeError("US archive is not ready")
            remote.command(["docker", "exec", "nginx", "nginx", "-s", "reload"])
            before = {line.split()[0]: line.split()[1] for line in baseline.splitlines() if line.split()[0] != "hermes"}
            after = remote.command(["docker", "ps", "--format", "{{.Names}} {{.ID}}"])
            current = dict(line.split() for line in after.splitlines())
            if any(current.get(name) != ident for name, ident in before.items()):
                raise RuntimeError("an unrelated container changed identity during deployment")
            report = {"image": image, "health": json.loads(result), "snapshot": snapshot, "unrelated_containers_unchanged": True}
            remote.write(snapshot + "/acceptance.json", json.dumps(report, indent=2) + "\n")
            return report
        except RuntimeError:
            time.sleep(5)
    raise RuntimeError("Hermes readiness did not pass; inspect only the Hermes logs and use previous-compose.yml to restore its former image")



def nginx(remote):
    path = "/home/machine/data_volume/nginx/conf/conf.d/default.conf"
    original = remote.read(path)
    network = json.loads(remote.command(["docker", "inspect", "nginx", "--format", "{{json .NetworkSettings.Networks}} "]))
    if "hermes_runtime" not in network:
        remote.command(["docker", "network", "connect", "hermes_runtime", "nginx"])
    if "location /hermes-api/api/v1/research/" in original:
        remote.command(["docker", "exec", "nginx", "nginx", "-t"])
        remote.command(["docker", "exec", "nginx", "nginx", "-s", "reload"])
        return {"nginx": "existing read-only proxy reloaded for current Hermes address"}
    block = """    # Hermes report reading only; mutation and scheduler endpoints stay internal.
    location /hermes-api/api/v1/research/ {
        limit_except GET { deny all; }
        proxy_pass http://hermes:8090/api/v1/research/;
        proxy_http_version 1.1;
        proxy_read_timeout 30s;
        proxy_set_header Host $host;
        proxy_set_header Authorization "";
    }
    location /hermes-api/ { return 404; }

"""
    if "    location / {" not in original:
        raise ValueError("nginx server location marker missing")
    target = original.replace("    location / {", block + "    location / {", 1)
    backup = DEPLOY + "/nginx-before-hermes.conf"
    stage = DEPLOY + "/nginx-hermes-staged.conf"
    remote.write(backup, original)
    remote.write(stage, target)
    _, password = credentials()

    def install(source):
        args = ["sudo", "-S", "-p", "", "install", "-o", "root", "-g", "root", "-m", "0644", source, path]
        stdin, out, err = remote.ssh.exec_command(shlex.join(args), timeout=30)
        stdin.write(password + "\n")
        stdin.flush()
        if out.channel.recv_exit_status():
            raise RuntimeError("nginx configuration install failed: " + err.read().decode()[-1000:])

    if remote.read(path) != original:
        raise RuntimeError("nginx changed during preparation; retry from current config")
    install(stage)
    try:
        remote.command(["docker", "exec", "nginx", "nginx", "-t"])
        remote.command(["docker", "exec", "nginx", "nginx", "-s", "reload"])
    except Exception:
        install(backup)
        remote.command(["docker", "exec", "nginx", "nginx", "-t"])
        remote.command(["docker", "exec", "nginx", "nginx", "-s", "reload"])
        raise
    return {"nginx": "read-only /hermes-api/api/v1/research/ enabled", "backup": backup}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["runtime", "app", "provision", "deploy", "nginx", "status"])
    parser.add_argument("--host", default="192.168.31.72")
    parser.add_argument("--source-archive", type=Path)
    parser.add_argument("--key-file", type=Path, default=Path.home() / ".config/chaos/hermes-openrouter.env")
    parser.add_argument("--proxy", default="http://192.168.31.170:7890")
    parser.add_argument("--image")
    args = parser.parse_args()
    remote = Remote(args.host)
    try:
        if args.mode == "runtime":
            if args.source_archive is None:
                parser.error("runtime requires --source-archive")
            result = prepare_runtime(remote, args.source_archive, args.proxy)
        elif args.mode == "app":
            result = prepare_app(remote, args.proxy)
        elif args.mode == "provision":
            result = provision(remote, args.key_file, args.proxy)
        elif args.mode == "nginx":
            result = nginx(remote)
        elif args.mode == "deploy":
            image = args.image or json.loads(remote.read(DEPLOY + "/app-build.json"))["image"]
            result = deploy(remote, image)
        else:
            result = {"runtime_log": remote.command(["tail", "-20", DEPLOY + "/runtime-build.log"]),
                      "images": remote.command(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}", "hermes*"])}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        remote.close()


if __name__ == "__main__":
    main()
