"""Asks for Yahoo's keys on the server, checks the bot token, then restarts Yahoo.
Typing is hidden and nothing is printed back. Enter alone keeps the current value."""

import getpass
import grp
import json
import os
import subprocess
import time
import urllib.error
import urllib.request

ENV = "/opt/yahoo/.env"
KEYS = [("DISCORD_TOKEN", "Discord bot token"), ("GEMINI_API_KEY", "Gemini key"), ("GROQ_API_KEY", "Groq key"),
        ("OPENROUTER_API_KEY", "OpenRouter key (chat only)")]


def discord_get(path, token):
    req = urllib.request.Request("https://discord.com/api/v10" + path, headers={
        "Authorization": f"Bot {token}", "User-Agent": "DiscordBot (https://discord.com, 1.0)"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


values = {}
if os.path.exists(ENV):
    with open(ENV) as f:
        values.update(line.strip().split("=", 1) for line in f if "=" in line and not line.startswith("#"))

for name, label, example in (("OWNER_ID", "Your Discord user ID", "numbers only"),
                             ("BOT_NAME", "Bot name", "Yahoo")):
    new = input(f"{label} [{values.get(name) or example}]: ").strip()
    if new:
        values[name] = new
if not values.get("OWNER_ID", "").isdigit():
    raise SystemExit("\nYour Discord user ID is required and is only numbers. Nothing was saved.")

print("\nPaste each key and press Enter. Nothing shows while you type. Enter alone skips it.\n")
for name, label in KEYS:
    state = "already set" if values.get(name) else "empty"
    new = "".join(getpass.getpass(f"{label} [{state}]: ").split())
    if new:
        values[name] = new

if not values.get("DISCORD_TOKEN"):
    raise SystemExit("\nThe Discord token is required. Nothing was saved.")
if not any(values.get(k) for k, _ in KEYS[1:]):
    print("\nNo AI key yet: the bot will be online but can't chat or take commands. Run this again to add one.")
try:
    print("\nBot:", discord_get("/users/@me", values["DISCORD_TOKEN"])["username"])
    flags = discord_get("/applications/@me", values["DISCORD_TOKEN"]).get("flags", 0)
except urllib.error.HTTPError as e:
    raise SystemExit(f"\nDiscord rejected that token (error {e.code}). Nothing was saved.")
except OSError as e:
    raise SystemExit(f"\nCouldn't reach Discord to check the token ({e}). Nothing was saved. Try again in a minute.")

fd = os.open(ENV + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    f.writelines(f"{k}={v}\n" for k, v in values.items())
os.chown(ENV + ".new", 0, grp.getgrnam("yahoo").gr_gid)
os.chmod(ENV + ".new", 0o640)
os.replace(ENV + ".new", ENV)
print("Keys saved.")

off = [name for name, bits in (("Server Members Intent", 3 << 14), ("Message Content Intent", 3 << 18)) if not flags & bits]
if off:
    print(f"\nStill off: {' and '.join(off)}. Turn on in the Discord Developer Portal > your bot > Bot, "
          "then run this again (just press Enter for every key).")
    raise SystemExit(1)
subprocess.run(["systemctl", "restart", "yahoo"], check=True)
time.sleep(8)
print("Yahoo is", subprocess.run(["systemctl", "is-active", "yahoo"], capture_output=True, text=True).stdout.strip())
subprocess.run(["journalctl", "-u", "yahoo", "-n", "6", "--no-pager", "-o", "cat"])
