from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from src.data_loader import MonthInfo
from src.google_slides_builder import generate_native_google_slides
from src.monthly_findings import (
    campaign_mix_values,
    change_clause,
    headline,
    mix_cell,
    money_short,
    summary_title,
    yoy_chart_title,
)
from src.monthly_google_slides_builder import (
    WWT_UK_MONTHLY_V2_TEMPLATE_MANIFEST,
    build_wendy_wu_monthly_slides_payload,
)
from src.monthly_google_slides_v2 import summary_table_requests
from tests.test_google_slides_native import (
    FakeGoogleWorkspaceClient,
    _configured_workspace,
    _is_replace_text,
    _write_wendy_wu_monthly_artifact,
)

V2_MANIFEST = json.loads(WWT_UK_MONTHLY_V2_TEMPLATE_MANIFEST.read_text(encoding="utf-8"))
HIGHLIGHT_STYLE = {"bold": True, "fontFamily": "Inter"}
BODY_STYLE = {"bold": False, "fontFamily": "Inter"}


def _cell(text: str, style: dict | None = None, alignment: str = "END") -> dict:
    return {
        "text": {
            "textElements": [
                {"paragraphMarker": {"style": {"alignment": alignment}}},
                {"textRun": {"content": f"{text}\n", "style": dict(style or BODY_STYLE)}},
            ]
        }
    }


def _ytd_table(object_id: str, months: int = 10) -> dict:
    header = ["Month", "Impressions", "Clicks", "CTR", "CPC", "Cost", "Sales Leads", "CPL", "CVR", "Revenue"]
    rows = [{"tableCells": [_cell(text, {"bold": True}) for text in header]}]
    for index in range(months):
        style = HIGHLIGHT_STYLE if index == months - 1 else BODY_STYLE
        label = pd.Timestamp(2026, index + 1, 1).strftime("%b")
        rows.append({"tableCells": [_cell(label, style, "START")] + [_cell("1", style) for _ in header[1:]]})
    rows.append({"tableCells": [_cell("Total", {"bold": True}, "START")] + [_cell("9", {"bold": True}) for _ in header[1:]]})
    return {"objectId": object_id, "table": {"rows": len(rows), "columns": len(header), "tableRows": rows}}


def _fake_v2_presentation() -> dict:
    """Slides in template order, with the object IDs the v2 manifest refers to."""
    slides: list[dict] = []
    for section in V2_MANIFEST["sections"]:
        if not section.get("prefix"):
            for slide in section["slides"]:
                slides.append({"objectId": slide["slide_id"], "pageElements": []})
            continue
        summary = [_ytd_table(section["summary_table_id"])]
        if section.get("campaign_mix_table_id"):
            summary.append({"objectId": section["campaign_mix_table_id"], "table": {"rows": 5, "columns": 2, "tableRows": []}})
        slides.append({"objectId": section["summary_slide_id"], "pageElements": summary})
        for chart in ("leads_yoy", "revenue_yoy"):
            if section.get(f"{chart}_slide_id"):
                slides.append(
                    {
                        "objectId": section[f"{chart}_slide_id"],
                        "pageElements": [{"objectId": section[f"{chart}_image_id"], "image": {}}],
                    }
                )
    return {"presentationId": "template", "slides": slides}


def _scope(leads: float, prior_leads: float, cost: float, prior_cost: float, revenue: float = 0.0, prior_revenue: float = 0.0) -> dict:
    total = {"Sales Leads": leads, "Cost": cost, "CPL": cost / leads if leads else None, "Revenue": revenue}
    prior = {"Sales Leads": prior_leads, "Cost": prior_cost, "CPL": prior_cost / prior_leads if prior_leads else None, "Revenue": prior_revenue}

    def change(a, b):
        return None if not b or a is None or b is None else a / b - 1

    return {"total": total, "prior_total": prior, "yoy": {k: change(total[k], prior[k]) for k in total}}


