import json
import re
import subprocess
import sys
import urllib.parse
import urllib.request

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


def fetch(url, data=None, headers=None, timeout=60):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def media_kind(raw):
    if len(raw) >= 12 and raw[4:8] == b"ftyp":
        return "audio" if raw[8:12] in (b"M4A ", b"M4B ", b"M4P ") else "mp4"
    if raw[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if raw[:3] == b"\xff\xd8\xff" or raw[:8] == b"\x89PNG\r\n\x1a\n" or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"):
        return "image"
    if raw[:3] == b"ID3" or (len(raw) >= 2 and raw[0] == 0xFF and (raw[1] >> 5) == 7):
        return "mp3"
    return None


def save(url, dest):
    _, raw = fetch(url, headers={"Referer": "https://www.tiktok.com/"})
    kind = media_kind(raw)
    print(f"save {dest} {len(raw)} bytes kind={kind} head={raw[:24]!r}")
    if dest.endswith(".mp4") and kind in (None, "audio"):
        raise ValueError(f"isi unduhan untuk {dest} bukan video (kind={kind}, diawali {raw[:40]!r})")
    if dest.endswith((".jpg", ".jpeg", ".png", ".webp")) and kind != "image":
        raise ValueError(f"isi unduhan untuk {dest} bukan gambar (kind={kind})")
    if not kind:
        raise ValueError(f"isi unduhan bukan media valid (diawali {raw[:60]!r})")
    with open(dest, "wb") as f:
        f.write(raw)
    print(f"OK {dest} {len(raw)} bytes")
    return dest


def yt_cookie_args():
    # Cookie YouTube opsional: bila workflow menyediakan cookies.txt (dari secret
    # YT_COOKIE_B64 di runner), yt-dlp memakainya agar tidak kena bot-check.
    # File itu hanya ada di runner, tidak pernah di-commit ke repo.
    import os
    if os.path.exists("cookies.txt") and os.path.getsize("cookies.txt") > 0:
        return ["--cookies", "cookies.txt"]
    return []


def run_ytdlp(args, outfile=None):
    try:
        r = subprocess.run(["yt-dlp"] + yt_cookie_args() + args, capture_output=True, text=True, timeout=600)
    except FileNotFoundError:
        print("yt-dlp tidak terinstall (workflow skip untuk format ini)")
        return False
    print("yt-dlp stdout tail:", (r.stdout or "")[-400:])
    print("yt-dlp stderr tail:", (r.stderr or "")[-600:])
    if r.returncode != 0:
        return False
    if outfile:
        import os
        if not (os.path.exists(outfile) and os.path.getsize(outfile) > 0):
            print(f"yt-dlp rc=0 tapi file {outfile} tidak ada")
            return False
        try:
            with open(outfile, "rb") as fh:
                head = fh.read(16)
            kind = media_kind(head)
            if not kind or (outfile.endswith(".mp4") and kind == "audio"):
                print(f"yt-dlp rc=0 tapi isi {outfile} bukan media valid untuk targetnya (kind={kind}): {head[:40]!r}")
                return False
        except Exception as e:
            print(f"cek isi {outfile} error: {str(e)[:120]}")
            return False
    return True


def yt_fallback_audio(title):
    r = subprocess.run(["yt-dlp"] + yt_cookie_args() + ["--flat-playlist", "--no-warnings", "-J", f"ytsearch5:{title}"], capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        print("yt fallback search error tail:", (r.stderr or "")[-400:])
        return False
    try:
        data = json.loads(r.stdout or "{}")
    except Exception as e:
        print("yt fallback search parse error:", str(e)[:160])
        return False
    entries = []
    for e in data.get("entries") or []:
        if not isinstance(e, dict):
            continue
        u = e.get("webpage_url") or e.get("url")
        if u:
            entries.append((str(e.get("id") or ""), str(e.get("title") or "")[:70], u))
    print(f"yt fallback candidates={len(entries)}")
    for vid, vtitle, u in entries[:3]:
        print(f"yt fallback try id={vid} title={vtitle}")
        if run_ytdlp(["-x", "--audio-format", "mp3", "-o", "audio.mp3", u], "audio.mp3"):
            return True
    return False


def ig_video_url(url):
    m = re.search(r"instagram\.com/(p|reel)/([A-Za-z0-9_-]+)", url)
    if not m:
        return None
    kind, code = m.group(1), m.group(2)
    for k in (kind, "p" if kind == "reel" else "reel"):
        try:
            _, raw = fetch(f"https://www.instagram.com/{k}/{code}/embed/")
            html = raw.decode("utf-8", "ignore")
            for mm in re.finditer(r'"contextJSON"\s*:\s*("(?:[^"\\]|\\[\s\S])*")', html):
                try:
                    data = json.loads(json.loads(mm.group(1)))
                    md = (data.get("gql_data") or {}).get("shortcode_media") or {}
                    if md.get("shortcode") == code and md.get("is_video") and md.get("video_url"):
                        return md["video_url"]
                except Exception:
                    continue
            og = re.search(r'property="og:video"[^>]*content="([^"]+)"', html)
            if og:
                return og.group(1).replace("&amp;", "&")
        except Exception as e:
            print("embed error:", str(e)[:160])
    return None


def tiktok_nowm(url):
    api = "https://www.tikwm.com/api/?url=" + urllib.parse.quote(url, safe="")
    _, raw = fetch(api)
    data = json.loads(raw.decode("utf-8", "ignore"))
    d = data.get("data") or {}
    if isinstance(d, dict):
        print(f"tikwm code={data.get('code')} msg={str(data.get('msg'))[:80]} keys={sorted(d.keys())[:24]} music={'yes' if d.get('music') else 'no'} play={'yes' if (d.get('hdplay') or d.get('play')) else 'no'}")
    else:
        print(f"tikwm code={data.get('code')} msg={str(data.get('msg'))[:80]} data_type={type(d).__name__}")
        d = {}
    return d.get("hdplay") or d.get("play"), d.get("music"), d


def resolve_redirect(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.geturl() or url
    except Exception as e:
        print("resolve redirect error:", str(e)[:160])
        return url


def tiktok_candidates(url, resolved):
    out = []
    for cand in (resolved, url):
        if not cand:
            continue
        clean = cand.split("?")[0].rstrip("/")
        for c in (clean, cand):
            if c and c not in out:
                out.append(c)
    return out


def tikwm_music_search(title, music_id):
    api = "https://www.tikwm.com/api/?keywords=" + urllib.parse.quote(title, safe="") + "&source=music"
    _, raw = fetch(api)
    data = json.loads(raw.decode("utf-8", "ignore"))
    d = data.get("data")
    items = []
    if isinstance(d, list):
        items = d
    elif isinstance(d, dict):
        for key in ("musics", "music", "data", "videos", "result"):
            if isinstance(d.get(key), list):
                items = d[key]
                break
    print(f"tikwm music-search code={data.get('code')} msg={str(data.get('msg'))[:80]} items={len(items)}")
    for it in items[:10]:
        if not isinstance(it, dict):
            continue
        print(f"tikwm music item id={it.get('id')} title={str(it.get('title'))[:60]} keys={sorted(it.keys())[:20]}")
        u = it.get("play") or it.get("music") or it.get("playUrl") or it.get("url")
        if u and str(it.get("id")) == str(music_id):
            return u
    for it in items[:10]:
        if isinstance(it, dict):
            u = it.get("play") or it.get("music") or it.get("playUrl") or it.get("url")
            if u and music_id and str(it.get("id")) == str(music_id):
                return u
    return None


def cobalt_audio(url):
    payload = json.dumps({"url": url, "downloadMode": "audio", "audioFormat": "mp3"}).encode()
    req = urllib.request.Request("https://api.cobalt.tools/", data=payload, headers={"Accept": "application/json", "Content-Type": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = json.loads(r.read().decode("utf-8", "ignore"))
    except Exception as e:
        detail = ""
        try:
            detail = e.read()[:300].decode("utf-8", "ignore")
        except Exception:
            detail = str(e)[:160]
        print("cobalt error:", detail[:300])
        return None
    print(f"cobalt status={body.get('status')} error={str(body.get('error'))[:160]}")
    if body.get("status") in ("redirect", "stream", "success"):
        return body.get("url")
    return None


def tt_music_alternatives(resolved, music_id, music_title):
    clean = (resolved or "").split("?")[0]
    probes = [
        ("tikwm-source-music", "https://www.tikwm.com/api/?url=" + urllib.parse.quote(clean, safe="") + "&source=music"),
        ("tikwm-idonly", "https://www.tikwm.com/api/?url=" + urllib.parse.quote(f"https://www.tiktok.com/music/{music_id}", safe="")),
        ("aweme-music-detail", f"https://api16-normal-c-useast1a.tiktokv.com/aweme/v1/music/detail/?music_id={music_id}&device_platform=android&os=android&app_name=musical_ly&version_code=300000"),
        ("tt-api-detail", "https://www.tiktok.com/api/music/detail/?musicId=" + urllib.parse.quote(str(music_id), safe="")),
    ]
    for label, api in probes:
        try:
            _, raw = fetch(api)
            text = raw.decode("utf-8", "ignore").replace("\\u002F", "/").replace("\\/", "/")
            print(f"probe {label} HTTP ok len={len(text)}")
            m = re.search(r'"(?:playUrl|play_url)"\s*:\s*"(https:[^"]+)"', text)
            if m:
                print(f"probe {label} playUrl:", m.group(1)[:140])
                return m.group(1)
            try:
                data = json.loads(text)
                d = data.get("data") if isinstance(data, dict) else None
                if isinstance(d, dict):
                    print(f"probe {label} code={data.get('code')} msg={str(data.get('msg'))[:80]} keys={sorted(d.keys())[:24]}")
                    u = d.get("music") or d.get("play") or d.get("playUrl")
                    if isinstance(u, str) and u.startswith("http"):
                        return u
                else:
                    print(f"probe {label} code={data.get('code') if isinstance(data, dict) else '?'} snippet={text[:240]}")
            except Exception:
                print(f"probe {label} snippet={text[:240]}")
        except Exception as e:
            detail = ""
            try:
                detail = e.read()[:240].decode("utf-8", "ignore")
            except Exception:
                detail = str(e)[:160]
            print(f"probe {label} error:", detail[:240])
    return None


def find_play_urls(obj, out, depth=0):
    if depth > 8 or len(out) >= 5:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("playUrl", "play_url") and isinstance(v, str) and v.startswith("http"):
                out.append(v)
            find_play_urls(v, out, depth + 1)
    elif isinstance(obj, list):
        for v in obj[:60]:
            find_play_urls(v, out, depth + 1)


def tiktok_music_from_page(url):
    _, raw = fetch(url)
    html = raw.decode("utf-8", "ignore")
    text = html.replace("\\u002F", "/").replace("\\/", "/")
    for kw in ("playUrl", "playAddr", "musicInfo", "__UNIVERSAL_DATA", "SIGI_STATE", "mp3", "downloadAddr"):
        print(f"tt page kw {kw} count={text.count(kw)}")
    mscript = re.search(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', html, re.S)
    if mscript:
        try:
            data = json.loads(mscript.group(1))
            found = []
            find_play_urls(data, found)
            print(f"tt universal-data playUrls={len(found)} top_keys={sorted(data.keys())[:16] if isinstance(data, dict) else type(data).__name__}")
            for u in found:
                print("tt universal playUrl:", u[:140])
            if found:
                return found[0]
        except Exception as e:
            print("tt universal-data parse error:", str(e)[:160])
    for pat in (
        r'"music"\s*:\s*\{.{0,8000}?"playUrl"\s*:\s*"(https:[^"]+)"',
        r'property="(?:og:music[^"]*|og:audio[^"]*)"[^>]*content="([^"]+)"',
        r'"playUrl"\s*:\s*"(https:[^"]+)"',
        r'(https:[^"\'\s<>]+\.(?:mp3|m4a)[^"\'\s<>]*)',
    ):
        m = re.search(pat, text, re.S)
        if m:
            u = m.group(1).replace("&amp;", "&")
            print("tt page scrape candidate:", u[:140])
            return u
    for kw in ("playUrl", '"music"'):
        idx = text.find(kw)
        if idx >= 0:
            print(f"tt page snippet around {kw}:", text[max(0, idx - 120):idx + 320].replace("\n", " ")[:440])
    print("tt page scrape: no music url found, html len", len(text))
    return None



def strip_emoji(text):
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def detect_lang(text):
    if re.search(r"[\u3040-\u30ff]", text):
        return "ja"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "zh-CN"
    if re.search(r"[\uac00-\ud7af]", text):
        return "ko"
    if re.search(r"[\u0600-\u06ff]", text):
        return "ar"
    if re.search(r"[\u0400-\u04ff]", text):
        return "ru"
    words = set(re.findall(r"[a-z]+", text.lower()))
    id_words = {"halo", "yang", "dan", "di", "ke", "dari", "untuk", "dengan", "ini", "itu", "saya", "aku", "kamu", "apa", "kabar", "ganteng", "cantik", "terima", "kasih", "tolong", "selamat", "pagi", "malam"}
    en_words = {"hello", "thank", "thanks", "you", "the", "and", "is", "are", "what", "your", "please", "good", "morning"}
    return "id" if len(words & id_words) >= len(words & en_words) else "en"


def chunk_text(text, max_len=150):
    chunks = []
    cur = ""
    for word in text.split():
        if cur and len(cur) + 1 + len(word) > max_len:
            chunks.append(cur)
            cur = word
        else:
            cur = (cur + " " + word).strip()
    if cur:
        chunks.append(cur)
    return chunks


def do_tts(raw_text):
    text = strip_emoji(raw_text)
    if not text:
        sys.exit("teks kosong setelah emoji dibuang")
    if len(text) > 500:
        sys.exit("teks melebihi 500 karakter")
    lang = detect_lang(text)
    chunks = chunk_text(text, 150)
    print(f"tts lang={lang} chars={len(text)} chunks={len(chunks)}")
    parts = []
    for ch in chunks:
        url = (
            "https://translate.google.com/translate_tts"
            f"?ie=UTF-8&client=tw-ob&tl={lang}&q={urllib.parse.quote(ch)}"
        )
        status, raw = fetch(url)
        print(f"chunk HTTP {status} len={len(raw)}")
        if len(raw) < 500:
            sys.exit("respons TTS tidak valid")
        parts.append(raw)
    with open("audio.mp3", "wb") as f:
        f.write(b"".join(parts))
    print(f"OK audio.mp3 {sum(len(p) for p in parts)} bytes")


def do_search(query):
    # Fallback search .play bila YouTube Data API di VPS tidak tersedia/kuota habis:
    # yt-dlp flat search mengambil halaman hasil saja (cepat, tanpa download video).
    q = query.strip()
    if not q:
        sys.exit("query kosong")
    r = subprocess.run(
        ["yt-dlp"] + yt_cookie_args() + ["--flat-playlist", "--no-warnings", "-J", f"ytsearch5:{q}"],
        capture_output=True, text=True, timeout=300,
    )
    print("search stdout tail:", (r.stdout or "")[-400:])
    print("search stderr tail:", (r.stderr or "")[-600:])
    if r.returncode != 0:
        sys.exit("gagal search youtube")
    try:
        data = json.loads(r.stdout)
    except Exception as e:
        sys.exit(f"output search tidak valid: {e}")
    results = []
    for ent in (data.get("entries") or [])[:5]:
        if not ent or not ent.get("id"):
            continue
        results.append({
            "id": ent.get("id"),
            "title": ent.get("title") or ent.get("id"),
            "channel": ent.get("channel") or ent.get("uploader") or "",
            "duration": ent.get("duration") or 0,
            "url": ent.get("url") or f"https://www.youtube.com/watch?v={ent.get('id')}",
        })
    with open("results.json", "w") as f:
        json.dump(results, f)
    print(f"OK results.json {len(results)} items")


def do_cookietest():
    # Uji cookie untuk checker berkala 12 jam di bot: simulate ekstraksi 1 video uji
    # (tanpa download). Berhasil = cookie diterima YouTube di runner (tidak bot-check).
    # Dicoba multi-varian client seperti audiofast: client default saja terbukti rapuh
    # ("Requested format is not available") walau cookie valid.
    test_ids = ["LFrW8ua4oiU", "dQw4w9WgXcQ", "aqz-KE-bpKQ"]
    variants = [
        [],
        ["--extractor-args", "youtube:player_client=ios"],
        ["--extractor-args", "youtube:player_client=android"],
        ["--extractor-args", "youtube:player_client=tv"],
        ["--extractor-args", "youtube:player_client=web"],
    ]
    for vid in test_ids:
        url = f"https://www.youtube.com/watch?v={vid}"
        for extra in variants:
            try:
                r = subprocess.run(
                    ["yt-dlp"] + yt_cookie_args() + extra + ["--no-warnings", "--simulate", "-f", "ba/b", "-O", "%(title)s", url],
                    capture_output=True, text=True, timeout=180,
                )
            except Exception as e:
                print(f"cookietest {vid} error: {e}")
                continue
            title = (r.stdout or "").strip()
            if r.returncode == 0 and title:
                with open("cookiestatus.json", "w") as f:
                    json.dump({"ok": True, "id": vid, "title": title}, f)
                print(f"OK cookiestatus.json id={vid} title={title[:80]}")
                return
            print(f"cookietest {vid} gagal rc={r.returncode}: {(r.stderr or '')[-200:]}")
    sys.exit("cookietest gagal di semua video uji")


def main():
    url = sys.argv[1]
    fmt = sys.argv[2] if len(sys.argv) > 2 else "full"
    host = urllib.parse.urlparse(url).hostname or ""
    print(f"kind-host={host} format={fmt} url={url}")

    if fmt == "tts":
        do_tts(url)
        return

    if fmt == "search":
        do_search(url)
        return

    if fmt == "cookietest":
        do_cookietest()
        return

    is_tt = "tiktok" in host
    is_yt = "youtube" in host or "youtu.be" in host
    is_fb = "facebook" in host or "fb.watch" in host
    is_cc = "capcut" in host
    is_ig = "instagram" in host

    if fmt == "audiofast" and is_tt:
        try:
            _, music, _d = tiktok_nowm(url)
            if music:
                save(music, "audio.mp3")
                return
        except Exception as e:
            print("tikwm music error:", str(e)[:160])
        sys.exit("gagal mengambil audiofast tiktok")

    if fmt == "audiofast" and is_yt:
        # .play: ambil stream audio asli (utamakan m4a) TANPA konversi MP3,
        # supaya workflow tidak perlu install ffmpeg (hemat ~40 dtk apt).
        # Anti-bot: banyak varian extractor + PO token fallback + Cobalt relay.
        variants = [
            [],  # default (+ cookie bila ada)
            ["--extractor-args", "youtube:player_client=ios"],
            ["--extractor-args", "youtube:player_client=android"],
            ["--extractor-args", "youtube:player_client=mweb"],
            ["--extractor-args", "youtube:player_client=tv"],
            ["--extractor-args", "youtube:player_client=web"],
            ["--extractor-args", "youtube:player_client=web_embedded"],
            ["--extractor-args", "youtube:player_client=web_music"],
            ["--extractor-args", "youtube:player_client=tv_embedded"],
            ["--extractor-args", "youtube:po_token=auto"],
            ["--extractor-args", "youtube:visitor_data=auto"],
            ["--extractor-args", "youtube:po_token=auto", "--extractor-args", "youtube:visitor_data=auto"],
        ]
        for vi, extra in enumerate(variants):
            print(f"audiofast variant {vi}: {' '.join(extra) if extra else 'default'}")
            if run_ytdlp(extra + ["-f", "ba[ext=m4a]/ba", "-o", "audio.m4a", url], "audio.m4a"):
                print(f"audiofast sukses variant {vi}")
                return
        # Fallback Cobalt untuk YouTube (bypass yt-dlp bot check)
        cob = cobalt_audio(url)
        if cob:
            print("cobalt fallback success, downloading audio...")
            save(cob, "audio.mp3")
            return
        sys.exit("gagal mengambil audiofast (semua varian + Cobalt gagal)")

    if fmt == "audio" and (is_tt or is_yt):
        if is_tt:
            resolved = resolve_redirect(url)
            print("tt resolved url:", resolved[:220])
            candidates = tiktok_candidates(url, resolved)
            for cand in candidates:
                try:
                    _, music, _d = tiktok_nowm(cand)
                    if music:
                        save(music, "audio.mp3")
                        return
                except Exception as e:
                    print("tikwm music error:", str(e)[:160])
            mm = re.search(r"/music/([A-Za-z0-9\-]+)-(\d+)", resolved or "")
            if mm:
                music_title = mm.group(1).replace("-", " ")
                music_id = mm.group(2)
                print(f"tt music page: title={music_title[:80]} id={music_id}")
                try:
                    found_music = tt_music_alternatives(resolved, music_id, music_title)
                    if found_music:
                        save(found_music, "audio.mp3")
                        return
                except Exception as e:
                    print("tt music alternatives error:", str(e)[:160])
            scrape_targets = []
            for cand in (resolved, url):
                if cand and cand not in scrape_targets:
                    scrape_targets.append(cand)
            for cand in scrape_targets:
                try:
                    scraped = tiktok_music_from_page(cand)
                    if scraped:
                        save(scraped, "audio.mp3")
                        return
                except Exception as e:
                    print("tt page music error:", str(e)[:160])
            for cand in candidates:
                try:
                    cob = cobalt_audio(cand)
                    if cob:
                        save(cob, "audio.mp3")
                        return
                except Exception as e:
                    print("cobalt audio error:", str(e)[:160])
            if mm:
                print(f"tt music fallback: ytsearch by sound title: {music_title[:80]}")
                if yt_fallback_audio(music_title):
                    return
            if resolved:
                url = resolved
        audio_args = ["-x", "--audio-format", "mp3", "-o", "audio.mp3"]
        if is_yt:
            # Runner datacenter sering kena bot-check YouTube tanpa cookie.
            # Coba client player lain dulu; bila cookies.txt tersedia (secret),
            # percobaan pertama (default + cookie) yang akan berhasil.
            variants = [
                [],
                ["--extractor-args", "youtube:player_client=ios"],
                ["--extractor-args", "youtube:player_client=android"],
                ["--extractor-args", "youtube:player_client=tv"],
            ]
            for extra in variants:
                if run_ytdlp(extra + audio_args + [url], "audio.mp3"):
                    return
        elif is_tt:
            try:
                up = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--pre", "yt-dlp"], capture_output=True, text=True, timeout=300)
                ver = subprocess.run(["yt-dlp", "--version"], capture_output=True, text=True, timeout=60)
                print(f"yt-dlp nightly upgrade rc={up.returncode} version={(ver.stdout or '')[:80]} err_tail={(up.stderr or '')[-260:]}")
            except Exception as e:
                print("yt-dlp nightly upgrade error:", str(e)[:160])
            for extra in [
                [],
                ["--extractor-args", "tiktok:api_hostname=api16-normal-no-global.tiktokv.com"],
                ["--extractor-args", "tiktok:api_hostname=api22-normal-c-alisg.tiktokv.com"],
                ["--extractor-args", "tiktok:api_hostname=api16-normal-c-useast1a.tiktokv.com"],
            ]:
                if run_ytdlp(extra + audio_args + [url], "audio.mp3"):
                    return
        elif run_ytdlp(audio_args + [url], "audio.mp3"):
            return
        sys.exit("gagal mengambil audio")

    if is_ig:
        v = None
        try:
            v = ig_video_url(url)
        except Exception as e:
            print("ig resolver error:", str(e)[:200])
        if v:
            save(v, "video.mp4")
            return
        if run_ytdlp(["-o", "video.mp4", url], "video.mp4"):
            return
        sys.exit("media IG tidak ditemukan (privat?)")

    if is_tt and fmt == "nowm":
        resolved = resolve_redirect(url)
        print("tt resolved url:", resolved[:220])
        for cand in tiktok_candidates(url, resolved):
            try:
                play, _, tdata = tiktok_nowm(cand)
                images = tdata.get("images") if isinstance(tdata, dict) else None
                if images:
                    print("tt photo post: simpan gambar pertama:", str(images[0])[:140])
                    save(images[0], "image.jpg")
                    return
                if play:
                    save(play, "video.mp4")
                    return
            except Exception as e:
                print("tikwm error:", str(e)[:160])
        if run_ytdlp(["-o", "video.mp4", resolved or url], "video.mp4"):
            return
        sys.exit("gagal mengambil video tiktok tanpa watermark")

    if is_yt:
        if run_ytdlp([
            "-f", "bv*[ext=mp4][vcodec^=avc1][height<=1080]+ba[ext=m4a]/bv*[height<=1080]+ba/b[ext=mp4]/b",
            "--merge-output-format", "mp4", "-o", "video.mp4", url,
        ], "video.mp4"):
            return
        sys.exit("gagal mengambil video youtube")

    if is_fb:
        if run_ytdlp(["-o", "video.mp4", url], "video.mp4"):
            return
        sys.exit("gagal mengambil video facebook")

    if is_cc:
        if run_ytdlp(["-o", "video.mp4", url], "video.mp4"):
            return
        try:
            _, raw = fetch(url)
            html = raw.decode("utf-8", "ignore")
            mp4s = re.findall(r'https?://[^"\'\\\s<>]+\.mp4[^"\'\\\s<>]*', html)
            mp4s = [x.replace("&amp;", "&") for x in mp4s]
            print("capcut mp4 candidates:", len(mp4s))
            if mp4s:
                save(mp4s[0], "video.mp4")
                return
        except Exception as e:
            print("capcut scrape error:", str(e)[:160])
        sys.exit("gagal mengambil video capcut")

    # fallback umum
    if run_ytdlp(["-o", "video.mp4", url], "video.mp4"):
        return
    sys.exit("platform tidak dikenal / gagal download")


if __name__ == "__main__":
    main()
