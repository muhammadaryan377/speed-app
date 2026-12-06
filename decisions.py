"""Aggregate observations without converting estimates into promised improvements."""

from collections import Counter
from urllib.parse import urlsplit, urlunsplit


def recommendations(findings):
    groups = {}
    for f in findings:
        u = urlsplit(f["resource"])
        resource = urlunsplit((u.scheme, u.netloc, u.path, u.query, ""))
        key = (f["group"], f["title"], resource)
        if key not in groups:
            groups[key] = {**f, "pages": set(), "devices": set(), "observations": 0}
        g = groups[key]
        g["pages"].add(f["page"])
        g["devices"].add(f["device"])
        g["observations"] += 1
    rows = []
    for g in groups.values():
        third = g["group"] == "Third-party"
        image = g["group"] == "Images"
        loading = g["group"] in ("Images", "CSS", "Loading")
        g.update(
            pages=sorted(g["pages"]),
            devices=sorted(g["devices"]),
            confidence="Observed on multiple pages"
            if len(g["pages"]) > 1
            else "Single-page observation",
            risk="High" if third or g["group"] == "JavaScript" else "Review required",
            eligibility="Inspect responsive placement or preview an image"
            if image
            else "Review theme ownership",
            dependencies="Consent and integration behavior"
            if third
            else "Theme layout and affected assets",
            impact="Possible loading delay; time savings unmeasured"
            if loading
            else "Impact requires controlled comparison",
            validation="Re-scan affected pages on both devices and check the affected interaction",
            cost="Theme or vendor review" if third else "Asset review",
        )
        rows.append(g)
    return sorted(
        rows,
        key=lambda g: (g["level"] != "High", -len(g["pages"]), g["risk"] == "High", g["title"]),
    )
