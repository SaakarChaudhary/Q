"""Build or install the standalone Q goal worker. No SSH, credentials or live dispatch."""
import argparse,hashlib,json,os,re,runpy,shutil,sys,tempfile,time,zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
PLUGIN=ROOT/"hermes/plugins/jarvis-work"
release=runpy.run_path(str(ROOT/"test/q_release.py"))
RUNTIME=release["runtime"]
TESTS=release["fixtures"]
os.umask(0o077)


def files():
    for n in (*RUNTIME,"__init__","sources","office_engine"):
        yield PLUGIN/(n+".py")
    for n in ("behavior.md","plugin.yaml","Browser.Dockerfile","office-requirements.txt",
              "jarvis-work.service","jarvis-work.timer","jarvis-events.service","jarvis-events.timer"):
        yield PLUGIN/n
    for n in (*TESTS,"q_release","jarvis_work_audit","q_browser","q_receipts","q_benchmark","q_portal","q_browser_flow","q_ten_forms"):
        yield ROOT/"test"/(n+".py")
    yield Path(__file__)
    for name in ("README.md","LICENSE","THIRD_PARTY.md","CONTRIBUTING.md","SECURITY.md",
                 "requirements.txt","requirements-browser.txt",".gitignore",".gitattributes",
                 "examples/demo.py","test/install_check.py","docs/INSTALL.md","docs/INSTALL-AI.md","docs/ARCHITECTURE.md","docs/Q.svg","docs/Q-upright-white.gif","docs/Q-upright-black.gif",
                 ".github/workflows/checks.yml"):
        yield ROOT/name


def build(path):
    entries={}
    for p in files():
        if not p.is_file() or p.resolve()!=p:raise ValueError(p.name)
        data=p.read_bytes()
        if p.suffix=='.py':compile(data,str(p),'exec')
        entries[str(p.relative_to(ROOT))]=data
    with zipfile.ZipFile(path,"w",zipfile.ZIP_DEFLATED) as out:
        for name,data in sorted(entries.items()):
            entry=zipfile.ZipInfo("Q/"+name)
            entry.compress_type=zipfile.ZIP_DEFLATED
            entry.external_attr=0o100644<<16
            out.writestr(entry,data)
    print(len(entries),"files",hashlib.sha256(path.read_bytes()).hexdigest())


def install(home,owner):
    import yaml
    if not re.fullmatch("[1-9][0-9]{0,19}",owner):raise ValueError("Supply the private owner chat ID")
    h=home/".hermes"
    q=h/"profiles/q"
    target=h/"jarvis-work"
    plugin=q/"plugins/jarvis-work"
    units=home/".config/systemd/user"
    def read(p):
        if p.is_symlink() or p.resolve()!=p:
            raise ValueError("Refusing a symlink in the install path")
        return p.read_text() if p.exists() else ""
    if target.exists() and any(target.iterdir()) and not (target/"portable").is_file():
        raise ValueError("Unmanaged runtime present. Use a dedicated account.")
    cfg=yaml.safe_load(read(q/"config.yaml")) or {}
    for names in (cfg.setdefault("plugins",{}).setdefault("enabled",[]),
                  cfg.setdefault("platform_toolsets",{}).setdefault("telegram",[])):
        if "jarvis-work" not in names:names.append("jarvis-work")
    cfg.setdefault("mcp_servers",{})["work-source"]=dict(
        command=sys.executable,args=[str(target/"sources.py")],enabled=True)
    cfg.setdefault("display",{}).update(busy_input_mode="queue",busy_text_mode="queue",memory_notifications="off")
    cfg.setdefault("skills",{}).setdefault("creation_nudge_interval",8)
    # Keep the original hidden marker so existing profiles upgrade in place.
    soul=read(q/"SOUL.md").split("<!-- Q GOALS -->",1)[0].rstrip()
    changes={q/"config.yaml":yaml.safe_dump(cfg,allow_unicode=True,sort_keys=False),
             q/"SOUL.md":soul+"\n\n<!-- Q GOALS -->\n"+(PLUGIN/"behavior.md").read_text(),
             target/"portable":"Standalone Q\n"}
    for env,keys in [(h/".env",["TELEGRAM_HOME_CHANNEL"]),(q/".env",["TELEGRAM_HOME_CHANNEL","TELEGRAM_ALLOWED_USERS"])]:
        data=read(env)
        for k in keys:
            existing=re.findall("(?m)^"+k+"=(.*)$",data)
            if not existing:data=data.rstrip()+"\n"+k+"="+owner+"\n"
            elif len(existing)!=1 or existing[0].strip().strip(chr(34)+chr(39))!=owner:
                raise ValueError("Owner differs from existing configuration")
        changes[env]=data
    for p in files():
        if p.parent!=PLUGIN:continue
        d=plugin if p.name in ("__init__.py","plugin.yaml") else units if p.suffix in (".service",".timer") else target
        changes[d/p.name]=p.read_text()
    changes={p:t for p,t in changes.items() if read(p)!=t}
    if not changes:
        print("Already installed")
        return
    folder=h/"backups"/("portable-"+str(time.time_ns()))
    for p in changes:
        if any(x.is_symlink() for x in (p,*p.parents) if x!=home and x.is_relative_to(home)):
            raise ValueError("Refusing a symlink destination")
    folder.mkdir(parents=True)
    manifest={}
    for p,t in changes.items():
        rel=str(p.relative_to(home))
        if p.exists():
            old=folder/rel
            old.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(p,old)
        manifest[rel]=hashlib.sha256(t.encode()).hexdigest()
    (folder/"manifest.json").write_text(json.dumps(manifest))
    try:
        for p,t in changes.items():
            p.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as f:
                f.write(t.encode())
                f.flush()
                os.fsync(f.fileno())
            os.replace(f.name,p)
    except Exception:
        rollback(home,folder.name,partial=True)
        raise
    print("Installed. Rollback identifier",folder.name)


def rollback(home,ident,partial=False):
    if not re.fullmatch("portable-[0-9]+",ident):raise ValueError("Invalid backup identifier")
    folder=home/".hermes/backups"/ident
    if folder.resolve()!=folder or (folder/"manifest.json").is_symlink():
        raise ValueError("Unexpected backup location")
    manifest=json.loads((folder/"manifest.json").read_text())
    replacements=[]
    for name,new in manifest.items():
        path=home/name
        source=folder/name
        if (not path.is_relative_to(home) or path.resolve()!=path or not source.is_relative_to(folder)
                or source.resolve()!=source or Path(name).is_absolute() or ".." in Path(name).parts):
            raise ValueError("Unexpected destination")
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest()!=new:
            if partial:continue
            raise ValueError("Newer edits detected. No files restored.")
        replacements.append((path,folder/name))
    for path,old in replacements:
        if old.is_file():shutil.copy2(old,path)
        else:path.unlink()
    print("Rolled back",len(replacements),"files")


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    cmd=ap.add_mutually_exclusive_group(required=True)
    cmd.add_argument("--build",type=Path)
    cmd.add_argument("--install",metavar="OWNER_CHAT_ID")
    cmd.add_argument("--rollback")
    cmd.add_argument("--check",action="store_true")
    ap.add_argument("--home",type=Path,default=Path.home())
    a=ap.parse_args()
    if a.build:build(a.build)
    elif a.check:release["exercise"](False)
    elif a.install:install(a.home.resolve(),a.install)
    else:rollback(a.home.resolve(),a.rollback)
