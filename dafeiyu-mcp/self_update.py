"""自动更新：服务器自己从 GitHub 拉 main，测试通过才替换，重启后 MCP 没连上就自动回滚。

为什么要有它：云端（Claude、GitHub Actions）ssh 不进北京 ECS，代码只能“服务器自己来拿”。
不调用 AI、不花 token。系统 cron 每天跑一次（deploy/dafeiyu-update），也可以手动：
    <astrbot python> /root/dafeiyu-mcp/self_update.py            # 有新版本就更新
    <astrbot python> /root/dafeiyu-mcp/self_update.py --check    # 只看，不动任何东西
    <astrbot python> /root/dafeiyu-mcp/self_update.py --force    # 忽略每天次数上限

流程：查 main 最新提交 → CI 必须全绿 → 下载 tar 包 → 在临时目录跑离线测试 →
备份当前代码 → 只替换 *.py / *.sh / requirements.txt → 重启 AstrBot →
90 秒内日志出现「Connected to MCP server dafeiyu」才算成功，否则恢复备份再重启。

刹车（R9）：一天最多更新 2 次；回滚过的版本不再自动重试，等下一个新提交。
不碰 config.json、state、data/、images/、登录态。
"""
import datetime as dt
import fcntl
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from zoneinfo import ZoneInfo

REPO = os.environ.get("DAFEIYU_REPO", "leonryuu29/cloud-server")
HOME = pathlib.Path(os.environ.get("DAFEIYU_HOME", "/root/dafeiyu-mcp"))
PY = os.environ.get("DAFEIYU_PY", sys.executable)
API = os.environ.get("DAFEIYU_API", "https://api.github.com")
CODELOAD = os.environ.get("DAFEIYU_CODELOAD", "https://codeload.github.com")
STATE = HOME / "update_state.json"
LOG = HOME / "update.log"
BACKUPS = HOME / "backups-code"
BERLIN = ZoneInfo("Europe/Berlin")
MAX_PER_DAY = 2
KEEP_BACKUPS = 5
VERIFY_SECONDS = 90
SYNC_GLOBS = ("*.py", "*.sh", "requirements.txt")


def now() -> dt.datetime:
    return dt.datetime.now(BERLIN)


def log(msg: str):
    line = f"{now():%Y-%m-%d %H:%M} {msg}"
    print(line)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    lines = LOG.read_text(encoding="utf-8").splitlines()
    if len(lines) > 500:
        LOG.write_text("\n".join(lines[-500:]) + "\n", encoding="utf-8")


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(st: dict):
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def fetch(url: str, accept: str = "application/vnd.github+json") -> bytes:
    """北京连 GitHub 不稳：最多试 3 次。"""
    err = None
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "dafeiyu-self-update"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception as e:      # noqa: BLE001
            err = e
            if i < 2:
                time.sleep(10)
    raise RuntimeError(f"连不上 GitHub：{type(err).__name__}: {str(err)[:100]}")


def latest_main() -> tuple[str, str]:
    c = json.loads(fetch(f"{API}/repos/{REPO}/commits/main"))
    return c["sha"], c["commit"]["message"].splitlines()[0][:60]


def ci_green(sha: str) -> bool:
    runs = json.loads(fetch(f"{API}/repos/{REPO}/commits/{sha}/check-runs"))["check_runs"]
    return bool(runs) and all(r["status"] == "completed" and r["conclusion"] == "success" for r in runs)


def download(sha: str, dest: pathlib.Path) -> pathlib.Path:
    data = fetch(f"{CODELOAD}/{REPO}/tar.gz/{sha}", accept="application/octet-stream")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        tar.extractall(dest, filter="data")
    roots = [p for p in dest.iterdir() if p.is_dir()]
    if len(roots) != 1 or not (roots[0] / "dafeiyu-mcp" / "server.py").exists():
        raise RuntimeError("下载的包里没有 dafeiyu-mcp/server.py")
    return roots[0]


def run_tests(src: pathlib.Path) -> tuple[bool, str]:
    r = subprocess.run([PY, "-m", "compileall", "-q", "dafeiyu-mcp"], cwd=src, capture_output=True, text=True, timeout=120)
    if r.returncode:
        return False, "编译失败：" + (r.stdout + r.stderr)[-200:]
    if not (src / "tests").is_dir():
        return True, "没有 tests/，只做了编译检查"
    r = subprocess.run([PY, "-m", "unittest", "discover", "-s", "tests"], cwd=src, capture_output=True, text=True, timeout=300)
    tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
    return r.returncode == 0, tail[0][:120]


