"""Draws Yahoo's own emojis: small glowing orbs, like its profile picture.

    python make_emojis.py   ->  yahoo/emoji_art/*.png with emoji_swap.json, and docs/emojis.png to look at

The bot uploads them itself when it starts. One that's there already is skipped, so a redrawn one needs a new name.
Needs Pillow. Each symbol is drawn at 4x in three key colours, then recoloured onto the orb and made small."""
import json
import math
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter

PREFIX = "yh_"
S, OUT = 512, 128
HERE = os.path.dirname(os.path.abspath(__file__))
MAIN, ACC, CUT = (255, 0, 0), (0, 255, 0), (0, 0, 255)      # symbol, detail, cut-out

WHITE = ((255, 255, 255), (226, 214, 255))
PINK = ((255, 158, 226), (255, 104, 206))
GREEN = ((150, 255, 196), (52, 224, 140))
RED = ((255, 150, 160), (255, 72, 98))
AMBER = ((255, 224, 140), (255, 176, 48))


def gradient(pair, start=90, end=S - 90):
    img = Image.new("RGB", (S, S))
    d = ImageDraw.Draw(img)
    for y in range(S):
        t = min(1, max(0, (y - start) / (end - start)))
        d.line([(0, y), (S, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(*pair)))
    return img


def make_orb():
    """Dark in the middle, pink light from the top left, blue from the bottom right, and a bright rim."""
    orb = gradient(((46, 16, 92), (22, 14, 74)), 0, S)
    for color, spot in (((214, 58, 200), [-70, -90, 250, 190]), ((86, 84, 255), [230, 330, 600, 640])):
        light = Image.new("RGB", (S, S))
        ImageDraw.Draw(light).ellipse(spot, fill=color)
        orb = ImageChops.screen(orb, light.filter(ImageFilter.GaussianBlur(62)))
    rim = Image.new("L", (S, S), 0)
    ImageDraw.Draw(rim).ellipse([14, 14, S - 14, S - 14], outline=255, width=20)
    orb.paste(gradient(((255, 190, 246), (150, 142, 255)), 0, S), (0, 0), rim)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse([14, 14, S - 14, S - 14], fill=255)
    orb.putalpha(mask)
    return orb


ORB = make_orb()


def make(draw, main=WHITE, detail=PINK):
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    draw(ImageDraw.Draw(layer))
    *keys, alpha = layer.split()
    img, none = ORB.copy(), Image.new("L", (S, S), 0)
    for key, fill in zip(keys, (gradient(main), gradient(detail), ORB.convert("RGB"))):
        img.paste(fill, (0, 0), Image.composite(alpha, none, key.point(lambda v: 255 if v > 127 else 0)))
    return img.resize((OUT, OUT), Image.LANCZOS)


# ── Pens ─────────────────────────────────────────────────────────────────────

def dot(d, x, y, r, fill=MAIN):
    d.ellipse([x - r, y - r, x + r, y + r], fill=fill)


def line(d, points, width=40, fill=MAIN):
    d.line(points, fill=fill, width=width, joint="curve")
    for x, y in points:
        dot(d, x, y, width / 2 - 1, fill)


def box(d, x0, y0, x1, y1, r=24, fill=MAIN):
    d.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=fill)


def arc(d, x, y, r, start, end, width=40, fill=MAIN):
    d.arc([x - r, y - r, x + r, y + r], start, end, fill=fill, width=width)
    for a in (start, end):
        a = math.radians(a)
        dot(d, x + (r - width / 2) * math.cos(a), y + (r - width / 2) * math.sin(a), width / 2 - 1, fill)


def star_points(x, y, big, small, n=5, turn=-90):
    return [(x + r * math.cos(a), y + r * math.sin(a)) for i in range(n * 2)
            for r, a in [(small if i % 2 else big, math.radians(i * 180 / n + turn))]]


def shield_shape(d, fill=MAIN, grow=0):
    g = grow
    d.polygon([(256, 98 - g), (388 + g, 142 - g / 2), (388 + g, 254), (366 + g / 2, 324), (318, 380 + g / 2), (256, 416 + g),
               (194, 380 + g / 2), (146 - g / 2, 324), (124 - g, 254), (124 - g, 142 - g / 2)], fill=fill)


