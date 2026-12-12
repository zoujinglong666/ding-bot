import os
import pathlib
import subprocess

env = {}
for line in pathlib.Path(".env").read_text(encoding="utf-8", errors="replace").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, _, v = line.partition("=")
        env[k.strip()] = v.strip()
base = ["node", str(pathlib.Path(os.environ.get("APPDATA", "")) / "npm/node_modules/"
                    "dingtalk-workspace-cli/bin/dws.js"),
        "chat", "+messages-send", "--as", "user",
        "--group", "cidWhd/tfcPry+SmL49vk8VbQ==",
        "--text", "小助手，查询下今天深圳天气。", "--yes", "-f", "json"]
out = subprocess.run(base, capture_output=True)
print(out.stdout.decode("utf-8", "replace")[:200])