def code_files(d: pathlib.Path) -> list[pathlib.Path]:
    return sorted({p for g in SYNC_GLOBS for p in d.glob(g) if p.is_file()})


def backup() -> pathlib.Path:
    dest = BACKUPS / now().strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True)
    for f in code_files(HOME):
        shutil.copy2(f, dest / f.name)
    for old in sorted(BACKUPS.iterdir())[:-KEEP_BACKUPS]:
        shutil.rmtree(old, ignore_errors=True)
    return dest


def install(src_dir: pathlib.Path) -> int:
    files = code_files(src_dir)
    for f in files:
        tmp = HOME / f".{f.name}.new"
        shutil.copy2(f, tmp)
        os.replace(tmp, HOME / f.name)      # 一个文件一个文件原子替换，不会出现半个文件
    return len(files)


def restart_astrbot() -> str:
    since = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    subprocess.run(["systemctl", "restart", "astrbot"], check=True, timeout=120)
    return since


def mcp_connected(since: str) -> bool:
    deadline = time.monotonic() + VERIFY_SECONDS
    while time.monotonic() < deadline:
        out = subprocess.run(["journalctl", "-u", "astrbot", "--since", since, "--no-pager"],
                             capture_output=True, text=True, timeout=30).stdout
        if "Connected to MCP server dafeiyu" in out:
            return subprocess.run(["systemctl", "is-active", "astrbot"], capture_output=True,
                                  text=True).stdout.strip() == "active"
        time.sleep(5)
    return False


def update(check: bool = False, force: bool = False) -> str:
    st = load_state()
    sha, title = latest_main()
    short = sha[:7]
    if sha == st.get("deployed"):
        return f"已经是最新版本 {short}"
    if sha in st.get("failed", []):
        return f"{short} 上次更新失败已回滚，不再自动重试（等下一个提交）"
    today = now().strftime("%Y-%m-%d")
    if not force and sum(1 for d in st.get("attempts", []) if d.startswith(today)) >= MAX_PER_DAY:
        return f"今天已经更新过 {MAX_PER_DAY} 次，{short} 明天再说"
    if not ci_green(sha):
        return f"{short} 的 CI 没全绿，不更新"
    if check:
        return f"有新版本 {short}「{title}」，CI 全绿，可以更新"

    st.setdefault("attempts", []).append(now().isoformat(timespec="minutes"))
    st["attempts"] = st["attempts"][-20:]
    save_state(st)
    with tempfile.TemporaryDirectory(prefix="dafeiyu-update-") as tmp:
        src = download(sha, pathlib.Path(tmp))
        ok, detail = run_tests(src)
        if not ok:
            st.setdefault("failed", []).append(sha)
            save_state(st)
            return f"{short} 测试没过，没有替换：{detail}"
        bak = backup()
        n = install(src / "dafeiyu-mcp")
    if mcp_connected(restart_astrbot()):
        st.update(deployed=sha, at=now().isoformat(timespec="minutes"), title=title, result="ok")
        save_state(st)
        return f"已更新到 {short}「{title}」：替换 {n} 个文件，MCP 已连接（备份 {bak.name}）"
    install(bak)
    restarted = mcp_connected(restart_astrbot())
    st.setdefault("failed", []).append(sha)
    st.update(result="rollback", at=now().isoformat(timespec="minutes"))
    save_state(st)
    return (f"{short} 上线后 MCP 没连上，已回滚到备份 {bak.name}"
            + ("，回滚后已恢复连接" if restarted else "，回滚后仍未连上，需要人来看！"))


def main(argv: list[str]) -> int:
    HOME.mkdir(parents=True, exist_ok=True)
    with open(HOME / ".update.lock", "w") as lk:
        try:
            fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("已经有一个更新在跑")
            return 0
        try:
            msg = update(check="--check" in argv, force="--force" in argv)
        except Exception as e:      # noqa: BLE001
            msg = f"更新出错：{type(e).__name__}: {str(e)[:150]}"
        if "--check" in argv:
            print(msg)
        else:
            log(msg)
        return 1 if ("回滚" in msg or "出错" in msg or "没过" in msg) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
