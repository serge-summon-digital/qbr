"""Request builders for the v2 (Summon design guide) monthly Google Slides template.

The v2 template is a tokenized copy of a finished monthly deck. Compared with v1:
- titles are findings (see monthly_findings), plus a big-number headline slide;
- charts are existing images swapped with replaceImage (no text placeholders);
- the YTD table keeps the template's own styling: rows are added/removed in the
  body so the header, the highlighted (latest month) row and the Total row keep
  their formatting, and text styles are re-applied from the template's exemplar cells;
- sections without data are deleted rather than filled with n/a, and the static
  {{SLIDE_NUMBER}} tokens are renumbered afterwards.
"""

from __future__ import annotations

from typing import Any, Sequence

from .data_loader import MonthInfo
from .monthly_findings import (
    campaign_mix_values,
    headline,
    summary_title,
    yoy_chart_title,
)

TITLE_LABELS = {"performance_max": "PMax"}
SLIDE_NUMBER_TOKEN = "{{SLIDE_NUMBER}}"


def is_v2_manifest(manifest: dict[str, Any]) -> bool:
    return str(manifest.get("schema_version", "")).startswith("2")


def section_title_label(section_manifest: dict[str, Any]) -> str:
    key = str(section_manifest.get("key"))
    return TITLE_LABELS.get(key, str(section_manifest.get("label") or key))


def section_replacements(
    *,
    section_manifest: dict[str, Any],
    scope: dict[str, Any],
    month: MonthInfo,
    include_revenue: bool,
) -> dict[str, str]:
    prefix = str(section_manifest["prefix"])
    key = str(section_manifest["key"])
    label = section_title_label(section_manifest)
    is_overall = key == "overall"
    month_name = month.start.strftime("%B")
    replacements: dict[str, str] = {
        f"{{{{{prefix}_TITLE}}}}": summary_title(
            label=label,
            scope=scope,
            month_name=month_name,
            is_overall=is_overall,
            lead_with_revenue=include_revenue
            and section_manifest.get("group") == "channel",
        ),
        f"{{{{{prefix}_LEADS_YOY_TITLE}}}}": yoy_chart_title(
            label=label,
            metric="leads",
            monthly=scope.get("monthly"),
            prior_monthly=scope.get("prior_monthly"),
            year=month.year,
            is_overall=is_overall,
        ),
    }
    if include_revenue:
        replacements[f"{{{{{prefix}_REVENUE_YOY_TITLE}}}}"] = yoy_chart_title(
            label=label,
            metric="revenue",
            monthly=scope.get("monthly"),
            prior_monthly=scope.get("prior_monthly"),
            year=month.year,
            is_overall=is_overall,
        )
    kpis = {str(item.get("key")): item for item in scope.get("kpis", []) if isinstance(item, dict)}
    revenue = kpis.get("Revenue")
    replacements[f"{{{{{prefix}_REVENUE_MOM}}}}"] = str(revenue.get("mom_label", "n/a")) if revenue else "n/a"
    replacements[f"{{{{{prefix}_REVENUE_YOY}}}}"] = str(revenue.get("yoy_label", "n/a")) if revenue else "n/a"
    if section_manifest.get("campaign_mix_table_id"):
        for suffix, value in campaign_mix_values(scope).items():
            replacements[f"{{{{{prefix}_MIX_{suffix}_YOY}}}}"] = value
    return replacements


def global_replacements(
    *, client_name: str, month: MonthInfo, overall: dict[str, Any] | None
) -> dict[str, str]:
    month_name = month.start.strftime("%B")
    if month.month == 1:
        ytd = "January"
    else:
        ytd = f"YTD January to {month_name}"
    replacements = {
        "{{CLIENT_NAME}}": client_name,
        "{{CLIENT_NAME_UPPER}}": client_name.upper(),
        "{{REPORT_PERIOD_SUBTITLE}}": f"{month_name} {month.year} ({ytd})",
        "{{MONTH_LONG_UPPER}}": f"{month_name} {month.year}".upper(),
    }
    if overall:
        value, text = headline(overall, month_name, month.year)
    else:
        value, text = "n/a", "No performance data available for this month"
    replacements["{{HEADLINE_VALUE}}"] = value
    replacements["{{HEADLINE_TEXT}}"] = text
    return replacements


# --------------------------------------------------------------------------- requests


