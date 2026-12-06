"""Conservative exact-ID extraction from Google's Markdown documentation."""
import re
import datetime as dt
from dataclasses import dataclass

ID = re.compile(r"(?<![\w/-])(gemini-[a-z0-9][a-z0-9.-]{1,126})(?![\w.-])")
HEADING = re.compile(r"^##\s+(.+)$", re.M)


def sections(markdown):
    matches = list(HEADING.finditer(markdown))
    return [(m.group(1), markdown[m.end():matches[i + 1].start() if i + 1 < len(matches) else len(markdown)])
            for i, m in enumerate(matches)]


def roster(markdown):
    # Google's current page has four model-code cards, then explicit Endpoint
    # columns in model tables. Links and prose alone are not model identifiers.
    codes = set(re.findall(r"\*Model code\*\s*\*\*(gemini-[a-z0-9][a-z0-9.-]{1,126})\*\*", markdown))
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


def prices(markdown):
    result = {}
    for title, body in sections(markdown):
        ids = set(re.findall(r'id="(gemini-[a-z0-9][a-z0-9.-]{1,126})"', title))
        if not ids:
            ids = set(re.findall(r"`(gemini-[a-z0-9][a-z0-9.-]{1,126})`", body[:600]))
        if not ids or len(ids) != 1:
            continue
        model = next(iter(ids))
        standard = re.search(r'(?:\{% tab title="Standard" %\}|^### Standard\s*$)([\s\S]*?)(?=\{% /tab %\}|^### |\Z)', body, re.M)
        block = standard.group(1) if standard else ""
        def free_row(name):
            return bool(re.search(r"\* " + name + r" price[^\n]*\n\s*\* Free of charge", block, re.I))
        def unavailable_row(name):
            return bool(re.search(r"\* " + name + r" price[^\n]*\n\s*\* Not available", block, re.I))
        free = free_row("Input") and free_row("Output")
        paid_note = bool(re.search(r"(?:not available on the Free tier|no free tier|paid tier only)", body, re.I))
        paid = paid_note or unavailable_row("Input") and unavailable_row("Output")
        restricted = bool(re.search(r"(?:existing|prior|previous) (?:active )?(?:API )?(?:users|use)|limited to.*(?:users|accounts)", body, re.I))
        conflict = free and paid or (free and bool(re.search(r"Every token.*billed", body, re.I)))
        tier = "RESTRICTED_FREE" if free and restricted else "FREE" if free else "PAID_ONLY" if paid else "UNKNOWN"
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