def bubble(d, x0, y0, x1, y1, fill=MAIN):
    box(d, x0, y0, x1, y1, 58, fill)
    d.polygon([(x0 + 40, y1 - 30), (x0 + 34, y1 + 58), (x0 + 128, y1 - 10)], fill=fill)


# ── Symbols ──────────────────────────────────────────────────────────────────

def orb(d):
    d.polygon(star_points(236, 270, 166, 50, 4), fill=MAIN)
    d.polygon(star_points(374, 148, 70, 22, 4), fill=ACC)


def people(d):
    dot(d, 256, 186, 74)
    d.pieslice([122, 282, 390, 550], 180, 360, fill=MAIN)


def messages(d):
    bubble(d, 104, 132, 408, 338)
    for x in (182, 256, 330):
        dot(d, x, 235, 23, CUT)


def channels(d):
    line(d, [(218, 122), (186, 390)], 42)
    line(d, [(326, 122), (294, 390)], 42)
    line(d, [(132, 204), (392, 204)], 42)
    line(d, [(120, 308), (380, 308)], 42)


def roles(d):
    d.polygon([(114, 116), (256, 116), (404, 264), (264, 404), (114, 258)], fill=MAIN)
    dot(d, 186, 188, 32, CUT)


def party(d):
    d.polygon([(100, 412), (186, 188), (324, 326)], fill=MAIN)
    d.line([(150, 282), (232, 366)], fill=CUT, width=24)
    line(d, [(272, 208), (300, 118)], 32, ACC)
    line(d, [(314, 258), (404, 226)], 32, ACC)
    dot(d, 384, 134, 27)
    dot(d, 214, 122, 20, ACC)
    dot(d, 392, 322, 20, ACC)


def memory(d):
    d.polygon([(148, 100), (364, 100), (364, 420), (256, 336), (148, 420)], fill=MAIN)
    d.polygon(star_points(256, 208, 66, 28), fill=CUT)


def catch_up(d):
    for x in (174, 338):
        d.ellipse([x - 74, 146, x + 74, 366], fill=MAIN)
        dot(d, x + 22, 272, 38, CUT)


def shield(d):
    shield_shape(d)
    line(d, [(196, 254), (242, 300), (320, 204)], 42, CUT)


def gear(d):
    for i in range(8):
        a = math.radians(i * 45)
        line(d, [(256, 256), (256 + 136 * math.cos(a), 256 + 136 * math.sin(a))], 62)
    dot(d, 256, 256, 116)
    dot(d, 256, 256, 50, CUT)


def undo(d):
    arc(d, 262, 280, 128, 215, 450, 46)
    d.polygon([(112, 118), (112, 268), (258, 236)], fill=MAIN)


def log(d):
    box(d, 134, 112, 378, 412, 36)
    box(d, 196, 82, 316, 154, 24, ACC)
    for y, x in ((222, 324), (286, 324), (350, 264)):
        line(d, [(190, y), (x, y)], 28, CUT)


def staff(d):
    d.polygon([(104, 158), (186, 236), (256, 114), (326, 236), (408, 158), (376, 334), (136, 334)], fill=MAIN)
    box(d, 136, 356, 376, 400, 18, ACC)


def welcome(d):
    """An open door with an arrow going in."""
    box(d, 250, 100, 396, 412, 26)
    box(d, 288, 140, 358, 372, 8, CUT)
    d.rectangle([250, 210, 300, 302], fill=CUT)
    line(d, [(106, 256), (278, 256)], 42, ACC)
    line(d, [(218, 186), (290, 256), (218, 326)], 42, ACC)


def in_the_way(d):
    box(d, 96, 170, 416, 296, 24)
    for x in (126, 236, 346):
        d.polygon([(x + 28, 170), (x + 74, 170), (x + 28, 296), (x - 18, 296)], fill=CUT)
    line(d, [(160, 312), (160, 392)], 38)
    line(d, [(352, 312), (352, 392)], 38)


def ok(d):
    line(d, [(134, 268), (222, 354), (382, 172)], 62)


def no(d):
    line(d, [(160, 160), (352, 352)], 62)
    line(d, [(352, 160), (160, 352)], 62)


def report(d):
    line(d, [(160, 118), (160, 404)], 38)
    d.polygon([(178, 118), (402, 118), (344, 204), (402, 290), (178, 290)], fill=ACC)


