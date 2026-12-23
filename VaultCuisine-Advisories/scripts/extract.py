"""Conservative exact-ID extraction from Google's Markdown documentation."""
import html
import re
import datetime as dt
from dataclasses import dataclass

ID = re.compile(r"(?<![\w/-])(gemini-[a-z0-9][a-z0-9.-]{1,126})(?![\w.-])")
HEADING = re.compile(r"^##\s+(.+)$", re.M)


def sections(markdown):
    matches = list(HEADING.finditer(markdown))
    return [(m.group(1), markdown[m.end():matches[i + 1].start() if i + 1 < len(matches) else len(markdown)])
            for i, m in enumerate(matches)]


_HTML_TABLE = re.compile(r"<table\b[^>]*>([\s\S]*?)</table\s*>", re.I)
_HTML_ROW = re.compile(r"<tr\b[^>]*>([\s\S]*?)</tr\s*>", re.I)
_HTML_CELL = re.compile(r"<t[hd]\b[^>]*>([\s\S]*?)</t[hd]\s*>", re.I)


def _html_tables(markdown):
    """Parse raw HTML tables into rows of whitespace-normalized cell text."""
    tables = []
    for body in _HTML_TABLE.findall(markdown):
        rows = []
        for row in _HTML_ROW.findall(body):
            cells = []
            for cell in _HTML_CELL.findall(row):
                cell = re.sub(r"</?code\b[^>]*>", "`", cell, flags=re.I)
                cells.append(" ".join(html.unescape(re.sub(r"<[^>]+>", " ", cell)).split()))
            rows.append(cells)
        if rows:
            tables.append(rows)
    return tables


def roster(markdown):
    # Google's current page has model-code cards, then explicit Endpoint
    # columns in model tables. Links and prose alone are not model identifiers.
    codes = set(re.findall(
        r"^[ \t]*(?:\*[ \t]+)?\*{1,2}Model code\*{1,2}:?[ \t]*(?:\r?\n[ \t]*)?"
        r"\*\*(gemini-[a-z0-9][a-z0-9.-]{1,126})\*\*", markdown, re.M))
    for rows in _html_tables(markdown):
        headers = rows[0]
        endpoints = [index for index, header in enumerate(headers) if header.casefold() == "endpoint"]
        if len(endpoints) != 1:
            continue
        endpoint_index = endpoints[0]
        for cells in rows[1:]:
            if len(cells) != len(headers) or endpoint_index >= len(cells):
                continue
            codes.update(re.findall(
                r"`(gemini-[a-z0-9][a-z0-9.-]{1,126})`", cells[endpoint_index]))
    for block in re.findall(r"\{% table\b[^%]*variant=\"model\"[^%]*%\}([\s\S]*?)\{% /table %\}", markdown):
        header = block.split("---", 1)[0]
        if not re.search(r"(?m)^\s*\*\s*Endpoint\s*$", header):
            continue
        for row in re.split(r"(?m)^\s*---\s*$", block)[1:]:
            # Only the last table cell is the Endpoint cell. It may contain
            # more than one exact code (for example the Omni model row).
            cells = re.split(r"(?m)^\s*\*\s+", row.strip())
            if len(cells) < 3:
                continue
            endpoint = cells[-1]
            codes.update(re.findall(r"`(gemini-[a-z0-9][a-z0-9.-]{1,126})`", endpoint))
    return codes


@dataclass(frozen=True)
class Pricing:
    tier: str
    caveat: str
    confident: bool


def _standard_html_rows(block):
    """Read Input/Output Free Tier cells from a raw HTML Standard pricing table."""
    for rows in _html_tables(block):
        if not rows or len(rows[0]) < 2:
            continue
        headers = [cell.casefold() for cell in rows[0]]
        if "feature" not in headers or "free tier" not in headers:
            continue
        feature_index, tier_index = headers.index("feature"), headers.index("free tier")
        found = {}
        for cells in rows[1:]:
            if len(cells) <= max(feature_index, tier_index):
                continue
            feature, value = cells[feature_index].casefold(), cells[tier_index].casefold()
            if feature.startswith("input price"):
                found["input"] = value
            elif feature.startswith("output price"):
                found["output"] = value
        if found:
            return found
    return {}


