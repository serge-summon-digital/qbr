"""Build the tokenization plan (object -> token text) from a dumped Oct deck JSON."""
import json, sys, re

LABELS = {"LEADS": "LEADS", "SPEND": "SPEND", "BLENDED CPL": "CPL", "CVR": "CVR",
          "CLICKS": "CLICKS", "CTR": "CTR", "REVENUE": "REVENUE"}
# slide number (1-based) -> (section key, prefix, role)
SECTIONS = [
    ("overall", "ALL", 4), ("brand", "BRAND", 7), ("generic", "GEN", 10),
    ("performance_max", "PMAX", 13), ("demand_gen", "DG", 16),
    ("china", "CHINA", 20), ("japan", "JAPAN", 23), ("se_asia", "SEA", 26),
    ("india", "INDIA", 29), ("other", "OTHER", 32), ("central_asia", "CA", 35),
]
MIX_ROWS = {"Generic": "GENERIC", "PMax": "PMAX", "Demand Gen": "DG", "Total": "TOTAL"}


def text(e):
    els = e.get("shape", {}).get("text", {}).get("textElements", [])
    return "".join(x.get("textRun", {}).get("content", "") for x in els).strip()


def cell_text(c):
    return "".join(x.get("textRun", {}).get("content", "") for x in c.get("text", {}).get("textElements", [])).strip()


def build(p):
    slides = p["slides"]
    shapes = []   # (objectId, new_text)
    cells = []    # (tableId, row, col, new_text)
    sections = []
    for s in slides:
        for e in s["pageElements"]:
            t = text(e)
            if re.fullmatch(r"\d{1,2}", t) and e["objectId"].endswith("_i3") or e["objectId"] == "p2_i229":
                shapes.append((e["objectId"], "{{SLIDE_NUMBER}}"))
    shapes += [
        ("p1_i203", "{{CLIENT_NAME}}: monthly PPC report"),
        ("p1_i204", "{{REPORT_PERIOD_SUBTITLE}} · Prepared by Summon"),
        ("p2_i230", "{{CLIENT_NAME_UPPER}} · {{MONTH_LONG_UPPER}}"),
        ("p2_i231", "{{HEADLINE_VALUE}}"),
        ("p2_i232", "{{HEADLINE_TEXT}}"),
    ]
    for key, prefix, n in SECTIONS:
        s = slides[n - 1]
        els = [e for e in s["pageElements"] if "shape" in e or "table" in e or "image" in e]
        texts = [(e, text(e)) for e in els]
        sec = {"key": key, "prefix": prefix, "summary_slide_id": s["objectId"]}
        found = set()
        for i, (e, t) in enumerate(texts):
            if t in LABELS and "shape" in e:
                f = LABELS[t]
                val = texts[i - 1][0]
                delta = texts[i + 1][0]
                assert texts[i + 1][1].startswith("MoM:"), (n, t, texts[i + 1][1])
                shapes.append((val["objectId"], f"{{{{{prefix}_{f}}}}}"))
                shapes.append((delta["objectId"], f"MoM: {{{{{prefix}_{f}_MOM}}}}\nYoY: {{{{{prefix}_{f}_YOY}}}}"))
                found.add(f)
                if f == "LEADS":
                    sec["highlight_card_value_id"] = val["objectId"]
        assert found == set(LABELS.values()), (n, found)
        tables = [e for e in els if "table" in e]
        for tb in tables:
            if tb["table"]["rows"] == 12:
                sec["summary_table_id"] = tb["objectId"]
            elif tb["table"]["rows"] == 5:
                sec["campaign_mix_table_id"] = tb["objectId"]
                for r, row in enumerate(tb["table"]["tableRows"]):
                    lab = cell_text(row["tableCells"][0])
                    if lab in MIX_ROWS:
                        cells.append((tb["objectId"], r, 1, f"{{{{{prefix}_MIX_{MIX_ROWS[lab]}_YOY}}}}"))
        title = f"{s['objectId']}_i2"
        shapes.append((title, f"{{{{{prefix}_TITLE}}}}"))
        sec["title_id"] = title
        for offset, kind in ((1, "leads_yoy"), (2, "revenue_yoy")):
            if n + offset > len(slides):
                continue
            cs = slides[n - 1 + offset]
            imgs = [e for e in cs["pageElements"] if "image" in e and not e["objectId"].endswith("_i4")]
            if len(imgs) != 1:
                continue  # not a chart slide (e.g. CA has no revenue slide in the source)
            ct = f"{cs['objectId']}_i2"
            sec[f"{kind}_slide_id"] = cs["objectId"]
            sec[f"{kind}_image_id"] = imgs[0]["objectId"]
            sec[f"{kind}_title_id"] = ct
            shapes.append((ct, f"{{{{{prefix}_{kind.upper()}_TITLE}}}}"))
        sections.append(sec)
    return shapes, cells, sections


if __name__ == "__main__":
    p = json.load(open(sys.argv[1]))
    shapes, cells, sections = build(p)
    ids = {e["objectId"] for s in p["slides"] for e in s["pageElements"]}
    missing = [o for o, _ in shapes if o not in ids]
    print("shapes", len(shapes), "cells", len(cells), "missing ids", missing)
    for s in sections:
        print(s)