def lifecycle(markdown):
    # Deprecation-table dates are earliest possible unless a separate exact
    # announcement confirms shutdown. Repeated identical specialist rows merge.
    records = {}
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
            match = re.fullmatch(r"`(gemini-[a-z0-9][a-z0-9.-]{1,126})`", cells[0])
            if not match:
                continue
            model, date, replacement = match.group(1), cells[2], cells[3]
            targets = sorted(set(re.findall(r"`(gemini-[a-z0-9][a-z0-9.-]{1,126})`", replacement)) - {model})
            route_targets = sorted(set(re.findall(r"\bautomatically routes?\s+(?:API requests\s+)?to\s+\[?`(gemini-[a-z0-9][a-z0-9.-]{1,126})`", replacement, re.I)))
            if date == "No shutdown date announced":
                item = {"facts": ["NO_SHUTDOWN_ANNOUNCED"]}
            elif date == "N/A" and re.search(r"automatically routes?", replacement, re.I) and re.search(r"\b(?:now|currently|is in effect|are in effect|no longer available|already routes)\b", replacement, re.I):
                item = {"kind": "ACTIVE_REDIRECTION", "targets": route_targets,
                        "review": f"Review active provider redirection: {replacement}"}
            elif re.search(r"(?:automatically route|automatically routes)", replacement, re.I):
                announced = re.search(r"(?:effective|starting|beginning)\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4})", replacement, re.I)
                if not announced or date != announced.group(1) or not route_targets:
                    item = {"review": f"Ambiguous lifecycle routing statement: {replacement}"}
                else:
                    item = {"kind": "ANNOUNCED_REDIRECTION", "date": date, "targets": route_targets,
                            "review": f"Review announced provider redirection on {date}: {replacement}"}
            else:
                item = {"kind": "EARLIEST_SHUTDOWN", "date": date, "targets": targets,
                        "review": f"Review earliest possible shutdown: {date}; replacement: {replacement}"}
            if model in records and records[model] != item:
                records[model] = {"review": "conflicting lifecycle table rows"}
            else:
                records[model] = item
    return records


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
        for line in re.split(r"\n\s*\*\s+", body):
            if not re.search(r"deprecat|retir|shutdown|redirec|rout|correct|replac", line, re.I):
                continue
            affected = set()
            ids = list(dict.fromkeys(re.findall(r"`(gemini-[a-z0-9][a-z0-9.-]{1,126})`", line)))
            excluded = set()
            for model in ids:
                for mention in re.finditer(re.escape(f"`{model}`"), line):
                    window = line[max(0, mention.start()-120):min(len(line), mention.end()+120)]
                    if re.search(r"\b(?:not deprecated|unaffected|not affected|remains available|not subject)\b", window, re.I):
                        excluded.add(model)
            # First model in an explicit named announcement is the subject;
            # subsequent IDs are destinations/recommendations unless explicitly
            # introduced as another affected model.
            title_subject = re.search(r"\*\*[^*]*(?:deprecation|shutdown|automatic routing)[^*]*\*\*:\s*\[?`(gemini-[a-z0-9][a-z0-9.-]{1,126})`", line, re.I)
            subject = title_subject or re.search(r"`(gemini-[a-z0-9][a-z0-9.-]{1,126})`[^\n]{0,80}\b(?:(?:is\s+)?deprecated|is shut down|will be shut down)", line, re.I)
            if subject:
                affected.add(next(group for group in subject.groups() if group))
            else:
                for model in ids:
                    pos = line.find(f"`{model}`")
                    prefix = line[max(0, pos-100):pos]
                    if re.search(r"\b(?:deprecates|deprecation of|shuts down|retires)\s*$", prefix, re.I):
                        affected.add(model)
            affected -= excluded
            if not affected and re.search(r"deprecat|retir|shutdown|redirec|rout|correct", line, re.I):
                ids = (set(ids) - excluded) & (eligible | set(known))
                if len(ids) == 1:
                    affected = ids
                elif ids and re.search(r"\b(?:affected models|models affected|the following models)\b", line, re.I):
                    affected = ids - excluded
                elif ids:
                    found.append(f"{title}: ambiguous lifecycle announcement: {', '.join(sorted(ids))}")
                    continue
            for model in sorted(affected):
                if model not in eligible and model not in known:
                    continue
                prior = known.get(model)
                if prior and prior.get("verifiedOn", "") >= announced.isoformat():
                    continue
                # Matching B1 evidence can predate the release-note date when
                # the same redirect fact/date/target/restriction is published.
                effective = re.search(r"(?:effective|starting|beginning)\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4})", line, re.I)
                route_targets = set(re.findall(r"\bautomatically routes?\s+(?:API requests\s+)?to\s+\[?`(gemini-[a-z0-9][a-z0-9.-]{1,126})`", line, re.I))
                if not route_targets:
                    route_targets = set(re.findall(r"\bredirects?\s+to\s+\[?`(gemini-[a-z0-9][a-z0-9.-]{1,126})`", line, re.I))
                if prior and effective and route_targets:
                    try:
                        effective_day = dt.datetime.strptime(effective.group(1), "%B %d, %Y").date().isoformat()
                    except ValueError:
                        effective_day = None
                    same_redirect = (effective_day == prior.get("redirectOn") and
                        route_targets == set(prior.get("redirectTargets", [])) and
                        bool(set(prior.get("facts", [])) & {"REDIRECTION_ANNOUNCED", "REDIRECTION_ACTIVE"}))
                    if same_redirect:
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
