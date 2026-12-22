#!/usr/bin/env python3
"""
Zero-AI-Credit Earnings Discussion Transcript Extractor (for GitHub Actions Ubuntu runner).

Extracts transcripts from MSX Earnings Discussion links without any paid AI credits
and without requiring local Mac installs when run in GitHub Actions:
  1. YouTube links -> free YouTube captions/subtitles (`youtube-transcript-api` or `yt-dlp`).
  2. Direct MP4 / webcast audio (or YouTube without captions) -> `yt-dlp` + `ffmpeg` + `faster-whisper` (CPU int8).

Writes: data/earnings_transcripts.json (keyed by canonical media key, e.g. "yt:<video_id>" or URL).
"""

import argparse
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
OUT_PATH = os.path.join(DATA_DIR, "earnings_transcripts.json")

NON_DOWNLOADABLE_HOSTS = (
    "teams.microsoft.com/l/meetup-join",
    "zoom.us/j/",
    "webex.com/meet/",
)


def normalize_media_url(url):
    """Unwrap Outlook SafeLinks and strip trailing PDF stream artifacts (e.g. ')Tj')."""
    u = str(url or "").strip()
    if not u:
        return ""
    # Strip trailing PDF text-object artifacts / stray punctuation attached during PDF extraction
    u = re.sub(r"\)[Tt][Jj]$", "", u).strip()
    u = u.rstrip(").,;]>")
    # Unwrap Outlook SafeLinks wrappers (e.g. eur02/eur04.safelinks.protection.outlook.com/?url=...)
    parsed = urllib.parse.urlparse(u)
    if "safelinks.protection.outlook.com" in (parsed.netloc or "").lower():
        qs = urllib.parse.parse_qs(parsed.query)
        if qs.get("url"):
            inner = urllib.parse.unquote(qs["url"][0]).strip()
            if inner and inner != u:
                return normalize_media_url(inner)
    return u


def is_truncated_youtube_url(url):
    """Return True for YouTube URLs whose video ID is shorter than 11 characters."""
    u = normalize_media_url(url)
    if "youtu" not in u.lower():
        return False
    return extract_youtube_id(u) is None


def extract_youtube_id(url):
    u = normalize_media_url(url)
    m = re.search(r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|embed/|shorts/|live/))([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])", u)
    if m:
        return m.group(1)
    parsed = urllib.parse.urlparse(u)
    qs = urllib.parse.parse_qs(parsed.query)
    if "v" in qs and qs["v"]:
        vid = qs["v"][0]
        if re.match(r"^[A-Za-z0-9_-]{11}$", vid):
            return vid
    return None


def canonical_media_key(url):
    u = normalize_media_url(url)
    vid = extract_youtube_id(u)
    if vid:
        return f"yt:{vid}"
    return u.split("#")[0]


def clean_transcript_text(segments):
    """Join caption/whisper segments into readable paragraphs capped at 50k chars."""
    lines = []
    buf = []
    for seg in segments:
        txt = re.sub(r"\s+", " ", str(seg or "")).strip()
        if not txt or txt in ("[Music]", "[Applause]", "[BLANK_AUDIO]"):
            continue
        buf.append(txt)
        if len(" ".join(buf)) >= 320 and txt.endswith((".", "?", "!", "؟")):
            lines.append(" ".join(buf))
            buf = []
    if buf:
        lines.append(" ".join(buf))
    out = "\n\n".join(lines).strip()
    return out[:50000]