def warning(d):
    points = [(256, 118), (404, 372), (108, 372)]
    d.polygon(points, fill=MAIN)
    line(d, [*points, points[0]], 44)
    line(d, [(256, 208), (256, 286)], 38, CUT)
    dot(d, 256, 346, 23, CUT)


def raid(d):
    d.pieslice([152, 172, 360, 380], 180, 360, fill=MAIN)
    d.rectangle([152, 274, 360, 338], fill=MAIN)
    box(d, 116, 352, 396, 404, 18)
    for a in (205, 270, 335):
        a = math.radians(a)
        line(d, [(256 + 138 * math.cos(a), 268 + 138 * math.sin(a)), (256 + 176 * math.cos(a), 268 + 176 * math.sin(a))], 32, ACC)


def power(d):
    arc(d, 256, 270, 146, -52, 232, 48)
    line(d, [(256, 116), (256, 246)], 48)


def ai(d):
    """A chip with an exclamation mark."""
    for i in (186, 256, 326):
        line(d, [(i, 116), (i, 396)], 28)
        line(d, [(116, i), (396, i)], 28)
    box(d, 146, 146, 366, 366, 34)
    line(d, [(256, 196), (256, 262)], 38, CUT)
    dot(d, 256, 320, 22, CUT)


def delete(d):
    box(d, 112, 144, 400, 188, 20)
    box(d, 206, 100, 306, 160, 20)
    d.polygon([(142, 208), (370, 208), (348, 412), (164, 412)], fill=MAIN)
    for x in (218, 294):
        line(d, [(x, 256), (x, 362)], 26, CUT)


def mute(d):
    d.polygon([(104, 206), (164, 206), (250, 126), (250, 386), (164, 306), (104, 306)], fill=MAIN)
    line(d, [(306, 204), (406, 308)], 40, ACC)
    line(d, [(406, 204), (306, 308)], 40, ACC)


def ignore(d):
    """A closed eye."""
    arc(d, 256, 150, 176, 28, 152, 44)
    for a in (40, 68, 112, 140):
        a = math.radians(a)
        line(d, [(256 + 160 * math.cos(a), 150 + 160 * math.sin(a)), (256 + 236 * math.cos(a), 150 + 236 * math.sin(a))], 34, ACC)


def go_to(d):
    line(d, [(142, 370), (362, 150)], 54)
    line(d, [(206, 142), (370, 142), (370, 306)], 54)


def refresh(d):
    arc(d, 256, 256, 146, 200, 330, 46)
    arc(d, 256, 256, 146, 20, 150, 46)
    d.polygon([(410, 132), (410, 262), (290, 224)], fill=MAIN)
    d.polygon([(102, 380), (102, 250), (222, 288)], fill=MAIN)


def question(d):
    arc(d, 256, 200, 100, 180, 400, 52)
    line(d, [(312, 246), (256, 292), (256, 312)], 50)
    dot(d, 256, 390, 32, ACC)


def reminder(d):
    line(d, [(136, 150), (178, 116)], 44, ACC)
    line(d, [(376, 150), (334, 116)], 44, ACC)
    dot(d, 256, 272, 146)
    line(d, [(256, 188), (256, 278), (318, 310)], 38, CUT)


def slow_down(d):
    d.polygon([(158, 132), (354, 132), (276, 256), (354, 380), (158, 380), (236, 256)], fill=MAIN)
    line(d, [(146, 122), (366, 122)], 42)
    line(d, [(146, 390), (366, 390)], 42)
    d.polygon([(256, 300), (310, 364), (202, 364)], fill=ACC)


def asleep(d):
    dot(d, 236, 276, 146)
    dot(d, 306, 214, 122, CUT)
    line(d, [(296, 140), (380, 140), (296, 238), (380, 238)], 32, ACC)


def ticket(d):
    box(d, 92, 158, 420, 354, 30)
    for x in (92, 420):
        dot(d, x, 256, 38, CUT)
    for y in (196, 256, 316):
        dot(d, 316, y, 13, CUT)
    line(d, [(166, 226), (256, 226)], 28, ACC)
    line(d, [(166, 288), (228, 288)], 28, ACC)


