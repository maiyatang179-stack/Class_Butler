"""启动本机联调用的推理服务。远程模型部署无需运行本脚本。"""
import os
import subprocess
from pathlib import Path
from urllib.request import urlopen


def main():
    from dotenv import dotenv_values

    root = Path(__file__).resolve().parents[1]
    config = dotenv_values(root / "server/.env", interpolate=False)
    if config.get("MODEL_BASE_URL") != "http://127.0.0.1:11435/v1" or not config.get("MODEL_API_KEY"):
        raise SystemExit("请先核对 server/.env 的本机模型地址和密钥。")
    try:
        with urlopen("http://127.0.0.1:11435/health", timeout=2) as response:
            if response.status == 200:
                print("本机模型服务已就绪。")
                return
    except OSError:
        pass
    local = Path(os.environ["LOCALAPPDATA"])
    binary = local / "Programs/Ollama/lib/ollama/llama-server.exe"
    definition = subprocess.check_output(["ollama", "show", "hermes-qwen3-native", "--modelfile"],
                                         encoding="utf-8")
    weights = Path(next(line[5:] for line in definition.splitlines() if line.startswith("FROM ")))
    if not binary.is_file() or not weights.is_file():
        raise SystemExit("找不到本机推理程序或模型权重。")
    keyfile = local / "ClassButler/model-api.key"
    keyfile.parent.mkdir(parents=True, exist_ok=True)
    keyfile.write_text(config["MODEL_API_KEY"] + "\n", encoding="utf-8")
    subprocess.run([str(binary), "-m", str(weights), "--alias", config["MODEL_NAME"],
                    "--host", "127.0.0.1", "--port", "11435", "-c", "3072", "-np", "1",
                    "-ngl", "0", "-b", "128", "-ub", "64", "--no-warmup", "--offline",
                    "--reasoning", "off", "--api-key-file", str(keyfile)], check=True)


if __name__ == "__main__":
    main()
