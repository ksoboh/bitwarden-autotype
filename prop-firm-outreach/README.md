# Prop firm outreach: one custom email per firm, built around a problem

The Pi's search gives you a list of prop firms. This turns that list into emails
that open with a specific problem each firm has, not with your service.

```
firms.csv  ->  research each firm on the web  ->  pick ONE real problem you solve
           ->  short problem-first email + a follow-up  ->  drafts.md / drafts.csv
```

It sends nothing. You read the drafts first.

## Setup (once, on the Pi)

```bash
cd prop-firm-outreach
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...     # put this in ~/.bashrc so it stays set
```

Then **fill in `offer.md`**. This matters most: the script can only match a
firm's problem to something you actually fix, and it only uses proof points
you write there. While `offer.md` still has TODO lines it prints a warning.

## Run

```bash
python3 personalize.py firms.csv --dry-run    # check the columns were read right
python3 personalize.py firms.csv --limit 5    # try 5 firms and read the results
python3 personalize.py firms.csv              # the full list
```

Input can be CSV, JSON or JSONL. Column names are matched loosely
(`name`/`company`/`firm`, `website`/`url`/`domain`, `email`/`contact`). Any
other columns, such as country or platform, are passed in as extra context.
Duplicate firms are dropped.

Output goes to `output/`:

- `drafts.md`: easiest to read. Best fits come first, and each draft shows the
  problem, the evidence, the source links, the email and the follow-up.
- `drafts.csv`: the same data, ready for a mail-merge or sending tool.
- `research_cache/`: the research brief for each firm. A rerun reuses it, so
  you only pay for research once (use `--refresh` to redo it).

To hook this into the Pi's search, run it on the search's output file as the
last step, for example `python3 personalize.py ../search/results.csv`.

## Why the emails should get more replies

- **Research first.** For each firm it checks the firm's site (rules, payouts,
  support, affiliate page), Trustpilot, Reddit, X, YouTube and news, and writes
  down only findings it has a source link for.
- **One problem, with evidence.** It picks the single problem that has real
  evidence and that your offer solves. If nothing fits, the firm is marked
  SKIP. A skipped firm costs you nothing; a generic email hurts your sender
  reputation.
- **Line 1 is about them.** The opening contains a specific detail, such as a
  rule name, a review pattern or a date, so the email couldn't have been sent
  to any other firm.
- **Cost before pitch.** It says what the problem is likely costing them
  (repeat buyers, refunds, review score), gives one line on the fix, and asks a
  small question such as "worth me sending over how I'd fix it?" instead of
  asking for a call.
- **Respectful tone.** It doesn't quote harsh reviews back at them, use
  flattery, include links in the first email, or invent numbers.
- **A useful follow-up.** The day 3-4 follow-up adds one new detail instead of
  "just bumping this".

## Before sending

- Read each draft and check one source link. You're putting your name on it.
- Send from a warmed-up mailbox, about 20-40 a day, not a burst of hundreds.
- Track replies per `problem` in the CSV. After about 50 sends you'll see
  which problems get replies, and you can move those to the top of `offer.md`.

## Cost

Each firm takes one research call (up to about 11 web searches and fetches)
and one drafting call, using Claude Opus 5.5. That works out to roughly a few
cents to about $0.15 per firm, depending on how much it reads. Try `--limit 5`
first to see the real number on your account.