class MonthlyFindingsTests(unittest.TestCase):
    def test_change_clause(self) -> None:
        self.assertEqual(change_clause(0.242), "rose 24%")
        self.assertEqual(change_clause(-0.25), "fell 25%")
        self.assertEqual(change_clause(-0.03), "held level (-3%)")
        self.assertEqual(change_clause(1.0), "doubled")

    def test_money_short(self) -> None:
        self.assertEqual(money_short(450283.08), "£450k")
        self.assertEqual(money_short(1_005_760), "£1.0m")
        self.assertEqual(money_short(850), "£850")

    def test_destination_summary_title_uses_cpl(self) -> None:
        # China Oct 2026: leads 139 vs 186, spend £13,459.62 vs £10,702.
        title = summary_title(
            label="China",
            scope=_scope(139, 186, 13459.62, 10702.0),
            month_name="October",
            is_overall=False,
            lead_with_revenue=False,
        )
        self.assertEqual(title, "China leads fell 25% year on year to 139 on 26% more spend, lifting CPL 68% to £97")

    def test_overall_summary_title_uses_revenue(self) -> None:
        title = summary_title(
            label="Overall",
            scope=_scope(1890, 1522, 67876.77, 46395.0, 450283.08, 338800.0),
            month_name="October",
            is_overall=True,
            lead_with_revenue=True,
        )
        self.assertEqual(
            title,
            "October leads rose 24% year on year to 1,890 and revenue rose 33% to £450k, on 46% more spend",
        )

    def test_chart_title_mixed_months(self) -> None:
        monthly = pd.DataFrame({"Month": ["Jan", "Feb", "Mar", "Total"], "Sales Leads": [10, 5, 4, 19]})
        prior = pd.DataFrame({"Month": ["Jan", "Feb", "Mar", "Total"], "Sales Leads": [8, 6, 5, 19]})
        title = yoy_chart_title(label="Japan", metric="leads", monthly=monthly, prior_monthly=prior, year=2026, is_overall=False)
        self.assertEqual(title, "Japan leads have trailed last year in 2 of 3 months, including March, level with last year to date")
        monthly["Sales Leads"] = [10, 7, 4, 21]
        title = yoy_chart_title(label="Japan", metric="leads", monthly=monthly, prior_monthly=prior, year=2026, is_overall=False)
        self.assertEqual(title, "Japan leads have beaten last year in 2 of 3 months, but not March, up 11% year to date")

    def test_chart_title_every_month_and_zero_revenue(self) -> None:
        monthly = pd.DataFrame({"Month": ["Jan", "Feb", "Total"], "Revenue": [200.0, 300.0, 500.0]})
        prior = pd.DataFrame({"Month": ["Jan", "Feb", "Total"], "Revenue": [100.0, 150.0, 250.0]})
        self.assertEqual(
            yoy_chart_title(label="", metric="revenue", monthly=monthly, prior_monthly=prior, year=2026, is_overall=True),
            "Revenue has beaten last year every month, up 100% year to date",
        )
        zero = pd.DataFrame({"Month": ["Jan", "Feb", "Total"], "Revenue": [0.0, 0.0, 0.0]})
        self.assertEqual(
            yoy_chart_title(label="India", metric="revenue", monthly=zero, prior_monthly=prior, year=2026, is_overall=False),
            "India has recorded no revenue this year, against £250 last year",
        )

    def test_headline(self) -> None:
        overall = _scope(1890, 1522, 1, 1)
        overall["monthly"] = pd.DataFrame({"Month": ["Jan", "Total"], "Sales Leads": [1330, 1330]})
        overall["prior_monthly"] = pd.DataFrame({"Month": ["Jan", "Total"], "Sales Leads": [1000, 1000]})
        value, text = headline(overall, "October", 2026)
        self.assertEqual(value, "+24.2%")
        self.assertEqual(text, "Sales leads (1,890) compared with October 2025, and up 33% year to date")

    def test_campaign_mix_values(self) -> None:
        self.assertEqual(mix_cell(10, 0), "New")
        self.assertEqual(mix_cell(0, 0), "-")
        scope = _scope(139, 186, 1, 1)
        scope["campaign_leads_month"] = {
            "current": {"Generic": 90, "Performance Max": 20},
            "prior": {"Generic": 100, "Performance Max": 43, "Demand Gen": 43},
        }
        self.assertEqual(
            campaign_mix_values(scope),
            {"GENERIC": "-10%", "PMAX": "-53%", "DG": "-100%", "TOTAL": "-25%"},
        )


