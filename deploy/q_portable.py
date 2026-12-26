"""Build or install the standalone Q goal worker. No SSH, credentials or live dispatch."""
import argparse,hashlib,json,os,re,runpy,shutil,stat,sys,tempfile,time,zipfile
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
    for n in ("composio-actions.json.gz","behavior.md","plugin.yaml","Browser.Dockerfile","Computer.Dockerfile","office-requirements.txt",
              "jarvis-work.service","jarvis-work.timer","jarvis-events.service","jarvis-events.timer"):
        yield PLUGIN/n
    for n in (*TESTS,"q_release","jarvis_work_audit","q_browser","q_receipts","q_benchmark","q_portal","q_browser_flow","q_ten_forms"):
        yield ROOT/"test"/(n+".py")
    yield Path(__file__)
    for name in (ROOT/"deploy/optional-files.txt").read_text().splitlines():
        if name.startswith("/") or ".." in Path(name).parts:raise ValueError("Unexpected source path")
        yield ROOT/name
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


def _digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def _read_file(home,path):
    # Check both backup and live paths, including dangling links and parent links.
    for part in (path,*path.parents):
        if part==home:break
        if part.is_symlink():raise ValueError("Refusing a symlink in a portable path")
    try:
        mode=path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):raise ValueError("Expected a regular portable file")
    return path.read_bytes()


def _replace(path,data,mode=0o600):
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(),mode)
            os.fsync(f.fileno())
        os.replace(tmp,path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _plugin_files(home):
    h=home/".hermes"
    plugin=h/"profiles/q/plugins/jarvis-work"
    units=home/".config/systemd/user"
    for p in files():
        if p.parent==ROOT/"hermes/q-mini" and p.name in ("server.mjs","client.js","index.html","loader.css","reminders.css","reminders.js"):
            yield p,h/"jarvis-work/q-mini"/p.name
        if p.parent!=PLUGIN:continue
        d=plugin if p.name in ("__init__.py","plugin.yaml") else units if p.suffix in (".service",".timer") else h/"jarvis-work"
        yield p,d/p.name


def install(home,owner):
    import yaml
    if not re.fullmatch("[1-9][0-9]{0,19}",owner):raise ValueError("Supply the private owner chat ID")
    h=home/".hermes"
    q=h/"profiles/q"
    target=h/"jarvis-work"
    originals={}
    def read(p):
        originals[p]=_read_file(home,p)
        return (originals[p] or b"").decode()
    cfg=yaml.safe_load(read(q/"config.yaml")) or {}
    for names in (cfg.setdefault("plugins",{}).setdefault("enabled",[]),
                  cfg.setdefault("platform_toolsets",{}).setdefault("telegram",[])):
        if "jarvis-work" not in names:names.append("jarvis-work")
    cfg.setdefault("mcp_servers",{})["work-source"]=dict(
        command=sys.executable,args=[str(target/"sources.py")],enabled=True)
    cfg.setdefault("display",{}).update(busy_input_mode="queue",busy_text_mode="queue")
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
    for source,dest in _plugin_files(home):
        changes[dest]=source.read_bytes()
    changes={p:t.encode() if isinstance(t,str) else t for p,t in changes.items()}
    for p in changes:
        if p not in originals:originals[p]=_read_file(home,p)
    changes={p:t for p,t in changes.items() if originals[p]!=t}
    if not changes:
        print("Already installed")
        return
    folder=h/"backups"/("portable-"+str(time.time_ns()))
    if folder.parent.is_symlink():raise ValueError("Refusing a symlink backup directory")
    folder.mkdir(parents=True)
    manifest={}
    for p,t in changes.items():
        rel=str(p.relative_to(home))
        original=originals[p]
        mode=None
        if original is not None:
            old=folder/rel
            old.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(p,old)
            if _read_file(home,old)!=original:raise ValueError("Original changed during backup")
            mode=old.stat().st_mode&0o777
        manifest[rel]=dict(installed_sha256=_digest(t),existed=original is not None,
                           original_sha256=_digest(original),original_mode=mode)
    _replace(folder/"manifest.json",json.dumps(dict(version=2,files=manifest)).encode())
    written=set()
    try:
        for p,t in changes.items():
            p.parent.mkdir(parents=True,exist_ok=True)
            if _read_file(home,p)!=originals[p]:raise ValueError("Destination changed during install")
            _replace(p,t)
            written.add(p)
    except Exception:
        rollback(home,folder.name,partial=True,written=written)
        raise
    print("Installed. Rollback identifier",folder.name)


def _unique_keys(pairs):
    result=dict(pairs)
    if len(result)!=len(pairs):raise ValueError("Duplicate key in portable manifest")
    return result


def rollback(home,ident,partial=False,*,written=None):
    if not re.fullmatch("portable-[0-9]+",ident):raise ValueError("Invalid backup identifier")
    folder=home/".hermes/backups"/ident
    manifest=json.loads(_read_file(home,folder/"manifest.json") or b"",object_pairs_hook=_unique_keys)
    if not isinstance(manifest,dict) or not manifest:raise ValueError("Invalid portable manifest")
    legacy="version" not in manifest
    if not legacy:
        if (set(manifest)!={"version","files"} or manifest["version"]!=2
                or not isinstance(manifest["files"],dict) or not manifest["files"]):
            raise ValueError("Invalid portable manifest")
        manifest=manifest["files"]
    h=home/".hermes"
    q=h/"profiles/q"
    managed={h/".env",q/".env",q/"config.yaml",q/"SOUL.md",h/"jarvis-work/portable"}
    managed.update(dest for _,dest in _plugin_files(home))
    replacements=[]
    for name,entry in manifest.items():
        path=home/name
        if path not in managed or name!=str(path.relative_to(home)):raise ValueError("Unexpected destination")
        old=folder/name
        original=_read_file(home,old)
        mode=old.stat().st_mode&0o777 if original is not None else None
        if legacy:
            # Old manifests cannot distinguish a new file from a lost backup.
            if original is None:raise ValueError("Ambiguous legacy backup. No files restored.")
            new=entry
        else:
            if (not isinstance(entry,dict) or set(entry)!={"installed_sha256","existed","original_sha256","original_mode"}
                    or entry["existed"] is not (original is not None)
                    or entry["original_mode"]!=mode
                    or entry["original_sha256"]!=_digest(original)):
                raise ValueError("Missing or corrupt original. No files restored.")
            new=entry["installed_sha256"]
        if not isinstance(new,str) or not re.fullmatch("[0-9a-f]{64}",new):
            raise ValueError("Invalid installed hash")
        if written is not None and path not in written:continue
        installed=_read_file(home,path)
        if _digest(installed)!=new:
            if partial:continue
            raise ValueError("Newer edits detected. No files restored.")
        replacements.append((path,installed,path.stat().st_mode&0o777,original,mode))
    # Restore exactly the bytes validated above, without reopening the backups.
    completed=[]
    try:
        for path,installed,installed_mode,original,mode in replacements:
            if _read_file(home,path)!=installed:raise ValueError("Destination changed during rollback")
            if original is None:path.unlink()
            else:_replace(path,original,mode)
            completed.append((path,installed,installed_mode,original))
    except Exception as error:
        # Leave a failed rollback retryable without overwriting intervening edits.
        for path,installed,installed_mode,original in reversed(completed):
            try:
                if _read_file(home,path)!=original:
                    raise ValueError("Destination changed after restore")
                _replace(path,installed,installed_mode)
            except (OSError,ValueError):
                error.add_note("Check incomplete rollback of "+str(path.relative_to(home)))
        raise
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
