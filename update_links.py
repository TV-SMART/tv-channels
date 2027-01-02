#!/usr/bin/env python3
"""
فحص روابط القنوات وتحديثها تلقائياً — app/src/main/assets/channels/channels.json

لكل قناة:
  ١) يُفحص الرابط الأساسي فحصاً عميقاً (القائمة ← أعلى جودة ← تحميل مقطع فعلي).
  ٢) يُبحث في القائمة العامة iptv-org عن روابط أخرى للقناة نفسها (بالمعرّف `match`)، من خوادم القناة
     أو موزّعيها الرسميين فقط (تُستبعد خوادم إعادة البث غير الرسمية)، وتُفحص، وتُحفظ احتياطيةً `backups`.
  ٣) إن تعطّل الأساسي وعمل احتياطي: يصير الاحتياطي أساسياً.
قنوات «الأولى» تُطلب روابطها من واجهتها عند كل تشغيل، فيُفحص هنا رابطها البديل فقط.

الاستخدام:  python3 -I tools/channels/update_links.py            (فحص وتحديث الملف)
            python3 -I tools/channels/update_links.py --dry-run  (تقرير فقط بلا تعديل)
            python3 -I tools/channels/update_links.py --list PATH  (ملف آخر، مثل مستودع التحديث التلقائي على GitHub)
            --keep   لا يحذف رابطاً فشل فحصه (للفحص من خارج السعودية: قد تكون القناة محجوبة هناك وتعمل عندنا)
"""
import gzip, json, re, sys, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIST = ROOT / "app/src/main/assets/channels/channels.json"
INDEX = "https://iptv-org.github.io/iptv/index.m3u"
UA = "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 Chrome/120 Safari/537.36"
# خوادم إعادة بث غير رسمية أو محجوبة جغرافياً — لا تُستخدم
BAD = ("omxx", "alwaysdata", "dothome", "workers.dev", "antik.sk", "bein", "github.io", "pluto", "samsung", "/udp/", "/rtp/", "maythamserver")
MAX_BACKUPS = 3


def get(url, ref=None, ua=None, limit=None, timeout=12):
    h = {"User-Agent": ua or UA}
    if ref: h["Referer"] = ref
    # بلا طلب جزئي (بعض الخوادم ترفضه): نقرأ أول جزء فقط ثم نغلق
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        body = r.read(limit) if limit else r.read()
    if not limit and body[:2] == b"\x1f\x8b":  # بعض الخوادم ترسل القائمة مضغوطة
        body = gzip.decompress(body)
    return r.geturl(), body


def deep_ok(url, ref=None, ua=None):
    """القائمة ← أعلى جودة ← مقطع حقيقي. يرجع (صحيح/خطأ، وصف)."""
    try:
        final, body = get(url, ref, ua)
        text = body.decode("utf-8", "ignore")
        if "<MPD" in text: return True, "dash"
        if "#EXTM3U" not in text: return False, "not a playlist"
        for _ in range(3):
            lines = text.splitlines()
            if any(l.startswith("#EXT-X-STREAM-INF") for l in lines):
                best, bw = None, -1
                for i, l in enumerate(lines):
                    if l.startswith("#EXT-X-STREAM-INF"):
                        m = re.search(r"BANDWIDTH=(\d+)", l); b = int(m[1]) if m else 0
                        nxt = next((x for x in lines[i + 1:] if x and not x.startswith("#")), None)
                        if nxt and b > bw: best, bw = nxt, b
                if not best: return False, "no variant"
                final, body = get(urllib.parse.urljoin(final, best), ref, ua)
                text = body.decode("utf-8", "ignore")
                continue
            # آخر مقطع (قوائم التسجيل الطويلة قد تحذف أقدم مقاطعها)
            seg = next((l for l in reversed(lines) if l and not l.startswith("#")), None)
            if not seg: return False, "empty playlist"
            get(urllib.parse.urljoin(final, seg), ref, ua, limit=4096)
            return True, "hls"
        return False, "nested too deep"
    except Exception as e:
        return False, str(e)[:60]


