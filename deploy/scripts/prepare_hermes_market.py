"""Run as the deployment account on the Hermes host before enabling market mounts."""
import json
import os
from pathlib import Path
import stat
import subprocess


def prepare():
    home = Path.home()
    market = home / "docker_deploy/hermes/market"
    root = home / "data_volume/us-research"
    secret = home / ".config/chaos/us-research/report-store.json"
    if os.getuid()!=1000 or os.getgid()!=1000 or secret.is_symlink() or secret.stat().st_mode & 0o077:
        raise ValueError("Expected private configuration under deployment account")
    payload = secret.read_bytes()
    if json.loads(payload)["bucket"]!="chaos-us-research":
        raise ValueError("Wrong bucket")
    for name in ("reports","sec","agent"):
        path=root/name
        info=path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=1000 or info.st_gid!=1000
                or stat.S_IMODE(info.st_mode) not in (0o700,0o750)):
            raise ValueError("Unexpected archive directory permissions")
    for path in (market,market/"control"):
        path.mkdir(mode=0o750,exist_ok=True)
        if path.is_symlink() or not path.is_dir() or path.stat().st_uid!=1000:
            raise ValueError("Invalid deployment directory")
        path.chmod(0o750)
    # Only the storage adapter can read this copy. Never put credentials into a command or image.
    image=subprocess.check_output(["docker","inspect","hermes","--format","{{.Image}}"],text=True).strip()
    code="""import os,sys
from pathlib import Path
data=sys.stdin.buffer.read()
target=Path('/vault/store.json')
if target.is_symlink():
    raise ValueError('Unexpected link')
if target.exists():
    if target.stat().st_mode & 0o077 or target.read_bytes()!=data:
        raise ValueError('Check US credential rotation before updating')
else:
    with os.fdopen(os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o400),'wb') as f:
        f.write(data)
"""
    try:
        market.chmod(0o770)
        subprocess.run(["docker","run","--rm","--network","none","--user","0:1000",
                        "--read-only","--cap-drop","ALL","--security-opt","no-new-privileges",
                        "--mount","type=bind,src="+str(market)+",dst=/vault",
                        "--entrypoint","/opt/research/.venv/bin/python",image,"-B","-c",code],
                       input=payload,check=True)
    finally:
        market.chmod(0o750)
    for name in ("reports","sec","agent"):
        (root/name).chmod(0o750)
    print("Prepared private market mounts")


if __name__=="__main__":
    prepare()
