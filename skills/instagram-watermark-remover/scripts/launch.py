"""Local entry point shared by the Mac and Windows launchers. Requires only stdlib."""
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NAME = "instagram-watermark-remover"
WINDOWS = os.name == "nt"
HOME = Path.home()
FLAGS = ["-I", "-B", "-X", "utf8"]
FILES = (
    "SKILL.md", "agents/openai.yaml", "scripts/launch.py", "scripts/run.command",
    "scripts/run.cmd", "scripts/process.py", "scripts/detect.py", "scripts/repair.py",
)


def default_output(home, windows):
    if windows:
        return home / "Videos" / "Instagram 成品"
    existing = home / "Desktop" / "快捷指令" / "去水印视频" / "已去片尾"
    return existing if existing.is_dir() else home / "Movies" / "Instagram 成品"


def install():
    """Install the named files only. Never replace an existing user installation."""
    parent = HOME / ".agents" / "skills"
    dest = parent / NAME
    codex = Path(os.environ.get("CODEX_HOME") or HOME / ".codex")
    for path in (dest, codex / "skills" / NAME, HOME / ".codex" / "skills" / NAME):
        if path.exists() or path.is_symlink():
            print(f"已存在同名技能，本次未覆盖。\n{path}", flush=True)
            return
    for rel in FILES:
        item = ROOT / rel
        if not item.is_file() or item.is_symlink() or ROOT not in item.resolve().parents:
            raise ValueError(f"缺少有效文件 {rel}，请完整解压安装包。")
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix=".ig-install-") as stage:
        folder = Path(stage) / NAME
        for rel in FILES:
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, folder / rel)
        if not WINDOWS:
            (folder / "scripts/run.command").chmod(0o755)
        folder.rename(dest)
    print(f"已安装到 {dest}\n打开 Codex，用 $instagram-watermark-remover 指定本地视频。", flush=True)


def find_python():
    runtime = HOME / ".cache/codex-runtimes/codex-primary-runtime/dependencies/python"
    venv = HOME / ".venvs/ig-reels"
    candidates = [
        os.environ.get("IG_PYTHON"),
        venv / ("Scripts/python.exe" if WINDOWS else "bin/python3"),
        runtime / ("python.exe" if WINDOWS else "bin/python3"),
        sys.executable,
    ]
    if not WINDOWS:
        candidates.extend((shutil.which("python3"), "/usr/bin/python3"))
    for candidate in dict.fromkeys(str(c) for c in candidates if c):
        if not Path(candidate).is_file():
            continue
        try:
            test = sp.run([candidate, *FLAGS, "-c",
                           "import numpy; from numpy.lib.stride_tricks import sliding_window_view; print(numpy.__version__)"],
                          stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=25)
        except (OSError, sp.TimeoutExpired):
            continue
        if test.returncode == 0:
            return candidate, test.stdout.decode("ascii", "replace").strip()
    raise ValueError("未找到带 NumPy 的 Python 3。请按使用说明安装依赖，或用 IG_PYTHON 指定解释器文件。")


def find_tool(name):
    filename = name + (".exe" if WINDOWS else "")
    dirs = [os.environ.get("IG_FFMPEG_DIR"), HOME / ".local/ig-reels/bin"]
    dirs += os.environ.get("PATH", "").split(os.pathsep)
    for directory in dirs:
        if not directory:
            continue
        folder = Path(str(directory).strip('"'))
        path = folder / filename
        if folder.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return str(path)
    raise ValueError(f"缺少 {filename}。请安装 FFmpeg，将其 bin 目录加入 PATH 或设置 IG_FFMPEG_DIR。")


def check():
    errors = []
    try:
        python, version = find_python()
        print(f"Python  {python}\nNumPy   {version}")
    except ValueError as exc:
        errors.append(str(exc))
    for name in ("ffmpeg", "ffprobe"):
        try:
            tool = find_tool(name)
            print(f"{name}  {tool}")
            sp.run([tool, "-version"], check=True, stdout=sp.DEVNULL, timeout=15)
            if name == "ffmpeg":
                encoders = sp.check_output([tool, "-hide_banner", "-encoders"], timeout=15)
                if b"libx264" not in encoders.split():
                    errors.append("FFmpeg 缺少 libx264 编码器。请安装带 libx264 的版本。")
        except (OSError, ValueError, sp.SubprocessError) as exc:
            errors.append(str(exc))
    if errors:
        raise ValueError("\n".join(errors))
    print(f"环境检查通过。默认输出目录为 {default_output(HOME, WINDOWS)}")


def select_files():
    if WINDOWS:
        try:
            import tkinter as tk
            from tkinter import filedialog
        except ImportError:
            print("此 Python 缺少 tkinter。可从资源管理器复制本地视频或文件夹的路径。")
            path = input("粘贴一个路径后按回车，直接回车取消。\n").strip().strip('"')
            return [path] if path else []
        root = tk.Tk()
        root.withdraw()
        try:
            return list(filedialog.askopenfilenames(
                parent=root, title="选择要去除 Instagram 水印和片尾的视频，可多选",
                filetypes=[("视频", "*.mp4 *.mov *.m4v"), ("所有文件", "*.*")]))
        finally:
            root.destroy()
    script = """
        try
            set itemsChosen to choose file with prompt "选择要去除 Instagram 水印和片尾的视频，可多选" of type {"public.movie"} with multiple selections allowed
            set outputPaths to ""
            repeat with selectedItem in itemsChosen
                set outputPaths to outputPaths & POSIX path of selectedItem & linefeed
            end repeat
            return outputPaths
        on error number -128
            return ""
        end try
    """
    return sp.check_output(["/usr/bin/osascript", "-e", script]).decode("utf-8").rstrip("\n").splitlines()


def main(args):
    if args in (["--install"], ["--check"]):
        if args == ["--install"]:
            install()
        check()
        return 0
    python, _ = find_python()
    env = os.environ.copy()
    env["IG_FFMPEG"] = find_tool("ffmpeg")
    env["IG_FFPROBE"] = find_tool("ffprobe")
    if not args:
        if not sys.stdin.isatty():
            raise ValueError("请指定本地视频或文件夹的路径。")
        paths = select_files()
        if not paths:
            print("已取消，没有处理视频。")
            return 0
        args = ["--", *paths]
    # An explicit --output later in the arguments overrides the platform default.
    cmd = [python, *FLAGS, str(ROOT / "scripts/process.py"),
           "--output", str(default_output(HOME, WINDOWS)), *args]
    return sp.run(cmd, env=env).returncode


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, EOFError, sp.SubprocessError) as error:
        print(f"无法继续。{error}", file=sys.stderr)
        sys.exit(2)
