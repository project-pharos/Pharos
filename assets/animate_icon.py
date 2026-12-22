#!/usr/bin/env python3
"""Draws assets/icon.gif: the icon of assets/icon.svg with its light turning.  Needs Pillow.

The two beams are one light seen from the side.  As it turns, the beams get shorter, the light points
at the viewer for a moment (a short glow), and the beams grow again on the other side.
"""
import math
import os

from PIL import Image, ImageDraw, ImageFilter

SIZE, OVER, FRAMES, FRAME_MS = 256, 4, 32, 55
UNIT = SIZE * OVER / 32                      # the drawing uses the 32 x 32 grid of the SVG
NAVY, AMBER, WHITE = (0x18, 0x22, 0x3F), (0xF2, 0xA5, 0x0C), (255, 255, 255)


def px(points):
    return [(x * UNIT, y * UNIT) for x, y in points]


def layer():
    return Image.new("RGBA", (SIZE * OVER, SIZE * OVER), (0, 0, 0, 0))


def frame(turn):
    """One picture; ``turn`` runs from 0 to 1 while the light makes half a revolution."""
    angle = turn * math.pi
    reach, near = math.cos(angle), math.sin(angle)           # sideways length, and how much it faces the viewer
    canvas = layer()
    ImageDraw.Draw(canvas).rounded_rectangle(px([(0, 0), (32, 32)]), radius=8 * UNIT, fill=NAVY + (255,))
    shape = canvas.getchannel("A")

    for side, strength in ((1, 0.6 + 0.25 * near), (-1, 0.6 - 0.25 * near)):
        length = 11 * reach * side                           # the far beam is the dimmer one
        if abs(length) < 0.15:
            continue
        beam = layer()
        start = 16 + math.copysign(2, length)
        ImageDraw.Draw(beam).polygon(px([(start, 11), (start + length, 8), (start + length, 14)]),
                                     fill=AMBER + (round(255 * strength),))
        canvas = Image.alpha_composite(canvas, beam)

    glow = layer()
    size = 2.5 + 5.5 * near ** 8
    ImageDraw.Draw(glow).ellipse(px([(16 - size, 11 - size), (16 + size, 11 + size)]),
                                 fill=(255, 214, 110, round(70 + 150 * near ** 8)))
    glow = glow.filter(ImageFilter.GaussianBlur(1.6 * UNIT))
    canvas = Image.alpha_composite(canvas, glow)

    draw = ImageDraw.Draw(canvas)
    tower = px([(12.8, 27), (14.2, 14), (17.8, 14), (19.2, 27)])
    draw.line(tower + tower[:2], fill=WHITE + (255,), width=round(1.6 * UNIT), joint="curve")
    lamp = tuple(round(a + (b - a) * 0.45 * near ** 8) for a, b in zip(AMBER, (255, 236, 170)))
    draw.rounded_rectangle(px([(14.2, 9), (17.8, 13)]), radius=0.8 * UNIT, fill=lamp + (255,))

    canvas.putalpha(shape)                                   # nothing reaches beyond the rounded square
    return canvas.resize((SIZE, SIZE), Image.LANCZOS)


def for_gif(picture):
    """Palette picture with the corners transparent (a GIF knows only fully transparent or not)."""
    alpha = picture.getchannel("A")
    solid = Image.new("RGBA", picture.size, NAVY + (255,))
    solid.alpha_composite(picture)
    out = solid.convert("RGB").quantize(colors=96, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    out.paste(255, mask=alpha.point(lambda value: 255 if value < 128 else 0))
    return out


def main():
    frames = [for_gif(frame(index / FRAMES)) for index in range(FRAMES)]
    target = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.gif")
    frames[0].save(target, save_all=True, append_images=frames[1:], duration=FRAME_MS, loop=0, transparency=255,
                   disposal=2, optimize=True)
    print(target, os.path.getsize(target), "bytes,", len(frames), "frames")


if __name__ == "__main__":
    main()