def parse_index():
    _, raw = get(INDEX, timeout=60)
    lines = raw.decode("utf-8", "ignore").splitlines()
    out = []
    for i, l in enumerate(lines):
        if not l.startswith("#EXTINF"): continue
        tid = (re.search(r'tvg-id="([^"]*)"', l) or [None, ""])[1]
        blk, j = [], i + 1
        while j < len(lines) and lines[j].startswith("#"): blk.append(lines[j]); j += 1
        if j >= len(lines): break
        out.append(dict(
            id=tid.split("@")[0], name=l.rsplit(",", 1)[-1], url=lines[j].strip(),
            ref=next((b.split("=", 1)[1] for b in blk if "referrer" in b), None),
            ua=next((b.split("=", 1)[1] for b in blk if "user-agent" in b), None),
        ))
    return out


def main():
    global LIST
    dry = "--dry-run" in sys.argv
    keep = "--keep" in sys.argv
    if "--list" in sys.argv:
        LIST = Path(sys.argv[sys.argv.index("--list") + 1]).resolve()
    chans = json.loads(LIST.read_text(encoding="utf-8"))
    print(f"تحميل القائمة العامة... ", end="", flush=True)
    idx = parse_index()
    print(f"{len(idx)} رابطاً")
    by_url = {e["url"]: e for e in idx}

    # معرّف القناة في القائمة العامة يُحفظ مرة واحدة (من تطابق الرابط)
    for c in chans:
        if not c.get("match") and c.get("url") in by_url and by_url[c["url"]]["id"]:
            c["match"] = by_url[c["url"]]["id"]

    def work(c):
        rep = {"id": c["id"], "name": c["name"]}
        if c.get("aloula"):
            # كما يفعل البرنامج: رابط جديد من واجهة «الأولى»
            try:
                api = json.loads(get(f"https://aloula.faulio.com/api/v1.1/channels/{c['aloula']}/player/live", "https://aloula.sba.sa/")[1])
                main_ok = deep_ok(api["streams"]["hls"], "https://aloula.sba.sa/")
            except Exception as e:
                main_ok = (False, "aloula api: " + str(e)[:40])
        else:
            main_ok = deep_ok(c["url"], c.get("referer"), c.get("userAgent")) if c.get("url") else (False, "no url")
        rep["main"] = main_ok
        cands = [e for e in idx if c.get("match") and e["id"] == c["match"] and e["url"] != c.get("url")
                 and not any(b in e["url"].lower() for b in BAD)]
        cands += [{"url": u} for u in c.get("backups", []) if u not in {x["url"] for x in cands}]
        good = []
        for e in cands:
            if len(good) >= MAX_BACKUPS: break
            if deep_ok(e["url"], e.get("ref") or c.get("referer"), e.get("ua") or c.get("userAgent"))[0]:
                good.append(e["url"])
        rep["backups"] = good
        return c, rep

    with ThreadPoolExecutor(12) as ex:
        results = list(ex.map(work, chans))

    swapped, dead, fine = [], [], 0
    for c, rep in results:
        backups = rep["backups"]
        if keep:
            # الروابط الاحتياطية القديمة التي فشلت هنا تبقى بعد الجديدة العاملة
            backups += [u for u in c.get("backups", []) if u not in backups]
        if not rep["main"][0] and backups and not c.get("aloula"):
            old = c["url"]; c["url"] = backups.pop(0); swapped.append((c["name"], old, c["url"]))
            if keep and old not in backups: backups.append(old)
        if backups: c["backups"] = backups
        else: c.pop("backups", None)
        if rep["main"][0]: fine += 1
        elif not swapped or swapped[-1][0] != c["name"]:
            dead.append((c["name"], rep["main"][1]))

    print(f"\nتعمل: {fine} من {len(chans)}   |   لها روابط احتياطية: {sum(1 for c, _ in results if c.get('backups'))}")
    for n, o, u in swapped: print(f"استُبدل: {n}\n   القديم {o}\n   الجديد {u}")
    for n, why in dead: print(f"معطّلة بلا بديل: {n} ({why})")
    if dry: print("\n(فحص فقط — لم يُعدَّل الملف)")
    else:
        LIST.write_text(json.dumps(chans, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"\nحُفظ: {LIST}")
    # رمز خروج غير صفري إن تعطّل أكثر من ربع القنوات (يوقف النشر الآلي حتى لا تُنشر قائمة خربة)
    return 1 if fine < len(chans) * 0.75 else 0


if __name__ == "__main__":
    sys.exit(main())
