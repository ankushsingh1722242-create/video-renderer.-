import os
import uuid
import shutil
import asyncio
import subprocess

from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.responses import FileResponse
from pydantic import BaseModel
from PIL import Image, ImageDraw, ImageFont
import edge_tts

# ---------- Look & feel ----------
W, H = 1080, 1920
BG = (15, 17, 26)
FG = (255, 255, 255)
ACCENT = (255, 196, 0)
MUTED = (170, 175, 190)
CARD = (30, 34, 48)
YES = (46, 204, 113)
NO = (231, 76, 60)
FONT_BOLD = os.getenv("FONT_BOLD", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
FONT_REG = os.getenv("FONT_REG", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
VOICE = os.getenv("TTS_VOICE", "en-US-GuyNeural")

app = FastAPI()


class RenderRequest(BaseModel):
    script: dict


def font(size, bold=True):
    return ImageFont.truetype(FONT_BOLD if bold else FONT_REG, size)


def wrap(draw, text, fnt, max_w):
    words, lines, cur = str(text).split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=fnt) <= max_w:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def text_block(draw, text, fnt, y, color=FG, max_w=W - 160, gap=12):
    for line in wrap(draw, text, fnt, max_w):
        w = draw.textlength(line, font=fnt)
        draw.text(((W - w) / 2, y), line, font=fnt, fill=color)
        y += fnt.size + gap
    return y


def pill(draw, text, y, fill=ACCENT, color=BG, size=44):
    f = font(size)
    w = draw.textlength(text, font=f)
    pad, x = 36, (W - w) / 2
    draw.rounded_rectangle([x - pad, y, x + w + pad, y + size + 40], radius=40, fill=fill)
    draw.text((x, y + 18), text, font=f, fill=color)
    return y + size + 40


def draw_scene(scene, path):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    t = scene.get("type")

    if t in ("hook", "fact"):
        y = 600
        if scene.get("badge"):
            y = pill(d, str(scene["badge"]), y) + 80
        y = text_block(d, scene.get("title", ""), font(96), y) + 50
        text_block(d, scene.get("subtitle", ""), font(56, False), y, MUTED)

    elif t == "card":
        y = 380
        if scene.get("step"):
            text_block(d, str(scene["step"]), font(160), y, ACCENT)
            y += 230
        y = text_block(d, scene.get("title", ""), font(100), y) + 30
        if scene.get("tag"):
            y = pill(d, str(scene["tag"]), y, size=40) + 90
        pf = font(52, False)
        for p in (scene.get("points") or [])[:4]:
            lines = wrap(d, p, pf, W - 320)
            h = len(lines) * 64 + 60
            d.rounded_rectangle([100, y, W - 100, y + h], radius=28, fill=CARD)
            d.ellipse([140, y + h / 2 - 14, 168, y + h / 2 + 14], fill=ACCENT)
            ly = y + 30
            for l in lines:
                d.text((200, ly), l, font=pf, fill=FG)
                ly += 64
            y += h + 30

    elif t == "table":
        y = 360
        y = text_block(d, scene.get("title", ""), font(84), y, ACCENT) + 80
        headers = scene.get("headers") or []
        rows = scene.get("rows") or []
        cols = max(len(headers), max((len(r) for r in rows), default=1), 1)
        x0 = 60
        cw = (W - 2 * x0) / cols

        def row(vals, y, hdr=False):
            h = 170
            d.rounded_rectangle([x0, y, W - x0, y + h - 16], radius=24, fill=ACCENT if hdr else CARD)
            for i, v in enumerate(vals[:cols]):
                v = str(v)
                cx = x0 + cw * i + cw / 2
                if hdr:
                    col = BG
                elif v.upper() == "YES":
                    col = YES
                elif v.upper() == "NO":
                    col = NO
                else:
                    col = FG
                f = font(38 if hdr else 48)
                ls = wrap(d, v, f, cw - 30)[:2]
                ty = y + (h - 16) / 2 - len(ls) * (f.size + 6) / 2
                for l in ls:
                    d.text((cx - d.textlength(l, font=f) / 2, ty), l, font=f, fill=col)
                    ty += f.size + 6
            return y + h

        if headers:
            y = row(headers, y, True)
        for r in rows:
            y = row(r, y)

    else:
        text_block(d, scene.get("title", ""), font(90), 800)

    img.save(path)


async def tts(text, path):
    await edge_tts.Communicate(text or " ", VOICE).save(path)


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-2000:])


@app.get("/")
def health():
    return {"status": "ok"}


@app.post("/render")
async def render(req: RenderRequest, bg: BackgroundTasks):
    scenes = req.script.get("scenes") or []
    if not scenes:
        raise HTTPException(400, "script.scenes is empty")

    work = f"/tmp/{uuid.uuid4().hex}"
    os.makedirs(work)
    try:
        parts = []
        for i, s in enumerate(scenes):
            img, aud, out = f"{work}/s{i}.png", f"{work}/s{i}.mp3", f"{work}/s{i}.mp4"
            draw_scene(s, img)
            await tts(s.get("narration", ""), aud)
            await asyncio.to_thread(run, [
                "ffmpeg", "-y", "-loop", "1", "-i", img, "-i", aud,
                "-af", "apad=pad_dur=0.4",
                "-c:v", "libx264", "-tune", "stillimage", "-preset", "veryfast",
                "-pix_fmt", "yuv420p", "-r", "30",
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                "-shortest", out,
            ])
            parts.append(out)

        lst = f"{work}/list.txt"
        with open(lst, "w") as fh:
            fh.write("".join(f"file '{p}'\n" for p in parts))
        final = f"{work}/final.mp4"
        await asyncio.to_thread(run, [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", lst,
            "-c", "copy", "-movflags", "+faststart", final,
        ])
    except Exception as e:
        shutil.rmtree(work, ignore_errors=True)
        raise HTTPException(500, f"Render failed: {e}")

    bg.add_task(shutil.rmtree, work, True)
    return FileResponse(final, media_type="video/mp4", filename="short.mp4")
          