class SummaryTableRequestTests(unittest.TestCase):
    def test_fewer_months_deletes_body_rows_and_restyles_latest_month(self) -> None:
        values = [["Month", "Impressions", "Clicks", "CTR", "CPC", "Cost", "Sales Leads", "CPL", "CVR", "Revenue"]]
        values += [[m] + ["2"] * 9 for m in ("Jan", "Feb", "Mar")]
        values += [["Total"] + ["6"] * 9]
        requests_body = summary_table_requests("t1", values, _ytd_table("t1"))
        deletes = [r for r in requests_body if "deleteTableRow" in r]
        self.assertEqual(len(deletes), 7)
        mar_style = next(
            r["updateTextStyle"]["style"]
            for r in requests_body
            if "updateTextStyle" in r and r["updateTextStyle"]["cellLocation"] == {"rowIndex": 3, "columnIndex": 0}
        )
        self.assertEqual(mar_style, HIGHLIGHT_STYLE)
        # Unchanged header cells are left alone.
        self.assertFalse(any(r.get("deleteText", {}).get("cellLocation", {}).get("rowIndex") == 0 for r in requests_body))

    def test_more_months_inserts_rows_after_first_body_row(self) -> None:
        values = [["Month"] + ["h"] * 9]
        values += [[pd.Timestamp(2026, m, 1).strftime("%b")] + ["2"] * 9 for m in range(1, 13)]
        values += [["Total"] + ["6"] * 9]
        requests_body = summary_table_requests("t1", values, _ytd_table("t1"))
        insert = next(r["insertTableRows"] for r in requests_body if "insertTableRows" in r)
        self.assertEqual(insert["number"], 2)
        self.assertEqual(insert["cellLocation"]["rowIndex"], 1)


