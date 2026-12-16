"""Creative investigation: look at what viewers were actually served.

Assets are cached by file content and playback window, never by case.
"""
from __future__ import annotations

import hashlib
import io
import os
import subprocess

INSPECT = """You inspect ad creatives for a media agency. Report only what is visible or written. Never guess.
Several independent assets may follow, each with its own asset_id. Judge each one only from its own images.
Reply with JSON: {"assets": [{"asset_id": str, "summary": str (max 45 words), "visible_text": [str], "product": str, "scenes": [{"at": "00:01.5", "shows": str}],
"standout_detail": str}]}. Use the timestamps printed before each frame. For still images use an empty scenes list."""

GATE = """You are the placement reviewer. Decide whether each ad, AS SERVED, meets each numbered creative requirement.
Requirements are independent bookings: judge each alone. Different requirements may accept different ads.
Check the artwork or frames, the ad copy, the button label and the served duration against every clause, including exclusions.
A claim in the copy does not prove what the artwork shows. If the requirement names a format (image, video, caption-only, gallery), check it.
Exactly the evidence given counts. Reply with JSON: {"results": [{"requirement_id": str, "verdicts": [{"ad_id": str, "meets": true|false, "sure": true|false,
"evidence": str (the exact detail that decided it, max 30 words), "reference": str (timestamp, image detail or line of copy)}]}]}"""


def stamp(ms):
    return f"{ms // 60000:02d}:{(ms % 60000) / 1000:04.1f}"


def served_window(option):
    """(start, end) in ms of the footage that played, or None when not recorded."""
    seg = option.get("segments") or []
    return (min(s["segment_start_ms"] for s in seg), max(s["segment_end_ms"] for s in seg)) if seg else None


class Studio:
    def __init__(self, store, model):
        self.store, self.model, self._frames, self.seen = store, model, {}, {}

    def frames(self, path, window, count=6):
        """JPEG frames from the served window, as [(timestamp, bytes)]."""
        key = (path, window, count)
        if key not in self._frames:
            full = os.path.join(self.store.dataset, path)
            if path.lower().endswith(".mp4"):
                import imageio_ffmpeg
                exe = imageio_ffmpeg.get_ffmpeg_exe()
                if window:
                    start, end = window
                else:
                    info = next(iter(imageio_ffmpeg.read_frames(full)))
                    start, end = 0, int(info["duration"] * 1000)
                step, out = (end - start) / count, []
                for i in range(count):
                    ms = int(start + step * (i + 0.5)) if i else start + min(200, int(step / 2))
                    p = subprocess.run([exe, "-v", "error", "-ss", f"{ms / 1000:.3f}", "-i", full, "-frames:v", "1",
                                        "-vf", "scale='min(640,iw)':-2", "-f", "image2", "-c:v", "mjpeg", "-"], capture_output=True)
                    if p.stdout:
                        out.append((stamp(ms), p.stdout))
                self._frames[key] = out
            else:
                from PIL import Image
                im = Image.open(full).convert("RGB")
                im.thumbnail((900, 900))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=85)
                self._frames[key] = [(None, buf.getvalue())]
        return self._frames[key]

    def _content(self, ad_id, window, count):
        ad, files, out = self.store.ads[ad_id], self.store.media(ad_id), []
        kind = "no media attached (caption only)" if not files else "video" if files[0].endswith(".mp4") else \
            "single image" if len(files) == 1 else f"gallery of {len(files)} images, in order"
        served = f", served window {stamp(window[0])} to {stamp(window[1])} ({(window[1] - window[0]) / 1000:.1f}s)" if window else ""
        out.append(f"Format: {kind}{served}.")
        for n, f in enumerate(files, 1):
            for t, data in self.frames(f, window if f.endswith(".mp4") else None, count):
                out += [f"Frame at {t}:" if t else f"Image {n}:", {"image": data}]
        return out, ad

    def inspect_batch(self, items):
        """Describe up to a handful of distinct assets in one call. items: [(ad_id, window)]."""
        content, ids = [], {}
        for n, (ad_id, window) in enumerate(items, 1):
            ids[f"asset_{n}"] = self.fingerprint(ad_id, window)
            content += [f"=== asset_{n}"] + self._content(ad_id, window, 4)[0]
        got = {a.get("asset_id"): a for a in self.model.ask(INSPECT, content, "inspect_creative", 4000)["assets"]}
        for name, key in ids.items():
            if name not in got:
                raise ValueError(f"no description for {name}")
            self.seen[key] = {k: v for k, v in got[name].items() if k != "asset_id"}

    def describe(self, ad_id, window=None):
        """Content-hash lookup. Identical files and windows share one interpretation."""
        if not self.store.media(ad_id):
            return {"summary": "Caption only. No image or video is attached."}
        key = self.fingerprint(ad_id, window)
        if key not in self.seen:
            self.inspect_batch([(ad_id, window)])
        return self.seen[key]

    def gate(self, requirements, ads):
        """requirements: {id: text}; ads: [(ad_id, window)]. Returns {id: {ad_id: verdict}}."""
        content = []
        for ad_id, window in ads:
            parts, ad = self._content(ad_id, window, 5)
            content += [f"--- {ad_id}\nAd copy: {ad['ad_copy']}\nButton: {ad['cta'] or 'none'}"] + parts
        content += [f"Requirement {k}: {v}" for k, v in requirements.items()]
        reply = self.model.ask(GATE, content, "check_creative_requirement", 2500)
        out = {}
        for r in reply["results"]:
            out[r["requirement_id"]] = {v["ad_id"]: v for v in r["verdicts"] if isinstance(v.get("meets"), bool)}
        for k in requirements:
            if set(out.get(k, {})) != {a for a, _ in ads}:
                raise ValueError(f"incomplete verdicts for {k}")
        return out

    def fingerprint(self, ad_id, window=None):
        h = hashlib.sha256(repr(window).encode())
        for f in self.store.media(ad_id):
            h.update(open(os.path.join(self.store.dataset, f), "rb").read())
        return h.hexdigest()[:16]
