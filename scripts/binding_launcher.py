"""Bootstrap the local desktop application in a per-user environment."""
import hashlib
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    if sys.version_info < (3, 12):  # noqa: UP036 -- 双击入口可能调用旧版系统 Python
        raise SystemExit("需要 Python 3.12 或以上版本。")
    project = hashlib.sha256(str(ROOT).lower().encode()).hexdigest()[:12]
    state = Path(os.environ["LOCALAPPDATA"]) / "ClassButler" / project
    state.mkdir(parents=True, exist_ok=True)
    python = state / "env/Scripts/python.exe"
    if not python.exists():
        subprocess.run([sys.executable, "-m", "venv", str(state / "env")], check=True)
    packages = ["Django>=5.2,<5.3", "pydantic>=2.7,<3", "httpx>=0.27,<1", "tzdata", "python-dotenv>=1,<2",
                "wcferry==39.6.0.0", "qrcode>=8,<9", "setuptools<81"]
    stamp = state / "installed.txt"
    signature = "\n".join(packages)
    if not stamp.exists() or stamp.read_text() != signature:
        subprocess.run([str(python), "-m", "pip", "install", *packages], check=True)
        stamp.write_text(signature)
    if "--prepare" in sys.argv:
        return 0
    return subprocess.call([str(python), str(ROOT / "scripts/binding_window.py"), str(state)])


if __name__ == "__main__":
    sys.exit(main())