def fetch_youtube_captions(video_id):
    """Try youtube-transcript-api (v1.x or v0.6.x) for English/Arabic captions (0 AI credits)."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError:
        return None, None

    try:
        api = YouTubeTranscriptApi()
        if hasattr(api, "fetch"):
            fetched = api.fetch(video_id, languages=["en", "en-US", "en-GB", "ar"])
            segs = [getattr(s, "text", None) or (s.get("text") if isinstance(s, dict) else "") for s in fetched]
            lang = getattr(fetched, "language_code", "en")
            txt = clean_transcript_text(segs)
            if txt:
                return txt, lang
        elif hasattr(YouTubeTranscriptApi, "get_transcript"):
            tlist = YouTubeTranscriptApi.get_transcript(video_id, languages=["en", "en-US", "en-GB", "ar"])
            txt = clean_transcript_text([s.get("text", "") for s in tlist])
            if txt:
                return txt, "en"
    except Exception:
        pass
    return None, None


def transcribe_with_whisper(url, model_size="base", item_timeout=240):
    """Download audio via yt-dlp/ffmpeg and transcribe locally with faster-whisper (0 AI credits)."""
    url = normalize_media_url(url)
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return None, "missing_faster_whisper"

    with tempfile.TemporaryDirectory() as tmpdir:
        audio_tpl = os.path.join(tmpdir, "audio.%(ext)s")
        wav_path = os.path.join(tmpdir, "audio_16k.wav")
        try:
            import shutil, sys
            ffmpeg_bin = shutil.which("ffmpeg")
            if not ffmpeg_bin:
                try:
                    import imageio_ffmpeg
                    ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
                except Exception:
                    ffmpeg_bin = "ffmpeg"
            yt_dlp_cmd = [shutil.which("yt-dlp")] if shutil.which("yt-dlp") else [sys.executable, "-m", "yt_dlp"]
            cmd = yt_dlp_cmd + [
                "--no-playlist",
                "--quiet",
                "--no-warnings",
                "--socket-timeout",
                "20",
                "--ffmpeg-location",
                ffmpeg_bin,
                "-x",
                "--audio-format",
                "wav",
                "-o",
                audio_tpl,
                url,
            ]
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=90)
            src_audio = next(
                (os.path.join(tmpdir, f) for f in os.listdir(tmpdir) if f.startswith("audio.")),
                None,
            )
            if not src_audio:
                return None, "download_empty"
            subprocess.run(
                [ffmpeg_bin, "-y", "-i", src_audio, "-ar", "16000", "-ac", "1", wav_path],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
            )
            worker_code = (
                "import json, sys; "
                "from faster_whisper import WhisperModel; "
                "m = WhisperModel(sys.argv[2], device='cpu', compute_type='int8'); "
                "segs, info = m.transcribe(sys.argv[1], beam_size=3, vad_filter=True); "
                "print(json.dumps({'lang': getattr(info, 'language', 'en') or 'en', 'texts': [s.text for s in segs]}))"
            )
            res = subprocess.run(
                [sys.executable, "-c", worker_code, wav_path, model_size],
                check=True,
                capture_output=True,
                text=True,
                timeout=item_timeout,
            )
            payload = json.loads(res.stdout.strip().splitlines()[-1])
            txt = clean_transcript_text(payload.get("texts") or [])
            if txt:
                return txt, payload.get("lang") or "en"
            return None, "empty_transcript"
        except subprocess.TimeoutExpired:
            return None, f"timeout_{item_timeout}s"
        except subprocess.CalledProcessError as e:
            err_lines = [ln.strip() for ln in (e.stderr or e.stdout or "").splitlines() if ln.strip()]
            detail = err_lines[-1] if err_lines else str(e)
            return None, detail[:240]
        except Exception as e:
            return None, str(e)[:240]


def collect_targets(tickers_filter=""):
    idx = json.load(open(os.path.join(DATA_DIR, "index.json"), encoding="utf-8"))
    all_tickers = [c["ticker"] for c in idx.get("companies") or []]
    if tickers_filter:
        tset = {x.strip().upper() for x in tickers_filter.split(",") if x.strip()}
        all_tickers = [t for t in all_tickers if t in tset]

    targets = []
    seen_keys = set()
    for sym in all_tickers:
        fpath = os.path.join(DATA_DIR, f"{sym}.json")
        if not os.path.exists(fpath):
            continue
        d = json.load(open(fpath, encoding="utf-8"))
        for ed in d.get("earningsDiscussions") or []:
            for lk in ed.get("links") or []:
                if lk.get("type") != "recording":
                    continue
                url = normalize_media_url(lk.get("url") or "")
                if not url or any(h in url.lower() for h in NON_DOWNLOADABLE_HOSTS):
                    continue
                mkey = canonical_media_key(url)
                if mkey in seen_keys:
                    continue
                seen_keys.add(mkey)
                targets.append({
                    "ticker": sym,
                    "period": ed.get("period") or "",
                    "title": ed.get("title") or "",
                    "url": url,
                    "mediaKey": mkey,
                    "youtubeId": extract_youtube_id(url),
                })
    # Prioritize direct non-YouTube recordings (.mp4 / webcasts) first so cloud batches don't stall on YouTube bot-checks
    targets.sort(key=lambda t: (1 if t["youtubeId"] else 0, t["ticker"]))
    return targets


def main():
    ap = argparse.ArgumentParser(description="Zero-AI-credit earnings call transcript extractor")
    ap.add_argument("--tickers", default="", help="Optional comma-separated tickers")
    ap.add_argument("--only-missing", action="store_true", help="Skip media keys already in earnings_transcripts.json")
    ap.add_argument("--skip-whisper", action="store_true", help="Only fetch YouTube captions, skip Whisper fallback")
    ap.add_argument("--whisper-model", default="base", help="faster-whisper model size (tiny, base, small)")
    ap.add_argument("--max", type=int, default=60, help="Max recordings to process per run (0 = all)")
    ap.add_argument("--item-timeout", type=int, default=240, help="Max seconds for Whisper per recording before skipping")
    ap.add_argument("--skip-log", default="", help="Optional path to write JSON list of skipped recordings")
    args = ap.parse_args()

    existing = json.load(open(OUT_PATH, encoding="utf-8")) if os.path.exists(OUT_PATH) else {}
    targets = collect_targets(args.tickers)
    if args.only_missing:
        targets = [t for t in targets if t["mediaKey"] not in existing]
    if args.max and args.max > 0:
        targets = targets[: args.max]

    print(f"Processing {len(targets)} earnings call recordings (existing={len(existing)})...")
    t0 = time.time()
    added = 0
    skipped = []

    for i, t in enumerate(targets, 1):
        mkey = t["mediaKey"]
        yt_id = t["youtubeId"]
        txt = None
        src = None
        lang = "en"
        skip_reason = "no_captions_or_audio"

        if is_truncated_youtube_url(t["url"]):
            skip_reason = "truncated_youtube_id"
        elif yt_id:
            txt, lang = fetch_youtube_captions(yt_id)
            if txt:
                src = "youtube_captions"

        if not txt and not args.skip_whisper and skip_reason != "truncated_youtube_id":
            txt, lang_or_err = transcribe_with_whisper(
                t["url"], model_size=args.whisper_model, item_timeout=args.item_timeout
            )
            if txt:
                src = f"whisper_{args.whisper_model}"
                lang = lang_or_err
            elif lang_or_err:
                skip_reason = lang_or_err

        if txt:
            existing[mkey] = {
                "ticker": t["ticker"],
                "url": t["url"],
                "source": src,
                "language": lang,
                "updatedAt": time.strftime("%Y-%m-%d"),
                "transcript": txt,
            }
            added += 1
            print(f"  [{i}/{len(targets)}] {t['ticker']:5s} ({time.time()-t0:5.1f}s) OK [{src}, {lang}, {len(txt)} chars]")
        else:
            skipped.append({
                "ticker": t["ticker"],
                "period": t.get("period") or "",
                "url": t["url"],
                "reason": skip_reason,
            })
            print(f"  [{i}/{len(targets)}] {t['ticker']:5s} ({time.time()-t0:5.1f}s) SKIP ({skip_reason})")

        if i % 5 == 0 or i == len(targets):
            with open(OUT_PATH, "w", encoding="utf-8") as f:
                json.dump(existing, f, indent=2, ensure_ascii=False)
            if args.skip_log:
                with open(args.skip_log, "w", encoding="utf-8") as sf:
                    json.dump(skipped, sf, indent=2, ensure_ascii=False)

    print(f"Done! Added {added} transcripts, skipped {len(skipped)} (total={len(existing)}) -> {OUT_PATH}")


if __name__ == "__main__":
    main()
