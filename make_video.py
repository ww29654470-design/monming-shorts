#!/usr/bin/env python3
# 莫名知道 v2：自製動態圖形 Shorts，無搬運素材
import os, math, json, subprocess, shutil
from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 720, 1280, 24
OUT = "output"
os.makedirs(OUT, exist_ok=True)
content_path = os.path.join(OUT, "content.json")
if not os.path.exists(content_path):
    raise SystemExit("找不到 output/content.json；請先執行 research.py")
with open(content_path, encoding="utf-8") as f:
    content = json.load(f)

FONT_PATH = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
if not os.path.exists(FONT_PATH):
    raise RuntimeError("找不到中文字型 fonts-noto-cjk")

def font(size):
    return ImageFont.truetype(FONT_PATH, size, index=0)

def wrap(draw, text, f, width):
    lines, line = [], ""
    for ch in str(text):
        test = line + ch
        if draw.textbbox((0, 0), test, font=f)[2] <= width:
            line = test
        else:
            if line:
                lines.append(line)
            line = ch
    if line:
        lines.append(line)
    return lines

def draw_chart(draw, values, y0=760):
    if len(values) < 2:
        return
    x0, x1, y1 = 95, 625, 1040
    vals = [float(v["close"]) for v in values]
    low, high = min(vals), max(vals)
    span = max(high - low, 1)
    pts = []
    for i, val in enumerate(vals):
        x = x0 + (x1-x0) * i / max(len(vals)-1, 1)
        y = y1 - (val-low) / span * 210
        pts.append((int(x), int(y)))
    draw.rounded_rectangle((70, y0, 650, 1080), radius=24, outline=(72, 125, 180), width=3)
    for i in range(4):
        y = y0 + 65 + i*65
        draw.line((95, y, 625, y), fill=(34, 58, 88), width=2)
    for a, b in zip(pts, pts[1:]):
        draw.line((a[0], a[1], b[0], b[1]), fill=(60, 220, 190), width=7)
    for x, y in pts:
        draw.ellipse((x-8, y-8, x+8, y+8), fill=(255, 220, 110))
    draw.text((95, 1010), f"最新收盤 {vals[-1]:,.2f}", font=font(25), fill=(245,248,255))
    draw.text((95, 1045), f"{values[-1]['date']}", font=font(20), fill=(165,190,215))

def frame(t, duration):
    im = Image.new("RGB", (W, H), (8, 15, 34))
    d = ImageDraw.Draw(im)
    # 自製動態裝飾
    for i in range(9):
        x = int((i*111 + t*(28+i*4)) % (W+100))-50
        y = int(180 + (i%4)*240 + 24*math.sin(t*1.2+i))
        r = 12 + (i*5)%24
        d.ellipse((x-r,y-r,x+r,y+r), outline=(30,75,125), width=3)
    d.rounded_rectangle((38, 45, 682, 1235), radius=34, outline=(54,112,170), width=3)
    d.text((72, 75), "莫名知道  •  每天多懂一點", font=font(25), fill=(125,220,255))
    d.rounded_rectangle((72, 125, 648, 136), radius=5, fill=(35,48,75))
    d.rounded_rectangle((72, 125, 72+int(576*t/duration), 136), radius=5, fill=(70,205,220))

    scenes = content["scenes"]
    idx = min(len(scenes)-1, int(t / duration * len(scenes)))
    scene = scenes[idx]
    text = scene.get("text", "") if isinstance(scene, dict) else str(scene)
    visual = scene.get("visual", "") if isinstance(scene, dict) else ""
    title = content.get("title", "")
    d.text((72, 190), f"{content.get('category','知識')}  |  {idx+1}/{len(scenes)}",
           font=font(22), fill=(150,205,230))
    hf = font(48)
    y = 330
    for line in wrap(d, title, hf, 540)[:2]:
        box = d.textbbox((0,0), line, font=hf)
        d.text(((W-(box[2]-box[0]))/2, y), line, font=hf,
               fill=(255,225,125), stroke_width=2, stroke_fill=(15,25,45))
        y += 70
    bf = font(39)
    y = 500
    for line in wrap(d, text, bf, 540)[:4]:
        box = d.textbbox((0,0), line, font=bf)
        d.text(((W-(box[2]-box[0]))/2, y), line, font=bf,
               fill=(245,248,255))
        y += 62

    if content.get("category") == "股票數據" and idx >= 2:
        draw_chart(d, content.get("chart_values", []), 760)
        d.text((75, 1110), "非投資建議｜行情可能延遲", font=font(21), fill=(255,190,140))
    elif visual:
        d.rounded_rectangle((105, 790, 615, 1010), radius=28,
                            fill=(15,31,58), outline=(45,105,150), width=2)
        for line_index, line in enumerate(wrap(d, visual, font(27), 450)[:3]):
            d.text((140, 835 + line_index*48), line, font=font(27), fill=(135,220,225))
    source_names = "、".join(s.get("name","") for s in content.get("sources", [])[:3])
    if source_names:
        d.text((72, 1165), "資料來源：" + source_names[:26], font=font(18), fill=(155,175,200))
    d.text((72, 1200), "自製動畫｜查證未通過不發布", font=font(18), fill=(120,150,180))
    return im

duration = 30
frames_dir = os.path.join(OUT, "frames")
os.makedirs(frames_dir, exist_ok=True)
for n in range(duration * FPS):
    frame(n/FPS, duration).save(os.path.join(frames_dir, f"{n:05d}.png"))

today = content.get("date", "daily").replace("-", "")
video = os.path.join(OUT, f"moming_shorts_{today}.mp4")
subprocess.run([
    "ffmpeg", "-y", "-framerate", str(FPS), "-i", f"{frames_dir}/%05d.png",
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS),
    "-movflags", "+faststart", video
], check=True)

sources_text = "\n".join(
    f"- {s.get('name','來源')}: {s.get('url','')}" for s in content.get("sources", [])
)
description = content.get("description", "") + "\n\n資料來源：\n" + sources_text
description += "\n\n#Shorts #莫名知道"
metadata = {
    "title": content.get("title", "莫名知道每日短片") + "｜莫名知道",
    "description": description,
    "tags": list(dict.fromkeys(content.get("tags", []) + ["Shorts", "莫名知道"]))
}
with open(os.path.join(OUT, f"moming_shorts_{today}.json"), "w", encoding="utf-8") as f:
    json.dump(metadata, f, ensure_ascii=False, indent=2)
print("Created:", video)
