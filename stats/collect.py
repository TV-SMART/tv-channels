#!/usr/bin/env python3
"""لقطة يومية لعدّادات التنزيل في صفحة الإصدارات ← docs/stats.json (تقرؤها صفحة الإحصاء).
install.txt = عدد التلفازات التي ثُبّت عليها البرنامج، ping.txt = مجموع أيام التشغيل (الفرق بين يومين = تلفازات ذلك اليوم)."""
import datetime, json, os, sys, urllib.request

REPO = os.environ.get("GITHUB_REPOSITORY", "TV-SMART/tv-channels")
OUT = sys.argv[1] if len(sys.argv) > 1 else "docs/stats.json"

def api(path):
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/{path}", headers={"Accept": "application/vnd.github+json"})
    tok = os.environ.get("GITHUB_TOKEN")
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

installs = pings = 0
versions = {}
for rel in api("releases?per_page=100"):
    for a in rel.get("assets", []):
        if rel["tag_name"] == "stats":
            if a["name"] == "install.txt": installs = a["download_count"]
            if a["name"] == "ping.txt": pings = a["download_count"]
        elif a["name"].endswith(".apk"):
            versions[rel["tag_name"]] = versions.get(rel["tag_name"], 0) + a["download_count"]

mecca = datetime.timezone(datetime.timedelta(hours=3))
now = datetime.datetime.now(mecca)
try:
    data = json.load(open(OUT))
except (OSError, ValueError):
    data = {"days": []}
day = {"date": now.strftime("%Y-%m-%d"), "installs": installs, "pings": pings, "versions": versions}
data["days"] = [d for d in data["days"] if d["date"] != day["date"]] + [day]
data["days"] = sorted(data["days"], key=lambda d: d["date"])[-400:]
data["updated"] = now.isoformat(timespec="minutes")
json.dump(data, open(OUT, "w"), ensure_ascii=False, indent=1)
print(day)