def lock(d):
    arc(d, 256, 206, 78, 180, 360, 42)
    line(d, [(178, 206), (178, 260)], 42)
    line(d, [(334, 206), (334, 260)], 42)
    box(d, 126, 238, 386, 412, 34)
    dot(d, 256, 306, 26, CUT)
    line(d, [(256, 310), (256, 356)], 26, CUT)


def edit(d):
    """A pencil and the line it writes."""
    d.polygon([(330, 106), (406, 182), (212, 376), (136, 300)], fill=MAIN)
    d.polygon([(124, 318), (194, 388), (100, 412)], fill=ACC)
    line(d, [(290, 146), (366, 222)], 20, CUT)
    line(d, [(268, 404), (404, 404)], 34, ACC)


def leave(d):
    """The open door of `welcome`, with the arrow going out."""
    box(d, 116, 100, 262, 412, 26)
    box(d, 154, 140, 224, 372, 8, CUT)
    d.rectangle([212, 210, 262, 302], fill=CUT)
    line(d, [(212, 256), (396, 256)], 42, ACC)
    line(d, [(332, 186), (404, 256), (332, 326)], 42, ACC)


# name: (drawing, the normal emojis in the code that turn into it, colours)
EMOJIS = {
    "orb": (orb, ["🔮"]), "people": (people, ["👤"]), "messages": (messages, ["💬"]), "channels": (channels, ["📁"]),
    "roles": (roles, ["🎭"]), "party": (party, ["🎉"]), "memory": (memory, ["🧠"]), "catchup": (catch_up, ["👀"]),
    "shield": (shield, ["🛡️"]), "gear": (gear, ["⚙️"]), "undo": (undo, ["↩️"]), "log": (log, ["📋"]),
    "staff": (staff, ["👮"]), "welcome": (welcome, ["👋"]), "blocked": (in_the_way, ["🚧"], AMBER),
    "ok": (ok, ["✅"], GREEN), "no": (no, ["❌"], RED), "report": (report, ["🚩"]), "warning": (warning, ["⚠️"], AMBER),
    "raid": (raid, ["🚨"], RED, WHITE), "offline": (power, ["🔴"], RED), "online": (power, ["🟢"], GREEN),
    "ai": (ai, ["🟠"], AMBER), "delete": (delete, ["🗑️"]), "mute": (mute, ["🔇"]), "ignore": (ignore, ["🙈"]),
    "goto": (go_to, ["🔗"]), "refresh": (refresh, ["🔄"]), "question": (question, ["❓"]), "reminder": (reminder, ["⏰"]),
    "wait": (slow_down, ["⏳"]), "asleep": (asleep, ["😴"]), "ticket": (ticket, ["🎫"]), "lock": (lock, ["🔒"]),
    "edit": (edit, ["✏️"]), "leave": (leave, ["🚪"]),
}


def preview(images):
    """Large, and at the size Discord shows them in a line, on dark and on light."""
    cols, cell = 8, 100
    rows = -(-len(images) // cols)
    half = rows * cell + 2 * 40 + 20
    sheet = Image.new("RGBA", (cols * cell + 20, half * 2), (49, 51, 56, 255))
    ImageDraw.Draw(sheet).rectangle([0, half, sheet.width, half * 2], fill=(255, 255, 255, 255))
    for i, img in enumerate(images):
        for top in (0, half):
            sheet.alpha_composite(img.resize((80, 80), Image.LANCZOS), (i % cols * cell + 20, i // cols * cell + 12 + top))
            sheet.alpha_composite(img.resize((22, 22), Image.LANCZOS),
                                  (i % 20 * 40 + 20, rows * cell + 16 + i // 20 * 36 + top))
    return sheet


if __name__ == "__main__":
    folder = os.path.join(HERE, "yahoo", "emoji_art")
    os.makedirs(folder, exist_ok=True)
    images, swap = [], {}
    for name, (draw, normal, *colors) in EMOJIS.items():
        images.append(make(draw, *colors))
        images[-1].save(os.path.join(folder, f"{PREFIX}{name}.png"), optimize=True)
        swap.update({e: PREFIX + name for e in normal})
    preview(images).save(os.path.join(HERE, "docs", "emojis.png"), optimize=True)
    with open(os.path.join(folder, "emoji_swap.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(swap, fh, ensure_ascii=False, indent=1)
    print(len(EMOJIS), "emojis in", folder)