def prices(markdown):
    result = {}
    for title, body in sections(markdown):
        ids = set(re.findall(r'id="(gemini-[a-z0-9][a-z0-9.-]{1,126})"', title))
        if not ids:
            ids = set(re.findall(r"`(gemini-[a-z0-9][a-z0-9.-]{1,126})`", body[:600]))
        if not ids or len(ids) != 1:
            continue
        model = next(iter(ids))
        standard = re.search(
            r'(?:\{% tab title="Standard" %\}|^### Standard\s*$|^Standard\s*$)([\s\S]*?)'
            r'(?=\{% /tab %\}|^### |^(?:Batch|Flex|Priority|Standard)\s*$|\Z)', body, re.M)
        block = standard.group(1) if standard else ""
        def free_row(name):
            return bool(re.search(r"\* " + name + r" price[^\n]*\n\s*\* Free of charge", block, re.I))
        def unavailable_row(name):
            return bool(re.search(r"\* " + name + r" price[^\n]*\n\s*\* Not available", block, re.I))
        html_rows = _standard_html_rows(block)
        html_free = html_rows.get("input") == "free of charge" and html_rows.get("output") == "free of charge"
        html_unavailable = html_rows.get("input") == "not available" and html_rows.get("output") == "not available"
        free = (free_row("Input") and free_row("Output")) or html_free
        paid_note = bool(re.search(r"(?:not available on the Free tier|no free tier|paid tier only)", body, re.I))
        paid = paid_note or (unavailable_row("Input") and unavailable_row("Output")) or html_unavailable
        restricted = bool(re.search(r"(?:existing|prior|previous) (?:active )?(?:API )?(?:users|use)|limited to.*(?:users|accounts)", body, re.I))
        conflict = free and paid or (free and bool(re.search(r"Every token.*billed", body, re.I)))
        tier = "UNKNOWN" if conflict else "RESTRICTED_FREE" if free and restricted else "FREE" if free else "PAID_ONLY" if paid else "UNKNOWN"
        caveat = "Standard API free input/output; account eligibility and charges are not guaranteed." if free else "Google documents no Standard API free tier." if paid else "Standard API pricing is not explicit."
        if restricted:
            caveat += " Google documents an access restriction."
        if conflict:
            caveat += " Conflicting billing statements require review."
        value = Pricing(tier, caveat, bool((free or paid) and not conflict))
        if model in result and result[model] != value:
            result[model] = Pricing("UNKNOWN", "Conflicting exact-model sections require review.", False)
        else:
            result[model] = value
    return result


def capabilities(model_markdown):
    # The roster card alone is insufficient evidence for API support or request schemas.
    return {model: {"purpose": "UNKNOWN", "release": "UNKNOWN", "capabilities": []}
            for model in roster(model_markdown)}


def detail_capabilities(markdown, model):
    """Only assert fields explicit on an exact model's own Google specification."""
    if not re.search(r"(?:Model code\s*\n\s*\*\s*|^##\s+)`?" + re.escape(model) + r"`?", markdown, re.M):
        return {}
    result = {}
    match = re.search(r"\*\*Inputs\*\*\s*([^\n]+)\s+\*\*Output\*\*\s*([^\n]+)", markdown)
    if match:
        inputs, outputs = match.group(1), match.group(2)
        if re.search(r"\bText\b", inputs):
            result["TEXT_INPUT"] = "SUPPORTED"
        if re.search(r"\bImage\b", inputs):
            result["IMAGE_INPUT"] = "SUPPORTED"
        if re.search(r"\bText\b", outputs):
            result["TEXT_OUTPUT"] = "SUPPORTED"
    return result


def generate_content_applicable(markdown):
    """Require an affirmative API-family statement, not an incidental mention."""
    return bool(re.search(r"(?:Supported APIs?|API interfaces?)\s*[:|]\s*[^\n]{0,100}\bgenerateContent\b|\bgenerateContent\b\s+API\s+(?:is\s+)?supported\b",
                          markdown, re.I)) and not bool(re.search(r"\bgenerateContent\b\s+API\s+(?:is\s+)?not supported\b", markdown, re.I))


_ID_CODE = r"gemini-[a-z0-9][a-z0-9.-]{1,126}"
_LINKED_ID = re.compile(r"`(" + _ID_CODE + r")`")
_ROUTING_LANGUAGE = re.compile(r"\b(?:routes?|routed|redirects?|redirected)\b", re.I)
_ROUTE_TARGET = re.compile(
    r"\b(?:routes?|routed|redirects?|redirected)\s+"
    r"(?:(?:API\s+requests?)\s+)?"
    r"(?:(?:now|currently|already|automatically|directly)\s+)*"
    r"to\s+\[?`(" + _ID_CODE + r")`", re.I)