def build_v2_requests(
    *,
    template_manifest: dict[str, Any],
    sections: Sequence[dict[str, Any]],
    replacements: dict[str, str],
    presentation: dict[str, Any],
    uploaded_assets: dict[tuple[str, str], str],
    include_revenue: bool,
) -> list[dict[str, Any]]:
    payload_by_key = {str(section["key"]): section for section in sections}
    deleted = _slides_to_delete(template_manifest, payload_by_key, include_revenue, uploaded_assets)

    requests_body: list[dict[str, Any]] = [
        {"deleteObject": {"objectId": slide_id}} for slide_id in deleted
    ]
    for token, value in replacements.items():
        requests_body.append(
            {
                "replaceAllText": {
                    "containsText": {"text": token, "matchCase": True},
                    "replaceText": value,
                }
            }
        )
    requests_body.extend(_slide_number_requests(presentation, deleted))

    elements = _elements_by_id(presentation)
    for section_manifest in _data_sections(template_manifest):
        key = str(section_manifest["key"])
        section = payload_by_key.get(key)
        if not section or section.get("missing"):
            continue
        table_id = section_manifest.get("summary_table_id")
        table_element = elements.get(str(table_id)) if table_id else None
        if table_element and section.get("table_values"):
            requests_body.extend(
                summary_table_requests(str(table_id), section["table_values"], table_element)
            )
        for chart_key in ("leads_yoy", "revenue_yoy"):
            image_id = section_manifest.get(f"{chart_key}_image_id")
            url = uploaded_assets.get((key, chart_key))
            slide_id = section_manifest.get(f"{chart_key}_slide_id")
            if image_id and url and slide_id not in deleted:
                requests_body.append(
                    {
                        "replaceImage": {
                            "imageObjectId": str(image_id),
                            "url": url,
                            "imageReplaceMethod": "CENTER_INSIDE",
                        }
                    }
                )
    return requests_body


def _data_sections(template_manifest: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        section
        for section in template_manifest.get("sections", [])
        if isinstance(section, dict) and section.get("prefix")
    ]


def _slides_to_delete(
    template_manifest: dict[str, Any],
    payload_by_key: dict[str, dict[str, Any]],
    include_revenue: bool,
    uploaded_assets: dict[tuple[str, str], str],
) -> list[str]:
    deleted: list[str] = []
    groups_present: dict[str, bool] = {}
    for section_manifest in _data_sections(template_manifest):
        key = str(section_manifest["key"])
        group = str(section_manifest.get("group") or "")
        section = payload_by_key.get(key)
        missing = not section or bool(section.get("missing"))
        groups_present[group] = groups_present.get(group, False) or not missing
        slide_keys = ("summary_slide_id", "leads_yoy_slide_id", "revenue_yoy_slide_id")
        for slide_key in slide_keys:
            slide_id = section_manifest.get(slide_key)
            if not slide_id:
                continue
            chart_key = slide_key.replace("_slide_id", "")
            drop = missing
            if slide_key == "revenue_yoy_slide_id" and not include_revenue:
                drop = True
            if slide_key != "summary_slide_id" and (key, chart_key) not in uploaded_assets:
                drop = True
            if drop:
                deleted.append(str(slide_id))
    divider_groups = {"channel_divider": "channel", "destination_divider": "destination"}
    for section in template_manifest.get("sections", []):
        group = divider_groups.get(str(section.get("key")))
        if group and not groups_present.get(group, False):
            deleted.extend(str(slide["slide_id"]) for slide in section.get("slides", []))
    return deleted


def _slide_number_requests(
    presentation: dict[str, Any], deleted: Sequence[str]
) -> list[dict[str, Any]]:
    requests_body = []
    remaining = [slide for slide in presentation.get("slides", []) if slide.get("objectId") not in set(deleted)]
    for number, slide in enumerate(remaining, start=1):
        requests_body.append(
            {
                "replaceAllText": {
                    "containsText": {"text": SLIDE_NUMBER_TOKEN, "matchCase": True},
                    "replaceText": str(number),
                    "pageObjectIds": [slide["objectId"]],
                }
            }
        )
    return requests_body


