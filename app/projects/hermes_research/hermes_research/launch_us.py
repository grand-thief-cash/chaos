"""Launch the optional local consumer beside the sealed US trial. No ingress ports."""
import argparse
import json
from pathlib import Path
import subprocess


def options(code, state, root, secret, image):
    def mount(source, target, readonly=True):
        return ["--mount","type=bind,src="+str(source)+",dst="+target+(",readonly" if readonly else "")]
    return ["docker","run","-d","--init","--name","chaos-us-research","--restart","unless-stopped",
            "--read-only","--cap-drop","ALL","--cap-add","DAC_OVERRIDE","--user","0:0",
            "--security-opt","no-new-privileges","--memory","1200m","--cpus","1.25","--pids-limit","180",
            "--tmpfs","/tmp:rw,noexec,nosuid,size=300m","--log-opt","max-size=5m","--log-opt","max-file=3",
            "-e","PYTHONPATH=/src","-e","PYTHONDONTWRITEBYTECODE=1","-e","HOME=/tmp","-e","NO_PROXY=*",
            *mount(code,"/src"),*mount(root/"reports","/input/reports"),*mount(root/"sec","/input/sec"),
            *mount(secret,"/run/us-store.json"),*mount(state,"/state",False),
            "--health-cmd",'/opt/research/.venv/bin/python -c "import json,time; h=json.load(open(\'/state/health.json\')); assert time.time()-h[\'at\']<240 and not h[\'failed\']"',
            "--health-interval=60s","--health-start-period=240s","--health-timeout=10s",
            "-w","/src","--entrypoint","/opt/research/.venv/bin/python",image,"-B","-m","hermes_research.us_follow"]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,required=True)
    parser.add_argument("--secret",type=Path,required=True)
    args=parser.parse_args()
    if not args.root.is_absolute() or not args.secret.is_absolute() or args.secret.stat().st_mode & 0o077:
        raise ValueError("Expected absolute local paths and private configuration")
    if json.loads(args.secret.read_text())["bucket"] != "chaos-us-research":
        raise ValueError("Wrong bucket")
    image=subprocess.check_output(["docker","inspect","hermes","--format","{{.Image}}"],text=True).strip()
    state=args.root/"agent"
    state.mkdir(mode=0o700,exist_ok=True)
    if state.is_symlink() or state.stat().st_mode & 0o077:
        raise ValueError("Private state directory required")
    code=Path(__file__).resolve().parent.parent
    subprocess.run(options(code,state,args.root,args.secret,image),check=True)


if __name__=="__main__":
    main()
