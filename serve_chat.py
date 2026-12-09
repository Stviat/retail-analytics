"""Start the private retail demo, reading an optional API key from the terminal."""
import os
import sys
import warnings
from getpass import GetPassWarning, getpass

import uvicorn


def configure_key():
    if os.environ.get("DEEPSEEK_API_KEY", "").strip() or not sys.stdin.isatty():
        return
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        while True:
            try:
                key = getpass("新版退款评测 | 粘贴 DeepSeek Key 后按回车（无回显）：").strip()
            except (GetPassWarning, EOFError):
                raise SystemExit("无法隐藏输入。请在交互终端运行或配置 Codespaces Secret。")
            if key:
                os.environ["DEEPSEEK_API_KEY"] = key
                print("凭证已载入，正在启动服务。", flush=True)
                return
            print("尚未输入，仍在等待。", flush=True)


if __name__ == "__main__":
    configure_key()
    uvicorn.run("stage4:app", host="127.0.0.1", port=int(os.environ.get("RETAIL_CHAT_PORT", "8001")), log_level="warning")