_EFFECTIVE_DATE = re.compile(r"\b(?:effective|starting|beginning)\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4})", re.I)
_SHUTDOWN_DATE = re.compile(
    r"\b(?:shuts?\s+down|shutdown|retir(?:e|es|ed|ement)|sunset(?:s|ted)?)\b"
    r"[^.;]{0,60}?\b(?:on|by|date(?:\s+is)?)?\s*:?\s*"
    r"([A-Z][a-z]+\s+\d{1,2},\s+\d{4})", re.I)
_ACTIVE_ROUTING = re.compile(
    r"\b(?:now|currently|already|is\s+in\s+effect|are\s+in\s+effect|has\s+taken\s+effect|have\s+taken\s+effect|in\s+effect)\b", re.I)
# Present-tense API routing states current request routing explicitly. AI Studio
# selection availability is separate from API endpoint availability.
_ACTIVE_API_ROUTING = re.compile(r"\b(?:automatically\s+)?routes\s+API\s+requests?\s+to\b", re.I)
_FUTURE_ROUTING = re.compile(
    r"\bwill\s+(?:now\s+|then\s+)?(?:automatically\s+)?(?:route|redirect|be\s+routed|be\s+redirected)\b", re.I)
_UNAFFECTED = re.compile(
    r"\b(?:not\s+(?:be\s+|being\s+)?deprecated|unaffected|not\s+affected|does\s+not\s+affect|"
    r"doesn't\s+affect|remains?\s+available|still\s+available|not\s+subject|continues?\s+to\s+be\s+available)\b", re.I)
_REPLACEMENT_PREFIX = re.compile(
    r"(?:\b(?:routes?|routed|redirects?|redirected|migrat(?:e|es|ed|ing)|upgrad(?:e|es|ed|ing)|"
    r"switch(?:es|ed|ing)?|mov(?:e|es|ed|ing))\b[^.;:]{0,60}\bto"
    r"|\b(?:replaced\s+by|succeeded\s+by|superseded\s+by|recommended\s+replacement(?:\s+is)?|"
    r"replacement(?:\s+is|\s+model)?|consider(?:ing)?|prefer(?:red)?|use|using|adopt(?:ing)?|choose|"
    r"alternative(?:\s+is)?)\b)\s*:?\s*(?:the\s+)?\[?\s*$", re.I)
_REPLACEMENT_SUFFIX = re.compile(
    r"^(?:\]\([^)]*\))?\s*(?:as\s+(?:a\s+|the\s+)?(?:recommended\s+)?(?:replacement|alternative)|"
    r"is\s+(?:a\s+|the\s+)?(?:recommended\s+)?(?:replacement|alternative)|"
    r"is\s+recommended\s+as\s+(?:a\s+|the\s+)?(?:replacement|alternative)|instead\b|replaces?\b|supersedes?\b)", re.I)
_STATE_AFTER_ID = re.compile(
    r"^(?:\]\([^)]*\))?(?:`[^`]*`|[^.;:]){0,100}?"
    r"\b(?:deprecated|shut\s+down|retired|sunset(?:ted)?|removed|withdrawn)\b", re.I)
_ACTION_IDS = re.compile(
    r"\b(?:deprecates?|deprecation\s+of|retires?|retiring|shuts?\s+down|shutting\s+down|"
    r"sunset(?:s|ting)?|removes?|removing|affects?|applies\s+to)\s+"
    r"(?:the\s+)?(?:models?\s+)?(?:both\s+)?"
    r"((?:\[?`" + _ID_CODE + r"`\]?(?:\([^)]*\))?(?:\s*(?:,|and|&)\s*)?)+)", re.I)
_AFFECTED_LIST = re.compile(
    r"(?:\baffected\s+models?\b|\bmodels?\s+affected\b|\bmodels?\s+(?:are|will\s+be)\s+affected\b|"
    r"\bthe\s+following\s+models?\b)[^`]{0,60}"
    r"((?:\[?`" + _ID_CODE + r"`\]?(?:\([^)]*\))?(?:\s*(?:,|and|&)\s*)?)+)", re.I)
