import copy
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1]
ROOT = SCRIPT.parent
sys.path.insert(0, str(SCRIPT))
from extract import api_notices, capabilities, detail_capabilities, generate_content_applicable, lifecycle, lifecycle_notices, prices, roster
from check_paths import check
from notify import issue_plan, notify
from sources import approved, fetch
from update import run, propose_pricing, pricing_conflicts, same_semantics
from validate import validate

FIX = Path(__file__).parent / "fixtures"
DOCS = {name: (FIX / f"{name}.md").read_text(encoding="utf-8") for name in ("models", "pricing", "deprecations", "changelog")}
DOCS["migration"] = "# Migration\n" + "GenerateContent remains available. " * 10
NOW = dt.datetime(2026, 12, 6, 21, tzinfo=dt.timezone.utc)
TEMP_ROOT = Path(os.environ.get("RUNNER_TEMP", "D:/codex-cache/work/vaultcuisine-stage8d4" if os.name == "nt" else "/tmp"))
TEMP_ROOT.mkdir(parents=True, exist_ok=True)


class ExtractionTests(unittest.TestCase):
    def test_new_model_discovery(self):
        self.assertIn("gemini-4-new", roster(DOCS["models"]))
        self.assertNotIn("gemini-4-new", capabilities(DOCS["models"]).get("gemini-4-new", {}).get("capabilities", []))

    def test_current_model_table_endpoints_and_coverage(self):
        sample = (FIX / "current-models.md").read_text(encoding="utf-8")
        self.assertEqual(roster(sample), {"gemini-4-neon", "gemini-4-hydrogen", "gemini-3.6-flash"})
        self.assertNotIn("gemini-4-incidental", roster(sample))

    def test_raw_html_model_table_extracts_endpoint_column_by_header(self):
        sample = """# Models
<table>
<thead>
<tr>
<th>

Model

</th>
<th>

Endpoint

</th>
<th>

Notes

</th>
</tr>
</thead>
<tbody>
<tr>
<th>

[Gemini 4 Carbon](/docs/models/gemini-4-carbon-link)

</th>
<th>

`gemini-4-carbon`

</th>
<th>

Description mentions `gemini-4-notes-decoy`.

</th>
</tr>
<tr>
<td>

[Gemini 4 Neon](/docs/models/gemini-4-neon)

</td>
<td>

`gemini-4-neon`

</td>
<td>

See [link](/docs/models/gemini-4-link-decoy).

</td>
</tr>
</tbody>
</table>
Prose mentions `gemini-4-prose-decoy`.
"""
        self.assertEqual(roster(sample), {"gemini-4-carbon", "gemini-4-neon"})

    def test_raw_html_model_table_supports_multiple_endpoints_per_cell(self):
        sample = """## All Gemini 3 models
<table>
<thead>
<tr>
<th>

Model

</th>
<th>

Description

</th>
<th>

Endpoint

</th>
</tr>
</thead>
<tbody>
<tr>
<td>

[Gemini 3.5 Transcribe](/docs/models/gemini-3.5-transcribe)

</td>
<td>

Legacy transcription model.

</td>
<td>

`gemini-3.5-transcribe`
`gemini-3.5-transcribe-live`

</td>
</tr>
<tr>
<td>

[Gemini Omni Flash](/docs/models/gemini-omni-flash)

</td>
<td>

Omni model.

</td>
<td>

`gemini-omni-1.2-flash`

</td>
</tr>
</tbody>
</table>
"""
        self.assertEqual(roster(sample), {
            "gemini-3.5-transcribe", "gemini-3.5-transcribe-live", "gemini-omni-1.2-flash"})

    def test_model_code_cards_support_current_markdown_list_spacing(self):
        sample = """# Models
## Gemini 4
*   *Model code* **gemini-4-carbon**
*   *Model code* **gemini-4-neon**
*   *Model code*
    **gemini-4-hydrogen**
Prose mentions `gemini-4-prose-decoy`.
"""
        self.assertEqual(roster(sample), {"gemini-4-carbon", "gemini-4-neon", "gemini-4-hydrogen"})

    def test_raw_html_model_table_without_required_endpoint_column_is_ignored(self):
        sample = """<table>
<thead><tr><th>Model</th><th>Description</th></tr></thead>
<tbody><tr><td>

[Gemini 4 Carbon](/docs/models/gemini-4-carbon)

</td><td>

`gemini-4-description-decoy`

</td></tr></tbody>
</table>
<table>
<thead><tr><th>Model</th><th>Endpoint</th><th>Endpoint</th></tr></thead>
<tbody><tr><td>

[Gemini 4 Neon](/docs/models/gemini-4-neon)

</td><td>

`gemini-4-neon`

</td><td>

`gemini-4-neon-other`

</td></tr></tbody>
</table>
"""
        self.assertEqual(roster(sample), set())

    def test_exact_model_capabilities(self):
        detail = (FIX / "model-detail.md").read_text(encoding="utf-8")
        self.assertEqual(detail_capabilities(detail, "gemini-4-hydrogen"),
                         {"TEXT_INPUT": "SUPPORTED", "IMAGE_INPUT": "SUPPORTED", "TEXT_OUTPUT": "SUPPORTED"})
        self.assertEqual(detail_capabilities(detail, "gemini-4-neon"), {})

    def test_capability_candidate_requires_affirmative_generate_content_api(self):
        self.assertFalse(generate_content_applicable("See the GenerateContent migration guide."))
        self.assertFalse(generate_content_applicable("GenerateContent API is not supported."))
        self.assertTrue(generate_content_applicable("Supported APIs: generateContent, models.list"))

    def test_free_paid_and_batch_separation(self):
        result = prices(DOCS["pricing"])
        self.assertEqual(result["gemini-4-hydrogen"].tier, "FREE")
        self.assertEqual(result["gemini-4-new"].tier, "PAID_ONLY")

    def test_free_removed_and_conflict(self):
        changed = DOCS["pricing"].replace("* Free of charge", "* Not available")
        self.assertEqual(prices(changed)["gemini-4-hydrogen"].tier, "PAID_ONLY")
        conflict = DOCS["pricing"].replace("`gemini-4-hydrogen`", "`gemini-4-hydrogen`\nEvery token is counted and billed.")
        result = prices(conflict)["gemini-4-hydrogen"]
        self.assertEqual(result.tier, "UNKNOWN")
        self.assertFalse(result.confident)

    def test_restricted_unknown_layout(self):
        restricted = DOCS["pricing"].replace("`gemini-4-hydrogen`", "`gemini-4-hydrogen`\nLimited to existing active API users.")
        self.assertEqual(prices(restricted)["gemini-4-hydrogen"].tier, "RESTRICTED_FREE")
        self.assertEqual(prices("## Gemini 4 New {% id=\"gemini-4-new\" %}\nNo table" )["gemini-4-new"].tier, "UNKNOWN")
        self.assertEqual(prices("<html>layout changed</html>"), {})

    def test_raw_html_standard_pricing_table_is_parsed(self):
        sample = """## Gemini 4 Test {#gemini-4-test}

*[`gemini-4-test`](/docs/models/gemini-4-test)*

Standard

<table>
<thead><tr><th>Feature</th><th>Free Tier</th><th>Paid Tier, per 1M tokens in USD</th></tr></thead>
<tbody>
<tr><td>Input price (text, image, video)</td><td>Free of charge</td><td>$1.00</td></tr>
<tr><td>Output price (including thinking tokens)</td><td>Free of charge</td><td>$4.00</td></tr>
</tbody>
</table>

Batch

<table>
<thead><tr><th>Feature</th><th>Free Tier</th></tr></thead>
<tbody><tr><td>Input price</td><td>Not available</td></tr><tr><td>Output price</td><td>Not available</td></tr></tbody>
</table>
"""
        result = prices(sample)["gemini-4-test"]
        self.assertEqual((result.tier, result.confident), ("FREE", True))

    def test_raw_html_standard_pricing_unavailable_partial_and_conflict(self):
        base = """## Gemini 4 Test {#gemini-4-test}

`gemini-4-test`

Standard

<table>
<thead><tr><th>Feature</th><th>Free Tier</th></tr></thead>
<tbody>
<tr><td>Input price</td><td>{input}</td></tr>
<tr><td>Output price</td><td>{output}</td></tr>
</tbody>
</table>
"""
        paid = prices(base.replace("{input}", "Not available").replace("{output}", "Not available"))["gemini-4-test"]
        self.assertEqual((paid.tier, paid.confident), ("PAID_ONLY", True))
        partial = prices(base.replace("{input}", "Free of charge").replace("{output}", "Not available"))["gemini-4-test"]
        self.assertEqual((partial.tier, partial.confident), ("UNKNOWN", False))
        conflict = prices(base.replace("{input}", "Free of charge").replace("{output}", "Free of charge")
                          + "\nEvery token is counted and billed.\n")["gemini-4-test"]
        self.assertEqual((conflict.tier, conflict.confident), ("UNKNOWN", False))
        self.assertIn("Conflicting billing statements require review.", conflict.caveat)

    def test_raw_html_standard_pricing_stops_at_other_sections(self):
        for marker in ("Batch", "Flex", "Priority", "Standard"):
            with self.subTest(marker=marker):
                sample = """## Gemini 4 Test {#gemini-4-test}

`gemini-4-test`

Standard

No pricing table for this section.

""" + marker + """

<table>
<thead><tr><th>Feature</th><th>Free Tier</th></tr></thead>
<tbody>
<tr><td>Input price</td><td>Free of charge</td></tr>
<tr><td>Output price</td><td>Free of charge</td></tr>
</tbody>
</table>
"""
                result = prices(sample)["gemini-4-test"]
                self.assertEqual((result.tier, result.confident), ("UNKNOWN", False))

    def test_lifecycle_earliest_and_replacement_review(self):
        found = lifecycle(DOCS["deprecations"])
        self.assertEqual(found["gemini-4-hydrogen"]["facts"], ["NO_SHUTDOWN_ANNOUNCED"])
        self.assertIn("earliest", found["gemini-4-new"]["review"])
        self.assertIn("gemini-4-hydrogen", found["gemini-4-new"]["review"])

    def test_current_lifecycle_table_notes_and_repeated_rows(self):
        found = lifecycle((FIX / "current-deprecations.md").read_text(encoding="utf-8"))
        for model in ("gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-argon"):
            self.assertEqual(found[model], {"facts": ["NO_SHUTDOWN_ANNOUNCED"]})
        self.assertEqual(found["gemini-2.5-flash"]["kind"], "ANNOUNCED_REDIRECTION")
        self.assertIn("December 1, 2026", found["gemini-2.5-flash"]["review"])
        self.assertIn("automatically route", found["gemini-2.5-flash"]["review"])
        self.assertEqual(found["gemini-3.8-live"], {"facts": ["NO_SHUTDOWN_ANNOUNCED"]})

    def test_raw_html_lifecycle_table_extracts_models_dates_and_replacements(self):
        sample = """# Gemini deprecations
<table>
<thead>
<tr>
<th>

Model

</th>
<th>

Release date

</th>
<th>

Shutdown date

</th>
<th>

Recommended replacement

</th>
</tr>
</thead>
<tbody>
<tr>
<th>

`gemini-4-neon`

</th>
<th>

November 18, 2026

</th>
<th>

No shutdown date announced

</th>
<th></th>
</tr>
<tr>
<td>

`gemini-4-argon`

</td>
<td>

October 13, 2026

</td>
<td>

December 15, 2026

</td>
<td>

`gemini-4-carbon` (`gemini-4-argon` is deprecated and is no longer available in Google AI Studio. Effective December 15, 2026, API requests to `gemini-4-argon` from existing projects automatically route to `gemini-4-carbon`. New projects cannot call `gemini-4-argon`. Use `gemini-4-neon` for faster responses.)

</td>
</tr>
<tr>
<td>

`gemini-2.5-pro-preview-03-25`

</td>
<td>

March 3, 2025

</td>
<td>

December 2, 2025

</td>
<td>

`gemini-3.8-flash`

</td>
</tr>
</tbody>
</table>
"""
        found = lifecycle(sample)
        self.assertEqual(found["gemini-4-neon"], {"facts": ["NO_SHUTDOWN_ANNOUNCED"]})
        self.assertEqual(found["gemini-4-argon"]["kind"], "ANNOUNCED_REDIRECTION")
        self.assertEqual(found["gemini-4-argon"]["date"], "December 15, 2026")
        self.assertEqual(found["gemini-4-argon"]["targets"], ["gemini-4-carbon"])
        self.assertEqual(found["gemini-2.5-pro-preview-03-25"]["kind"], "EARLIEST_SHUTDOWN")
        self.assertEqual(found["gemini-2.5-pro-preview-03-25"]["date"], "December 2, 2025")
        self.assertEqual(found["gemini-2.5-pro-preview-03-25"]["targets"], ["gemini-3.8-flash"])
        self.assertIn("earliest possible shutdown", found["gemini-2.5-pro-preview-03-25"]["review"])

    def test_raw_html_lifecycle_columns_are_matched_by_header_and_malformed_tables_skipped(self):
        sample = """<table>
<thead><tr><th>Recommended replacement</th><th>Model</th><th>Shutdown date</th><th>Release date</th></tr></thead>
<tbody><tr><td></td><td>`gemini-4-neon`</td><td>No shutdown date announced</td><td>November 18, 2026</td></tr></tbody>
</table>
<table>
<thead><tr><th>Model</th><th>Release date</th><th>Recommended replacement</th></tr></thead>
<tbody><tr><td>`gemini-4-carbon`</td><td>November 10, 2026</td><td>`gemini-4-neon`</td></tr></tbody>
</table>
<table>
<thead><tr><th>Model</th><th>Release date</th><th>Shutdown date</th></tr></thead>
<tbody><tr><td>`gemini-4-hydrogen`</td><td>November 12, 2026</td><td>December 15, 2026</td></tr></tbody>
</table>
<table>
<thead><tr><th>Model</th><th>Shutdown date</th><th>Shutdown date</th><th>Recommended replacement</th></tr></thead>
<tbody><tr><td>`gemini-4-argon`</td><td>December 15, 2026</td><td>December 16, 2026</td><td>`gemini-4-carbon`</td></tr></tbody>
</table>
"""
        self.assertEqual(lifecycle(sample), {"gemini-4-neon": {"facts": ["NO_SHUTDOWN_ANNOUNCED"]}})

    def test_raw_html_lifecycle_incomplete_row_requires_review(self):
        sample = """<table>
<thead><tr><th>Model</th><th>Release date</th><th>Shutdown date</th><th>Recommended replacement</th></tr></thead>
<tbody><tr><td>`gemini-4-carbon`</td><td>November 10, 2026</td></tr></tbody>
</table>
"""
        self.assertEqual(lifecycle(sample)["gemini-4-carbon"], {"review": "incomplete lifecycle table row"})

    def test_raw_html_lifecycle_ambiguous_routing_and_conflicting_shutdown_require_review(self):
        sample = """<table>
<thead><tr><th>Model</th><th>Release date</th><th>Shutdown date</th><th>Recommended replacement</th></tr></thead>
<tbody>
<tr><td>`gemini-2.5-flash`</td><td>June 17, 2025</td><td>N/A</td><td>`gemini-3.5-flash-lite` (requests automatically route to `gemini-3.5-flash-lite`)</td></tr>
<tr><td>`gemini-4-carbon`</td><td>November 10, 2026</td><td>December 15, 2026</td><td>`gemini-4-neon` (effective December 1, 2026, API requests automatically route to `gemini-4-neon`)</td></tr>
<tr><td>`gemini-4-hydrogen`</td><td>November 12, 2026</td><td>December 1, 2026</td><td>`gemini-4-neon`</td></tr>
<tr><td>`gemini-4-hydrogen`</td><td>November 12, 2026</td><td>December 2, 2026</td><td>`gemini-4-neon`</td></tr>
</tbody>
</table>
"""
        found = lifecycle(sample)
        self.assertIn("Ambiguous lifecycle routing statement", found["gemini-2.5-flash"]["review"])
        self.assertIn("Ambiguous lifecycle routing statement", found["gemini-4-carbon"]["review"])
        self.assertEqual(found["gemini-4-hydrogen"], {"review": "conflicting lifecycle table rows"})

    def test_existing_markdown_model_and_lifecycle_tables_remain_supported(self):
        models = """# Models
*   *Model code* **gemini-4-hydrogen**
{% table variant="model" %}
* Model
* Endpoint
---
* [Gemini 4 Neon](/docs/models/gemini-4-neon)
* `gemini-4-neon`
{% /table %}
"""
        deprecations = """{% table %}
* Model
* Release date
* Shutdown date
* Recommended replacement
---
* `gemini-4-hydrogen`
* November 12, 2026
* No shutdown date announced
*
{% /table %}
"""
        self.assertEqual(roster(models), {"gemini-4-hydrogen", "gemini-4-neon"})
        self.assertEqual(lifecycle(deprecations)["gemini-4-hydrogen"], {"facts": ["NO_SHUTDOWN_ANNOUNCED"]})

    def test_api_breaking_and_dedupe(self):
        notices = api_notices(DOCS["changelog"])
        self.assertEqual(len(notices), 1)
        first = issue_plan({"api": notices})
        self.assertEqual(first, issue_plan({"api": notices}))
        self.assertEqual(len({title for title, _ in first}), 1)

    def test_optional_interactions_tool_retrieval_is_not_breaking(self):
        sample = (FIX / "current-changelog.md").read_text(encoding="utf-8")
        self.assertEqual(api_notices(sample), [])

    def test_optional_interactions_mid_conversation_feature_is_not_breaking(self):
        sample = "# Release notes\n## December 3, 2026\n* **Mid-conversation system instructions (Public Preview)**: The Interactions API now supports `system_input` steps (`v1beta`). Send new system instructions or update function tools (`added_tools` and `removed_tools`) mid-conversation without invalidating the prompt cache.\n"
        self.assertEqual(api_notices(sample), [])

    def test_genuine_generate_content_migration_remains_a_warning(self):
        sample = "# Release notes\n## December 4, 2026\n* The generateContent API will stop working and must migrate to the Interactions API by January 15, 2027.\n"
        notices = api_notices(sample)
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["deadline"], "2027-01-15")

    def test_model_list_removal_remains_a_warning(self):
        sample = "# Release notes\n## December 4, 2026\n* The models.list v1beta Model List API endpoint is removed effective January 15, 2027.\n"
        notices = api_notices(sample)
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["deadline"], "2027-01-15")

    def test_previously_verified_lifecycle_announcement_is_quiet(self):
        note = "# Release notes\n## November 19, 2026\n* `gemini-2.5-flash` is deprecated. Effective November 20, 2026, API requests automatically route to `gemini-3.5-flash-lite`.\n"
        known = {"gemini-2.5-flash": {
            "verifiedOn": "2026-11-23",
            "facts": ["DEPRECATED", "REDIRECTION_ANNOUNCED"],
            "redirectOn": "2026-11-20",
            "redirectTargets": ["gemini-3.5-flash-lite"]}}
        self.assertEqual(lifecycle_notices(note, known, {"gemini-2.5-flash"}, NOW.date()), [])

    def test_lifecycle_notice_excludes_replacement_and_alternative_targets(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* **Gemini 2.5 Pro deprecation and automatic routing**: `gemini-2.5-pro` is deprecated. "
                "Effective December 1, 2026, API requests to `gemini-2.5-pro` automatically route to "
                "`gemini-3.8-flash`. For a faster alternative, consider `gemini-3.7-flash`.\n")
        eligible = {"gemini-2.5-pro", "gemini-3.8-flash", "gemini-3.7-flash"}
        findings = lifecycle_notices(note, {}, eligible, dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 1)
        self.assertIn("gemini-2.5-pro", findings[0])
        self.assertNotIn("gemini-3.8-flash", " ".join(findings))
        self.assertNotIn("gemini-3.7-flash", " ".join(findings))

    def test_lifecycle_notice_excludes_explicitly_unaffected_model(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-flash` is deprecated. Effective December 1, 2026, requests automatically route to "
                "`gemini-3.5-flash-lite`. `gemini-2.5-flash-lite` is not deprecated and remains available.\n")
        eligible = {"gemini-2.5-flash", "gemini-2.5-flash-lite"}
        findings = lifecycle_notices(note, {}, eligible, dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 1)
        self.assertIn("gemini-2.5-flash", findings[0])
        self.assertNotIn("gemini-2.5-flash-lite", " ".join(findings))

    def test_lifecycle_notice_identifies_multi_model_announcement(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-pro` and `gemini-2.5-flash` are deprecated. Effective December 1, 2026, "
                "API requests route to `gemini-3.8-flash`.\n")
        eligible = {"gemini-2.5-pro", "gemini-2.5-flash", "gemini-3.8-flash"}
        findings = lifecycle_notices(note, {}, eligible, dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 2)
        joined = " ".join(findings)
        self.assertIn("gemini-2.5-pro", joined)
        self.assertIn("gemini-2.5-flash", joined)
        self.assertNotIn("gemini-3.8-flash", joined)

    def test_ambiguous_multi_model_lifecycle_announcement_fails_closed(self):
        note = "# Release notes\n## December 1, 2026\n* `gemini-2.5-pro` and `gemini-2.5-flash` routing changed; use `gemini-3.8-flash`.\n"
        findings = lifecycle_notices(note, {}, {"gemini-2.5-pro", "gemini-2.5-flash"}, dt.date(2026, 12, 6))
        self.assertTrue(findings)
        self.assertIn("ambiguous", findings[0])
        self.assertNotIn("gemini-3.8-flash", " ".join(findings))

    def test_lifecycle_table_requires_explicit_active_evidence(self):
        future = """{% table %}* Model\n* Release date\n* Shutdown date\n* Recommended replacement\n---\n* `gemini-2.5-flash`\n* June 17, 2025\n* December 1, 2026\n* `gemini-3.5-flash-lite` (effective December 1, 2026, requests automatically route to `gemini-3.5-flash-lite`)\n{% /table %}"""
        active = future.replace("* December 1, 2026\n", "* N/A\n").replace("effective December 1, 2026, requests automatically route", "requests now automatically route")
        self.assertEqual(lifecycle(future)["gemini-2.5-flash"]["kind"], "ANNOUNCED_REDIRECTION")
        self.assertEqual(lifecycle(active)["gemini-2.5-flash"]["kind"], "ACTIVE_REDIRECTION")

    def test_lifecycle_table_incomplete_routing_and_shutdown_only_are_conservative(self):
        incomplete = """{% table %}* Model\n* Release date\n* Shutdown date\n* Recommended replacement\n---\n* `gemini-2.5-flash`\n* June 17, 2025\n* N/A\n* `gemini-3.5-flash-lite` (requests automatically route to `gemini-3.5-flash-lite`)\n{% /table %}"""
        shutdown = """{% table %}* Model\n* Release date\n* Shutdown date\n* Recommended replacement\n---\n* `gemini-2.5-pro`\n* June 17, 2025\n* December 1, 2026\n* `gemini-3.8-flash`\n{% /table %}"""
        self.assertIn("Ambiguous lifecycle routing statement", lifecycle(incomplete)["gemini-2.5-flash"]["review"])
        self.assertEqual(lifecycle(shutdown)["gemini-2.5-pro"]["kind"], "EARLIEST_SHUTDOWN")

    def test_present_tense_endpoint_routing_is_active_not_shutdown(self):
        sample = """<table>
<thead><tr><th>Model</th><th>Release date</th><th>Shutdown date</th><th>Recommended replacement</th></tr></thead>
<tbody>
<tr><td>`gemini-3.5-flash`</td><td>May 19, 2026</td><td>N/A</td><td>`gemini-3.6-flash` (`gemini-3.5-flash` is no longer available in Google AI Studio; the endpoint is not shutting down and automatically routes API requests to `gemini-3.6-flash`)</td></tr>
<tr><td>`gemini-3.7-flash`</td><td>August 13, 2026</td><td>N/A</td><td>`gemini-3.8-flash` (`gemini-3.7-flash` is no longer available in Google AI Studio; the endpoint is not shutting down and automatically routes API requests to `gemini-3.8-flash`)</td></tr>
</tbody>
</table>
"""
        found = lifecycle(sample)
        self.assertEqual(found["gemini-3.5-flash"]["kind"], "ACTIVE_REDIRECTION")
        self.assertEqual(found["gemini-3.5-flash"]["targets"], ["gemini-3.6-flash"])
        self.assertIn("Review active provider redirection", found["gemini-3.5-flash"]["review"])
        self.assertEqual(found["gemini-3.7-flash"]["kind"], "ACTIVE_REDIRECTION")
        self.assertEqual(found["gemini-3.7-flash"]["targets"], ["gemini-3.8-flash"])
        self.assertNotIn("EARLIEST_SHUTDOWN", found["gemini-3.7-flash"])

    def test_effective_date_endpoint_routing_remains_announced_redirection(self):
        sample = """<table>
<thead><tr><th>Model</th><th>Release date</th><th>Shutdown date</th><th>Recommended replacement</th></tr></thead>
<tbody>
<tr><td>`gemini-2.5-flash`</td><td>June 17, 2025</td><td>December 1, 2026</td><td>`gemini-3.5-flash-lite` (`gemini-2.5-flash` is deprecated and is no longer available in Google AI Studio. Effective December 1, 2026, the endpoint automatically routes API requests to `gemini-3.5-flash-lite`.)</td></tr>
</tbody>
</table>
"""
        found = lifecycle(sample)["gemini-2.5-flash"]
        self.assertEqual(found["kind"], "ANNOUNCED_REDIRECTION")
        self.assertEqual(found["date"], "December 1, 2026")
        self.assertEqual(found["targets"], ["gemini-3.5-flash-lite"])

    def test_future_endpoint_routing_announcement_remains_non_active(self):
        sample = """<table>
<thead><tr><th>Model</th><th>Release date</th><th>Shutdown date</th><th>Recommended replacement</th></tr></thead>
<tbody>
<tr><td>`gemini-3.5-flash`</td><td>May 19, 2026</td><td>December 1, 2026</td><td>`gemini-3.6-flash` (`gemini-3.5-flash` is deprecated. Effective December 1, 2026, the endpoint will automatically route API requests to `gemini-3.6-flash`.)</td></tr>
</tbody>
</table>
"""
        found = lifecycle(sample)["gemini-3.5-flash"]
        self.assertEqual(found["kind"], "ANNOUNCED_REDIRECTION")
        self.assertNotEqual(found["kind"], "ACTIVE_REDIRECTION")
        self.assertEqual(found["targets"], ["gemini-3.6-flash"])

    def test_present_tense_endpoint_routing_matches_published_active_redirection(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-3.5-flash` is no longer available in Google AI Studio; the endpoint is not shutting down and "
                "automatically routes API requests to `gemini-3.6-flash`.\n")
        known = {"gemini-3.5-flash": {"verifiedOn": "2026-12-06", "facts": ["REDIRECTION_ACTIVE"],
                                      "redirectTargets": ["gemini-3.6-flash"],
                                      "replacements": ["gemini-3.6-flash"]}}
        self.assertEqual(lifecycle_notices(note, known, {"gemini-3.5-flash"}, dt.date(2026, 12, 6)), [])
        changed = {"gemini-3.5-flash": {**known["gemini-3.5-flash"], "redirectTargets": ["gemini-4-carbon"]}}
        findings = lifecycle_notices(note, changed, {"gemini-3.5-flash"}, dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 1)
        self.assertIn("gemini-3.5-flash", findings[0])

    def test_incomplete_published_evidence_does_not_suppress_announcement(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-pro` is deprecated. Effective December 1, 2026, API requests automatically route to `gemini-3.8-flash`.\n")
        known = {"gemini-2.5-pro": {"verifiedOn": "2026-12-06"}}
        findings = lifecycle_notices(note, known, {"gemini-2.5-pro"}, dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 1)
        self.assertIn("gemini-2.5-pro", findings[0])

    def test_changed_lifecycle_evidence_not_suppressed_by_later_verified_on(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-pro` is deprecated. Effective December 1, 2026, API requests automatically route to `gemini-3.8-flash`.\n")
        base = {"verifiedOn": "2026-12-06", "facts": ["DEPRECATED", "REDIRECTION_ANNOUNCED"],
                "redirectOn": "2026-12-01", "redirectTargets": ["gemini-3.8-flash"]}
        self.assertEqual(lifecycle_notices(note, {"gemini-2.5-pro": base},
                                           {"gemini-2.5-pro"}, dt.date(2026, 12, 6)), [])
        changed_target = {**base, "redirectTargets": ["gemini-4-carbon"], "replacements": ["gemini-4-carbon"]}
        findings = lifecycle_notices(note, {"gemini-2.5-pro": changed_target},
                                     {"gemini-2.5-pro"}, dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 1)
        self.assertIn("gemini-2.5-pro", findings[0])
        changed_date = {**base, "redirectOn": "2026-12-15"}
        findings = lifecycle_notices(note, {"gemini-2.5-pro": changed_date},
                                     {"gemini-2.5-pro"}, dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 1)
        self.assertIn("gemini-2.5-pro", findings[0])

    def test_explicit_restriction_change_requires_review(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-pro` is deprecated. Effective December 1, 2026, API requests automatically route to "
                "`gemini-3.8-flash`. Access is limited to existing active API users.\n")
        base = {"verifiedOn": "2026-12-06", "facts": ["DEPRECATED", "REDIRECTION_ANNOUNCED"],
                "redirectOn": "2026-12-01", "redirectTargets": ["gemini-3.8-flash"]}
        self.assertEqual(len(lifecycle_notices(note, {"gemini-2.5-pro": base},
                                               {"gemini-2.5-pro"}, dt.date(2026, 12, 6))), 1)
        restricted = {**base, "facts": [*base["facts"], "ACCESS_RESTRICTED"],
                      "restriction": "EXISTING_ACTIVE_API_USERS"}
        self.assertEqual(lifecycle_notices(note, {"gemini-2.5-pro": restricted},
                                           {"gemini-2.5-pro"}, dt.date(2026, 12, 6)), [])

    def test_matching_routing_and_shutdown_evidence_is_quiet(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-pro` is deprecated. Effective December 1, 2026, API requests automatically route to "
                "`gemini-3.8-flash`. The model will be shut down on December 15, 2026.\n")
        known = {"gemini-2.5-pro": {
            "verifiedOn": "2026-12-06",
            "facts": ["DEPRECATED", "REDIRECTION_ANNOUNCED", "SCHEDULED_SHUTDOWN"],
            "redirectOn": "2026-12-01",
            "redirectTargets": ["gemini-3.8-flash"],
            "replacements": ["gemini-3.8-flash"],
            "shutdownOn": "2026-12-15"}}
        self.assertEqual(lifecycle_notices(note, known, {"gemini-2.5-pro"}, dt.date(2026, 12, 6)), [])

    def test_changed_shutdown_date_with_matching_routing_requires_review(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-pro` is deprecated. Effective December 1, 2026, API requests automatically route to "
                "`gemini-3.8-flash`. The model will be shut down on December 15, 2026.\n")
        known = {"gemini-2.5-pro": {
            "verifiedOn": "2026-12-06",
            "facts": ["DEPRECATED", "REDIRECTION_ANNOUNCED", "SCHEDULED_SHUTDOWN"],
            "redirectOn": "2026-12-01",
            "redirectTargets": ["gemini-3.8-flash"],
            "replacements": ["gemini-3.8-flash"],
            "shutdownOn": "2026-12-31"}}
        findings = lifecycle_notices(note, known, {"gemini-2.5-pro"}, dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 1)
        self.assertIn("gemini-2.5-pro", findings[0])

    def test_missing_published_shutdown_evidence_with_matching_routing_requires_review(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-pro` is deprecated. Effective December 1, 2026, API requests automatically route to "
                "`gemini-3.8-flash`. The model will be shut down on December 15, 2026.\n")
        known = {"gemini-2.5-pro": {
            "verifiedOn": "2026-12-06",
            "facts": ["DEPRECATED", "REDIRECTION_ANNOUNCED"],
            "redirectOn": "2026-12-01",
            "redirectTargets": ["gemini-3.8-flash"],
            "replacements": ["gemini-3.8-flash"]}}
        findings = lifecycle_notices(note, known, {"gemini-2.5-pro"}, dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 1)
        self.assertIn("gemini-2.5-pro", findings[0])

    def test_shutdown_date_colon_format_is_compared(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-pro` is deprecated. Effective December 1, 2026, API requests automatically route to "
                "`gemini-3.8-flash`. Shutdown date: December 15, 2026.\n")
        known = {"gemini-2.5-pro": {
            "verifiedOn": "2026-12-06",
            "facts": ["DEPRECATED", "REDIRECTION_ANNOUNCED", "SCHEDULED_SHUTDOWN"],
            "redirectOn": "2026-12-01",
            "redirectTargets": ["gemini-3.8-flash"],
            "replacements": ["gemini-3.8-flash"],
            "shutdownOn": "2026-12-15"}}
        self.assertEqual(lifecycle_notices(note, known, {"gemini-2.5-pro"}, dt.date(2026, 12, 6)), [])
        changed = {**known, "gemini-2.5-pro": {**known["gemini-2.5-pro"], "shutdownOn": "2026-12-31"}}
        findings = lifecycle_notices(note, changed, {"gemini-2.5-pro"}, dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 1)
        self.assertIn("gemini-2.5-pro", findings[0])

    def test_routing_only_announcement_remains_quiet_when_matching(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-pro` is deprecated. Effective December 1, 2026, API requests automatically route to "
                "`gemini-3.8-flash`.\n")
        known = {"gemini-2.5-pro": {
            "verifiedOn": "2026-12-06",
            "facts": ["DEPRECATED", "REDIRECTION_ANNOUNCED"],
            "redirectOn": "2026-12-01",
            "redirectTargets": ["gemini-3.8-flash"],
            "replacements": ["gemini-3.8-flash"]}}
        self.assertEqual(lifecycle_notices(note, known, {"gemini-2.5-pro"}, dt.date(2026, 12, 6)), [])

    def test_non_routing_shutdown_date_matching_and_changed(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-pro` is deprecated. The model will be shut down on December 15, 2026.\n")
        base = {"verifiedOn": "2026-12-06", "facts": ["DEPRECATED", "SCHEDULED_SHUTDOWN"],
                "shutdownOn": "2026-12-15"}
        self.assertEqual(lifecycle_notices(note, {"gemini-2.5-pro": base},
                                           {"gemini-2.5-pro"}, dt.date(2026, 12, 6)), [])
        changed = {**base, "shutdownOn": "2026-12-31"}
        findings = lifecycle_notices(note, {"gemini-2.5-pro": changed},
                                     {"gemini-2.5-pro"}, dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 1)
        self.assertIn("gemini-2.5-pro", findings[0])

    def test_non_routing_effective_date_is_not_shutdown_date(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-pro` is deprecated. Effective December 1, 2026, the change takes effect. "
                "The model will be shut down on December 15, 2026.\n")
        matching = {"verifiedOn": "2026-12-06", "facts": ["DEPRECATED", "SCHEDULED_SHUTDOWN"],
                    "shutdownOn": "2026-12-15"}
        self.assertEqual(lifecycle_notices(note, {"gemini-2.5-pro": matching},
                                           {"gemini-2.5-pro"}, dt.date(2026, 12, 6)), [])
        wrong = {**matching, "shutdownOn": "2026-12-01"}
        findings = lifecycle_notices(note, {"gemini-2.5-pro": wrong},
                                     {"gemini-2.5-pro"}, dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 1)
        self.assertIn("gemini-2.5-pro", findings[0])

    def test_non_routing_missing_or_unparseable_shutdown_date_requires_review(self):
        facts = ["DEPRECATED", "SCHEDULED_SHUTDOWN"]
        heading = "# Release notes\n## December 1, 2026\n"
        undated = heading + "* `gemini-2.5-pro` is deprecated. The model will be shut down.\n"
        unparseable = (heading + "* `gemini-2.5-pro` is deprecated. "
                       "The model will be shut down on December 32, 2026.\n")
        dated = (heading + "* `gemini-2.5-pro` is deprecated. "
                 "The model will be shut down on December 15, 2026.\n")
        cases = [
            (undated, {"facts": facts, "shutdownOn": "2026-12-15"}),
            (unparseable, {"facts": facts, "shutdownOn": "2026-12-15"}),
            (dated, {"facts": facts}),
            (dated, {"facts": ["DEPRECATED"]}),
        ]
        for note, prior in cases:
            known = {"gemini-2.5-pro": {"verifiedOn": "2026-12-06", **prior}}
            findings = lifecycle_notices(note, known, {"gemini-2.5-pro"}, dt.date(2026, 12, 6))
            self.assertEqual(len(findings), 1)
            self.assertIn("gemini-2.5-pro", findings[0])

    def test_routing_missing_or_unparseable_shutdown_date_requires_review(self):
        base = {"verifiedOn": "2026-12-06",
                "facts": ["DEPRECATED", "REDIRECTION_ANNOUNCED", "SCHEDULED_SHUTDOWN"],
                "redirectOn": "2026-12-01", "redirectTargets": ["gemini-3.8-flash"],
                "replacements": ["gemini-3.8-flash"], "shutdownOn": "2026-12-15"}
        prefix = ("# Release notes\n## December 1, 2026\n"
                  "* `gemini-2.5-pro` is deprecated. Effective December 1, 2026, API requests automatically route to "
                  "`gemini-3.8-flash`. ")
        notes = [
            prefix + "The model will be shut down.\n",
            prefix + "The model will be shut down on December 32, 2026.\n",
        ]
        for note in notes:
            findings = lifecycle_notices(note, {"gemini-2.5-pro": base},
                                         {"gemini-2.5-pro"}, dt.date(2026, 12, 6))
            self.assertEqual(len(findings), 1)
            self.assertIn("gemini-2.5-pro", findings[0])

    def test_routing_shutdown_date_matching_evidence_remains_suppressible(self):
        note = ("# Release notes\n## December 1, 2026\n"
                "* `gemini-2.5-pro` is deprecated. Effective December 1, 2026, API requests automatically route to "
                "`gemini-3.8-flash`. The model will be shut down on December 15, 2026.\n")
        known = {"gemini-2.5-pro": {
            "verifiedOn": "2026-12-06",
            "facts": ["DEPRECATED", "REDIRECTION_ANNOUNCED", "SCHEDULED_SHUTDOWN"],
            "redirectOn": "2026-12-01",
            "redirectTargets": ["gemini-3.8-flash"],
            "replacements": ["gemini-3.8-flash"],
            "shutdownOn": "2026-12-15"}}
        self.assertEqual(lifecycle_notices(note, known, {"gemini-2.5-pro"}, dt.date(2026, 12, 6)), [])

    def test_december_first_changelog_subjects_exclude_targets_replacements_and_unaffected(self):
        note = (FIX / "december-1-lifecycle-changelog.md").read_text(encoding="utf-8")
        known = {row["modelId"]: row for row in json.loads(
            (FIX / "published-lifecycle-revision-3.json").read_text(encoding="utf-8"))["records"]}
        findings = lifecycle_notices(note, known, set(known), dt.date(2026, 12, 6))
        self.assertEqual(findings, [])
        changed = dict(known)
        changed["gemini-2.5-pro"] = {**known["gemini-2.5-pro"], "redirectTargets": ["gemini-other"]}
        findings = lifecycle_notices(note, changed, set(changed), dt.date(2026, 12, 6))
        self.assertEqual(len(findings), 1)
        self.assertIn("gemini-2.5-pro", findings[0])
        for excluded in ("gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash-lite"):
            self.assertNotIn(excluded, " ".join(findings))

    def test_existing_api_issue_is_not_recreated(self):
        notices = {"api": api_notices(DOCS["changelog"]), "review": [], "failures": []}
        title, body = issue_plan(notices)[0]
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            path = Path(directory) / "notices.json"
            path.write_text(json.dumps(notices), encoding="utf-8")
            with patch("notify.api", return_value=[{"title": title, "body": body, "state": "closed", "url": "https://api.github.com/repos/rekluzlabs/rekluzlabs.github.io/issues/1"}]) as mocked:
                notify(path, "synthetic-token")
                self.assertEqual(mocked.call_count, 1)

    def test_existing_user_issue_is_not_closed_or_edited(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            path = Path(directory) / "notices.json"
            path.write_text(json.dumps({"failures": [], "review": [], "coverage": [], "api": []}), encoding="utf-8")
            old = {"title": "VaultCuisine advisory failures require attention", "body": "User notes",
                   "state": "open", "user": {"login": "repository-owner"}, "url": "https://api.github.com/issues/1"}
            with patch("notify.api", return_value=[old]) as mocked:
                notify(path, "synthetic-token")
                self.assertEqual(mocked.call_count, 1)

    def test_unchanged_bot_review_issue_has_no_repeat_update(self):
        notices = {"failures": [], "coverage": [], "review": ["New exact material correction"], "api": []}
        title, body = issue_plan(notices)[0]
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            path = Path(directory) / "notices.json"
            path.write_text(json.dumps(notices), encoding="utf-8")
            old = {"title": title, "body": body, "state": "open",
                   "user": {"login": "github-actions[bot]"}, "url": "https://api.github.com/issues/1"}
            with patch("notify.api", return_value=[old]) as mocked:
                notify(path, "synthetic-token")
                self.assertEqual(mocked.call_count, 1)

    def test_open_bot_review_issue_updates_when_summary_changes(self):
        notices = {"failures": [], "coverage": [], "review": ["Route target changed to gemini-new"], "api": []}
        title, body = issue_plan(notices)[0]
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            path = Path(directory) / "notices.json"
            path.write_text(json.dumps(notices), encoding="utf-8")
            old = {"title": title, "body": "- Route target remains gemini-old",
                   "state": "open", "user": {"login": "github-actions[bot]"},
                   "url": "https://api.github.com/issues/1"}
            calls = []
            def mocked_api(method, url, token, payload=None):
                calls.append((method, url, payload))
                return [old] if method == "GET" else {"ok": True}
            with patch("notify.api", side_effect=mocked_api):
                notify(path, "synthetic-token")
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[1], ("PATCH", old["url"], {"body": body}))

    def test_closed_unchanged_bot_finding_is_not_recreated_or_reopened(self):
        notices = {"failures": [], "coverage": [], "review": ["New exact material correction"], "api": []}
        title, body = issue_plan(notices)[0]
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            path = Path(directory) / "notices.json"
            path.write_text(json.dumps(notices), encoding="utf-8")
            old = {"title": title, "body": body, "state": "closed",
                   "user": {"login": "github-actions[bot]"}, "url": "https://api.github.com/issues/1"}
            with patch("notify.api", return_value=[old]) as mocked:
                notify(path, "synthetic-token")
                self.assertEqual(mocked.call_count, 1)

    def test_closed_bot_finding_reopens_when_material_evidence_changes(self):
        notices = {"failures": [], "coverage": [], "review": ["Route target changed to gemini-new"], "api": []}
        title, body = issue_plan(notices)[0]
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            path = Path(directory) / "notices.json"
            path.write_text(json.dumps(notices), encoding="utf-8")
            old = {"title": title, "body": "- Route target remains gemini-old",
                   "state": "closed", "user": {"login": "github-actions[bot]"},
                   "url": "https://api.github.com/issues/1"}
            calls = []
            def mocked_api(method, url, token, payload=None):
                calls.append((method, url, payload))
                return [old] if method == "GET" else {"ok": True}
            with patch("notify.api", side_effect=mocked_api):
                notify(path, "synthetic-token")
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[1], ("PATCH", old["url"], {"state": "open", "body": body}))

    def test_closed_api_finding_reopens_for_changed_excerpt(self):
        old_notice = {"date": "December 3, 2026", "summary": "GenerateContent removal was confirmed."}
        notices = {"failures": [], "coverage": [], "review": [],
                   "api": [old_notice]}
        title, body = issue_plan(notices)[0]
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            path = Path(directory) / "notices.json"
            path.write_text(json.dumps(notices), encoding="utf-8")
            old = {"title": title, "body": body.replace("was confirmed", "was only previewed"),
                   "state": "closed", "user": {"login": "github-actions[bot]"},
                   "url": "https://api.github.com/issues/2"}
            calls = []
            def mocked_api(method, url, token, payload=None):
                calls.append((method, url, payload))
                return [old] if method == "GET" else {"ok": True}
            with patch("notify.api", side_effect=mocked_api):
                notify(path, "synthetic-token")
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[1][0], "PATCH")
            self.assertEqual(calls[1][2]["state"], "open")

    def test_manual_closed_issue_is_never_reopened_or_recreated(self):
        notices = {"failures": [], "coverage": [], "review": ["Material manual review"], "api": []}
        title, body = issue_plan(notices)[0]
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            path = Path(directory) / "notices.json"
            path.write_text(json.dumps(notices), encoding="utf-8")
            old = {"title": title, "body": "- Old manual summary",
                   "state": "closed", "user": {"login": "repository-owner"},
                   "url": "https://api.github.com/issues/3"}
            with patch("notify.api", return_value=[old]) as mocked:
                notify(path, "synthetic-token")
                self.assertEqual(mocked.call_count, 1)

    def test_open_and_closed_duplicates_prevent_duplicate_notifications(self):
        notices = {"failures": [], "coverage": [], "review": ["New exact material correction"], "api": []}
        title, body = issue_plan(notices)[0]
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            path = Path(directory) / "notices.json"
            path.write_text(json.dumps(notices), encoding="utf-8")
            open_old = {"title": title, "body": body, "state": "open",
                        "user": {"login": "github-actions[bot]"}, "url": "https://api.github.com/issues/4"}
            closed_old = {"title": title, "body": "- changed",
                          "state": "closed", "user": {"login": "github-actions[bot]"},
                          "url": "https://api.github.com/issues/5"}
            with patch("notify.api", return_value=[open_old, closed_old]) as mocked:
                notify(path, "synthetic-token")
                self.assertEqual(mocked.call_count, 1)

    def test_approved_sources(self):
        self.assertTrue(approved("https://aistudio.google.com/docs/pricing.md"))
        self.assertFalse(approved("http://aistudio.google.com/docs/pricing.md"))
        self.assertFalse(approved("https://evil.example/docs/pricing.md"))
        self.assertFalse(approved("https://aistudio.google.com.evil.example/docs/pricing.md"))

    def test_source_timeout(self):
        class TimedOut:
            def open(self, request, timeout):
                self.assert_timeout(timeout)
                raise TimeoutError("synthetic timeout")
            def assert_timeout(self, timeout):
                if timeout != 12:
                    raise AssertionError("unbounded timeout")
        with patch("sources.build_opener", return_value=TimedOut()):
            with self.assertRaises(TimeoutError):
                fetch("https://aistudio.google.com/docs/pricing.md")


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.docs = {kind: json.loads((ROOT / f"gemini-{kind.lower()}.json").read_text(encoding="utf-8")) for kind in ("LIFECYCLE", "COMPATIBILITY", "PRICING")}
        self.docs["LIFECYCLE"] = json.loads((FIX / "published-lifecycle-revision-2.json").read_text(encoding="utf-8"))

    def test_current_production_documents(self):
        for kind, doc in self.docs.items():
            self.assertTrue(validate(doc, kind, now=NOW))

    def test_old_revision_and_missing_record(self):
        old = self.docs["PRICING"]
        changed = copy.deepcopy(old)
        with self.assertRaises(ValueError):
            validate(changed, "PRICING", previous=old, now=NOW)
        changed["revision"] += 1
        changed["records"].pop()
        with self.assertRaises(ValueError):
            validate(changed, "PRICING", previous=old, now=NOW)

    def test_invalid_schema_and_duplicate(self):
        doc = copy.deepcopy(self.docs["PRICING"])
        doc["schemaVersion"] = 2
        with self.assertRaises(ValueError):
            validate(doc, "PRICING", now=NOW)

    def test_revised_lifecycle_date_requires_fresh_evidence(self):
        old = self.docs["LIFECYCLE"]
        changed = copy.deepcopy(old)
        changed["revision"] += 1
        row = next(r for r in changed["records"] if "shutdownOn" in r)
        row["shutdownOn"] = "2027-01-01"
        with self.assertRaises(ValueError):
            validate(changed, "LIFECYCLE", previous=old, now=NOW)

    def test_unsupported_capability_rejected(self):
        doc = copy.deepcopy(self.docs["COMPATIBILITY"])
        doc["records"][0]["capabilities"].append({"capability": "REMOTE_COMMAND", "support": "SUPPORTED"})
        with self.assertRaises(ValueError):
            validate(doc, "COMPATIBILITY", now=NOW)
        doc["schemaVersion"] = 1
        doc["records"].append(copy.deepcopy(doc["records"][0]))
        with self.assertRaises(ValueError):
            validate(doc, "PRICING", now=NOW)

    def test_correction_and_revised_date_rules(self):
        old = self.docs["PRICING"]
        next_doc = copy.deepcopy(old)
        next_doc["revision"] += 1
        next_doc["records"][0]["tier"] = "UNKNOWN"
        with self.assertRaises(ValueError):
            validate(next_doc, "PRICING", previous=old, now=NOW)
        next_doc["records"][0]["correction"] = True
        self.assertTrue(validate(next_doc, "PRICING", previous=old, now=NOW))

    def test_ga3_lifecycle_b1_and_b2_candidates_preserve_prior_evidence(self):
        old = self.docs["LIFECYCLE"]
        for name in ("b1", "b2"):
            candidate = json.loads((FIX / f"gemini-lifecycle.candidate-{name}.json").read_text(encoding="utf-8"))
            self.assertTrue(validate(candidate, "LIFECYCLE", previous=old,
                                     now=dt.datetime(2026, 12, 6, 21, tzinfo=dt.timezone.utc)))

    def test_ga3_rejected_original_candidate_requires_correction_for_fact_transition(self):
        old = copy.deepcopy(self.docs["LIFECYCLE"])
        candidate = json.loads((FIX / "gemini-lifecycle.candidate.json").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            validate(candidate, "LIFECYCLE", previous=old,
                     now=dt.datetime(2026, 12, 6, 21, tzinfo=dt.timezone.utc))

    def test_uncited_access_restricted_removal_is_rejected(self):
        old = copy.deepcopy(self.docs["LIFECYCLE"])
        candidate = copy.deepcopy(old)
        candidate["revision"] += 1
        candidate["publishedAt"] = "2026-11-28T12:00:00Z"
        row = next(r for r in candidate["records"] if "ACCESS_RESTRICTED" in r["facts"])
        row["facts"].remove("ACCESS_RESTRICTED")
        row.pop("restriction", None)
        row["verifiedOn"] = "2026-11-28"
        with self.assertRaises(ValueError):
            validate(candidate, "LIFECYCLE", previous=old,
                     now=dt.datetime(2026, 11, 28, 13, tzinfo=dt.timezone.utc))

    def test_no_unnecessary_pricing_revision(self):
        old = self.docs["PRICING"]
        proposed, _, changes = propose_pricing(old, prices(DOCS["pricing"]), {"gemini-4-hydrogen"}, {"gemini-4-hydrogen"}, "2026-11-27")
        self.assertEqual(proposed, old)
        self.assertFalse(changes)

    def test_record_order_and_metadata_do_not_change_semantics(self):
        old = self.docs["COMPATIBILITY"]
        proposed = copy.deepcopy(old)
        proposed["records"].reverse()
        proposed["revision"] += 1
        proposed["publishedAt"] = "2026-11-27T12:00:00Z"
        self.assertTrue(same_semantics(old, proposed))
        proposed["records"][0]["purpose"] = "UNKNOWN"
        self.assertFalse(same_semantics(old, proposed))

    def test_four_exact_gemini_four_lifecycle_additions_validate(self):
        old = self.docs["LIFECYCLE"]
        changed = copy.deepcopy(old)
        extracted = lifecycle((FIX / "current-deprecations.md").read_text(encoding="utf-8"))
        for model in ("gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-argon"):
            self.assertNotIn(model, {row["modelId"] for row in old["records"]})
            changed["records"].append({"modelId": model, "verifiedOn": "2026-11-27",
                "evidence": ["https://aistudio.google.com/docs/deprecations"], "facts": extracted[model]["facts"]})
        changed["revision"] = old["revision"] + 1
        changed["publishedAt"] = "2026-11-27T12:00:00Z"
        self.assertTrue(validate(changed, "LIFECYCLE", previous=old, now=NOW))

    def test_new_documented_free_tier_can_be_proposed(self):
        old = copy.deepcopy(self.docs["PRICING"])
        old["records"] = [r for r in old["records"] if r["modelId"] == "gemini-4-hydrogen"]
        new_section = DOCS["pricing"].replace("gemini-4-new", "gemini-4-test").replace("not available on the Free tier", "available on the Free tier").replace("* Not available", "* Free of charge")
        observed = prices(new_section)
        proposed, review, changes = propose_pricing(old, observed, {"gemini-4-test", "gemini-4-hydrogen"}, {"gemini-4-test"}, "2026-11-27")
        self.assertIn("gemini-4-test", changes)
        self.assertEqual(next(r for r in proposed["records"] if r["modelId"] == "gemini-4-test")["tier"], "FREE")
        self.assertEqual(len(old["records"]), 1)

    def test_second_dry_run_documents_validate_and_preserve_prior_evidence(self):
        for kind in ("LIFECYCLE", "PRICING"):
            candidate = json.loads((FIX / f"second-dry-run-gemini-{kind.lower()}.json").read_text(encoding="utf-8"))
            self.assertTrue(validate(candidate, kind, previous=self.docs[kind],
                                     now=dt.datetime(2026, 11, 27, 19, tzinfo=dt.timezone.utc)))
        lifecycle_doc = json.loads((FIX / "second-dry-run-gemini-lifecycle.json").read_text(encoding="utf-8"))
        pricing_doc = json.loads((FIX / "second-dry-run-gemini-pricing.json").read_text(encoding="utf-8"))
        self.assertEqual(set(pricing_conflicts(pricing_doc, lifecycle_doc)), {
            "gemini-2.5-flash: FREE pricing conflicts with lifecycle ACCESS_RESTRICTED",
            "gemini-2.5-pro: FREE pricing conflicts with lifecycle ACCESS_RESTRICTED"})

    def test_restricted_free_proposal_preserves_access_and_redirection_warning(self):
        lifecycle_doc = self.docs["LIFECYCLE"]
        observed = prices((FIX / "current-pricing-2.5.md").read_text(encoding="utf-8"))
        current = copy.deepcopy(self.docs["PRICING"])
        current["records"] = [row for row in current["records"] if row["modelId"] == "gemini-2.5-flash-lite"]
        proposed, review, changes = propose_pricing(current, observed,
            {"gemini-2.5-flash", "gemini-2.5-pro"}, {"gemini-2.5-flash", "gemini-2.5-pro"},
            "2026-11-27", lifecycle_doc)
        self.assertEqual(set(changes), {"gemini-2.5-flash", "gemini-2.5-pro"})
        self.assertFalse(review)
        self.assertFalse(pricing_conflicts(proposed, lifecycle_doc))
        for model in changes:
            row = next(r for r in proposed["records"] if r["modelId"] == model)
            self.assertEqual(row["tier"], "RESTRICTED_FREE")
            self.assertIn("existing active users", row["restrictions"])
            self.assertIn("2026-12-01", row["restrictions"])
            self.assertIn("billed at replacement rates", row["restrictions"])
            self.assertEqual(len(row["evidence"]), 2)


class RunTests(unittest.TestCase):
    def test_publish_with_coverage_blocker_never_writes_even_with_gates(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            root = Path(directory) / "VaultCuisine-Advisories"
            (root / "scripts").mkdir(parents=True)
            (root / "scripts" / "update.py").write_text("fixture", encoding="utf-8")
            for kind in ("lifecycle", "compatibility", "pricing"):
                (root / f"gemini-{kind}.json").write_bytes((ROOT / f"gemini-{kind}.json").read_bytes())
            prior = {kind: (root / f"gemini-{kind}.json").read_bytes()
                     for kind in ("lifecycle", "compatibility", "pricing")}
            with patch.dict(os.environ, {"VC_ADVISORY_PUBLISH": "true", "VC_LIVE_SYNC_VERIFIED": "true"}):
                with self.assertRaisesRegex(ValueError, "publication blocked"):
                    run(root, Path(directory) / "out", DOCS, publish=True, today=NOW)
            self.assertEqual(prior, {kind: (root / f"gemini-{kind}.json").read_bytes()
                                     for kind in prior})
    def test_dry_run_preserves_existing_and_reports(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            out = Path(directory) / "out"
            before = [(ROOT / f"gemini-{kind}.json").read_bytes() for kind in ("lifecycle", "compatibility", "pricing")]
            result = run(ROOT, out, DOCS, today=NOW)
            self.assertTrue((out / "report.md").exists())
            self.assertEqual(before, [(ROOT / f"gemini-{kind}.json").read_bytes() for kind in ("lifecycle", "compatibility", "pricing")])
            self.assertIn("semantic extraction incomplete", "\n".join(result["coverage"]))
            self.assertNotIn("COMPATIBILITY", result["changes"])

    def test_empty_roster_blocks_new_model_proposals(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            bad = dict(DOCS)
            bad["models"] = "# Models\n" + ("No explicit model endpoint is listed here.\n" * 10)
            result = run(ROOT, Path(directory), bad, today=NOW)
            self.assertTrue(result["coverage"])
            self.assertNotIn("COMPATIBILITY", result["changes"])
            self.assertNotIn("PRICING", result["changes"])
            report = (Path(directory) / "report.md").read_text(encoding="utf-8")
            self.assertIn("- models: retrieved from", report)
            self.assertIn("Exact roster IDs: 0 (blocked)", report)

    def test_complete_unchanged_roster_does_not_churn_compatibility(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            docs = dict(DOCS)
            current = json.loads((ROOT / "gemini-compatibility.json").read_text(encoding="utf-8"))
            docs["models"] = "# Models\n## Current exact codes\n" + "\n".join(
                f"*   *Model code* **{row['modelId']}**" for row in current["records"] if row["modelId"].startswith("gemini-"))
            result = run(ROOT, Path(directory), docs, today=NOW)
            self.assertNotIn("COMPATIBILITY", result["changes"])
            self.assertFalse((Path(directory) / "gemini-compatibility.json").exists())

    def test_partial_and_empty_sources_preserve(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            bad = dict(DOCS)
            bad["pricing"] = "bad"
            result = run(ROOT, Path(directory), bad, today=NOW)
            self.assertIn("pricing", result["failures"][0])
            self.assertNotIn("PRICING", result["changes"])

    def test_publish_requires_both_gates(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            with self.assertRaises(ValueError):
                run(ROOT, Path(directory), DOCS, publish=True, today=NOW)

    def test_root_path_restriction(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            with self.assertRaises(ValueError):
                run(Path(directory), Path(directory) / "out", DOCS, today=NOW)

    def test_publication_restricted_to_advisory_files(self):
        self.assertTrue(check(["VaultCuisine-Advisories/gemini-pricing.json"]))
        with self.assertRaises(ValueError):
            check(["index.html"])


if __name__ == "__main__":
    unittest.main()
 
