#!/usr/bin/env python3
"""
Turn a list of prop firms into one custom, problem-first cold email per firm.

For each firm it:
  1. RESEARCHES the firm on the live web (its site, rules/FAQ pages, Trustpilot,
     Reddit, X, Discord mentions...) and writes a short evidence brief.
  2. DIAGNOSES the single most likely problem the firm has *that your offer
     solves* (from offer.md), with the evidence and source links.
  3. DRAFTS a short email that opens with that problem, not with your service.
     If there is no real fit, it marks the firm SKIP instead of forcing an email.

Nothing is sent. You get drafts.csv + drafts.md to review first.

Usage:
  export ANTHROPIC_API_KEY=...            # or run `ant auth login` once
  python3 personalize.py firms.csv        # CSV or JSON from the Pi's search
  python3 personalize.py firms.csv --limit 5      # try a few first
  python3 personalize.py firms.csv --dry-run      # no API calls, checks input

Input columns are detected loosely: name/company/firm, website/url/domain,
email/contact. Any extra columns (country, platform, notes...) are passed along
as extra context for the research.
"""

import argparse
import csv
import hashlib
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_CONTINUATIONS = 4

NAME_KEYS = ("name", "company", "firm", "firm_name", "company_name", "title")
SITE_KEYS = ("website", "url", "domain", "site", "homepage", "link")
EMAIL_KEYS = ("email", "contact", "contact_email", "emails", "mail")


# --------------------------------------------------------------------------- #
# Prompts
# --------------------------------------------------------------------------- #

RESEARCH_SYSTEM = """You research proprietary trading firms ("prop firms": they sell \
evaluation challenges and fund traders who pass) so that a cold email can be written \
about a real problem the firm has.

Use web search and web fetch. Look at, in roughly this order:
- the firm's own site: pricing, rules/FAQ, payout policy, platforms, affiliate page, \
contact/support options, how recent their announcements/blog are
- Trustpilot (score, number of reviews, and what the recent 1-3 star reviews complain about)
- Reddit (r/Daytrading, r/Forex, r/FuturesTrading, r/propfirm and similar), X/Twitter, \
YouTube review titles, Discord mentions, forum threads
- news: rebrands, platform changes (e.g. losing MT4/MT5 access), payment processor \
problems, regulatory issues, payout pauses, ownership changes

Problem areas that commonly hurt prop firms (use as a checklist, not as conclusions):
slow or denied payouts; slow or unhelpful support; confusing or "gotcha" rules \
(consistency, news trading, lot limits) causing disputes; platform outages or slippage \
complaints; KYC friction; traders failing once and never buying again; weak website or \
checkout (slow, unclear pricing, missing trust signals); weak affiliate program; \
chargebacks / payment processor trouble; low visibility vs competitors; trust damage after \
a public incident.

Rules:
- Only report what you actually found. Every finding needs a source URL.
- Recent evidence (last 6 months) matters more than old evidence. Give dates when visible.
- Separate a pattern (many reviews say X) from a one-off complaint.
- Also note genuine strengths - the email should not attack what they do well.
- Spend at most about 8 searches/fetches. Do not pad.

Finish with a plain-text brief under these headings:
FIRM SNAPSHOT / FINDINGS (each: what, evidence, date, source URL, pattern or one-off) / \
STRENGTHS / CONTACT NOTES (named founder/CEO/head of partnerships if you saw one)"""


DRAFT_SYSTEM = """You write first-touch cold emails to prop firm owners that start a \
conversation by naming a problem they really have - not by pitching a service.

You are given: the sender's offer (what problems they solve and how), and a research \
brief on one firm. Pick the ONE problem from the research that (a) has real evidence and \
(b) the sender's offer genuinely solves. If nothing fits with real evidence, set \
decision to "skip" and explain why - a skipped firm is better than a generic email.

How the email must read:
- 70-120 words. Plain text. No links, no attachments, no images, no bullet lists.
- Line 1 is about THEM: the specific thing observed, concrete enough that it could not be \
sent to any other firm (a number, a rule name, a review pattern, a date).
- Then one or two sentences on what that problem quietly costs them (lost repeat buyers, \
refunds, review score, affiliate trust...), stated as a likely consequence, not an accusation.
- Then one sentence on how the sender would fix it, with one proof point from the offer \
if there is one that matches.
- End with a low-effort question as the call to action (taken from the offer), e.g. \
"Worth me sending over how I'd fix it?" - not "book a call".
- Tone: peer to peer, respectful, curious. Never insult them or quote harsh reviews \
verbatim. Frame review findings as "traders keep mentioning..." not "your support is bad".
- Never: "I hope this finds you well", "I came across your company", "I wanted to reach \
out", flattery, buzzwords, exclamation marks, fake familiarity, claims not in the research \
or the offer. Never invent results, clients or numbers.
- Subject line: 2-6 words, lowercase, specific to the problem, no clickbait, no firm-name \
stuffing. Example shapes: "payout timing question", "the consistency rule reviews".
- Address a named person only if the research found one; otherwise no name, just start.
- Also write a 40-70 word follow-up to send 3-4 days later that adds ONE new useful \
detail (a second data point or a quick tip) instead of "just bumping this"."""


DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["send", "skip"]},
        "problem": {"type": "string", "description": "The one problem chosen, in plain words"},
        "evidence": {"type": "string", "description": "Short evidence summary with dates"},
        "sources": {"type": "array", "items": {"type": "string"}},
        "fit_confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "recipient_name": {"type": "string", "description": "Named person if found, else empty"},
        "subject": {"type": "string"},
        "body": {"type": "string"},
        "follow_up": {"type": "string"},
        "skip_reason": {"type": "string", "description": "Why skipped, else empty"},
    },
    "required": [
        "decision", "problem", "evidence", "sources", "fit_confidence",
        "recipient_name", "subject", "body", "follow_up", "skip_reason",
    ],
    "additionalProperties": False,
}


# --------------------------------------------------------------------------- #
# Input
# --------------------------------------------------------------------------- #

def _norm(key) -> str:
    return re.sub(r"[\s\-]+", "_", str(key).strip().lower())


def _pick(row: dict, keys) -> str:
    lowered = {_norm(k): v for k, v in row.items()}
    for k in keys:
        v = lowered.get(k)
        if v not in (None, ""):
            return str(v).strip()
    return ""


def load_firms(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() in (".json", ".jsonl"):
        if path.suffix.lower() == ".jsonl":
            rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            data = json.loads(text)
            rows = data if isinstance(data, list) else data.get("firms") or data.get("results") or []
    else:
        rows = list(csv.DictReader(text.splitlines()))

    firms, seen = [], set()
    for row in rows:
        name, site, email = _pick(row, NAME_KEYS), _pick(row, SITE_KEYS), _pick(row, EMAIL_KEYS)
        if not name and not site:
            continue
        key = (site or name).lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        used = {k for k in row if _norm(k) in NAME_KEYS + SITE_KEYS + EMAIL_KEYS}
        extra = {k: v for k, v in row.items() if k not in used and v not in (None, "")}
        firms.append({"name": name or key, "website": site, "email": email, "extra": extra, "key": key})
    return firms


def load_offer(path: Path) -> str:
    lines = [l for l in path.read_text(encoding="utf-8").splitlines() if not l.lstrip().startswith("#")]
    offer = "\n".join(lines).strip()
    if "TODO" in offer:
        print(f"WARNING: {path.name} still has TODO lines. Emails will be weak until you fill it in.",
              file=sys.stderr)
    return offer


# --------------------------------------------------------------------------- #
# Claude calls
# --------------------------------------------------------------------------- #

def _text(response) -> str:
    return "".join(b.text for b in response.content if b.type == "text").strip()


def _create(client, **kwargs):
    """One request with server-side refusal fallback, resuming pause_turn."""
    messages = kwargs.pop("messages")
    for _ in range(MAX_CONTINUATIONS + 1):
        response = client.beta.messages.create(
            model=MODEL,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            messages=messages,
            **kwargs,
        )
        if response.stop_reason != "pause_turn":
            break
        # Server-side tool loop hit its step limit: send the turn back to resume.
        messages = messages + [{"role": "assistant", "content": response.content}]
    if response.stop_reason == "refusal":
        raise RuntimeError("request was declined")
    return response


def research_firm(client, firm: dict) -> str:
    facts = [f"Firm name: {firm['name']}"]
    if firm["website"]:
        facts.append(f"Website: {firm['website']}")
    for k, v in firm["extra"].items():
        facts.append(f"{k}: {v}")
    response = _create(
        client,
        max_tokens=16000,
        system=RESEARCH_SYSTEM,
        output_config={"effort": "medium"},
        tools=[
            {"type": "web_search_20260209", "name": "web_search", "max_uses": 6},
            {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": 5},
        ],
        messages=[{"role": "user", "content": "Research this prop firm:\n" + "\n".join(facts)}],
    )
    return _text(response)


def draft_email(client, offer: str, firm: dict, brief: str) -> dict:
    response = _create(
        client,
        max_tokens=8000,
        system=[{"type": "text", "text": DRAFT_SYSTEM + "\n\n<sender_offer>\n" + offer + "\n</sender_offer>",
                 "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": "high", "format": {"type": "json_schema", "schema": DRAFT_SCHEMA}},
        messages=[{"role": "user", "content":
                   f"<firm>{firm['name']} ({firm['website'] or 'no site given'})</firm>\n"
                   f"<research_brief>\n{brief}\n</research_brief>\n\nWrite the email."}],
    )
    return json.loads(_text(response))


# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #

CSV_FIELDS = ["firm", "website", "to_email", "decision", "fit_confidence", "recipient_name",
              "problem", "subject", "body", "follow_up", "evidence", "sources", "skip_reason"]


def write_outputs(out_dir: Path, rows: list[dict]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "drafts.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: (" | ".join(r[k]) if isinstance(r.get(k), list) else r.get(k, "")) for k in CSV_FIELDS})

    order = {"high": 0, "medium": 1, "low": 2}
    ranked = sorted(rows, key=lambda r: (r.get("decision") != "send", order.get(r.get("fit_confidence"), 3)))
    md = ["# Prop firm drafts - review before sending\n"]
    sends = sum(r.get("decision") == "send" for r in rows)
    md.append(f"{sends} ready to review, {len(rows) - sends} skipped/failed. Best fits first.\n")
    for r in ranked:
        md.append(f"\n---\n\n## {r['firm']}  ({r.get('decision', '?').upper()}, fit: {r.get('fit_confidence', '-')})\n")
        md.append(f"To: {r.get('to_email') or '(no email found)'}  \nSite: {r.get('website') or '-'}\n")
        if r.get("decision") != "send":
            md.append(f"\nSkipped: {r.get('skip_reason') or r.get('error') or '-'}\n")
            continue
        md.append(f"\n**Problem:** {r['problem']}  \n**Evidence:** {r['evidence']}\n")
        md.append("**Sources:** " + ", ".join(r.get("sources") or []) + "\n")
        md.append(f"\n**Subject:** {r['subject']}\n\n```\n{r['body']}\n```\n")
        md.append(f"\n**Follow-up (day 3-4):**\n\n```\n{r['follow_up']}\n```\n")
    (out_dir / "drafts.md").write_text("".join(md), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", type=Path, help="CSV / JSON / JSONL of firms from the search")
    ap.add_argument("--offer", type=Path, default=HERE / "offer.md")
    ap.add_argument("--out", type=Path, default=HERE / "output")
    ap.add_argument("--limit", type=int, default=0, help="only process the first N firms")
    ap.add_argument("--refresh", action="store_true", help="ignore cached research and redo it")
    ap.add_argument("--dry-run", action="store_true", help="parse input only, no API calls")
    args = ap.parse_args()

    firms = load_firms(args.input)
    if args.limit:
        firms = firms[: args.limit]
    offer = load_offer(args.offer)
    print(f"{len(firms)} firms loaded from {args.input.name}")

    if args.dry_run:
        for f in firms:
            print(f"  - {f['name']:<30} {f['website']:<35} {f['email']}")
        return 0

    import anthropic
    client = anthropic.Anthropic()
    cache_dir = args.out / "research_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    for i, firm in enumerate(firms, 1):
        print(f"[{i}/{len(firms)}] {firm['name']} ...", flush=True)
        row = {"firm": firm["name"], "website": firm["website"], "to_email": firm["email"]}
        cache = cache_dir / (re.sub(r"[^a-z0-9]+", "-", firm["key"])[:60] + "-"
                             + hashlib.sha1(firm["key"].encode()).hexdigest()[:6] + ".txt")
        try:
            if cache.exists() and not args.refresh:
                brief = cache.read_text(encoding="utf-8")
            else:
                brief = research_firm(client, firm)
                cache.write_text(brief, encoding="utf-8")
            row.update(draft_email(client, offer, firm, brief))
            print(f"    -> {row['decision']} ({row['fit_confidence']}): {row['problem'][:80]}")
        except anthropic.RateLimitError:
            print("    rate limited, waiting 60s and moving on", file=sys.stderr)
            time.sleep(60)
            row.update(decision="error", skip_reason="rate limited - rerun to retry")
        except (anthropic.APIStatusError, anthropic.APIConnectionError, RuntimeError, json.JSONDecodeError) as e:
            print(f"    failed: {e}", file=sys.stderr)
            row.update(decision="error", skip_reason=f"failed: {e}")
        rows.append(row)
        write_outputs(args.out, rows)  # save progress after every firm

    print(f"\nDone. Review {args.out / 'drafts.md'} (and drafts.csv) before sending anything.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