_RESTRICTED_NOTICE = re.compile(
    r"\b(?:existing|prior|previous)\s+(?:active\s+)?(?:API\s+)?users?\b"
    r"|\b(?:access|usage)\s+(?:is\s+)?restricted\b"
    r"|\blimited\s+to\s+[^.]{0,60}\b(?:users?|accounts?)\b", re.I)
_UNRESTRICTED_NOTICE = re.compile(
    r"\b(?:unrestricted|no\s+longer\s+restricted|restriction\s+removed|available\s+to\s+all\s+users)\b", re.I)


def _route_targets(text):
    return sorted(set(_ROUTE_TARGET.findall(text)))


def _active_routing(text):
    if _FUTURE_ROUTING.search(text):
        return False
    if _ACTIVE_ROUTING.search(text):
        return True
    return bool(_ACTIVE_API_ROUTING.search(text)) and not bool(_EFFECTIVE_DATE.search(text))


def _shutdown_day(text):
    match = _SHUTDOWN_DATE.search(text)
    if not match:
        return None
    try:
        return dt.datetime.strptime(" ".join(match.group(1).split()), "%B %d, %Y").date().isoformat()
    except ValueError:
        return None


def _excluded_models(text, ids):
    excluded = set()
    sentences = re.split(r"(?<=[.!?])\s+|;\s*|,?\s+\b(?:but|while|whereas)\b", text, flags=re.I)
    for model in ids:
        token = f"`{model}`"
        for sentence in sentences:
            if token not in sentence:
                continue
            for mention in re.finditer(re.escape(token), sentence):
                window = sentence[max(0, mention.start()-100):min(len(sentence), mention.end()+100)]
                if _UNAFFECTED.search(window):
                    excluded.add(model)
                    break
            if model in excluded:
                break
    return excluded


def _replacement_models(text, ids):
    result = set()
    for model in ids:
        token = f"`{model}`"
        for mention in re.finditer(re.escape(token), text):
            before = text[max(0, mention.start()-100):mention.start()]
            after = text[mention.end():mention.end()+120]
            if _REPLACEMENT_PREFIX.search(before) or _REPLACEMENT_SUFFIX.search(after):
                result.add(model)
                break
    return result


def _explicit_affected_models(text, ids, excluded):
    affected = set()
    for model in ids:
        if model in excluded:
            continue
        token = f"`{model}`"
        for mention in re.finditer(re.escape(token), text):
            if _STATE_AFTER_ID.match(text[mention.end():mention.end()+180]):
                affected.add(model)
                break
    for pattern in (_ACTION_IDS, _AFFECTED_LIST):
        for match in pattern.finditer(text):
            affected.update(_LINKED_ID.findall(match.group(1)))
    return affected - excluded


def _lifecycle_item(model, date, replacement):
    targets = sorted(set(_LINKED_ID.findall(replacement)) - {model})
    routing = bool(_ROUTING_LANGUAGE.search(replacement))
    route_targets = _route_targets(replacement)
    effective = _EFFECTIVE_DATE.search(replacement)
    active = _active_routing(replacement)
    if date == "No shutdown date announced":
        return {"facts": ["NO_SHUTDOWN_ANNOUNCED"]}
    if routing:
        if active and route_targets and not effective:
            return {"kind": "ACTIVE_REDIRECTION", "targets": route_targets,
                    "review": f"Review active provider redirection: {replacement}"}
        if effective and date == effective.group(1) and route_targets and not active:
            return {"kind": "ANNOUNCED_REDIRECTION", "date": date, "targets": route_targets,
                    "review": f"Review announced provider redirection on {date}: {replacement}"}
        return {"review": f"Ambiguous lifecycle routing statement: {replacement}"}
    return {"kind": "EARLIEST_SHUTDOWN", "date": date, "targets": targets,
            "review": f"Review earliest possible shutdown: {date}; replacement: {replacement}"}


