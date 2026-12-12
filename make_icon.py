#!/usr/bin/env python3
"""Draw Muse Agent icon: dark rounded square, white M, small green status dot."""
from PIL import Image, ImageDraw

S = 256
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle([8, 8, S - 8, S - 8], radius=56, fill=(23, 32, 54, 255))
# M as thick polyline
pts = [(58, 188), (58, 68), (128, 150), (198, 68), (198, 188)]
d.line(pts, fill=(255, 255, 255, 255), width=30, joint="curve")
for x, y in pts:
    d.ellipse([x - 15, y - 15, x + 15, y + 15], fill=(255, 255, 255, 255))
# green status dot bottom-right
d.ellipse([176, 176, 232, 232], fill=(46, 204, 113, 255), outline=(23, 32, 54, 255), width=8)
img.save("icon.png")
img.save("icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icon.png + icon.ico written")
