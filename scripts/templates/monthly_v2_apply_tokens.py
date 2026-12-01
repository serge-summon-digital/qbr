"""Copy a finished monthly deck (Summon v2 design) and turn its values into {{tokens}}.

Usage (from repo root):
    python3 scripts/templates/monthly_v2_apply_tokens.py SOURCE_PRESENTATION_ID DRIVE_FOLDER_ID "Template title" OUT_JSON

Writes OUT_JSON with the new presentation id, per-section object ids and the tokens applied;
use it to write the docs/google_slides_templates/*_v2_template.json manifest.
The slide-number layout in monthly_v2_plan_tokens.SECTIONS matches the WWT UK Oct 2026 deck.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(".env")
from monthly_v2_plan_tokens import build  # noqa: E402
from src.google_workspace import GoogleWorkspaceClient, GoogleWorkspaceConfig  # noqa: E402


def main(source: str, folder: str, title: str, out_json: str) -> None:
    c = GoogleWorkspaceClient(GoogleWorkspaceConfig.from_env())
    pid = c.copy_file(source, title, folder)["id"]
    # Central Asia has no revenue YoY slide in the WWT source: duplicate its leads slide.
    c.batch_update_presentation(pid, [{"duplicateObject": {"objectId": "p36", "objectIds": {
        "p36": "ca_rev_yoy", "p36_i825": "ca_rev_yoy_chart", "p36_i2": "ca_rev_yoy_title",
        "p36_i3": "ca_rev_yoy_num", "p36_i4": "ca_rev_yoy_logo"}}}])
    before = c.get_presentation(pid)
    shapes, cells, sections = build(before)
    shapes += [("ca_rev_yoy_title", "{{CA_REVENUE_YOY_TITLE}}"), ("ca_rev_yoy_num", "{{SLIDE_NUMBER}}")]
    sections[-1].update(revenue_yoy_slide_id="ca_rev_yoy", revenue_yoy_image_id="ca_rev_yoy_chart",
                        revenue_yoy_title_id="ca_rev_yoy_title")

    reqs = []
    for oid, text in shapes:
        reqs += [{"deleteText": {"objectId": oid, "textRange": {"type": "ALL"}}},
                 {"insertText": {"objectId": oid, "insertionIndex": 0, "text": text}}]
    cell_by_id = {e["objectId"]: e for s in before["slides"] for e in s["pageElements"] if "table" in e}
    for tid, r, col, text in cells:
        loc = {"rowIndex": r, "columnIndex": col}
        src = cell_by_id[tid]["table"]["tableRows"][r]["tableCells"][col]["text"]["textElements"]
        style = next(x["textRun"]["style"] for x in src if "textRun" in x)
        align = next(x["paragraphMarker"]["style"].get("alignment", "END") for x in src if "paragraphMarker" in x)
        reqs += [
            {"deleteText": {"objectId": tid, "cellLocation": loc, "textRange": {"type": "ALL"}}},
            {"insertText": {"objectId": tid, "cellLocation": loc, "insertionIndex": 0, "text": text}},
            # Empty table cells lose their run style, so restore it explicitly.
            {"updateTextStyle": {"objectId": tid, "cellLocation": loc, "textRange": {"type": "ALL"},
                                 "style": style, "fields": ",".join(k for k in style if k != "link")}},
            {"updateParagraphStyle": {"objectId": tid, "cellLocation": loc, "textRange": {"type": "ALL"},
                                      "style": {"alignment": align}, "fields": "alignment"}},
        ]
    for i in range(0, len(reqs), 400):
        c.batch_update_presentation(pid, reqs[i:i + 400])
    Path(out_json).write_text(json.dumps(
        {"presentation_id": pid, "sections": sections, "shape_tokens": shapes, "cell_tokens": cells}, indent=1))
    print(f"https://docs.google.com/presentation/d/{pid}/edit")


if __name__ == "__main__":
    main(*sys.argv[1:5])