def lifecycle(markdown):
    # Deprecation-table dates are earliest possible unless a separate exact
    # announcement confirms shutdown. Repeated identical specialist rows merge.
    records = {}
    def record(model, item):
        if model in records and records[model] != item:
            records[model] = {"review": "conflicting lifecycle table rows"}
        else:
            records[model] = item
    for table in re.findall(r"\{% table\b[^%]*%\}([\s\S]*?)\{% /table %\}", markdown):
        header = table.split("---", 1)[0]
        if not all(re.search(r"(?m)^\s*\*\s*" + column + r"\s*$", header)
                   for column in ("Model", "Shutdown date", "Recommended replacement")):
            continue
        for block in re.split(r"(?m)^\s*---\s*$", table)[1:]:
            parts = re.split(r"(?m)^\s*\*\s*", block.strip())
            cells = [" ".join(cell.split()) for cell in (parts[1:] if parts[0] == "" else parts)]
            if len(cells) != 4:
                continue
            match = re.fullmatch(r"`(?:" + _ID_CODE + r")`", cells[0])
            if not match:
                continue
            model, date, replacement = match.group(0)[1:-1], cells[2], cells[3]
            record(model, _lifecycle_item(model, date, replacement))
    for rows in _html_tables(markdown):
        headers = rows[0]
        columns = {}
        for name in ("Model", "Release date", "Shutdown date", "Recommended replacement"):
            matches = [index for index, header in enumerate(headers) if header.casefold() == name.casefold()]
            if len(matches) != 1:
                columns = None
                break
            columns[name] = matches[0]
        if columns is None:
            continue
        for cells in rows[1:]:
            model = re.fullmatch(r"`(" + _ID_CODE + r")`",
                                 cells[columns["Model"]] if columns["Model"] < len(cells) else "")
            if not model:
                continue
            if len(cells) != len(headers) or max(columns.values()) >= len(cells):
                record(model.group(1), {"review": "incomplete lifecycle table row"})
                continue
            record(model.group(1), _lifecycle_item(
                model.group(1), cells[columns["Shutdown date"]], cells[columns["Recommended replacement"]]))
    return records


def _notice_matches_published(prior, text):
    if not prior:
        return False
    facts = set(prior.get("facts", []))
    if not facts:
        return False
    routing = bool(_ROUTING_LANGUAGE.search(text))
    route_targets = set(_route_targets(text))
    effective = _EFFECTIVE_DATE.search(text)
    effective_day = None
    if effective:
        try:
            effective_day = dt.datetime.strptime(" ".join(effective.group(1).split()), "%B %d, %Y").date().isoformat()
        except ValueError:
            return False
    active = _active_routing(text)
    says_deprecated = bool(re.search(r"\bdeprecat", text, re.I))
    says_shutdown = bool(re.search(r"\b(?:shut\s*down|shutdown|retir(?:e|ed|ement)|sunset(?:ted)?)\b", text, re.I))
    if routing:
        if not route_targets:
            return False
        if active and effective:
            return False
        if active and not effective:
            if "REDIRECTION_ACTIVE" not in facts:
                return False
            if set(prior.get("redirectTargets", [])) != route_targets:
                return False
        elif effective_day and not active:
            if "REDIRECTION_ANNOUNCED" not in facts:
                return False
            if prior.get("redirectOn") != effective_day:
                return False
            if set(prior.get("redirectTargets", [])) != route_targets:
                return False
        else:
            return False
        if says_deprecated and "DEPRECATED" not in facts:
            return False
        if prior.get("replacements") and not route_targets <= set(prior["replacements"]):
            return False
        if says_shutdown:
            if not facts & {"SHUT_DOWN", "EARLIEST_SHUTDOWN", "SCHEDULED_SHUTDOWN"}:
                return False
            shutdown_day = _shutdown_day(text)
            if not shutdown_day or prior.get("shutdownOn") != shutdown_day:
                return False
    elif says_shutdown:
        if not facts & {"SHUT_DOWN", "EARLIEST_SHUTDOWN", "SCHEDULED_SHUTDOWN"}:
            return False
        shutdown_day = _shutdown_day(text)
        if not shutdown_day or prior.get("shutdownOn") != shutdown_day:
            return False
    elif says_deprecated:
        if "DEPRECATED" not in facts:
            return False
    else:
        return False
    if _RESTRICTED_NOTICE.search(text):
        if "ACCESS_RESTRICTED" not in facts or prior.get("restriction") != "EXISTING_ACTIVE_API_USERS":
            return False
    if _UNRESTRICTED_NOTICE.search(text) and "ACCESS_RESTRICTED" in facts:
        return False
    return True


