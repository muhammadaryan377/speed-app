"""Local catalog for repeatable browser measurements, independent of Shopify credentials."""

import hashlib
import io
import random
import re
from PIL import Image, ImageDraw
from db import DATA, db

PAGES = {
    "/": "Homepage",
    "/products/field-jacket": "Product",
    "/collections/essentials": "Collection",
    "/cart": "Cart",
    "/blogs/journal": "Article",
    "/search?q=field": "Search",
}
IMAGES = {
    "field-jacket": "Field jacket",
    "weekend-tote": "Weekend tote",
    "studio-cap": "Studio cap",
}


def path(key):
    if key not in IMAGES:
        raise ValueError("Unknown demo asset")
    return DATA / (key + ".jpg")


def init():
    for idx, (key, title) in enumerate(IMAGES.items()):
        target = path(key)
        if not target.exists():
            size = (1500, 1000)
            palette = [
                ((230, 219, 192), (69, 84, 60)),
                ((219, 210, 194), (148, 90, 49)),
                ((199, 211, 210), (64, 82, 103)),
            ]
            bg, ink = palette[idx]
            canvas = Image.new("RGB", size, bg)
            draw = ImageDraw.Draw(canvas)
            if idx == 0:
                draw.polygon(
                    [
                        (495, 205),
                        (626, 158),
                        (750, 222),
                        (874, 158),
                        (1005, 205),
                        (1200, 655),
                        (1030, 715),
                        (950, 520),
                        (970, 868),
                        (530, 868),
                        (550, 520),
                        (470, 715),
                        (300, 655),
                    ],
                    fill=ink,
                )
                draw.line([(750, 220), (750, 858)], fill=bg, width=12)
            elif idx == 1:
                draw.arc((580, 100, 920, 490), 180, 360, fill=ink, width=42)
                draw.rounded_rectangle((435, 335, 1065, 860), 38, fill=ink)
            else:
                draw.pieslice((380, 230, 1080, 890), 180, 360, fill=ink)
                draw.ellipse((630, 525, 1200, 666), fill=ink)
            noise = Image.effect_noise(size, 10).convert("RGB")
            Image.blend(canvas, noise, 0.16).save(target, "JPEG", quality=98)
        with db() as c:
            c.execute(
                "INSERT OR IGNORE INTO assets VALUES(?,?,?,?)",
                ("demo", key, title, "/fixture/media/" + key),
            )
    for name, body in FILES.items():
        file = DATA / name
        if not file.exists():
            file.write_text(body)


FILES = {
    "theme.css": "/* Fieldwork theme */\nbody { margin: 0; background: #eee9df; color: #28362a; font: 18px Georgia, serif; }\nmain { max-width: 960px; margin: 36px auto; padding: 28px; }\nimg { max-width: 100%; }\nfigure { margin: 64px 0; }\nnav a { margin-right: 12px; }",
    "catalog.js": "/* Storefront interaction */\ndocument.addEventListener('change', function (event) {\n  if (event.target.id === 'variant') {\n    document.querySelector('#selection').textContent = event.target.value;\n  }\n});",
}


def html(route):
    title = PAGES.get(route, "Homepage")
    lazy = 'loading="lazy"' if (DATA / "lazy.flag").exists() else ""
    nav = " ".join(f'<a href="/fixture{u}">{n}</a>' for u, n in PAGES.items())
    return f"""<!doctype html><html><head><meta name="viewport" content="width=device-width"><title>Fieldwork | {title}</title>
    <link href="/fixture/theme.css" rel="stylesheet"></head><body><main><nav>{nav}</nav><h1>Fieldwork / {title}</h1>
    <img src="/fixture/media/field-jacket" width="520" style="height:auto" alt="Field jacket"><p>Utility goods for everyday use.</p>
    <label>Size <select id="variant"><option>Medium</option><option>Large</option></select></label> <span id="selection"></span>
    <section style="padding-top:100vh"><figure><img {lazy} src="/fixture/media/weekend-tote" width="290" alt="Weekend tote"></figure>
    <img {lazy} src="/fixture/media/studio-cap" width="240" alt="Studio cap"></section></main><script src="/fixture/catalog.js"></script></body></html>"""