class WendyWuMonthlyV2SlidesTests(unittest.TestCase):
    def _generate(
        self, root: Path, presentation: dict, artifact_path: Path | None = None
    ) -> tuple[FakeGoogleWorkspaceClient, object]:
        artifact_path = artifact_path or _write_wendy_wu_monthly_artifact(root)
        fake_client = FakeGoogleWorkspaceClient(presentation=presentation)
        with patch(
            "src.monthly_google_slides_builder.detect_latest_complete_month",
            return_value=MonthInfo(2026, 8),
        ):
            result = generate_native_google_slides(
                client_id="wendy_wu",
                client_name="Wendy Wu Tours",
                report_mode="monthly",
                request_dir=root,
                report_artifacts_path=artifact_path,
                google_client=fake_client,
                workspace_config=_configured_workspace(),
                export_pdf=False,
            )
        return fake_client, result

    def test_payload_has_v2_titles_headline_and_campaign_mix(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            artifact_path = _write_wendy_wu_monthly_artifact(root)
            with patch(
                "src.monthly_google_slides_builder.detect_latest_complete_month",
                return_value=MonthInfo(2026, 8),
            ):
                payload = build_wendy_wu_monthly_slides_payload(
                    request_dir=root, artifact=json.loads(artifact_path.read_text(encoding="utf-8"))
                )
        replacements = payload["replacements"]
        self.assertEqual(payload["template_version"], 2)
        self.assertEqual(replacements["{{REPORT_PERIOD_SUBTITLE}}"], "August 2026 (YTD January to August)")
        self.assertEqual(replacements["{{HEADLINE_VALUE}}"], "+100.0%")
        self.assertEqual(replacements["{{CHINA_TITLE}}"], "China leads doubled year on year to 10 on 100% more spend")
        self.assertEqual(replacements["{{JAPAN_MIX_GENERIC_YOY}}"], "+100%")
        self.assertEqual(replacements["{{JAPAN_MIX_PMAX_YOY}}"], "-")
        self.assertEqual(replacements["{{ALL_REVENUE_YOY}}"], "+100.00%")
        overall = next(s for s in payload["sections"] if s["key"] == "overall")
        self.assertNotIn("cpl_cvr", overall["charts"])

    def test_generate_swaps_images_rewrites_tables_and_numbers_slides(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_client, result = self._generate(Path(tmpdir), _fake_v2_presentation())
        self.assertEqual(result.status, "success", result.message)
        batch = fake_client.batch_requests
        self.assertFalse(any("deleteObject" in r for r in batch))
        self.assertEqual(
            sum(1 for r in batch if r.get("deleteTableRow", {}).get("tableObjectId") == "p4_i86"), 2
        )
        self.assertTrue(any(r.get("replaceImage", {}).get("imageObjectId") == "p5_i105" for r in batch))
        self.assertTrue(any(r.get("replaceImage", {}).get("imageObjectId") == "ca_rev_yoy_chart" for r in batch))
        numbers = [
            r["replaceAllText"]
            for r in batch
            if r.get("replaceAllText", {}).get("containsText", {}).get("text") == "{{SLIDE_NUMBER}}"
        ]
        self.assertEqual(len(numbers), 37)
        self.assertEqual(numbers[-1]["pageObjectIds"], ["ca_rev_yoy"])
        self.assertEqual(numbers[-1]["replaceText"], "37")
        self.assertTrue(any(_is_replace_text(r, "{{CLIENT_NAME}}", "Wendy Wu Tours") for r in batch))

    def test_missing_section_slides_are_deleted_and_numbering_closes_gap(self) -> None:
        presentation = _fake_v2_presentation()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            csv_path = root / "source_data" / "performance.csv"
            artifact_path = _write_wendy_wu_monthly_artifact(root)
            df = pd.read_csv(csv_path)
            df[df["Destination"] != "Central Asia & Mongolia"].to_csv(csv_path, index=False)
            fake_client, result = self._generate(root, presentation, artifact_path)
        self.assertEqual(result.status, "success", result.message)
        deleted = [r["deleteObject"]["objectId"] for r in fake_client.batch_requests if "deleteObject" in r]
        self.assertEqual(deleted, ["p35", "p36", "ca_rev_yoy"])
        numbers = [
            r["replaceAllText"]
            for r in fake_client.batch_requests
            if r.get("replaceAllText", {}).get("containsText", {}).get("text") == "{{SLIDE_NUMBER}}"
        ]
        self.assertEqual(len(numbers), 34)
        self.assertEqual(numbers[-1]["pageObjectIds"], ["p34"])


if __name__ == "__main__":
    unittest.main()


def test_summon_yoy_charts_render(tmp_path):
    import pandas as pd

    from src.chart_builder import ChartBuilder

    monthly = pd.DataFrame(
        {"Month": ["Jan", "Feb", "Total"], "Sales Leads": [10, 0, 10], "Revenue": [5000.0, 0.0, 5000.0]}
    )
    prior = pd.DataFrame(
        {"Month": ["Jan", "Feb", "Total"], "Sales Leads": [8, 4, 12], "Revenue": [0.0, 2500.0, 2500.0]}
    )
    charts = ChartBuilder(tmp_path).build_monthly_v2_charts(
        "overall", monthly, prior, True, year=2026, source="Source: GA4, January to February 2026 compared with 2025"
    )
    assert set(charts) == {"leads_yoy", "revenue_yoy"}
    assert all(path.exists() and path.stat().st_size > 0 for path in charts.values())