def lifecycle_notices(markdown, known=None, eligible=None, today=None):
    known = known or {}
    eligible = eligible or set()
    today = today or dt.datetime.now(dt.timezone.utc).date()
    found = []
    for title, body in sections(markdown):
        dated = re.match(r"([A-Z][a-z]+ \d{1,2}, \d{4})", title)
        if not dated:
            continue
        try:
            announced = dt.datetime.strptime(dated.group(1), "%B %d, %Y").date()
        except ValueError:
            continue
        if not 0 <= (today - announced).days <= 45:
            continue
        for raw in re.split(r"\n\s*\*\s+", body):
            line = " ".join(raw.split())
            if not re.search(r"deprecat|retir|shutdown|redirec|rout|correct|replac", line, re.I):
                continue
            ids = list(dict.fromkeys(_LINKED_ID.findall(line)))
            excluded = _excluded_models(line, ids)
            replacements = _replacement_models(line, ids)
            affected = (_explicit_affected_models(line, ids, excluded) - replacements) & (set(ids) - excluded)
            if not affected:
                remaining = [model for model in ids if model not in excluded and model not in replacements]
                candidates = [model for model in remaining if model in eligible or model in known]
                if len(candidates) == 1:
                    affected = {candidates[0]}
                elif len(candidates) > 1:
                    found.append(f"{title}: ambiguous lifecycle announcement: {', '.join(sorted(candidates))}")
                    continue
            for model in sorted(affected):
                if model not in eligible and model not in known:
                    continue
                prior = known.get(model)
                if _notice_matches_published(prior, line):
                    continue
                found.append(f"{title}: {model}: inspect official announcement/correction and exact deadline")
    return sorted(set(found))[:100]


VAULT_API_TERMS = re.compile(r"generateContent|models\.list|model\.list|Model List API|authentication|API key|API endpoint|API version", re.I)
INTERACTIONS_API_TERMS = re.compile(r"Interactions API|system_input|added_tools|removed_tools|defer_loading|tool retrieval|tool_search", re.I)
OPTIONAL_FEATURE_TERMS = re.compile(r"\b(?:Preview|Public Preview)\b|tool retrieval|mid-conversation|defer_loading|tool_search|added_tools|removed_tools", re.I)
BREAK_TERMS = re.compile(r"breaking|must migrate|must use|now requires|requires migration|no longer (?:supported|accepted)|will stop working|sunset|retir(?:e|ed|ement)|shut down|remov(?:e|ed|al)|deprecat|migration (?:required|deadline)", re.I)
DEADLINE = re.compile(r"\b(?:by|on|effective|starting)\s+([A-Z][a-z]+ \d{1,2}, \d{4})", re.I)


def api_notices(markdown):
    notices = []
    for title, body in sections(markdown):
        dated = re.match(r"([A-Z][a-z]+ \d{1,2}, \d{4})", title)
        if not dated:
            continue
        try:
            day = dt.datetime.strptime(dated.group(1), "%B %d, %Y").date()
        except ValueError:
            continue
        age = (dt.datetime.now(dt.timezone.utc).date() - day).days
        for line in re.split(r"\n\s*\*\s+", body):
            short = " ".join(line.split())[:500]
            interactions_only_feature = (
                INTERACTIONS_API_TERMS.search(short) and
                OPTIONAL_FEATURE_TERMS.search(short) and
                not VAULT_API_TERMS.search(short)
            )
            if interactions_only_feature:
                continue
            if VAULT_API_TERMS.search(short) and BREAK_TERMS.search(short):
                deadline = DEADLINE.search(short)
                due = None
                if deadline:
                    try:
                        due = dt.datetime.strptime(deadline.group(1), "%B %d, %Y").date()
                    except ValueError:
                        pass
                until = (due - dt.datetime.now(dt.timezone.utc).date()).days if due else None
                if age < 0 or (age > 60 and (until is None or until < 0 or until > 30)):
                    continue
                notice = {"date": title.strip(), "summary": short, "source": "https://aistudio.google.com/docs/changelog"}
                if due:
                    notice["deadline"] = due.isoformat()
                notices.append(notice)
    return notices[:100]


def migration_risks(markdown):
    introduction = markdown[:3000]
    if re.search(r"generateContent.{0,100}(?:deprecated|no longer supported|must migrate|sunset)", introduction, re.I | re.S):
        return [{"date": "undated migration guide", "summary": "Google documents migration from GenerateContent to the Interactions API; inspect continued availability and deadlines.", "source": "https://aistudio.google.com/docs/migrate-to-interactions"}]
    return []