def _elements_by_id(presentation: dict[str, Any]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for slide in presentation.get("slides", []):
        for element in slide.get("pageElements", []):
            if element.get("objectId"):
                found[str(element["objectId"])] = element
    return found


# --------------------------------------------------------------------------- YTD table


def _cell_text(cell: dict[str, Any]) -> str:
    return "".join(
        part.get("textRun", {}).get("content", "")
        for part in cell.get("text", {}).get("textElements", [])
    ).strip()


def _cell_style(cell: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    style: dict[str, Any] = {}
    alignment = None
    for part in cell.get("text", {}).get("textElements", []):
        if not style and "textRun" in part:
            style = {k: v for k, v in part["textRun"].get("style", {}).items() if k != "link"}
        if alignment is None and "paragraphMarker" in part:
            alignment = part["paragraphMarker"].get("style", {}).get("alignment")
    return style, alignment


def summary_table_requests(
    table_id: str, values: Sequence[Sequence[str]], table_element: dict[str, Any]
) -> list[dict[str, Any]]:
    """Rewrite the YTD table: header, one row per month, Total; latest month highlighted.

    Body rows are deleted from / inserted after the first body row so the last body
    row (highlighted in the template) and the Total row keep their fills and borders.
    """
    table = table_element["table"]
    rows = table.get("tableRows", [])
    existing_rows = len(rows)
    columns = int(table.get("columns", len(values[0]) if values else 0))
    if existing_rows < 3 or not values:
        return []

    def exemplar(row_index: int) -> list[tuple[dict[str, Any], str | None]]:
        cells = rows[row_index].get("tableCells", [])
        return [_cell_style(cells[c]) if c < len(cells) else ({}, None) for c in range(columns)]

    styles = {
        "header": exemplar(0),
        "body": exemplar(1),
        "highlight": exemplar(existing_rows - 2),
        "total": exemplar(existing_rows - 1),
    }
    texts = [
        [_cell_text(cell) for cell in row.get("tableCells", [])] for row in rows
    ]

    requests_body: list[dict[str, Any]] = []
    body = texts[1:-1]
    target_body = len(values) - 2
    if target_body < len(body):
        for _ in range(len(body) - target_body):
            requests_body.append(
                {"deleteTableRow": {"tableObjectId": table_id, "cellLocation": {"rowIndex": 1, "columnIndex": 0}}}
            )
        body = body[len(body) - target_body :]
    elif target_body > len(body):
        extra = target_body - len(body)
        requests_body.append(
            {
                "insertTableRows": {
                    "tableObjectId": table_id,
                    "cellLocation": {"rowIndex": 1, "columnIndex": 0},
                    "insertBelow": True,
                    "number": extra,
                }
            }
        )
        body = [body[0]] + [[""] * columns for _ in range(extra)] + body[1:]
    current_texts = [texts[0], *body, texts[-1]]

    final_rows = len(values)
    for row_index in range(final_rows):
        if row_index == 0:
            kind = "header"
        elif row_index == final_rows - 1:
            kind = "total"
        elif row_index == final_rows - 2:
            kind = "highlight"
        else:
            kind = "body"
        row_values = values[row_index]
        for column_index in range(columns):
            text = str(row_values[column_index]) if column_index < len(row_values) else ""
            location = {"rowIndex": row_index, "columnIndex": column_index}
            old = current_texts[row_index][column_index] if column_index < len(current_texts[row_index]) else ""
            if old == text:
                continue  # unchanged cell keeps its template text and style
            if old:
                requests_body.append(
                    {"deleteText": {"objectId": table_id, "cellLocation": location, "textRange": {"type": "ALL"}}}
                )
            if not text:
                continue
            requests_body.append(
                {"insertText": {"objectId": table_id, "cellLocation": location, "insertionIndex": 0, "text": text}}
            )
            style, alignment = styles[kind][column_index]
            if style:
                requests_body.append(
                    {
                        "updateTextStyle": {
                            "objectId": table_id,
                            "cellLocation": location,
                            "textRange": {"type": "ALL"},
                            "style": style,
                            "fields": ",".join(style.keys()),
                        }
                    }
                )
            if alignment:
                requests_body.append(
                    {
                        "updateParagraphStyle": {
                            "objectId": table_id,
                            "cellLocation": location,
                            "textRange": {"type": "ALL"},
                            "style": {"alignment": alignment},
                            "fields": "alignment",
                        }
                    }
                )
    return requests_body


__all__ = [
    "build_v2_requests",
    "global_replacements",
    "is_v2_manifest",
    "section_replacements",
    "summary_table_requests",
]
