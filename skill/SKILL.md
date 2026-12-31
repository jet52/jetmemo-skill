---
name: jetmemo
version: 3.24.0-dev2
description: 'Generate bench memos for the North Dakota Supreme Court from appellate case PDFs. Use when the user provides case documents (briefs, notices of appeal, orders) and asks to draft a bench memo, generate a bench memo, prepare a case summary, or analyze an appeal. Triggers: bench memo, jetmemo, jet memo, draft memo, generate memo, case analysis, prepare memo, analyze appeal, memo for oral argument.'
---

# Bench Memo Generator

Generate bench memos for ND Supreme Court oral arguments from appellate case PDFs. Uses a three-phase pipeline — Preparation, Parallel Analysis, Synthesis — to delegate focused analysis to subagents and minimize token usage in the main context.

## Fixed Paths

`${CLAUDE_SKILL_DIR}` below is replaced by the harness with this skill's absolute directory (standalone install, plugin cache, or Cowork mount alike) before you read this file — the paths you see are literal. Keep them double-quoted in shell commands; on Windows the path may contain spaces.

| Resource               | Path                                                      |
| ---------------------- | --------------------------------------------------------- |
| This skill             | `${CLAUDE_SKILL_DIR}/`                            |
| Style reference        | `${CLAUDE_SKILL_DIR}/references/style-spec.md`    |
| ND citation style      | `${CLAUDE_SKILL_DIR}/references/nd-citation-style.md` |
| Memo format reference  | `${CLAUDE_SKILL_DIR}/references/memo-format.md`   |
| Must-read list         | `${CLAUDE_SKILL_DIR}/scripts/must_read.py`                |
| Memo checker           | `${CLAUDE_SKILL_DIR}/scripts/check_memo.py`               |
| Citation checker       | `${CLAUDE_SKILL_DIR}/scripts/verify_citations.py` |
| splitmarks             | `${CLAUDE_SKILL_DIR}/scripts/splitmarks.py`       |
| Model-comparison spec  | `${CLAUDE_SKILL_DIR}/references/model-comparison.md` |
| Comparison metrics     | `${CLAUDE_SKILL_DIR}/scripts/compare_agents.py`   |
| Markdown spacing tidy  | `${CLAUDE_SKILL_DIR}/scripts/md_tidy.py`          |

> **Dependencies:**
> - **Python packages come from the skill's own venv**, built by `bootstrap_env.py` from `requirements.txt` (Step 0, **Python environment**): `pypdf`, `pdfplumber`, `python-docx`, `beautifulsoup4`, `click`, `httpx[socks]`, `markdownify`. Do not `pip install` them system-wide and do not improvise a substitute interpreter (`uv run --with …`, another project's venv): the venv is keyed to this skill's version, so every run uses the same packages.
> - verify_citations.py uses a bundled copy of `jetcite` (in `lib/jetcite/`); to update, run `make vendor-jetcite` from the project root
> - `httpx` (ideally `httpx[socks]`) is optional: jetcite uses it to resolve source URLs, but imports and citation scanning work without it. When httpx (or its `socksio` extra under a SOCKS proxy) is missing, network lookups degrade gracefully to search URLs — prefer MCP servers for retrieval in that case (see the **Legal-Research MCP Servers** section).
> - `ctrack-fetch` (optional, external — a Node CLI expected on `PATH`) powers the Step 0.5 Supreme Court docket sweep. Current versions write the docket register (`{case}_docket.json`) by default (`-N/--no-docket` disables); older versions need `-D/--docket`. When the tool is absent or offline, Step 0.5 degrades per its own rules (skip + disclose in the memo); nothing else depends on it.

### No local reference library

The skill keeps no local copy of any authority and writes none. There is no reference directory to read and no cache to fill. Every opinion, statute, rule, and constitutional provision is read at run time, in the order set out in **Legal-Research MCP Servers**: the ndlaw MCP for North Dakota authority, the CourtListener MCP for federal and other-state cases, and `WebFetch` on the `url` the citation checker supplies when no MCP covers the cite. The citation checker itself only parses citations and builds URLs; it reads no reference files and fetches nothing.

---

## The Essential-Documents Rule (non-negotiable)

Some documents must be **read in full** before any analysis, regardless of length, scan quality, or token cost:

1. **Every order and judgment on appeal** — the dispositions under review. These are short and dispositive; there is never an excuse to work from the briefs' description of them.
2. **Every document on the memo's Quick Reference / key-documents and highly-relevant lists.** If a document is important enough to list for the justices, it is important enough to have been read.
3. **Every district court party filing that bears on a contested issue's preservation** — the application, answer, motions, responses, closing briefs, proposed findings, proposed jury instructions, and the like. Preservation is a fact about the record, not about the briefs; it cannot be established or refuted from the appellate briefs alone. Step 2.6 is the mechanism.
4. The **relevant portions** of large supporting items (full transcript, full record) — read in part, but read; never assume their contents.

Token efficiency exists to make *thorough* reading affordable. Splitting, text extraction, and parallel agents are tools for reading the whole essential set cheaply — **never** a license to skip it. When efficiency and thoroughness conflict over an essential document, **thoroughness wins, every time.**

- **Never infer** the contents, reasoning, or grounds of an order, judgment, or key document from the parties' briefs. The briefs are advocacy; the order is the ruling.
- **Hedging is a symptom, not a style.** If you are about to write "the district court *appears to* have," "*seems to* have," or "*evidently*" about the lower court's reasoning, stop — that phrasing means you have not read the order. Read it, then state what it actually says with a pinpoint cite.
- **Watch for subject substitution — the same failure wearing a confident face.** "The brief identifies no motion for an evaluation," "the appellant does not cite where this was raised," "the brief is silent on preservation." These read as findings but their *subject is the brief*, where the reader needs a claim about *the record*. They can be literally true and materially false — the motion may sit in the record, uncited. Whenever the reader needs a record fact, make the record the subject of the sentence, or say plainly that the filings were not searched. A phrase list will not catch every form of this; the test is what the sentence is *about*.
- **The negative-proof rule.** A memo may not characterize an issue as unpreserved, waived, or first raised on appeal except in one of these three forms:
  1. **Searched and absent** — the district court filings and transcript were searched and the argument is not there. Say where you looked.
  2. **Record incomplete** — the filings that would show preservation are not in the record on appeal. Say which are missing.
  3. **Preserved** — cite the filing or transcript page where it was raised.
  
  A brief page is never a sufficient source for any of the three. **The appellant bears the burden** of establishing that an issue was preserved and of providing a record adequate to show it, so forms 1 and 2 may both be resolved against the appellant — but only *after* the search, and the memo must say the search happened and what it covered. Support any burden statement in the memo with authority verified through the normal citation pipeline; do not assert it bare.
- **A missing essential document is a blocking condition, not a workaround.** If an order or judgment cannot be located in the provided materials, ask the user — do not proceed on inference. If a key document genuinely is not in what was provided, say so explicitly in the memo; never paper over the gap.

This rule governs the entire pipeline below; Steps 0, 2.5, 2.6, and 5 enforce it.

---

## Phase 1: Preparation (Orchestrator, Sequential)

### Step 0.0: Model Gate (run before anything else)

jetmemo's reliability was measured on Opus-class models. The exposure here is larger than in a single-context skill: Phase 2 fans out to as many as eight parallel readers and **this context never reads the briefs or the record itself** — it sees only what those agents report back. A weaker reader's miss surfaces nowhere downstream, and the two blocking gates that would otherwise catch it (Step 2.5's essential-documents gate, Step 2.6's preservation trace) are the model's own assessment of its own reading. Confirm the runtime model before any of that starts.

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/check_model.py"
```

Stdlib only — system `python3`, ahead of the update check. It prints one line, `MODEL_GATE: <status> model=<id> tier=<family> source=<origin>`, and exits 0 (`ok`), 2 (`warn`), or 3 (`unknown`). **A nonzero exit is the gate firing, not a broken script.**

- **`ok`** — an Opus-, Fable-, or Mythos-class model. Continue to Step 0 and say nothing about the model; do not mention that the check ran.
- **`unknown`** — the model could not be detected (no transcript yet, no `$CLAUDE_CODE_SESSION_ID`). Identify yourself from your own system prompt and re-run once with that id — substitute your actual model, do not copy the example:
  ```bash
  python3 "${CLAUDE_SKILL_DIR}/scripts/check_model.py" --model claude-opus-5
  ```
  If it still reports `unknown`, treat it as `warn`.
- **`warn`** — a Sonnet- or Haiku-class model, or any model name the gate does not recognize. **Stop. Scan no PDFs, split nothing, spawn no agent, until the user answers.**

**On `warn`, ask with `AskUserQuestion`.** Do not pose it rhetorically and proceed.

- **Question:** "jetmemo is running on `<model>`. We strongly recommend Opus for this work — reliability testing is based on Opus-class models, and this pipeline delegates all of its reading to subagents that inherit your model, so a weaker reader's miss will not surface anywhere downstream. How would you like to proceed?"
- **Header:** "Model"
- **Options:**
  1. **Switch to Opus (recommended)** — End here, having done no work. Tell the user to run `/model opus` (or restart with `claude --model opus`) and re-invoke jetmemo.
  2. **Continue on `<model>`** — Run the full pipeline now, with the reduced-reliability caveat recorded in the memo. **Supported, not a defect:** Opus is not on every plan, and a memo from this model is still worth having — it simply carries a higher miss rate, which the memo will say.

If the user proceeds, carry it forward in exactly two places: say it once when you announce the run, and add this line to the memo immediately above the provenance footer (Step 10), so a reader who never saw the prompt still sees it:

```
> **Reduced-reliability model.** This memo was generated on [model id], outside the Opus-class set jetmemo's reliability testing is based on. Its record citations, preservation findings, and brief coverage carry a higher miss rate than the same run on an Opus-class model.
```

Do not repeat the warning in every issue or in every agent's output. Note that Step 6.5's jetredline audit runs its own gate and reports the model under `### Coverage` in its results — that is an independent cross-check, not a duplicate to suppress.

**Where `AskUserQuestion` is unavailable — headless `claude -p`, or any caller that cannot answer — never block.** State the warning once, add the memo line above, and run the full pipeline. A caller that cannot answer a question must still get its memo.

### Step 0: Scan, Classify, and Split

**Update check:** Run `python3 "${CLAUDE_SKILL_DIR}/scripts/check_update.py"` silently. If it prints output, include it as a note to the user.

**Python environment:** Run once, with system `python3`:

```bash
python3 "${CLAUDE_SKILL_DIR}/bootstrap_env.py"
```

It finds or builds this skill's virtual environment and prints one line, `VENV_PYTHON=<absolute path>`. **Capture that path as a literal string** and use it wherever this document writes `$VENV_PYTHON`, which is every script below except the stdlib-only ones (`check_model.py`, `check_update.py`, `must_read.py`, `check_memo.py`, `provenance.py`, `compare_agents.py`, `md_tidy.py`, which stay on `python3`). Substitute the literal path into the command; do not rely on a shell variable, which does not survive between tool calls. The venv lives in a prebuilt `skill/.venv` if one exists, else `~/.cache/jet-skills/jetmemo/<version>/venv` (built on first use, about 10 seconds, needs network), else the system temp dir (read-only home, e.g. Cowork). It is cheap after the first run. Never create a venv in the working directory.

If it exits 1 (no writable location, or no network for the first build), create one by hand and use its python the same way:

```bash
python3 -m venv /tmp/jetmemo-venv
/tmp/jetmemo-venv/bin/pip install -r "${CLAUDE_SKILL_DIR}/requirements.txt" -q
```

**Pass the path to subagents.** Any subagent that runs one of this skill's scripts (a targeted extraction, a split, a citation pass) gets the literal `VENV_PYTHON` path in its prompt, with the instruction to use it in place of `python3`.

**Viewing a page.** Wherever this document calls for a **visual read**, render the page and Read the image. Do not Read the PDF itself: some models cannot open a PDF, and for some the attempt ends the session, but they can read an image. Copy this note **verbatim** into the prompt of every subagent that may need a visual read:

> **Viewing a page.** To look at PDF page N, render it, then use the Read tool on the PNG, not on the PDF:
>
> ```bash
> mkdir -p /tmp/jetmemo-pages/{case_number} && pdftoppm -f N -l N -r 150 -png "<file>.pdf" "/tmp/jetmemo-pages/{case_number}/<item>" && ls "/tmp/jetmemo-pages/{case_number}/<item>"*
> ```
>
> For a range, set `-f` and `-l` to its ends. If print is small or handwriting is unclear, render again at `-r 300`. The page number in the PNG's name is the PDF page, so take pinpoints from it. If `pdftoppm` is not installed, use the Read tool on the PDF's pages instead. If you cannot view a page, or cannot make out part of it, say which page and which part in your report. Never fill the gap from the extracted text or by guessing.

1. **Scan** the working directory for `.pdf` files.

2. **Classify** each PDF from the text of its first 2 pages. One command covers them all:

   ```bash
   for f in *.pdf; do echo "=== $f"; pdftotext -l 2 "$f" - | head -c 1500; done
   ```

   Where that prints little or nothing, or text that does not read as sentences, view page 1 (**Viewing a page**, above) and classify from the image. A file name is a lead, not a classification. If `pdftotext` is not installed, view the first 2 pages. Types:

   | Type               | Look for                                                            |
   | ------------------ | ------------------------------------------------------------------- |
   | `appellant-brief`  | "Brief of Appellant", filed by appellant's counsel                  |
   | `appellee-brief`   | "Brief of Appellee", "Brief of State", filed by appellee/respondent |
   | `reply-brief`      | "Reply Brief"                                                       |
   | `notice-of-appeal` | "Notice of Appeal"                                                  |
   | `order`            | District court order, judgment, findings                            |
   | `dc-filing`        | A **party** filing in the district court: application, petition, answer, motion, response, reply, closing/post-hearing brief, proposed findings, proposed jury instructions, offer of proof. These are where preservation lives — never leave them in `other` |
   | `record-index`     | Register of actions, index of record, docket sheet — the enumeration of what was filed below and when |
   | `transcript`       | Hearing or trial transcript                                         |
   | `writ-petition`    | "Petition for Supervisory Writ", "Application for Writ", "Petition for Writ of Habeas Corpus" |
   | `writ-response`    | "Response to Petition", response filed by opposing party in writ proceeding |
   | `writ-reply`       | "Reply" filed by petitioner in writ proceeding                      |
   | `other`            | Anything else                                                       |

   > **Writ proceedings:** If the case is a writ proceeding, use "petitioner/respondent" terminology throughout instead of "appellant/appellee." Agent A handles the petition (or appellant brief), Agent B handles the response (or appellee brief).

3. **Split large PDFs down to individual record items.**

   **First, check whether the records already arrived split.** The `record-fetch` tool splits packets into per-document files by default, named `R{idx} - {DocumentName}.pdf` (e.g., `R38 - Order.pdf`). If the working directory already contains a set of such per-document files (filenames beginning with `R` followed by a number), the record is **already split** — skip splitmarks for those and classify them directly. Splitting is only a fallback for records that arrive as an un-split combined PDF (e.g., a clerk-emailed packet or a brief's appendix).

   **Record numbers are not zero-padded, so a prefix glob over-matches.** `R2*` matches R2 and R20–R29; `R3*.txt` matches R3 and R30–R39. Concatenating such a glob silently mixes other filings into what looks like one document's text, and reads as corruption. Select a record item by its full prefix including the separator, `"R2 - "*`, or by its exact filename from the manifest. Never `cat R2*`, `ls R3*`, or the like.

   For any PDF over ~30 pages that looks like a combined record or appendix, split recursively until each output file represents a single record item (e.g., R2, R7, R36):

   ```bash
   $VENV_PYTHON "${CLAUDE_SKILL_DIR}/scripts/splitmarks.py" record.pdf --dry-run -vv   # preview bookmark tree
   $VENV_PYTHON "${CLAUDE_SKILL_DIR}/scripts/splitmarks.py" record.pdf -o .split_records --no-clobber -v --check-text  # first pass
   ```

   `--check-text` runs `pdftotext` over each output file and warns on stderr in
   two distinct cases. **Read those warnings** — they name, up front, exactly
   which record items need the visual read the Essential-Documents Rule requires
   below, instead of an agent discovering it after loading the file and getting
   nothing.

   | Warning | What it means | What to do |
   |---|---|---|
   | `appears image-scanned (avg N chars/page)` | Under ~50 chars/page — no usable text layer | Mark `needs_visual_read`; `ocrmypdf --skip-text` if you OCR it |
   | `has a text layer that is present but CORRUPT` | Dense text, but it scores as unreliable OCR | Mark `needs_visual_read`; **`ocrmypdf --force-ocr`** — `--skip-text` is a silent no-op here |

   The second case is the dangerous one and the reason not to trust a character
   count alone: a scan can yield 60 chars/page of confident nonsense
   ("the assessmellt thereof shall Le suberdmate to the gelleral plall"), which
   an agent will read and quote as if it were the record. Treat a CORRUPT
   warning as at least as serious as an image-only one — never as "text is
   present, proceed."

   The flag needs `pdftotext` on `PATH`; without poppler it degrades to "can't
   check," so its silence is not proof of a text layer. Corrupt-layer detection
   additionally needs `scripts/textquality.py` beside `splitmarks.py` (both are
   bundled); without it the check falls back to the density test alone and the
   second row above will never fire.

   After the first pass, check if any output file is still large (>30 pages) and has sub-bookmarks. If so, run `splitmarks` again on that file:

   ```bash
   $VENV_PYTHON "${CLAUDE_SKILL_DIR}/scripts/splitmarks.py" .split_records/R.Cited.pdf --dry-run -vv   # check for sub-bookmarks
   $VENV_PYTHON "${CLAUDE_SKILL_DIR}/scripts/splitmarks.py" .split_records/R.Cited.pdf -o .split_records/cited --no-clobber -v --check-text  # split again
   ```

   Repeat until every output file is a single record item or has no further bookmarks. Then classify all resulting split files the same way.

   **Locate the dispositions on review (mandatory — per the Essential-Documents Rule).** The order(s) and judgment(s) being appealed must be found and isolated, even when buried in a large scanned record batch. Do not stop at "no order in the manifest":
   - Identify the order's/judgment's **record number and date** from the notice of appeal and the briefs' record citations (e.g., "R38").
   - **Read the record index** (usually the first record item) to map that record number to its page range in the combined batch.
   - Split with `splitmarks` to isolate it; if the batch has no bookmarks, target that specific page range.
   - **If the item is image-scanned and text extraction is thin, perform a visual read** (**Viewing a page**, above) — this is mandatory, not "if time permits." Mark it `needs_visual_read` and ensure an agent actually reads it. `splitmarks --check-text` (above) names these files at split time; treat each warning as a `needs_visual_read` candidate rather than waiting to discover it downstream.

   **Enumerate the district court party filings from the record index.** The same record index used above to map record numbers is the only reliable inventory of what was filed below. Read it and list every `dc-filing` — application/petition, answer, motions, responses, closing or post-hearing briefs, proposed findings, proposed jury instructions — with its record number and date. Record this list in the manifest even for filings you do not yet expect to need. Step 2.6 traces preservation against it, and a filing that never entered the manifest can never be searched. If no record index is present, note that in the manifest: it means the filing inventory is incomplete and Step 2.6's search is bounded by whatever happens to be in the working directory.

4. If **no PDFs** found, ask the user. If many files or ambiguous, confirm with the user.

5. **Build a manifest:** `{path, type, page_count, essential, read_status}` for every document. Track this manifest for all subsequent steps. Set `essential: true` for every order and judgment on appeal (and add other documents to the essential set in Step 2.5 once the key-documents list exists). Initialize `read_status: unread`; an agent flips it to `read` only after it has actually read the document's text (or visually read its pages). The Step 2.5 gate checks this field.

6. **Subagent comparison mode (test feature, default OFF).** Scan the user's request for one of: "subagent comparison test", "model comparison test", "compare subagents", "model bakeoff", "run comparison test". If **and only if** one is present, set `comparison_mode: true` and read `${CLAUDE_SKILL_DIR}/references/model-comparison.md` — it governs how Phase 2 and Step 3.6 dispatch. Otherwise set `comparison_mode: false`, do not read that file, and run the normal pipeline. Never offer or infer this mode; it triples Phase 2 cost and is for skill development, not memo production.

7. **Strength assessment mode:** Default `strength_mode: true`. Scan the user's request for suppression keywords: "neutral", "no assessment", "both sides only", "without assessment", or "no strength assessment." If found, set `strength_mode: false`. **Do not ask the user which mode they want.** When the request contains no suppression keyword, proceed directly with the strength assessment without prompting. When `strength_mode` is enabled, the memo assesses, for each issue, which side has the stronger argument and how well each position fits the text, precedent, and established interpretive principles — stated with appropriate qualifications, hedging, and an explicit confidence level (high / moderate / low), and **never** as a recommended disposition. When suppressed, the memo presents both sides' strongest positions without assessing which is stronger. In either mode, if there are close questions the memo may include suggested questions for oral argument designed to press counsel on the central strength or weakness of a position.

### Step 0.5: Supreme Court Docket Sweep

The working directory holds the briefs and the district court record — it does not hold the Supreme Court's own docket, where motions, single-justice orders, clerk refusals, argument waivers, and superseded briefs live. Any of those can change what record the Court may consider, what the parties' operative filings are, and what the panel must decide alongside the merits. Sweep the docket before analysis so those constraints reach Step 3 framing rather than surfacing after the memo is drafted.

**Run** (requires the `ctrack-fetch` tool, ≥ the version writing the docket register by default, and network access):

```bash
ctrack-fetch -c {case_number} -a -o ndsc-docket
```

The tool writes `ndsc-docket/{case_number}_docket.json` by default — the **full register**: every docket entry with filed date, type, description, and document count, including entries with **no document**. The register is the critical output; dispositions ("Granted/Denied by Chief Justice…"), clerk refusal notices, and argument waivers are often register-only and invisible to a documents-only fetch. (On an older ctrack-fetch, pass `-D` explicitly; if `{case_number}_docket.json` does not appear after the run, the installed version predates the register feature — treat it as a degraded sweep and disclose that the register was unavailable.) `-a` downloads the entry documents (skipping service documents) into the same directory; `{case_number}_manifest.json` maps them to register entries by `docketId`.

**Reuse a fresh sweep.** If `ndsc-docket/{case_number}_docket.json` already exists and its `fetchedAt` (a UTC timestamp; compare against `date -u`) is less than 12 hours old, an orchestrator such as jetprep has just run this exact sweep: skip the fetch and use what is on disk. An older or missing register means run the fetch. Re-running is safe either way: ctrack-fetch writes fixed filenames, overwrites them in place, and rewrites the register and manifest.

**Degradation:** If `ctrack-fetch` is not installed, the network is unavailable, or the case is not yet in cTrack, skip this step — but **disclose it in the memo** (one line in BACKGROUND: "The Supreme Court docket was not checked (offline/tool unavailable); motions or orders entered there are not reflected here."). Never fail the run over the sweep, and never silently omit it.

**Classify the register** into five buckets (ignore service documents, fee mechanics, and routine record-transmission certificates unless they carry a constraint):

1. **Record-constraining orders** — any order or notice limiting what the Court will consider: leave to file late transcripts denied, a filing stricken or received-but-not-filed, supplementation denied. These are **essential documents** (read the underlying motion, response, and order if documents exist) and must reach Step 3 *before* legal framing — a preservation or merits analysis built on excluded material is wrong, not merely incomplete. Feed them to Step 3 item 0.5 and to the memo's BACKGROUND and preservation discussions.
2. **Pending motions — flag for resolution with the merits.** Match every `Motion`-type entry against later disposition entries (granted/denied/moot/withdrawn, by justice, Court, or clerk). **Any motion with no apparent disposition is presumptively pending, and the memo must tell the Court it will need to resolve it with the merits** — a motion to strike, a motion for judicial notice, a motion to dismiss the appeal, a motion to supplement the record, a Rule 38 fee motion, whatever it is. Matching is textual and imperfect: when no disposition entry is found, say the docket "reflects no ruling" rather than asserting none exists. These feed the dedicated Pending Motions item in Step 4 and the CONCLUSION.
3. **Briefing history** — rejected, corrected, or superseded briefs. Rule: if any operative brief **quotes or relies on an earlier version of an opponent's filing** (e.g., an admission in a brief later rejected as noncompliant and refiled), the earlier version becomes an **essential document** — fetch and read it; the quotation cannot be verified from the operative brief alone.
4. **Posture facts** — oral argument waived/scheduled, a party's notice of nonappearance, consolidation with another appeal, the case summary / preliminary statement of issues. These reach the memo header, ¶1, and the CONCLUSION (e.g., oral argument questions are conditional if argument was waived).
5. **Everything else** — note and move on.

**Manifest integration:** Add swept documents to the Step 0 manifest with types `sct-motion`, `sct-response`, `sct-order`, `sct-notice`, `sct-brief-superseded`, `sct-other`, and the usual `essential`/`read_status` fields. Bucket-1 orders (with their motion papers) and bucket-3 superseded briefs relied on by an operative brief are `essential: true` and pass through the Step 2.5 read gate like any other essential document.

### Step 1: Read References and Extract Text

1. **Read references** into main context (small files, needed for synthesis):
   - `${CLAUDE_SKILL_DIR}/references/style-spec.md`
   - `${CLAUDE_SKILL_DIR}/references/memo-format.md`
   - `${CLAUDE_SKILL_DIR}/references/nd-citation-style.md` — the ND Supreme Court's Redbook supplement; governs every ND case, statute, and session-law citation the memo writes

2. **Extract text** from all PDFs using the smart extraction script, which tries multiple PDF libraries in priority order and picks the best result:

   ```bash
   $VENV_PYTHON "${CLAUDE_SKILL_DIR}/scripts/extract_text.py" <file1>.pdf <file2>.pdf ...
   ```

   The script tries extractors in this order: `pdftotext` (Poppler) → `pypdf` → `PyMuPDF` → `pdfplumber` → `marker`. Each page is scored individually. It stops as soon as one extractor produces good output (≥ 70% of text-bearing pages score ≥ 5 words/line). If only marginal output is found, it uses the best available. The script writes two files per PDF:

   - `<file>.txt` — extracted text
   - `<file>.extraction.json` — per-page quality metadata including `visual_read_pages` (1-indexed page numbers that need visual read) and `visual_read_ranges` (compact string like `"31-40, 45"`)

   **Incomplete text layers.** A scanned page can carry a text layer that holds only part of the page: the text reads fine and is missing whole paragraphs. The script OCRs a few image pages of each PDF and compares. Pages where OCR reads many words the layer lacks are listed in `ocr_mismatch_pages` and included in `visual_read_pages`. This is a sample unless a sampled page fails, and it does not catch handwriting, so an unflagged page is not proven complete: if a page's text breaks off, skips, or lacks something a brief says is there, view the page. If `ocr_check.status` is `not run` (usually because `tesseract` is not installed), say in the memo's BACKGROUND that scanned pages were not checked for missing text. The check adds a few minutes on a large record; give the command a long timeout, and if it is cut off, the `.txt` files and sidecars already written are still good.

   **Page markers.** Each page of a `.txt` opens with a line `[[page N]]`, where N is the page of the PDF (1-indexed). That is the number a record pinpoint names: `R45:12` is page 12 of the R45 PDF, the text under `[[page 12]]` in its `.txt`. A brief is cited by its **printed** page number, which often differs from the PDF page because of the cover and tables; read the printed number from the page itself and use the marker only to locate it. A pinpoint is taken from the marker (or the printed number), never estimated from position in the file. `verify_citations.py` strips the markers before scanning, so they do not disturb citation extraction. A `.txt` from before extract_text.py 1.4.0 has no markers (`"page_markers"` is absent from its `.extraction.json`): re-extract it.

   Exit codes:
   - **0:** usable text was extracted for all PDFs
   - **1:** one or more PDFs failed extraction entirely — mark those as `needs_visual_read: true` in the manifest

   When specific pages need visual read (listed in `.extraction.json`), the agent prompt **must** receive both the `.txt` path and the PDF path, with the **Viewing a page** note and this instruction: "The extracted text for pages [ranges] is missing, garbled, or incomplete. View those pages and rely on the image, not the text."

4. **Extract citation list:** Run the citation checker on all `.txt` files to build a structured citation list. This determines which conditional agents to launch.

   ```bash
   cat *.txt | $VENV_PYTHON "${CLAUDE_SKILL_DIR}/scripts/verify_citations.py" --json > citations.json
   ```

   The checker parses citations and builds source URLs. It reads no reference files and fetches nothing, so it runs the same with or without a network; retrieving and reading each authority is the job of Agents D and E.

   The output is a JSON array. Each entry has `cite_type`, `jurisdiction`, `url`, and `search_hint`. Case entries also carry `antecedent_name` (the case name preceding the cite — a heuristic, may be `null`) and, for parallel citations, `parallel_cite`, `redundant_parallel`, and `primary_cite` (entries marked `redundant_parallel: true` are a parallel form of `primary_cite` — the same case). Use `cite_type` to determine which agents to launch:
   - Any `cite_type` in `neutral_cite`, `us_supreme_court`, `federal_reporter`, `regional_reporter` → launch Agent D
   - Any `cite_type` in `statute`, `statute_chapter`, `regulation`, `court_rule`, `constitution` → launch Agent E

   **Splice-suspect entries.** A neutral-cite entry with `splice_suspect: true` may have captured page furniture (a page-number footer) as its opinion number — the matched text spans a line break and a bare number immediately follows it in the brief. `splice_repair_candidate` holds the rejoined cite (e.g. the phantom `2025 ND 13` with candidate `2025 ND 127`). Agent D must verify the candidate before reporting the original, and must never report any cite as nonexistent or as an unrelated case without first attempting this repair.

   **Pin-cite entries.** Entries with `cite_type: "pin_cite"` are Bluebook short forms from the briefs (`491 F.3d at 363`, `Goss at 365`, `Niemeyer, ¶ 12`, `Id. ¶ 15`, bare `Rule 60(b)`) back-referencing an earlier full citation. They carry `parent_normalized` (the full cite they point to), and `pin_page` or `pin_paragraph` (a pin has no source of its own; it is verified against the parent's text). The parent is not always a case: an `Id.` after a rule/statute/constitution cite, and a bare `Rule 60(b)` short form (attributed to its rule set — parent like `N.D.R.Civ.P. 60`, subdivision in `pinpoint`), resolve to that authority. Route each resolved pin with its parent's verifier — Agent D for case parents, Agent E for rule/statute/constitution parents — so the pinpoint can be checked against the parent's text. Entries with a `pin_warning` field are **unresolved short forms** (no earlier full cite matches — e.g. a transposed volume number, or an `Id.` after an ambiguous string cite): treat each as a likely citation defect in the brief and note it in the memo's citation-check section. An entry with `pin_note` (and `unparsed_antecedent`: `brief`, `record`, or `transcript`) is an `Id.` that follows a brief, record, or transcript cite: correct usage pointing at a source the checker does not parse — not a defect; there is nothing to verify and nothing to report. Pin entries themselves never launch a standalone agent.

5. **List what must be read.** The briefs point to what helps the briefs. This script names the rest from the file names and the record cites: every ruling, every sworn statement, every motion paper, and each other item that both sides, or the order and a side, cite.

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/must_read.py" --case-dir . --order R40 --order R42 --transcript R50
   ```

   Name each order and judgment on appeal with `--order` and each transcript with `--transcript`; they have their own agents. If it says a brief was not recognized, name it: `--doc "At. Br.=opening.pdf"` (`"Ae. Br."`, `"At. Reply Br."`).

   Mark everything it lists `essential: true` in the manifest. **RULINGS**, **SWORN**, and **CITED BY MORE THAN ONE** go to Agent C4 in Phase 2; **MOTION PAPERS** join the `dc-filing` set that Agent G reads in Step 2.6. **YOUR CALL** is what was too long to require; take from it what an issue turns on. You may drop an item only if its first page shows it is routine (a scheduling order, proof of mailing), and the manifest says so.

   **Keep its list of items cited but not in the folder,** and add any item the record index shows that bears on an issue and is not there (a video, a sealed exhibit, a file that failed to download). Step 4 discloses them.

   If it exits 2 because the record is not split into `R<n> - <Name>.pdf` files, make the same list by hand from the record index.

---

## Legal-Research MCP Servers (ndlaw, CourtListener)

Two MCP servers are the primary source for authority lookup and verification. **Neither is required** — every check degrades gracefully to the web tier (`WebFetch` on the citation's `url` → CourtListener search API). Never fail or stall a memo because an MCP server is absent or returns no data.

**Availability:** Before relying on a server, check whether its tools are present in your tool set — an ndlaw tool such as `verify_citation` or `lookup_authority`, or a CourtListener tool such as `mcp__claude_ai_CourtListener__search`. If a tool is not present, skip silently to the next tier.

> **Namespace.** ndlaw tools appear under whatever prefix the host assigns — commonly `mcp__ndlaw__*` for a locally-run server or `mcp__claude_ai_ndlaw__*` for a hosted connector. **Do not hard-match one prefix**; look for the tool *names* below and call whichever prefix is present. If several ndlaw servers are connected at once they carry the same corpus and the same tools, so pick one and stay with it — prefer a local server when there is one (per-call latency in single-digit milliseconds against roughly 100–250 ms for a remote, and no network dependency).
>
> This server was formerly packaged as **ndcourts-mcp** under an `mcp__ndcourts__*` prefix. That name is retired. Any instruction to call `mcp__ndcourts__…` is stale — the call will silently find no tool and the run will fall through to the web tier.

**Source precedence — apply at every authority lookup or verification; fall through on a miss:**

1. **ndlaw MCP** (primary for **all** North Dakota authority) — ND opinions 1889–present, the ND Constitution, the Century Code, court rules, and the Administrative Code, plus Attorney General and Judicial Ethics Advisory Committee opinions where installed. A public endpoint is at `https://ndlaw.org/mcp`. Deterministic and, when run locally, free of network or proxy — so it works in sandboxes (e.g. Cowork) where outbound HTTP is restricted.
2. **CourtListener MCP** (secondary) — the case law ndlaw does not carry: U.S. Supreme Court, federal, and other-state authority, and any ND opinion missing from the ND corpus.
3. **Web** (fallback) — `WebFetch` on the `url` from `citations.json`, then the CourtListener search API. The path when no MCP server is connected or the MCP returns no match, and the primary path for **non-ND** statutes, rules, and constitutions (U.S.C., C.F.R., federal rules, the U.S. Constitution), which neither server covers.

**Never go to the web for any ND authority — case, statute, rule, constitutional provision, or admin-code section — without first trying ndlaw.** ndlaw carries the text plus effective-date versioning, the citator, and cross-references that a fetched web page cannot express.

**ndlaw tools — case law:**

- `lookup_opinion(citation, include_text=False, text_limit=5000)` → metadata and all known parallel citations for a cite; set `include_text=True` for the first `text_limit` characters.
- `get_opinion_text(citation, offset=0, limit=10000)` → opinion text in chunks; paginate by advancing `offset` (max `limit` 50000).
- `get_pinpoint(citation, paragraph=N)` **or** `get_pinpoint(citation, quote="…")` → a paragraph's text from its number, or the ¶ a quote lives in (with verbatim status). Paragraph pinpoints need ¶ markers (generally 1997+ opinions).
- `verify_citation(query, expected_case_name="…")` → `found`, canonical case name, filing date, authoring justice, the full Redbook parallel-cite set, and a ready-to-paste `formatted` cite; catches wrong volume/page/year. With `expected_case_name`, flags name drift.
- `verify_quotation(citation, quote)` → whether the quote is verbatim (whitespace/curly-quote/dash-tolerant), a word-level diff of any discrepancy, the closest actual text, and the pinpoint ¶.
- `case_summary(citation)` → one-call front matter (caption, parallel cites, date, author, panel, voting record, disposition, ¶ count). **`disposition` and `syllabus_points` are derived/heuristic — verify against the opinion.**
- `search_opinions(query, date_from=None, date_to=None, author=None, limit=20)` → full-text search (AND / OR / NOT, quoted phrases), relevance-ranked. `search_faceted(query=None, case_type=None, disposition=None, date_from=None, date_to=None, …)` → the same with metadata filters; newest first when `query` is omitted, and `disposition` is a partial match ("REVERSED"). `search_by_case_type(case_type, date_from=None, date_to=None)` and `list_opinions_by_date(date_from, date_to)` → by classification or filing date. `get_citing_opinions`, `more_like_this`, `check_treatment`, `get_subsequent_history` → the citator surface Agent F uses.

**ndlaw tools — statutes, rules, constitution, admin code** (this is the corpus a prior version of this skill wrongly declared out of scope):

- `lookup_authority(citation, as_of_date=None)` → the text of an N.D.C.C. section, court rule, constitutional provision, or N.D.A.C. section, with heading, effective window, enacting authority, source URL, and a count of opinions construing it. **`as_of_date` (ISO `YYYY-MM-DD`) returns the version in force on that date** — the only way to read a provision as the district court applied it, and something a web fetch of the current code cannot do at all. The 1889↔1981 constitutional renumbering is bridged automatically.
- `get_authority_history(citation)` → the amendment history of a provision.
- `search_authority(query, …)` → full-text search across the constitution, code, rules, and admin code.
- `find_opinions_construing(authority)` → the opinions citing a provision.
- `get_notes_of_decisions(authority, subsection=…, …)` → an annotated notes-of-decisions view: citing sentences with ¶ pinpoints, the subsection each mention cites, depth-of-treatment signals, and the provision version in force when each opinion was filed.
- `get_provision_xrefs(citation)` → what a provision cites and everything that cites it, across corpora.

**Cardinal caution:** ndlaw is a research aid, not an authoritative reporter. Derived and heuristic fields — `disposition`, `syllabus_points`, every citator and notes-of-decisions signal, and jetcite's `antecedent_name` — are best-effort and explicitly non-authoritative. Use MCP results to locate and check authority; cite to the text itself.

---

## Phase 2: Parallel Analysis (Subagents)

> **If `comparison_mode` is on** (Step 0, item 6 — rare), do not use the simultaneous
> dispatch below. Follow `references/model-comparison.md` instead: each slot is
> dispatched to three arms paired-parallel, slot by slot, and the Opus arm's output
> is the one the memo is built from. Everything else in Phase 2 and Steps 3.6–3.7 is
> unchanged.

Launch all applicable agents **simultaneously** using the Task tool (`subagent_type: general-purpose`). Each agent gets:

- Paths to relevant `.txt` files (or PDF paths and the **Viewing a page** note if `needs_visual_read`), each as its **exact filename** from the manifest — never a glob or a bare record number. If an agent must find record items itself, tell it to match `"R{n} - "*`, not `R{n}*` (see Step 0, item 3)
- Focused extraction instructions
- **The page-pinpoint note, verbatim, in every prompt that asks for record or brief pinpoints** (A, B, C1, C2, C3, C4, G, H, and any targeted read):

  > **Page pinpoints.** Each page of a `.txt` file opens with a line `[[page N]]`; N is the PDF page. For a record item, that N is the pinpoint: text under `[[page 12]]` of R45 is `R45:12`. For a brief, cite the page number **printed on the page**, which can differ from N; use the marker to find the page, then read its printed number. Take every pinpoint from the marker or the printed number. Never estimate a page from where a passage falls in the file. When a passage runs across a marker, cite both pages. If a file has no markers, say so in your report instead of guessing pages.
- Expected output format (structured markdown)
- The literal `VENV_PYTHON` path, if the agent may run any of this skill's scripts (see Step 0, **Python environment**)

**For Agents D and E** (and any agent doing citation or authority lookups), also **copy the "Legal-Research MCP Servers" section above into the agent's prompt** — including the namespace note, so the subagent matches tool *names* rather than a hard-coded prefix. The subagent does not read this SKILL, so it needs the source precedence and tool signatures inline to prefer the MCP over the web.

### Agent A: Appellant Brief Analysis

**Reads:** appellant brief text, notice of appeal text, district court order text (if available)

**Prompt template:**

> **Appellant Brief Analysis**
>
> Read these files:
>
> - Appellant brief: `[path to .txt or .pdf]`
> - Notice of appeal: `[path]` (if available)
> - District court order: `[path]` (if available)
>
> Extract the following in structured markdown:
>
> **1. Case Metadata**
>
> - Case number (format: YYYYNNNN, e.g., 20990001)
> - Case name (Party v. Party)
> - District court case number(s) (e.g., 00-0000-CV-00000) — look on the brief cover page, notice of appeal, or district court order caption. If multiple district court cases are consolidated in one appeal, list all of them with a note about which record items belong to each.
> - Appellant name and counsel
> - Appellee name and counsel
> - Lower court (county, judge if available)
> - Procedural posture (what order is being appealed)
> - Oral argument date (if stated; "not specified" if unknown)
>
> **2. Issues on Appeal**
> For each issue, provide:
>
> - Issue heading (consolidate sub-arguments under the same legal theory as A, B, C)
> - Standard of review the appellant argues, with case citation
> - Each sub-argument with record citations
>
> **Issue consolidation rule:** If the appellant raises multiple sub-arguments under the same legal theory (e.g., multiple instances of ineffective assistance), group them as sub-points (A, B, C) under ONE issue. Each distinct legal theory or constitutional claim is its own issue.
>
> **3. Key Facts**
> Chronological list of key facts with record citations for every assertion.
>
> **4. Key Documents for Quick Reference**
> 4-8 documents important for the court to consider in resolving issues on appeal -- with record citations and brief descriptions.
>
> **5. Exhibit & Key Evidence Index**
> For each key piece of evidence (including exhibits, transcript testimony, etc) referenced:
> - Exhibit identifier and record citation (pinpoint page)
> - What the appellant/petitioner claims it proves
> - Short identifying quote (≤ 25 words) from the brief where it is discussed
>
> **6. Statutory Interpretation**
> If any issue involves interpretation of constitution, code, or other legal text (including contract, will, jury instruction, etc):
> - Which provision and the specific text at issue
> - What interpretation the appellant/petitioner advocates
> - Pinpoint cite to brief page where the argument appears
>
> **7. Preservation Assertions (brief-derived — not findings)**
> For each issue, report **what the brief asserts** about preservation, labeled as the brief's assertion rather than as a fact about the record:
> - The record citation the brief gives for where the argument was raised below (objection, motion, filing, hearing colloquy) — or **"brief gives none."**
> - Any express preservation argument the brief makes (e.g., that plain-error review applies, or that the issue was preserved by a specific filing).
>
> **Do not conclude that an issue was unpreserved.** The absence of a record citation in a brief is evidence about the brief, not about the record — the filing may exist and simply be uncited. Write "brief gives no record citation for where this was raised," never "this was not raised below." A later step searches the district court filings and makes that finding from the record.
>
> **8. Concessions and Limits on the Party's Own Position**
> List every place the brief concedes a point, disclaims an argument, or states a limit on its own rule ("this doctrine does not apply when…", "we do not contend…", "even if…"). For each: brief page and ¶, and the sentence quoted exactly. Include concessions made in passing or in a footnote. Do not characterize an argument as a concession; if the brief does not give the point up in its own words, it is not one.
>
> **Citation precision:** For every factual assertion, provide the record cite with pinpoint page (R##:page) and a short quote (≤ 15 words) identifying the relevant passage. For every argument, give the brief page (printed number) and ¶ where it is made.
>
> Return only the structured extraction. Do not analyze or recommend.

### Agent B: Appellee Brief Analysis

**Reads:** appellee brief text

**Prompt template:**

> **Appellee Brief Analysis**
>
> Read: `[path to appellee brief .txt or .pdf]`
>
> Extract the following in structured markdown:
>
> **1. Metadata Corrections**
>
> - Appellee name and counsel
> - Any corrections to case metadata (case number, case name, procedural posture)
>
> **2. Responses to Issues**
> For each issue the appellee addresses:
>
> - Which appellant issue it responds to (note any reframing)
> - Standard of review the appellee argues (note any disagreements with appellant)
> - Arguments with record and case citations
> - Preservation/waiver arguments (if any — did appellant fail to raise issue below?)
>
> **3. Cross-Appeal Issues**
> If the appellee raises cross-appeal issues, extract them with the same structure as appellant issues.
>
> **4. Additional Facts**
> Any facts the appellee raises that the appellant omitted, with record citations.
>
> **5. Exhibit & Key Evidence Index**
> For each exhibit or key piece of evidence the appellee/respondent references:
> - Exhibit identifier and record citation (pinpoint page)
> - What the appellee/respondent claims it proves
> - Note if this exhibit was also cited by the other side (and for a different purpose)
>
> **6. Statutory Interpretation**
> If any issue involves interpretation of constitution, code, or other legal text:
> - What interpretation the appellee/respondent advocates
> - Whether they agree on the text at issue or frame it differently
>
> **7. Procedural/Jurisdictional Arguments**
> - Arguments about appropriateness of review (mootness, standing, ripeness, jurisdiction)
> - Arguments that an issue was not preserved or was waived
> - Arguments that the appeal is untimely or procedurally defective
>
> **8. Factual Omissions**
> List significant facts from the appellant's brief that the appellee does NOT address or dispute. Also list facts the appellee emphasizes that the appellant omitted.
>
> **9. Concessions and Limits on the Party's Own Position**
> List every place the brief concedes a point, disclaims an argument, or states a limit on its own rule ("this doctrine does not apply when…", "we do not contend…", "even if…"). For each: brief page and ¶, and the sentence quoted exactly. Include concessions made in passing or in a footnote. Do not characterize an argument as a concession; if the brief does not give the point up in its own words, it is not one.
>
> **Citation precision:** For every factual assertion, provide the record cite with pinpoint page (R##:page) and a short quote (≤ 15 words) identifying the relevant passage. For every argument, give the brief page (printed number) and ¶ where it is made.
>
> Return only the structured extraction. Do not analyze or recommend.

### Agent C1: Reply Brief (Conditional)

**Launch only if** a reply brief exists in the manifest.

**Reads:** the reply brief, **and the opening brief and the appellee's brief it answers.** Whether an argument is new in reply, or was dropped, is a comparison; an agent given only the reply cannot make it and will guess. With several appellants, pair each reply with its own party's opening brief.

**Prompt template:**

> **Reply Brief Analysis**
>
> Read all three, in full:
>
> - Reply brief: `[path to reply brief .txt or .pdf]`
> - The same party's opening brief: `[path]`
> - The appellee's brief the reply answers: `[path]`
>
> You are reporting on the **reply**. The other two are there so that every statement below about what is new, dropped, or conceded rests on a comparison you made, not on what the reply says about itself.
>
> Extract the following in structured markdown:
>
> - **New arguments** in the reply that are not in the opening brief — for each, the reply page and ¶, and where in the opening brief you looked for it. Separate a genuinely new argument from a fair response to a point the appellee raised (cite the appellee's page it answers).
> - **New authorities** not cited in the opening brief, with the proposition each is cited for.
> - **Arguments from the opening brief the reply does not defend** after the appellee answered them — opening-brief page, appellee's answer page, and a note that the reply is silent.
> - **Concessions and limits on the party's own position** — every place the reply concedes a point, disclaims an argument, or states a limit on its own rule ("this doctrine does not apply when…"). Page and ¶, sentence quoted exactly. Do not characterize an argument as a concession; if the reply does not give the point up in its own words, it is not one.
> - **Clarifications or shifts** in the appellant's/petitioner's position between the opening brief and the reply.
> - **Responses to preservation/waiver challenges** — does the reply address the appellee's claim that an issue wasn't preserved, and with what record citation?
>
> Return only the structured extraction. Do not analyze or recommend.

### Agent C2: District Court Orders (Mandatory)

**Always launch** whenever the appeal is from a district court order or judgment — which is nearly every appeal. Per the Essential-Documents Rule, the order(s) and judgment(s) on review **must** be read in full; this agent is the vehicle. The only case in which it does not run is one with no order or judgment at all (rare — confirm with the user before skipping). "The order wasn't in the manifest" is **not** a reason to skip — Step 0 requires locating it first, including by visual read of a scanned batch.

**Reads:** district court order(s) and judgment(s) text — pass the specific split record items (e.g., R7, R36, R37) isolated in Step 0, not the full record PDF. If an item is `needs_visual_read`, pass the PDF path with the **Viewing a page** note and instructions to view those pages. After reading, the order's/judgment's `read_status` in the manifest becomes `read`.

**Prompt template:**

> **District Court Order Analysis**
>
> Read these files:
>
> - `[path to each order .txt or .pdf]`
>
> Extract the following for each order:
>
> - Findings of fact (numbered list with citations)
> - Conclusions of law
> - Specific ruling being appealed
> - **Every separate ground of decision, enumerated**, each with a pinpoint cite (R##:page or :¶) to where the order states it. Courts frequently rule on multiple alternative grounds (e.g., failure of proof, untimeliness, res judicata, misuse of process) — capture **all** of them, and note which the court treats as the **primary/dispositive** ground versus **alternative** grounds.
> - Any finding the court made that resolves a disputed point (distinguish a *court finding* from a party's *argument* — attribute it to the court, not to a party)
> - Judge's reasoning for the ruling
>
> Return only the structured extraction. Do not analyze or recommend.

### Agent C3: Hearing Transcript (Conditional)

**Launch only if** a transcript exists in the manifest.

**Reads:** transcript text or PDF. If the transcript is marked `needs_visual_read`, pass the PDF path with the **Viewing a page** note and instructions to view it page by page. Because this is slow, indicate this may delay analysis.

**Prompt template:**

> **Hearing Transcript Analysis**
>
> Read: `[path to transcript .txt or .pdf]`
>
> [If needs_visual_read: "This transcript had poor text extraction. View it page by page." plus the **Viewing a page** note]
>
> Extract the following in structured markdown:
>
> - Key testimony (witness, topic, substance) for each witness
> - Preservation of error: objections made or not made, judge's rulings on objections
> - **Legal-argument index** — a locator table, **not** a summary. Arguments are preserved orally as often as in writing, and one made at hearing and never reduced to writing is invisible to anyone reading only the filings; this index is how a later step finds them without re-reading the transcript.
>   - **Skip this entirely if the transcript is under ~50 pages** — say "short transcript, no index needed" and move on. A later step will simply read it.
>   - Otherwise, list each **locus where law was argued rather than facts developed**: motion hearings, motions in limine, Rule 29/50 motions, sidebar or bench argument on an objection, jury-instruction conferences, offers of proof, argument on the law in closing, post-trial motion argument.
>   - One row per locus: **page range | who argued | a subject tag of ten words or fewer**. Do not summarize the argument, do not record what was decided, and do not assess whether it preserved anything. A tag like "competency evaluation under 29-32.1-01(3)(b)" is the whole job.
>   - If argument is scattered through witness examination rather than confined to discrete loci, **say so** — it means the index is a guide, not an inventory, and the later reader should search beyond it.
> - Colloquy relevant to issues on appeal
> - Any admissions or concessions by either party
>
> Return only the structured extraction. Do not analyze or recommend.

### Agent C4: Other Rulings, Sworn Statements, and Shared Exhibits (Conditional)

**Launch only if** the must-read list (Step 1, item 5) has anything under RULINGS, SWORN, or CITED BY MORE THAN ONE. If those run past about 150 pages, use two agents and divide the items by record number.

**Prompt template:**

> **Other Rulings, Sworn Statements, and Shared Exhibits**
>
> Read each of these in full: `[exact paths]`
>
> For each, in structured markdown, with a pinpoint (R##:page, and ¶ where numbered) for every statement:
>
> - **A ruling:** what was asked, what the court decided, each reason it gave, and any finding or characterization of the evidence or the claims. Note anything it left open or said it would decide later.
> - **A sworn statement:** who, on whose side, and for what purpose; each fact stated from the witness's own knowledge; what is only belief, hearsay, or conclusion; and what it does **not** say on the point it was offered for.
> - **An exhibit:** what it is, its date, who sent it to whom, whether it was received, and what it says on the points the parties cite it for. Quote the words that matter as whole sentences.
>
> **Quote whole sentences,** with the condition or hedge in them. If the next sentence changes the meaning, quote it too.
>
> End with a list of any place where two of these items conflict.
>
> Return only the structured extraction. Do not analyze or recommend.

### Agent D: Precedent Lookup (Conditional)

**Launch only if** `citations.json` contains entries with `cite_type` in `neutral_cite`, `us_supreme_court`, `federal_reporter`, or `regional_reporter`.

**Reads:** ND opinions through the ndlaw MCP and other case law through the CourtListener MCP (first choice), web sources via jetcite-provided URLs (fallback)

**Input:** Pass Agent D the filtered list of case citation entries from `citations.json` — all entries where `cite_type` is `neutral_cite`, `us_supreme_court`, `federal_reporter`, or `regional_reporter`. Each entry includes `cite_type`, `jurisdiction`, `url`, and `search_hint`.

**Prompt template:**

> **Precedent Verification**
>
> You have a list of case citations extracted from appellate briefs, with pre-resolved URLs from the citation checker. For each citation, look up the opinion and extract relevant information.
>
> **Citation data format:** Each citation entry includes:
> - `cite_text` / `normalized`: the citation string
> - `cite_type`: one of `neutral_cite`, `us_supreme_court`, `federal_reporter`, `regional_reporter`
> - `jurisdiction`: jurisdiction code (e.g., `nd`, `us`, `oh`, `wy`)
> - `url`: source URL (ndcourts.gov, CourtListener, Justia, etc.)
> - `search_hint`: the cite in compact form, for search queries
> - `antecedent_name`: best-effort case name preceding the cite (e.g. "State v. Smith"). Heuristic — may be `null`; use it to identify the case and to sanity-check the lookup.
> - `redundant_parallel` / `primary_cite`: if `redundant_parallel` is `true`, this entry is a parallel citation form of `primary_cite` (the same case). Verify the `primary_cite` entry once; do not separately verify the redundant one.
> - `splice_suspect` / `splice_repair_candidate`: the cite may have captured a page-number footer as its opinion number. Verify `splice_repair_candidate` first; report the original number only if the candidate also fails. **Never report a cite as nonexistent or as an unrelated case without attempting this repair** — also apply it when an unflagged neutral cite fails to resolve or its `antecedent_name` clearly names a different case than the resolved caption.
> - `cite_type: "pin_cite"` entries are short-form back-references (`491 F.3d at 363`, `Id. ¶ 15`) to the full cite named in `parent_normalized`. Do not look them up independently — open the parent's opinion (from the same source you used for the parent entry) and confirm the cited `pin_page`/`pin_paragraph` exists and supports the proposition. A pin whose `parent_normalized` is a rule, statute, or constitutional provision (e.g. an `Id.` after `N.D.R.Civ.P. 60(b)`, or a bare `Rule 60(b)`) belongs to Agent E's authorities, not yours — skip it. An entry with `pin_warning` is an unresolved short form — report it as a probable citation error in the brief (check whether a digit-transposed volume or a different case was intended). An entry with `pin_note` (and `unparsed_antecedent`: `brief`, `record`, or `transcript`) is an `Id.` that follows a brief, record, or transcript cite: correct usage pointing at a source the checker does not parse — not a defect; there is nothing to verify and nothing to report.
>
> ---
>
> **Sources and precedence — MCP before web.** Follow the **Legal-Research MCP Servers** precedence (included in your instructions above): prefer ndlaw for ND cites and the CourtListener MCP for other case law, falling through to the web only on a miss. For each ND case citation, verify and retrieve via ndlaw first — `verify_citation(query, expected_case_name="…")` for existence, caption, and the Redbook parallel-cite set; `verify_quotation(citation, quote)` for any quoted passage; `get_pinpoint(citation, paragraph=N)` for a pinpoint ¶; and `lookup_opinion` / `get_opinion_text` to read the opinion. For U.S. Supreme Court, federal, and other-state cites, try the CourtListener MCP. **Never go to the web for an ND case citation without first trying ndlaw.**
>
> The `url` field in the citation data comes from the citation checker (jetcite), which only **generates** URLs — it never fetches over the network and has no knowledge of MCP. That field supports the web-fallback tier below; it does **not** mean the web should be tried before an MCP. Only fall through to the web steps if no MCP is connected or the MCP returned no match.
>
> **Lookup strategy by citation type (web fallbacks, used only when no MCP source applies):**
>
> **Neutral citations (`neutral_cite`):** Any state's medium-neutral citation (e.g., 2024 ND 156, 2022-Ohio-4635).
>
> 1. **Official court website (primary web fallback):** If no MCP returned the opinion, use WebFetch on the `url` from the citation data. For ND cases, if the direct URL fails, fall back to the search endpoint:
>    ```
>    https://www.ndcourts.gov/supreme-court/opinions?cit1=YYYY&citType=ND&cit2=NNN&pageSize=10&sortOrder=1
>    ```
> 2. **CourtListener search API (secondary web fallback):** Use WebFetch:
>    ```
>    https://www.courtlistener.com/api/rest/v4/search/?q=%22{search_hint}%22&type=o
>    ```
>    Returns JSON (no auth required) with `caseName`, `neutralCite`, `syllabus`.
>
> **U.S. Supreme Court (`us_supreme_court`):**
>
> 1. **Justia / CourtListener:** Use WebFetch on the `url` field.
>
> **Federal reporters (`federal_reporter`) and regional reporters (`regional_reporter`):**
>
> 1. **CourtListener:** Use WebFetch on the `url` field.
> 2. **CourtListener search API (if redirect URL fails):** Use WebFetch:
>    ```
>    https://www.courtlistener.com/api/rest/v4/search/?q=%22{search_hint}%22&type=o
>    ```
>
> ---
>
> **Limitations of web fallbacks:** Web sources typically provide summary text (syllabus, headnotes), not full opinions. Pinpoint paragraph verification is not possible from web summaries.
>
> **Citations to verify:**
> [Insert citation entries from citations.json, plus the proposition each is cited for in the briefs. When `antecedent_name` is present, present each as "*antecedent_name*, <cite>" (e.g. "*State v. Smith*, 2024 ND 156") so the named case travels with its citation. Collapse parallel forms: list only the `primary_cite` of each pair and note its parallel cite alongside; omit entries marked `redundant_parallel: true` as separate items.]
>
> **Prioritization:** Focus on opinions cited for standards of review and contested holdings first. If the list exceeds 15 citations, skip string cites (citations grouped in a series without individual discussion). Prioritize ND cases (most relevant to this court's precedent), then U.S. Supreme Court cases, then federal and state cases.
>
> **For each citation:**
>
> 1. **Locate the opinion.** Prefer a connected MCP — the ndlaw MCP for ND cites, the CourtListener MCP for others — before the web. Otherwise use WebFetch on the `url`, then CourtListener search. If none produces a result, mark as "Not found" and move on.
> 2. **Read the cited paragraph** (MCP: the pinpoint ¶, plus 1-2 surrounding paragraphs for context; web: use the syllabus and snippet). If there is no pinpoint and the full text is available, skim the full opinion.
> 3. **Extract the holding and key rule** from the cited paragraph(s) or syllabus.
> 4. **Assess support:** Does the cited paragraph (or syllabus) actually support the proposition it's cited for? Report: **Supports**, **Partially supports**, **Does not support**, or **Insufficient data** (when the web fallback syllabus is too sparse to assess).
> 5. **Standard of review:** If the opinion articulates a standard of review, note it.
> 6. **Name check:** If `antecedent_name` is present and the opinion you located has a clearly different case name, flag it as a possible mis-cite (wrong volume/page or wrong reporter). `antecedent_name` is heuristic — flag only clear conflicts, not formatting or abbreviation differences, and never flag when it is `null`.
>
> **Return three sections:**
>
> **A. Lookup Methods Summary:** One line tallying how the citations were located, so the reader can confirm the MCP was tried before the web. Count each citation once, by the source that actually produced the result (the `Source` column value):
>
> `Lookup methods — ndlaw MCP: N | CourtListener MCP: N | web: N | not found: N`
>
> Then add a one-line **ND web-fallback note**: if every ND citation was resolved via the ndlaw MCP, write "All ND cites via MCP." If any ND citation fell through to the web, list those cites and the reason (e.g., "ndlaw MCP not connected" or "MCP returned no match"). This makes any web fallback for ND opinions explicit rather than silent.
>
> **B. Citation Verification Table:**
>
> | Citation | Type | Cited For | Source | Supports? | Holding/Key Rule | Standard of Review |
> | -------- | ---- | --------- | ------ | --------- | ---------------- | ------------------ |
>
> Source column values: "ndlaw MCP", "CourtListener MCP", "ndcourts.gov (highlight)", "CourtListener", "CourtListener (syllabus)", "Justia", or "Not found". Record the source that actually produced the result, so the Source column and the section-A tally agree. If step 6 flags a possible mis-cite, prefix the Holding/Key Rule cell with "POSSIBLE MIS-CITE:" and state the name conflict.
>
> **C. Legal Framework Narrative:**
> For each issue area, write a brief narrative (2-4 sentences) summarizing the legal framework established by the cited cases. Group by issue.

### Agent E: Statutory, Administrative Code & Court Rule Verification (Conditional)

**Launch only if** `citations.json` contains entries with `cite_type` in `statute`, `statute_chapter`, `regulation`, `court_rule`, or `constitution`.

**Reads:** ND statutes, court rules, constitutional provisions, and admin-code sections through the ndlaw MCP; other authority from its official source via jetcite-provided URLs

**Input:** Pass Agent E the filtered list of statutory/regulatory/rule/constitution entries from `citations.json`, plus any `pin_cite` entries whose `parent_normalized` names one of those authorities (an `Id.` after a rule or statute cite; a bare `Rule 60(b)` attributed to its rule set). Each entry includes `cite_type`, `jurisdiction`, `url`, and `search_hint`.

**Prompt template:**

> **Statutory, Regulatory, Constitutional & Court Rule Verification**
>
> You have a list of statute, regulation, constitution, and/or court rule citations extracted from appellate briefs, with pre-resolved URLs from the citation checker. For each citation, look up the text and verify that it exists and supports the proposition it is cited for. Also verify the accuracy of any direct quotes from these sources.
>
> **Citation data format:** Each citation entry includes:
> - `cite_text` / `normalized`: the citation string
> - `cite_type`: `statute`, `statute_chapter`, `regulation`, `court_rule`, or `constitution`
> - `jurisdiction`: jurisdiction code (e.g., `nd`, `us`)
> - `url`: official source URL (ndlegis.gov, ndcourts.gov, govinfo.gov, etc.)
> - `search_hint`: the section or rule number in compact form (e.g., `14-07.1-02`), for finding the provision on a fetched page
> - `cite_type: "pin_cite"` entries are short-form back-references (an `Id.` after a rule/statute cite, or a bare `Rule 60(b)`) to the authority named in `parent_normalized`, with any subdivision in `pinpoint`. Do not look them up independently — verify the referenced subdivision and the surrounding proposition against the **parent** authority's text (retrieved the same way as the parent entry).
>
> **Lookup order:**
>
> 1. **ndlaw MCP — for every ND authority (statute, court rule, constitutional provision, admin-code section).** Call `lookup_authority(citation)`. It returns the provision text, heading, effective window, enacting authority, and source URL. **When the issue turns on what the provision said at the time of the events or the district court's ruling, pass `as_of_date="YYYY-MM-DD"`** — a provision amended since then would otherwise be verified against text the district court never applied, which is a silent and serious error. Use `get_authority_history(citation)` when the amendment timeline itself matters, and `find_opinions_construing(authority)` or `get_notes_of_decisions(authority, subsection=…)` when you need the opinions applying the provision. Look for the tool names under whatever prefix the host assigned (see the Legal-Research MCP Servers section in your instructions).
>
> 2. **Web — for non-ND authority, and for ND authority only when no ndlaw server is connected or ndlaw returns no match.** Use WebFetch on the `url` from the citation data, and find the provision on the page with the `search_hint` value. For court rules, find the subsection (e.g., `(b)`) within the rule. **This tier is primary for non-ND authority** — U.S.C., C.F.R., the federal rules, the U.S. Constitution — which ndlaw does not carry.
>
> **Never go to the web for an ND statute, rule, constitutional provision, or admin-code section without first trying ndlaw.** Report in your table which tier produced each result.
>
> **Citations to verify:**
> [Insert citation entries from citations.json, plus the proposition each is cited for and any quoted language from the briefs]
>
> **For each citation:**
>
> 1. **Locate the section.** Follow the lookup order above. If no tier produces the text, mark as "Not found" and move on.
> 2. **Extract the relevant text** of the cited subsection.
> 3. **Assess support:** Does the section actually support the proposition it's cited for? Report: **Supports**, **Partially supports**, or **Does not support**.
> 4. **Quote verification:** If the brief quotes the statute or rule, compare the quoted text against the actual text. Report: **Accurate**, **Minor discrepancy** (with details), or **Inaccurate** (with details).
>
> **Return two sections:**
>
> **A. Statutory Verification Table:**
>
> | Citation | Cited For | Source | Found | Supports? | Quote Accurate? | Actual Text (excerpt) |
> | -------- | --------- | ------ | ----- | --------- | --------------- | --------------------- |
>
> Source column values: "ndlaw MCP", "ndlaw MCP (as of YYYY-MM-DD)", or the web host. If any **ND** authority was resolved on the web, add a line naming it and why (no ndlaw server connected, or ndlaw returned no match) — the same web-fallback disclosure Agent D makes for case law.
>
> **B. Key Statutory Provisions:**
> For each issue area, list the controlling statutory or regulatory provisions with their relevant text excerpted.

---

## Phase 3: Synthesis (Orchestrator, Sequential)

### Step 2: Collect and Consolidate

**GATE: Do not begin synthesis until ALL launched agents have returned or timed out (20-minute timeout).** The case-law agent alone can take more than five minutes on a normal case. Use `TaskOutput` with `block: true` for each agent to wait for completion. If an agent exceeds the timeout, treat it as failed and apply fallback handling.

Collect results from all agents. Then:

- **Resolve metadata discrepancies** between Agent A and Agent B results (case number, names, procedural posture). If conflicts remain, note both versions and flag for user review.
- **Build master issue list** using the appellant's framing as the primary structure.
- **Map appellee's responses** to each appellant issue (from Agent B).
- **Merge** arguments, facts, and citations per issue from all agents.

**Comparative analysis** — using the merged agent results, build the following tables for use in the memo:

1. **Disputed vs. Undisputed Facts:** Cross-reference Agent A and Agent B fact lists. A fact is "undisputed" if both sides cite it or neither contests it. A fact is "disputed" if the parties offer conflicting accounts or one side challenges the other's characterization. For each disputed fact, note both versions with pinpoint cites.

2. **Exhibit Cross-Reference:** Merge lists of key evidence from Agents A and B. For each exhibit or record item, show what each side claims it proves. Flag exhibits cited by only one side.

3. **Preservation & Waiver — what the parties assert (no assessment here):** For each issue, tabulate three columns: the record citation the appellant's brief gives for preservation (or "none given"), the appellee's waiver or non-preservation argument (or "none"), and whether the two conflict. **Do not assess adequacy at this step.** Every entry is brief-derived and provisional; Step 2.6 searches the district court filings and supplies the finding. Label the table as such so a downstream reader cannot mistake it for a record-based conclusion.

4. **Preservation questions to trace:** From the table, list every issue needing a record trace in Step 2.6 — which, per Step 2.6, is **every issue on appeal**, with these flagged as the highest-yield: an issue where the appellant gives no record citation, and an issue where the appellee affirmatively argues non-preservation. Flagging is for prioritization within the trace, not for narrowing it. **Do not write "first raised on appeal" or "unpreserved" anywhere at this step** — no document read so far can support that finding.

5. **Reply-Only Arguments:** From Agent C1, list arguments that appear in the reply but not in the opening brief. These may be improper new arguments — flag them.

6. **Concessions:** Merge the concession lists from Agents A, B, and C1 into one table: party, brief page and ¶, the quoted sentence, and the issue it bears on. A concession often decides more than the argument around it — a party's stated limit on its own rule can be the opponent's best point — so carry each one into Step 3 for the issue it touches. Before relying on one in the memo, read the quoted sentence in its paragraph; an agent's label is not enough to call something a concession.

**Fallback handling:** If any subagent fails or times out, read the relevant document(s) directly in main context and perform that analysis step here. If >50% of documents failed text extraction in Step 1, abandon the parallel approach entirely and fall back to viewing the pages in sequence in main context (**Viewing a page**, Step 0).

### Step 2.5: Essential-Documents Read Gate (blocking)

**GATE: Do not begin legal framing or memo generation until every essential document has been read.** This closes the Essential-Documents Rule with a hard check.

1. **Assemble the essential set:** the union of
   - every order and judgment on appeal (manifest `essential: true`),
   - everything on the must-read list (Step 1, item 5) that you did not drop as routine,
   - every document on Agent A's **Key Documents for Quick Reference** list, plus any document an agent flagged as highly relevant to an issue, and
   - every `dc-filing` bearing on any issue's preservation.
   
   Mark each of these `essential: true` in the manifest if not already.

   **Derive the `dc-filing` set from the record index and the master issue list — never from Agent A's citations.** The Quick Reference list comes from the appellant's brief, so a brief that fails to cite its own closing argument would keep that document out of the essential set: exactly the filing whose absence the memo would then wrongly report. Work the other direction. For each issue on the master issue list, ask which filings *could* have raised it — the operative pleading, any dispositive motion and response, post-hearing or closing briefs, proposed findings, proposed instructions — and mark those essential whether or not any brief cites them. When in doubt, include; these filings are short relative to the briefs.

   **Division of labor with Step 2.6:** this step **locates, manifests, splits, and extracts** the `dc-filing` set — including any visual read a scanned filing needs. Step 2.6 is what **reads** them for preservation. Do not treat that as a circular gate: the requirement here is that each filing be retrievable and machine-readable, not yet analyzed.

2. **Confirm each was actually read.** A document counts as read only if its text (or a visual read of its pages) is present in an agent's returned analysis — not merely named, and not characterized from a brief's description of it.

3. **Read the unread.** For any essential document with `read_status: unread`, launch a targeted read now (Agent C2-style for orders; a focused subagent reading the specific record item for others, using the Step 0 retrieval procedure for scanned/buried items) and **block** until it returns. Then set `read_status: read`.

   **A document in the folder is read, not disclaimed.** The memo may not tell its reader that a document it had was not checked, and no confidence level may rest on one. If you find yourself writing that, read the document now.

4. **Handle genuine absence:**
   - If an **order or judgment** cannot be located in the provided materials, **stop and ask the user** for it — do not proceed on inference.
   - If a **key/highly-relevant document** is genuinely not in what was provided, note this explicitly (it will be flagged in the memo and to the user) and proceed; never substitute a brief's characterization for the missing document.
   - If **no `dc-filing` is in the manifest at all** — a briefs-only run — do not block. Set `preservation_trace: unavailable`, tell the user which filings would be needed and offer to accept them, and proceed. Step 2.6 degrades per its own rules, and the memo discloses the limit. Do not silently report the brief-derived version.

Only when the essential set is fully read (or its absence explicitly flagged) may you continue to Step 2.6.

### Step 2.6: Preservation Trace (Agent G — synthesis subagent)

Preservation is a fact about the district court record. Nothing read before this step can establish it: Agents A and B read advocacy, Agent C2 reads the order (which shows what the court *ruled on*, not everything that was *raised*), and Agent C3 reads a hearing that may not be where the issue was joined. This step is where the record is actually searched.

It runs **here — after the Step 2.5 read gate, before Step 3 framing** — because Step 3 analyzes preservation before reaching the merits and lowers its confidence where preservation is doubtful. A trace that ran later would arrive after the framing it exists to inform. (Contrast Agent F at Step 3.6, which supplements framing that has already happened.)

**Scope: every issue on the master issue list.** Not just the contested ones. Contest is itself a brief-derived signal, and narrowing by it rebuilds the closed circuit this step exists to break. The filings are read once regardless; the marginal cost is tracing, not reading.

**Launch condition:** at least one `dc-filing` or transcript in the manifest. If none, skip and set `preservation_trace: unavailable` (see Degradation).

**Reads:** the `dc-filing` set marked essential in Step 2.5, the record index, and the transcript — the latter bounded by Agent C3's **legal-argument index**, which names the page ranges where law was argued. Agent G reads those ranges, not the whole transcript. Two exceptions: if C3 reported a short transcript with no index, G reads it entire; if C3 reported that argument is scattered through witness examination, the index is a starting point and G searches beyond it. The division is deliberate — C3 locates, G reads. Neither reads the whole transcript for the other's purpose.

**How to invoke:** one subagent (Task tool, `subagent_type: general-purpose`), `description: "Preservation trace"`. Block on it (`TaskOutput` with `block: true`) before Step 3. If it fails or times out, do the trace in main context rather than skipping it — the filings are short relative to the briefs, and a skipped trace reintroduces the defect. Only a genuine absence of filings produces `preservation_trace: unavailable`.

**Prompt template:**

> **Preservation Trace**
>
> You are searching the district court record to establish, as a matter of record fact, where each issue on appeal was raised below. The appellate briefs are **not** evidence of this and are not provided for that purpose. Search the filings.
>
> **Files:**
> - District court party filings: `[paths]`
> - Record index / register of actions: `[path]`
> - Transcript: `[path]`
> - Transcript legal-argument index (page ranges where law was argued): `[Agent C3's index — or "short transcript, read it entire," or "argument scattered; index is a guide only"]`
> - Objections and rulings already extracted: `[Agent C3 output]`
>
> **Issues to trace:** [the full master issue list from Step 2, verbatim]
>
> **Part 1 — Forward trace. For each issue, report:**
>
> - **Where raised below** — the filing or transcript page, with a pinpoint cite (R##:page or transcript page) and a short quote (≤ 25 words) of the language that raised it. Look in *all* of: the operative pleading or application, dispositive motions and responses, closing or post-hearing briefs, proposed findings, proposed jury instructions, offers of proof, and oral argument at hearing. An issue may be preserved by any of these; do not stop at the first place you would expect to find it.
>
>   For the transcript, **read the page ranges the legal-argument index names** — that index is a locator, so it carries subject tags but not substance; you supply the substance by reading the pages. If the index says the transcript is short, read it entire. If it says argument is scattered through witness examination, treat the index as a starting point and search further.
> - **Relief requested** — what the party actually asked the court to do.
> - **Whether the court ruled on it** — and if so, where.
> - **Verdict**, exactly one of:
>   - `PRESERVED` — found, with the pinpoint above.
>   - `SEARCHED-NOT-FOUND` — you read the filings and transcript pages listed and the argument is not in them. **List what you searched — filings by record number, transcript by page range.** This verdict is only available if you actually read them.
>   - `RECORD-INCOMPLETE` — the filings that would show it are not in the materials provided. Name what is missing (from the record index, if present).
>
> There is no fourth option and no "unclear." If you cannot reach one of these three, say which filings you would need.
>
> **Part 2 — Reverse trace (equally important). Independently of the issue list**, report every legal argument, claim, statute, rule, or case that was **raised below and does not appear on appeal**. Give the pinpoint where it was raised and one line on what it was. Scope this to the **filings** plus the transcript pages you read for Part 1 — do not read the rest of the transcript hunting for more. The filings are where a dropped theory is most visible, and a bounded reverse trace that reports what it covered beats an unbounded one that never finishes. This tells the Court what is *not* before it, and a party's shift in theory between the district court and this Court is itself worth knowing. Do not filter these by whether they seem important — report them and let the memo decide.
>
> **Part 3 — Discrepancies.** Note any place where a party's appellate brief characterizes the proceedings below in a way the filings do not support.
>
> **Rules:**
> - Never write "not raised below" without having searched and listed the filings you searched.
> - Absence of a citation in an appellate brief is not evidence of anything. Ignore what the briefs say about preservation entirely; you are the check on it.
> - Attribute arguments to the party who made them, and distinguish a party's argument from the court's ruling.
>
> Return the structured trace. Do not analyze the merits or recommend.

**Using the results:**

- Every preservation statement in the memo derives from this trace, cited to a district court filing or transcript page.
- `SEARCHED-NOT-FOUND` supports a non-preservation conclusion — the appellant bears the burden of establishing preservation — but the memo must say the search happened and what it covered.
- `RECORD-INCOMPLETE` may also be resolved against the appellant, who bears the burden of providing an adequate record, but is stated as a record gap, not as a finding that the issue was never raised.
- Part 2 findings are placed per Step 4 (at or just before the standard-of-review discussion for the affected issue; in BACKGROUND's procedural history if issue-wide).

**Degradation (`preservation_trace: unavailable`):** if no district court filings reached the manifest, the memo states plainly, in each affected issue's preservation discussion, that preservation could not be independently assessed because the district court filings were not in the materials provided, and reports the parties' competing assertions as assertions. It does **not** report the brief-derived version as a finding, and no issue is analyzed as unpreserved. Confidence on any assessment touching preservation is capped at moderate (Step 3).

### Step 3: Legal Framing

For each consolidated issue:

0. **Ground the issue in the order's actual ruling.** State the district court's actual grounds of decision for this issue from Agent C2's reading of the order — enumerated, with pinpoint cites to the order (R##:page or :¶), distinguishing the primary/dispositive ground from alternative grounds. Do not characterize the ruling from the briefs. If the court decided on a threshold or dispositive ground, say so; the analysis and any strength assessment should track how the court actually disposed of the issue rather than treating every sub-question as co-equal.

0.5. **Apply Supreme Court docket constraints (Step 0.5).** Before framing any issue, apply every record-constraining order from the docket sweep: if an order excludes material from consideration (late-ordered transcripts, a stricken filing), the preservation and merits analysis must run on the record *as constrained*, with the excluded material treated separately — the memo may describe what excluded material would show (it may be physically in the certified record, and the panel can revisit a single-justice order), but must label it as excluded and must not rest any preservation or merits conclusion on it without flagging the exclusion. Where the constraint guts a party's argument (e.g., testimony-based issues with the transcripts excluded), say so; where preservation survives on non-excluded sources (the parties' common account in the briefs, written filings, the order itself), rest it there. Also identify, per issue, any **pending motion** from Step 0.5 bucket 2 whose resolution interacts with the issue (a motion to strike the very material an issue relies on; a motion to dismiss that would moot the merits), and note the interaction.
1. **Determine correct standard of review** — adjudicate between the parties' positions using Agent D's precedent analysis (if available). If both sides cite the same standard, adopt it. If they disagree, assess which is correct based on the cited authorities.
2. **Identify the strongest argument supporting the district court's ruling** — articulate the best case for affirmance with specific citations.
3. **Identify the strongest counterargument** — the best case for the opposing position, with specific citations.
3.5. **Apply the concessions (Step 2, table 6).** For each concession bearing on this issue, ask what follows from it under the conceding party's own theory, and whether the opponent used it. A concession the opponent did not exploit is still part of the analysis; say that the opponent did not rely on it.
4. **Assess preservation from the Step 2.6 trace** — not from the briefs. State where the issue was raised below with a pinpoint cite to the filing or transcript page, or that the filings named in the trace were searched and it is not there, or that the record is incomplete as to it. If the parties dispute preservation, resolve the dispute against the trace, not against which brief is more confident. **A preservation conclusion sourced to a brief page is not a conclusion — it is the defect Step 2.6 exists to prevent.**

   **If `preservation_trace: unavailable`,** say so in this issue's preservation discussion and treat preservation as an open question — then **analyze the merits in full anyway.** An untraced non-preservation belief must not truncate the merits analysis; a false "unpreserved" that shortens an issue costs the Court more than a false "preserved," because it tells a justice the issue can be disposed of without reaching it. An untraced preservation doubt flags; it never disposes.
5. **Flag statutory interpretation issues** — if the issue turns on statutory text, identify the interpretive question, the competing readings, and any relevant canons.
6. **If `strength_mode` is enabled (default)**, assess which side has the stronger argument on this issue and whether it is more consistent with the text, precedent, and established interpretive principles, with reasoning. State the assessment with appropriate qualifications and hedging and an explicit confidence level (high / moderate / low), and note what would change it. Do **not** state or imply a recommended disposition — do not say the ruling should be affirmed, reversed, or remanded, or that the Court should rule a particular way; the assessment addresses argument strength and doctrinal fit, not how the case should be decided. Where the stronger argument may still not carry the outcome (e.g., a preservation problem, the standard of review, or a dispositive threshold ground), say so and lower the confidence accordingly. **Confidence is asymmetric as to preservation:** any assessment that rests on an issue being unpreserved, waived, or first raised on appeal is **capped at moderate** unless the Step 2.6 trace returned `PRESERVED` or `SEARCHED-NOT-FOUND` for that issue. A `RECORD-INCOMPLETE` verdict or an unavailable trace caps it at moderate no matter how confident the appellee's waiver argument sounds. For close questions, suggest one or two questions for oral argument that would press counsel on the central strength or weakness of a position. If `strength_mode` is disabled, end the analysis after presenting both sides' strongest positions without assessing which is stronger.

   **Give distinct parts their own confidence.** Where an issue or an award has parts that stand on different evidence or different law (two kinds of work, two counts, two grounds, liability and amount), assess each part and give each its own level. One level for the whole hides the weak part behind the strong one. Do not split an issue whose parts would come out the same.
7. **Answer four questions that are easy to miss:**
   - **Did the court rule more than once,** or both orally and in writing? If so, how do the versions differ, and which one governs?
   - **If the reason given is wrong, can the result stand on another?** If it cannot be told whether the court would have reached the same result, what follows?
   - **Who had the burden** at each step, and did the court hold the right party to it?
   - **What would each side actually get** if it won this issue?

**Then look across the issues.** Say which ones matter only if another comes out a certain way, and what happens to the judgment, including the amount, under each combination that matters. State the result in a sentence or two in ¶1 and the CONCLUSION: "the award stands if either Issue I or Issue III does." This describes how the issues fit together; it recommends nothing.

### Step 3.5: Interpretive Panel (Optional)

**Prerequisite:** The jetpanel skill must be installed at `~/.claude/skills/jetpanel/SKILL.md`. If it is not installed, skip this step silently.

**Activation:** Run this step when ALL of the following are true:
1. `strength_mode` is enabled (default)
2. Step 3 identified a close interpretive question — one where the legal framing shows strong arguments on both sides of a statutory or constitutional interpretation issue, competing canons, or genuine textual ambiguity

**How to invoke:** Spawn a subagent using the Agent tool with the following instructions:

> Read the jetpanel skill at `~/.claude/skills/jetpanel/SKILL.md` and execute it in integration mode.
>
> **Question Presented:** {the close interpretive question from Step 3}
>
> **Provision at Issue:** {the statute, constitutional clause, or rule}
>
> **Competing Positions:**
> - Position A: {appellant's reading with interpretive basis}
> - Position B: {appellee's reading with interpretive basis}
>
> **Relevant Authority:**
> {Key precedent from Agent D results, statutory text from Agent E results, with file paths and URLs}
>
> **Output mode:** integration — return the condensed "Interpretive Panel" section for insertion into a bench memo.

The subagent returns a condensed panel section. Insert it into the memo after the relevant issue's Analysis paragraph (Step 4), before the next issue heading or CONCLUSION. Use the `### Interpretive Panel: {Issue heading}` format.

**Multiple close questions:** If Step 3 flags more than one close interpretive question, spawn one panel subagent per question. Run them in parallel.

**Token budget note:** Each panel invocation adds ~85-170K tokens via the subagent. This runs in a separate context and does not consume the main memo's context window, but the condensed output (~200-500 tokens per question) is inserted into the main context for memo generation.

### Step 3.6: Supplemental Authority (Agent F — synthesis subagent)

The citation rule permits — and often expects — the memo to cite controlling authority the parties missed (see Important Rules). This step is how that authority enters the draft: a grounded, bounded lookup in the ND corpus, run **before** drafting so the first draft is already complete. It is a synthesis-phase subagent (distinct from the Phase 2 extraction agents), launched after Step 3 framing because it needs the issues, the provisions that are points of decision, and the cases each side leans on.

**The five categories — the ONLY things Agent F looks for:**

1. **Controlling ND precedent the parties missed** on the dispositive question of an issue.
2. **Negative treatment** (overruled, superseded, abrogated, limited, called into doubt) of a case **a party leans on**.
3. **On-point ND construction of the statute or rule at issue** that the parties did not cite.
4. **The Court's most recent statement of the standard of review or governing test** for each issue, when it is newer than the authority the parties cite for it. A standard restated or refined last year is the one the panel will write from; a brief citing a ten-year-old case for it is not wrong, but the memo should carry the current one.
5. **The closest factual analog each way** on the dispositive question: the ND opinion nearest these facts that came out for the ruling under review, and the nearest that came out against it. One of each, when they exist.

Categories 4 and 5 were added after comparing eight memos against the Court's staff memos (November 2026). In five of the eight, staff cited a recent restatement of the standard or the closest decided case and the memo did not, because the lookup was anchored to the parties' own citations and capped at two or three results.

This is still **not** a literature review. Persuasive authority from other courts, secondary sources, and cases that are merely on the same topic do not belong. If a candidate does not fall in one of the five, leave it out.

**Four bounding rules (all apply):**

- **Runs whenever the ndlaw MCP is connected.** Every issue has a standard of review, so category 4 always applies. Categories 1–3 and 5 apply to an issue when Step 3 identified a statute or rule that is a point of decision, or a load-bearing case a party relies on.
- **Search widely, report narrowly.** The agent may search the corpus by topic, provision, case type, and date; that is how categories 4 and 5 are found. What it reports is capped: at most one authority per issue for category 4, two for category 5 (one each way), and two or three for categories 1–3 together. The test for 1–3 and 5 is "would a careful clerk flag this to the justice?" — controlling or closest, material, on the dispositive question. Reject cumulative or tangential hits.
- **MCP-grounded or it doesn't happen.** Every candidate must be **retrieved from the ndlaw MCP and actually read** (`search → read → cite`), never recalled from memory and then "verified." Searching the corpus by topic is not recall: the fabrication risk comes from proposing a cite from memory, not from reading what a search returns. This step is **MCP-only**: no web fallback. If the ndlaw MCP is absent, skip the step entirely and note the limitation.
- **Neutral presentation.** Supplemental authority is reported for what it holds. If it cuts against a party (including the party who would otherwise win), say so even-handedly; added authority is not advocacy.

**How to invoke:** Launch one subagent (Task tool, `subagent_type: general-purpose`), `description: "Supplemental ND authority lookup"`. **Copy the ndlaw tool signatures from the "Legal-Research MCP Servers" section into the prompt** (the subagent does not read this SKILL and needs the tool list) — but make clear this lookup is **MCP-only**: do not import the section's web fallback precedence here. Supply, per issue: the dispositive legal question; the standard of review each side asserts and the case each cites for it; the provision(s) that are points of decision, with the subsection; the load-bearing cases each side relies on; the case type (e.g., child support modification, post-conviction relief, administrative appeal); three or four sentences of the facts the issue turns on, with how the district court ruled; and the brief-derived citation list (so the subagent can exclude what the parties already cited).

**Prompt template:**

> **Supplemental Authority Lookup (bounded)**
>
> For each issue below, find ND authority the parties did **not** cite, limited strictly to these five categories. Use the ndlaw MCP **only**. You may search the corpus freely — by topic, provision, case type, and date — but every authority you report must be one you retrieved and read in this session; never propose a cite from memory, and do not fall back to web search. If the ndlaw MCP is unavailable, return "MCP unavailable — no supplemental lookup performed" and stop.
>
> 1. **Controlling ND precedent the parties missed** on the dispositive question. Start from authority already in the case — `get_citing_opinions(<lead case the party cites>)`, `more_like_this(<lead case>)` — then run `search_opinions` on the dispositive question in the Court's own vocabulary to catch a line of cases the parties' leads do not cite.
> 2. **Negative treatment of a relied-on case:** for each load-bearing case a party cites, `check_treatment(<cite>)` and `get_subsequent_history(<cite>)`. Report only adverse treatment (overruled/superseded/abrogated/limited/doubted).
> 3. **On-point ND construction of the statute/rule at issue:** `get_notes_of_decisions(<provision>, subsection="<the subsection in dispute>")`, falling back to `find_opinions_construing(<provision>)`; report ND opinions construing the same provision on the point in dispute.
> 4. **Most recent statement of the standard of review or governing test.** For each issue, find the Court's newest opinion stating the standard (or multi-part test) that governs it, in this case type. Use `search_opinions` or `search_faceted` with the standard's key phrase and `date_from` set three years back, newest first; `get_citing_opinions` on the case the parties cite for the standard, newest first, works too. Read the paragraph. Report it **only if** it is newer than every case the parties cite for that standard; say whether it restates the standard unchanged or adds, drops, or rewords a part, and quote the changed language. If the parties already cite the newest statement, say "current."
> 5. **Closest factual analog each way.** Using the facts supplied for the issue, find the ND opinion closest on its facts in which the Court upheld a ruling like this one, and the closest in which it did not. `get_notes_of_decisions` on the provision and subsection (ordered by weight, then by recency) and `search_faceted` with a `disposition` filter are the efficient routes. Read enough of each to confirm the facts and the holding. Report at most one each way, with the two or three facts that make it close and the one that best distinguishes it. If nothing is close, say "none close" — do not stretch.
>
> **Exclude** anything already in this brief-derived citation list: [insert citations.json cites]. **Report at most:** one authority per issue for category 4, two for category 5, and two or three for categories 1–3 together — only what a careful clerk would flag to the justice.
>
> **For each authority returned, give:** the issue it bears on; the citation; which category (1–5); the proposition it supports or the treatment it carries; a **pinpoint** (¶) you read (`get_pinpoint` / `verify_quotation`) confirming it; one line on **why it is material**; and confirmation it is **not** in the parties' briefs. If a category yields nothing material for an issue, say "none."
>
> **End with a search log:** for each issue and category, the tool calls you ran and how many results you read. A category reported as "none" with no search behind it is not a finding.
>
> Return a structured list grouped by issue. Do not draft memo prose.

**Use of the results in Step 4:** Incorporate each returned authority into the relevant issue's analysis, **tagged as the memo's addition** (in text or a parenthetical, e.g., "(not cited by the parties)"). A category 4 authority goes in the issue's standard-of-review paragraph beside the parties' cite; if it changes the standard's wording, state the current wording. Category 5 authorities go in the Analysis, each on the side it supports, with the distinguishing fact. These citations then flow through Step 7 (linking) and **trigger the mandatory Step 9 verification** (added authority must be verified with extra care). If Agent F returns nothing, the draft proceeds on the parties' authority alone — that is a normal outcome, not a failure.

**Degradation:** No ndlaw MCP → skip this step and note in the memo that supplemental-authority lookup was not run (corpus unavailable). Do not substitute open web search for the bounded corpus lookup.

### Step 3.7: Questions the Parties Did Not Raise (Agent H — synthesis subagent)

Everything before this step is built on the parties' framing: the issue list is the appellant's, the authorities are the briefs', and Agent F starts from both. A point no party raised cannot surface that way. In the November 2026 comparison with staff memos, the staff's best contributions were of exactly this kind: a procedural error in how the district court disposed of the case, a ground for affirmance the appellee never argued, and a governing provision of the same guideline that neither brief cited.

This step looks for those, in four bounded categories, and reports them **separately from the assessment of the arguments the parties made.**

**Launch condition:** always, in parallel with Agent F. With no ndlaw MCP, run categories (a) and (b) from the record alone and say that (c) and (d) were not run.

**The four categories:**

- **(a) What the governing procedure required.** Identify the procedural vehicle of the ruling under review (summary dismissal of a post-conviction application, denial of a Rule 60 motion, modification of child support or parenting time, an administrative appeal, a suppression ruling, and so on). Retrieve the statute or rule that governs that procedure and the ND cases stating what the district court must do and find. Check the order and the register of actions against them. Report any departure no party raised, and what the cases say about whether it is waived, harmless, or reversible without objection.
- **(b) Grounds for affirmance not argued.** A ground the record supports though the district court did not rely on it and the appellee does not brief it. Start with arguments made below and rejected or left unaddressed that were not renewed on appeal (Step 2.6 Part 2, and Agent C2's list of the order's grounds), then anything the order's own findings would support.
- **(c) Governing provisions not cited.** Read the sections and subsections around each provision in dispute — the rest of the section, the definitions, the neighboring sections of the chapter or guideline — and report any that these facts trigger and no brief cites.
- **(d) First-impression questions.** Only when no ND authority decides the interpretive question on which an issue turns. Report where the provision came from (a uniform act, a model code, another state's statute, a federal rule) and how the courts construing that source text have divided. This is the one place authority from other courts enters the memo on its own motion.

**Bounds:**

- **At most two points per issue,** and only ones a careful clerk would raise with the justice: a point that could change the result or the scope of the remand. A defect that changes nothing is not reported.
- **Jurisdiction is the exception to the cap.** A defect in subject-matter jurisdiction, appealability, or timeliness is always reported, in the memo proper, whether or not a party raised it.
- **Retrieved and read, never recalled.** ND authority comes from the ndlaw MCP. For category (d) only, other-court authority comes from the CourtListener MCP, with the opinion read at the cited page. No open web search.
- **Both sides of the point.** For each, state the best answer to it. The party it cuts against has not been heard.

**How to invoke:** one subagent (Task tool, `subagent_type: general-purpose`), `description: "Questions not raised by the parties"`. Copy the "Legal-Research MCP Servers" tool signatures into the prompt. Supply: the order(s) on appeal by exact filename, with Agent C2's enumerated grounds; the record index; the master issue list with the dispositive question and provision for each; the case type and procedural vehicle; Step 2.6's Part 2 (arguments raised below and absent on appeal); and the brief-derived citation list.

**Prompt template:**

> **Questions the Parties Did Not Raise (bounded)**
>
> The briefs frame this appeal. Your job is to find what they left out, in four categories only. Read the order(s) on appeal yourself: `[paths]`. Record index: `[path]`. Every authority you report must be one you retrieved and read in this session — ND authority from the ndlaw MCP; for category (d) only, other courts' opinions from the CourtListener MCP. Never cite from memory. No web search.
>
> **Case type and procedural vehicle:** [e.g., "post-conviction relief; summary dismissal after the State answered"]
>
> **Issues, with the dispositive question and provision for each:** [list]
>
> **The order's grounds (from the order analysis):** [Agent C2's enumerated grounds]
>
> **Arguments raised below and not renewed on appeal:** [Step 2.6 Part 2]
>
> **(a) Required procedure.** Retrieve the statute or rule governing this procedural vehicle (`lookup_authority`, with `as_of_date` set to the date of the ruling) and the ND cases stating what the district court must do before ruling and what it must find (`get_notes_of_decisions`, `search_opinions`). Compare the order and the register of actions against those requirements, step by step. Report each departure no party raised: what was required, what happened, the record pinpoint, and what the cases say about waiver, harmlessness, or reversal without objection.
>
> **(b) Unargued grounds for affirmance.** Identify any ground the record supports for upholding the ruling that the court did not rely on and the appellee does not brief. Check first the arguments raised below and not renewed. For each: the ground, the record support with a pinpoint, the authority, and the best answer to it.
>
> **(c) Uncited governing provisions.** For each provision in dispute, read the whole section and its neighbors in the chapter or guideline (`lookup_authority` on the section and on adjacent sections; `get_provision_xrefs`). Report any provision these facts trigger that no brief cites: its text, why it applies, and what it would change.
>
> **(d) First impression.** For each issue, say whether an ND opinion decides the dispositive interpretive question (`get_notes_of_decisions` on the provision and subsection). Only if none does: report the provision's source from its history and source notes (`get_authority_history`), then search the CourtListener MCP for opinions construing the source text or materially identical text in other jurisdictions. Report how those courts divide, with one or two representative opinions each way that you read at the cited page.
>
> **Limits:** at most two points per issue, and only points that could change the result or the scope of a remand. Report every defect in jurisdiction, appealability, or timeliness regardless of that limit. If a category yields nothing for an issue, say "none" and name what you searched.
>
> **For each point, give:** the issue; the category; the point in one sentence; the record pinpoint; the authority with the ¶ or page you read; the best answer to it; and whether any party touched it below or on appeal (with the pinpoint if so).
>
> Return a structured list grouped by issue. Do not assess which party should prevail and do not draft memo prose.

**Use of the results in Step 4:**

- Each point goes in a short paragraph at the end of the affected issue's Analysis, opening with the bold label **Not raised by the parties:**. State the point, its support, and the best answer to it.
- **It does not move the strength assessment or its confidence level.** The assessment is of the arguments as the parties presented them. State separately, in one sentence, how the point would bear on the issue if the Court reached it. A memo that rates an issue "close" on the strength of an argument no party made tells the reader the briefing is closer than it is.
- Say that the party the point cuts against has not addressed it, and add a question for oral argument that would let that party answer.
- A jurisdictional defect is not confined to that paragraph: it goes in BACKGROUND and ¶1 as well.
- Authority added here is added authority: tagged, linked in Step 7, and verified in the mandatory Step 9.
- If Agent H returns nothing, the memo says nothing. Do not write "no unraised issues were found."

**If Agent H fails or times out,** proceed without it and say in the Step 10 report that the step did not complete. It supplements the analysis; unlike the preservation trace, the memo is not wrong without it.

### Step 4: Generate the Memo

**Record citation hyperlinking:** All record citations in the markdown output must be hyperlinks to `record.ndcourts.gov`. Use the district court case number from metadata to construct URLs:

- `R45` → `[R45](https://record.ndcourts.gov/Case/{dc_docket}/45)`
- `R45:12` → `[R45:12](https://record.ndcourts.gov/Case/{dc_docket}/45#page=12)`
- `R45:12:¶15` → `[R45:12:¶15](https://record.ndcourts.gov/Case/{dc_docket}/45#page=12)`

When multiple record items appear together, hyperlink each separately:
`([R240](https://record.ndcourts.gov/Case/{dc_docket}/240); [R268](https://record.ndcourts.gov/Case/{dc_docket}/268))`

**Multiple district court cases (Rule 30(b)(1)):** When the appeal consolidates multiple district court cases, each record citation must identify which case the record item belongs to, using the mapping from Agent A's metadata. The URL must use that item's district court case number. On first reference, use the full district court case number; on subsequent references, use only the last four digits:
- First: `[00-0000-CV-00000 R55:22](https://record.ndcourts.gov/Case/00-0000-CV-00000/55#page=22)`
- Later: `[0000 R55:22](https://record.ndcourts.gov/Case/00-0000-CV-00000/55#page=22)`

**Paragraph symbol rule:** Never use "para." or "paras." anywhere in the memo — always use ¶ (singular) or ¶¶ (plural). In record citations, no space between ¶/¶¶ and the number (per N.D.R.App.P. 30): `¶3`, `¶¶7–14`. In case law citations, include a space (per Bluebook): `¶ 12`, `¶¶ 6–8`.

**Length target (soft):** Aim for an **8–12 page** memo (see `memo-format.md` for the page/word proxy). To reach it, **prune facts not necessary to understand and resolve the issues on appeal** — completeness of *reading* (the Essential-Documents Rule) does not mean completeness of *recounting*. Use judgment on analytical depth: simple cases stay short; genuinely complex or multi-issue cases warrant more. **A memo over 18 pages must be justified** by multiple issues or particularly complicated issues — if it runs long for any other reason, it is over-written; cut. Reading everything essential and then writing tight are the same discipline, not opposites.

**Different names for different people.** When a person and a company, or two people, share a name, never let one word stand for both. Choose a short form for each at first mention ("Harlan Smith"; "the Company") and keep to it, in the parties' arguments and the analysis alike. "Smith testified" and "Smith billed" must not leave the reader to work out which Smith.

**The same thing, not a similar thing.** Before setting one figure, date, or document against another, confirm that both concern the same building, project, period, or transaction. If they do not, say so or leave the comparison out.

**Proof of reading:** State the district court's procedural posture and **each ground of decision** from the order itself, with a pinpoint cite to the order (e.g., `R38:2–9`). If you cannot pinpoint-cite the order's grounds, you have not read it — return to Step 2.5. Attribute court findings to the court, not to a party.

Write the complete bench memo in markdown per `memo-format.md`:

1. **Header** — case number, case name, oral argument date (omit if unknown), "Claude First Draft"
2. **Quick Reference** — 4-8 key documents with record citations (from Agent A) — every one of which was read per Step 2.5
3. **Opening [¶1]** — summarize the case and identify all issues. If `strength_mode` (default), summarize each issue's strength assessment with its confidence level, by part where the parts differ, and how the issues depend on one another (state no recommended disposition). Otherwise, state the key tension or question the case presents.
4. **BACKGROUND** — factual and procedural history with record citations for every assertion. Include the district court's grounds of decision with pinpoint cites to the order; prune facts not needed to resolve the issues. Where a **whole claim or theory was litigated below and abandoned on appeal** (Step 2.6 Part 2) — one with no issue section to live in — note it here in a sentence, with the pinpoint where it was raised. Include a short **appellate procedural history** from the Step 0.5 docket sweep when it matters: record-constraining orders (with their motion/response/order cites), oral-argument waiver, superseded briefs an operative brief relies on, party nonappearance. Cite docket-only entries as "(Sup. Ct. Dkt., {date})" and swept documents by their docket entry. If the sweep was skipped, the one-line disclosure goes here. **Name what was not available:** one sentence listing the record items that were not in the materials and could bear on an issue, who cites them, and which issue they touch ("The trial videos, Exhibits 64–66, were not in the materials; both sides cite them on Issue IV"). Omit it if nothing is missing.
4.5. **PENDING MOTIONS (conditional section)** — If Step 0.5 bucket 2 found any motion the docket reflects no ruling on, add a short section (after BACKGROUND, before Issue I) listing each pending motion: movant, relief sought, response if any, and one line on how it interacts with the merits. State plainly that **the Court will need to resolve each of these with the merits** — a motion to strike, a motion for judicial notice, a motion to dismiss the appeal, a motion to supplement the record, or any other undecided motion. This is procedural housekeeping, not a disposition: describe what each motion asks and what turns on it; do not recommend how to rule. Omit the section entirely if nothing is pending.
5. **Issue sections** — Roman numerals (I., II., III.), each with:
   - Preservation, sourced to the Step 2.6 trace with a pinpoint to the district court filing or transcript page — never to a brief page
   - Any **argument raised below but abandoned on appeal** bearing on this issue (Step 2.6 Part 2), stated in a sentence at or just before the standard of review. It belongs there because it goes to the scope of review — what the appellant has and has not brought before the Court, and whether an unchallenged ground of the district court's decision still stands
   - Standard of review with case authority
   - Appellant's arguments with citations
   - Appellee's arguments with citations
   - Sub-arguments (A, B, C) as needed
   - Analysis and assessment — tracking the court's actual grounds; where a threshold ground is dispositive, you may note that alternative grounds need not be reached rather than developing each at equal length
   - Any **supplemental authority from Step 3.6 (Agent F)** bearing on the issue, woven into the analysis and **tagged as the memo's addition** ("(not cited by the parties)") — a newer statement of the standard beside the parties' cite in the standard-of-review paragraph; the closest analog each way in the Analysis
   - Any **point from Step 3.7 (Agent H)**, in a closing paragraph labeled **Not raised by the parties:**, kept apart from the strength assessment
6. **CONCLUSION** — If `strength_mode` (default), restate each issue's strength assessment with its confidence level and the qualifications that bear on it, followed by any suggested questions for oral argument on close issues. Otherwise, summarize the key analytical considerations for each issue without assessing which side is stronger. If any pending motions were listed (item 4.5), restate in one sentence that they await resolution with the merits. If the docket shows oral argument was waived, present any suggested questions conditionally ("if argument is ordered").

### Step 5: Self-Review

Review the memo against this checklist before presenting:

- [ ] **Every order and judgment on appeal was read in full** and is pinpoint-cited; its grounds of decision are stated from the order itself, not the briefs (Essential-Documents Rule / Step 2.5)
- [ ] **Every Quick Reference / key / highly-relevant document was actually read** — none is characterized solely from a party's brief; any genuinely-absent one is explicitly flagged
- [ ] **Nothing on the must-read list went unread,** and the memo nowhere says that a document in the folder was not checked
- [ ] **No [verify] or [review] mark in the body:** the point was settled from the source, or stated as an open question in words
- [ ] **Parts of an issue or award that stand on different footing have separate confidence levels,** and ¶1 and the CONCLUSION say how the issues depend on one another
- [ ] **No hedging about the district court's reasoning** ("appears to," "seems," "evidently") — any such phrase is resolved by reading the order, or flagged as a true record gap
- [ ] **Every preservation conclusion cites a district court filing or transcript page — never a brief page.** Search the draft for "the brief identifies no," "the brief does not cite," "the brief is silent," and any other sentence whose subject is a brief where the reader needs a record fact; each must be converted to a record-based statement or replaced with an explicit statement that the filings were searched (naming them) or were not available
- [ ] **No issue is characterized as unpreserved, waived, or first raised on appeal** except in one of the three permitted forms (searched-and-absent naming the filings searched / record-incomplete naming what is missing / preserved with a pinpoint)
- [ ] **Arguments raised below but abandoned on appeal (Step 2.6 Part 2) are reported** — at or just before the affected issue's standard of review, or in BACKGROUND if issue-wide — or the trace returned none
- [ ] **If `preservation_trace: unavailable`:** the memo says so in each affected issue, presents the parties' preservation positions as assertions rather than findings, analyzes every issue's merits in full, and caps preservation-dependent confidence at moderate
- [ ] **Length is appropriate:** ~8–12 pages typical; facts not needed to resolve the issues are pruned; not over 18 pages (about 5,900 words) without the **Length.** line described in Step 6.55
- [ ] **Record items that were not in the materials and bear on an issue are named in BACKGROUND**
- [ ] **No name stands for both a person and a company,** or for two people
- [ ] All issues from Step 2 are addressed
- [ ] Paragraph numbering [¶1], [¶2], etc. is sequential throughout
- [ ] Every fact in BACKGROUND has a record citation
- [ ] Each issue section has a standard of review with case authority
- [ ] **Any supplemental authority added beyond the briefs (Steps 3.6 and 3.7) is tagged as the memo's addition, presented neutrally, and verified via the mandatory Step 9** — or none was added
- [ ] **Each standard of review cites the Court's most recent statement of it** where Step 3.6 found one newer than the parties' authority
- [ ] **Every point from Step 3.7 sits under "Not raised by the parties:"**, states the best answer to it, and does not move any strength assessment or confidence level; a jurisdictional defect is also in BACKGROUND and ¶1 — or Step 3.7 returned none
- [ ] **Every concession the memo relies on is quoted from the brief with its page**, and was read in context, not taken from an agent's label
- [ ] Both sides' arguments are fairly presented with citations
- [ ] Disputed facts are noted inline in BACKGROUND with both versions and cites
- [ ] Preservation is addressed for each issue (or noted as not at issue), grounded in the Step 2.6 trace
- [ ] Each issue analysis identifies the strongest argument for and against the district court
- [ ] Exhibit table included if ≥ 2 contested exhibits
- [ ] Writ terminology used correctly if writ proceeding
- [ ] **No recommended disposition in any mode** — the memo never states or implies that the ruling should be affirmed, reversed, or remanded, or that the Court should rule a particular way.
- [ ] If `strength_mode` (default): each issue's strength assessment appears in ¶1 and CONCLUSION, stated with an explicit confidence level (high / moderate / low) and the qualifications that bear on it.
- [ ] If `strength_mode` with close questions: suggested oral argument questions appear in CONCLUSION
- [ ] If neutral mode (`strength_mode` disabled): memo does NOT assess which side is stronger; analysis ends with both sides' positions
- [ ] No placeholder brackets like [Date], [page], [County]
- [ ] Every citation is verified (exists and supports the proposition); any authority not cited by the parties is verified with extra care and flagged as the memo's addition
- [ ] Citation formats are correct (see style-spec.md)
- [ ] Record citations include pinpoint pages where available
- [ ] If Agent D ran: its Lookup Methods Summary is reported to the user (and carried into the Step 9 appendix when verification runs), with any ND web fallback explained
- [ ] **Supreme Court docket swept (Step 0.5) or its absence disclosed** — the memo reflects the register, not just the working-directory documents; if the sweep was skipped, BACKGROUND says so in one line
- [ ] **No analysis relies on material a Supreme Court order excludes without flagging the exclusion** — every record-constraining order from the sweep is stated, and preservation/merits conclusions rest on non-excluded sources or are expressly qualified
- [ ] **Every motion the docket reflects no ruling on is listed as pending for resolution with the merits** (Step 4 item 4.5) — motions to strike, for judicial notice, to dismiss, to supplement, or any other undecided motion — or the memo has no pending-motions section because none is pending

Fix any issues found before presenting the memo to the user.

### Step 6: Write Output

Write the memo to a file in the current working directory:

- Default filename: `{case_number}_memo.md` (e.g., `20990001_memo.md`)
- If the user specifies a different output path, use that

When presenting the finished memo to the user, include Agent D's **Lookup Methods Summary** line (and its ND web-fallback note) in your reply, so the user can see whether ND opinions were verified against the ndlaw MCP or pulled from the web — even when Step 9 verification is not run (the brief-only case, where it remains optional). If Agent D did not run (no case citations), omit it.

### Step 6.5: jetredline Audit (Default On)

Audit the finished markdown memo with the jetredline skill, then feed its findings back into the draft. This catches prose, consistency, jurisdictional, fact, and argument-coverage issues before the memo is finalized.

**Activation:** Run by default. **Opt out** only if the user's request contains "skip audit," "no audit," or "without audit" — then run the checker (Step 6.55, item 5) and go to Step 7.

**Prerequisite:** jetredline must be installed at `~/.claude/skills/jetredline/SKILL.md`. If it is not, skip this step and Step 6.6 silently, run the checker (Step 6.55, item 5), and proceed to Step 7.

**Why a separate skill:** jetredline owns the style, consistency, and analytical-rigor rules; invoking it (rather than reimplementing them) means jetmemo inherits its future improvements. **Citation verification is deliberately excluded** — jetmemo's Step 9 is the citation authority, so the audit skips jetredline's Pass 3A/3B to avoid duplicate work.

**Invoke four subagents at once** (Task tool, `subagent_type: general-purpose`). One reader asked to check everything samples; four with one job each do not. Each gets the first block below, then its own job:

> Audit one aspect of this bench memo. You did not write it, and nobody has told you it is right.
>
> - Memo (markdown): `{case_number}_memo.md`. Read it in full first.
> - Read `~/.claude/skills/jetredline/references/audit-mode.md`: it sets the rules and the form of the results. You are a caller-spawned audit in that mode, running only the passes named below. **Do not open jetredline's `SKILL.md`** (it is long, and its choices are made here) unless a file named below is missing.
> - Pass files are in `~/.claude/skills/jetredline/references/pass-instructions/`. Where one speaks of a temp folder or a results file, ignore it and return your results to me. Write no files and change nothing.
> - Passes 3A and 3B (citation format and verification) and readability metrics are **not** part of this audit.
> - Briefs and record: `[brief/record .pdf paths]`. **Text already exists** in the `.txt` beside each; do not re-run pdftotext. Each page opens with a `[[page N]]` line (N = PDF page): check record pinpoints against those markers, and brief pinpoints against the page number printed on the page. `[the **Viewing a page** note]`
> - Do not read my working files (agent results, manifest, drafts). The audit rests on the briefs and record.

| Agent | Passes | Job |
| --- | --- | --- |
| **Audit: law and style** | 1, 2, 3C, 5 | `pass1-jurisdiction.md` (memo variant), `pass2-style.md`, `pass5-rigor.md`. Does each assessment follow from its reasons? Do ¶1, the issue, and the CONCLUSION agree on it and on the confidence? Does each side get its best argument? Returns the ```json `edits[]` block (at most 40, preserving link syntax and never editing a URL), then Jurisdiction, Analytical Rigor, Negative Treatment, and Style Notes |
| **Audit: facts, first half** | 4 | `pass4-factcheck.md`, on the opening, BACKGROUND, and the first half of the issues |
| **Audit: facts, second half** | 4 | `pass4-factcheck.md`, on the remaining issues and the CONCLUSION |
| **Audit: brief coverage** | 6 | `pass6-brief-matching.md`, all briefs. Also check every statement that a party concedes, does not dispute, or does not address something |

Add to both fact prompts:

> For every figure, date, or document the memo sets against another, confirm that both concern the **same** building, project, period, or transaction; a comparison across two of them is a failed claim even if each figure is right.
>
> Check **every** statement about what the district court found, held, or said, every quotation from the record, every date and amount, and every concession, against the page cited. Read around the passage to see whether it was cut short: the hedge, the condition, the next sentence, the other witness. Then ask what the memo leaves out: a finding or testimony on the same pages that cuts against what the memo says. Return `### Fact-Check` with the claims that fail or are only partly supported and what the source says, those that change an issue first, and a line with how many you checked and how many passed.

Wait for all four. If one fails or times out, say in the audit summary which part did not complete, and go on with the rest; **never block delivery on the audit.**

**Process the results:**

1. **Auto-apply mechanical edits.** For each entry in the `edits[]` block where `type == "replace"` **and** `source_pass == "style"`, apply the change to the markdown by exact `old` → `new` replacement.
   - If `old` is not found, or matches more than one location, **do not apply** — add it to a "Could not auto-apply (review manually)" list.
   - Apply only these style edits without judgment. Everything else goes through Step 6.55 or 6.6.
2. **Sort the rest.** Fact-Check, Jurisdiction, and Analytical Rigor findings go to Step 6.55. The **Brief Coverage** table goes to Step 6.6. Negative Treatment goes in the audit summary, and any flagged case the memo relies on is checked now with `check_treatment`.

### Step 6.55: Correct the Memo

An error the audit found and the memo still contains is worse than one nobody found. Do this whether or not the audit ran in full.

1. **For each finding, open the source page and decide.** The auditor can be wrong. Never correct the memo on an auditor's word alone, and never reject a finding on your memory of the record.
2. **Fix what the source shows is wrong, everywhere the memo says it:** ¶1, BACKGROUND, the issue, the CONCLUSION, and any table.
3. **Follow the correction into the reasoning.** If an assessment or its confidence rested on the wrong fact, or on the absence of the omitted one, work the assessment out again. Do not leave the old assessment standing on a new fact.
4. **Leave judgment calls to the user.** A finding you reject, or one that turns on a matter of opinion, goes in the audit summary with your reason in a sentence.
5. **Run the checker,** from the case folder, and settle what it reports:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/check_memo.py" {case_number}_memo.md
   ```

   `unfinished`: the memo says something was not checked, or carries a flag; open the source and settle it. `malformed`: a record cite whose ¶ has no number; give the page alone. `not-found`, `near`, `wrong-page`, `wrong-item`: the quoted words are not on the cited page; compare them with the page itself, since a scan's text can be wrong where the memo is right. A question the memo suggests for argument is in quotation marks but quotes nobody; ignore it. If the briefs are not recognized by file name, brief quotations show as `not-found`; check those by hand.
6. **Bring it back to length.** Corrections add words. The checker prints the word count and reports `long` above about 18 pages. Cut in this order: anything said both in BACKGROUND and in an issue; facts no assessment uses; authorities beyond the best one or two for a point; a point under "Not raised by the parties" that could not change the result; a weak argument's detail, down to a sentence. Never cut a correction, a side's best argument, or the caveat that makes a statement true. Reread each paragraph you cut against its source.

   If four or more issues, or an unusual record, truly need more than 18 pages, add one line just above the provenance footer: `> **Length.** This memo runs about N pages because ...`. The reason names the issues that need the room. "The corrections added material" is not a reason.

Do not run the audit again on the corrected memo.

### Step 6.6: Brief-Gap Remediation

Process the **Brief Coverage** table from the audit (Pass 6) to fill genuinely-omitted arguments before finalizing. This is the audit's highest-value feedback: an argument jetmemo never addressed will not surface in its own Step 5 self-review, because jetmemo builds its issue list from the appellant's framing.

1. **Select gaps.** Take every row marked `Addressed = No` or `Partial`. Then **filter out** rows that are correct omissions — do **not** draft fill-ins for an argument that:
   - was **waived or not preserved** — but **only when the Step 2.6 trace returned `SEARCHED-NOT-FOUND` for it.** If the trace is unavailable, or returned `RECORD-INCOMPLETE`, or the non-preservation belief rests on the briefs, **do not apply this filter** — draft the fill-in. Otherwise a false non-preservation finding suppresses the very gap jetredline's Pass 6 exists to catch, and the backstop is disabled by the error it was placed there to catch;
   - is **mooted** by the disposition of another issue;
   - is **already treated under a different heading** (scan the memo — the brief-matcher can flag a consolidated sub-argument as missing; that is a false positive).
   
   Classify the survivors: `No` → **add**; `Partial` → **deepen**.

2. **Draft each fill-in.** Use the appellant/appellee analysis already in context (Agents A/B) first. If the argument's substance is not fully captured there, spawn a focused subagent to read **only** the cited brief span (the page range in the `Brief Source` column, from the existing `.txt`) and return a drafted section. Draft in the memo's format and voice — standard of review, the party's argument, the opposing response, and analysis — with record and authority citations like the rest of the memo.

3. **Insert** each fill-in under the correct issue heading (or as a new sub-point A/B/C), or deepen the existing partial treatment in place.

4. **Do not re-audit** the additions (avoids regress), but run `check_memo.py` once more on their quotations. Their new citations are verified downstream — Step 7 links them and Step 9 verifies them.

### Step 6.7: Reconcile Paragraph Numbering

After Steps 6.5–6.6, the auto-applied edits, corrections, and any fill-ins may have shifted content. Re-sequence the `[¶N]` markers so numbering is sequential and contiguous throughout the memo. Do this last, immediately before Step 7. Confirm no `[¶N]` is duplicated or skipped.

**Audit summary — present to the user** (after Step 9, with the finished memo):

```
## Memo Audit (jetredline)

- Auto-applied: N style/grammar edits
- Corrected: [each factual or reasoning correction, with its ¶ and source page; and any assessment or confidence level that changed; or "none"]
- Arguments filled in: [for each — "Added: {party}'s {argument}, br. pp. X–Y" or "Deepened: …"; or "none"]
- For your review: [findings you rejected or left to the user's judgment, each with the reason; Negative Treatment; anything `check_memo.py` still reports]
- Could not auto-apply: [list, or "none"]
```

Each filled-in argument must be listed prominently here so it is clearly a second-pass addition open to your scrutiny, not original drafting.

### Step 7: Link Authority Citations

Hyperlink citations to authority in the memo markdown. This converts bare citation text (e.g., `2024 ND 156`) into markdown links (e.g., `[2024 ND 156](url)`), so they become clickable in the docx output.

**Build a memo-derived citation list first**, then merge with the brief-derived `citations.json` from Step 1, and run `link_citations.py` against the merged file. The memo-derived list catches forms that appear in the memo but not verbatim in the briefs (e.g., `N.D.R.Civ.P. 52` cleanly parsed, vs. a multi-line jetcite artifact from the brief).

```bash
# Generate memo-derived citation list
$VENV_PYTHON "${CLAUDE_SKILL_DIR}/scripts/verify_citations.py" --file {memo_file} --json > memo_citations.json

# Merge brief + memo citations (de-dup by cite_text, prefer entries with URLs)
python3 -c "
import json
brief = json.load(open('citations.json'))
memo = json.load(open('memo_citations.json'))
merged = {}
for e in brief + memo:
    t = e.get('cite_text','').strip()
    u = e.get('url')
    if t and u and t not in merged:
        merged[t] = e
json.dump(list(merged.values()), open('merged_citations.json','w'), indent=2)
"

# Link with the enriched set. The third argument is the memo's own scan: it
# is what lets each Id. be linked to its own antecedent.
$VENV_PYTHON "${CLAUDE_SKILL_DIR}/scripts/link_citations.py" {memo_file} merged_citations.json memo_citations.json
```

**`Id.` citations.** `Id.` names no authority of its own, so it is never linked from the merged text map (an `Id.` in a brief says nothing about an `Id.` in the memo). Each `Id.` jetcite resolved in the memo's own scan is linked at its own offset instead, with only the `Id.` token inside the link. The script prints to stderr every `Id.` it declined to link and why: unresolved antecedent, an intervening brief/record/transcript cite (an `Id.` to a brief is itself improper — see `nd-citation-style.md`), or a `¶` pin whose antecedent is not a paragraph-numbered opinion. **Relay that list in the Step 10 report** — each entry is a citation to check, not noise. `memo_citations.json` must be the scan of the memo *as it stands when the linker runs*; rescan if the memo was edited in between.

`link_citations.py` (version ≥ 2) automatically derives short-form aliases:
- Any linked `N.D.R.{Set}.P. {N}` registers `Rule {N}` as an alias (skipped if ambiguous across rule sets).
- Any linked `N.D.C.C. § {S}` registers `§ {S}` and `Section {S}` as aliases.

Subsection references (e.g., `Rule 9(a)(3)`, `§ 27-19.1-01(5)`) are linked at the parent rule/section — the subsection is left as plain text following the link.

Citations already inside markdown links are left untouched. If `citations.json` does not exist (e.g., citation extraction was skipped), skip this step.

**Link destination.** Links go to the official sites (ndcourts.gov, ndlegis.gov) by default. With `JETCITE_PREFER=ndlaw` in the environment, ND opinions, court rules, N.D.C.C., and N.D.A.C. citations link to `https://ndlaw.org/cite/{citation}` instead, which opens at the pinpoint (`¶ 17`, a reporter page, a rule subdivision); each ndlaw.org page links to its official source. The variable must be the same for every `verify_citations.py` run whose output feeds the linker. It changes only the links: the `url` field each entry carries stays the official, fetchable source, so never `WebFetch` an ndlaw.org link — use the ndlaw MCP for ND text.

### Step 8: Generate Word Document

Convert the markdown memo to a formatted .docx file matching the Court's bench memo template (QTPalatine 13pt, justified, 1.2 line spacing):

```bash
$VENV_PYTHON "${CLAUDE_SKILL_DIR}/scripts/memo_to_docx.py" {memo_file}
```

This produces `{case_number}_memo.docx` alongside the markdown file. The docx uses the same styles as the Court's bench memos: Title, Address Block (with tab-aligned metadata), Heading 1 (centered section heads), Heading 2 (issue headings), Heading 3 (sub-arguments), and Main Body Text. Page numbers appear in the footer.

`python-docx` comes from the skill venv (Step 0, **Python environment**). If the script reports it missing, re-run `bootstrap_env.py` rather than installing it system-wide.

> **Regenerate after later edits.** Steps 9 (verification append) and 10 (provenance footer) modify the markdown after this point. Re-run `memo_to_docx.py` as the **final** action so the `.docx` reflects them — Step 10 does this for you.

### Step 9: Citation Verification (Mandatory if the memo adds non-brief authority; otherwise optional)

**When this step is required:** If the memo cites **any** authority that does **not** appear in the parties' briefs (a case, statute, rule, or constitutional provision the memo added — see the verification rule in Important Rules), this step is **mandatory**, not optional. The relaxed citation rule permits adding missed authority only on the condition that it is verified "with extra care," and this is where that verification happens. If the memo cites only authority drawn from the briefs, run this step when the user requests verification or when you want to flag potential issues.

To decide which case you are in, diff the memo's citations against the brief-derived `citations.json` from Step 1: any cite in the memo but not in the briefs is **added authority** and triggers mandatory verification (and must be tagged as the memo's addition per the Important Rules).

Run the citation checker on the finished memo:

```bash
$VENV_PYTHON "${CLAUDE_SKILL_DIR}/scripts/verify_citations.py" --file {memo_file}
```

The human-readable output shows total citations found, how many resolve to a source URL and how many do not, grouped by type.

For JSON output (to inspect individual citations), add `--json`.

**Verify added authority with extra care.** For each added (non-brief) citation, confirm via the ndlaw MCP, the CourtListener MCP, or another authoritative source that the authority exists **and** supports the proposition it is cited for — `verify_citation` / `verify_quotation` / `get_pinpoint` for ND cases (see the Legal-Research MCP Servers section). A bare resolve by `verify_citations.py` (which only checks that a URL can be formed) is **not** sufficient for added authority. If an added citation cannot be confirmed to exist and support its proposition, remove it from the memo — do not ship it flagged-but-unverified.

After verification, append a summary to the memo. Carry the **Lookup Methods Summary** from Agent D (section A) into this appendix verbatim, so the finished memo shows whether ND opinions were checked against the ndlaw MCP rather than pulled from the web:

```
## CITATION VERIFICATION

Verified: X | Unverified: Y | Skipped: Z

Lookup methods (case law) — ndlaw MCP: N | CourtListener MCP: N | web: N | not found: N
ND web-fallback: [Agent D's note — "All ND cites via MCP," or the list of ND cites resolved on the web and why]

### Added Authority (not cited by the parties)
- [list each citation the memo added beyond the briefs, with its verification status and source — or "None: all authority drawn from the parties' briefs"]

### Unverified Citations
- [list any citations that could not be confirmed]
```

To group a list in this appendix (by party, or cases apart from statutes), label each group with a `####` heading (`#### Cases`, `#### {Party}`), not a bold-only line. `memo_to_docx.py` renders `####` as a bold, unnumbered label.

The script's own URL/unresolved counts describe URL *resolution* and are separate from the Lookup Methods tally, which reflects where Agent D actually retrieved each opinion (MCP or web). Record citations (R##) reference the appellate record and are not checked by the script.

### Step 10: Stamp Provenance Footer (final step)

Stamp a provenance footer onto the finished memo so the report carries a reproducibility record — which Claude model and which jetmemo version generated it, and on what date — for later validation and comparison as the model and the skill change over time. Run this **last**, after any Step 9 verification append, then regenerate the `.docx` so the footer appears in both files:

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/provenance.py" --file {memo_file} --subagents
python3 "${CLAUDE_SKILL_DIR}/scripts/md_tidy.py" {memo_file}
$VENV_PYTHON "${CLAUDE_SKILL_DIR}/scripts/memo_to_docx.py" {memo_file}
```

`md_tidy.py` inserts the blank lines Markdown needs before and after headings, lists, tables, and code fences. Without them pandoc (and anything built on its Markdown reader) renders a list that follows a paragraph line as one run-on paragraph, and markdownlint flags MD022/MD031/MD032/MD058. It changes only blank lines, skips code fences and front matter, and is idempotent. Run it on any other Markdown file this skill writes for the user, too.

The footer reads, e.g.: *Report generated by Claude Opus 4.8 (claude-opus-4-8) using jetmemo v3.7.0 on 2026-06-05. AI-generated first draft for internal use; verify all citations and findings before relying.*

`--subagents` adds a table of the delegated analysis agents below that line — the model each ran on and what it consumed:

| Agent | Model | Tokens | Tools | Time |
|---|---|---|---|---|
| Issue 1 — standard of review | claude-opus-5[1m] | 88.4k | 21 | 3m 12s |
| Record chronology | claude-opus-5[1m] | 64.9k | 14 | 2m 05s |

- Rows are labelled from each agent's `description`, so **give every delegated agent a short, specific description** ("Issue 2 preservation analysis", not "analysis"). Only numbers, the model ID, and that description cross into the report; no prompt or result text does.
- **Tokens is a single total per agent.** Background subagents — the default — report completion through a `<task-notification>` carrying one `subagent_tokens` figure with no input/output/cache breakdown, so a wider schema cannot be filled. Synchronous agents still emit the older self-contained record, which the script also reads; those rows show `—` for Model, which that record omits.
- The table is **omitted** whenever nothing was delegated or the transcript can't be read — the transcript is an undocumented internal format, so a missing table is expected behavior, never an error to chase. Do **not** hand-write it from your own recollection of the agents.
- **Model, version, and date are all sourced deterministically by the script** — version from this skill's `SKILL.md` frontmatter (then a `VERSION` file), date from the system clock, and the model from this session's transcript, the same place the agent rows above come from. Do not hand-type any of them.
- **Do not pass `--model`.** Your own recollection of which model you are is exactly the self-report a validation record must not rest on. If the script exits 2 because no transcript is readable, then and only then re-run it with `--model "<friendly name> (<exact id>)"` using the id Step 0.0 resolved.
- The stamp is **idempotent**: re-running replaces the existing footer rather than appending a duplicate, so it is safe to run on every regeneration.

---

## Token Efficiency

These strategies make it affordable to read the **whole essential set** thoroughly — they are not a budget to be protected by skipping documents. The Essential-Documents Rule overrides every row below: orders, judgments, and key documents are read in full no matter the cost, and the "fallback" of a visual read on a scanned PDF is **mandatory** for an essential document, not optional. Efficiency buys thoroughness; it never substitutes for it.

| Content           | Strategy                                  | Rationale                            |
| ----------------- | ----------------------------------------- | ------------------------------------ |
| Briefs (30-50pp)  | `extract_text.py` -> `.txt`, agent reads text | ~50% token savings vs multimodal PDF |
| Large record PDFs | `splitmarks` first, then extract per-file | Agents load only relevant documents  |
| District court filings | Read the record index first, then only the filings that could bear on an issue | The index bounds the search; filings are short relative to briefs |
| Long transcripts | Agent C3 indexes where law was argued; Agent G reads only those ranges | One pass locates, one pass reads — neither reads it whole for the other's purpose |
| Scanned pages     | Agent renders the page to PNG and Reads it (**Viewing a page**, Step 0) | Only the flagged pages, not the whole PDF |
| ND opinions       | Agent reads through the ndlaw MCP (`get_pinpoint`, `get_opinion_text`) | Paragraph-addressable; loads only what is cited |
| N.D.C.C. / N.D.A.C. | `lookup_authority` via the ndlaw MCP, web fallback | One provision per call; dated version on request |
| Court Rules        | `lookup_authority` via the ndlaw MCP, web fallback | One rule per call; dated version on request |
| Reference files   | Orchestrator reads directly               | Small, needed for synthesis          |

## Fallback Handling

- If a subagent fails or times out: orchestrator reads the document directly in main context and performs that analysis step itself
- If `extract_text.py` exits with code 1 for a PDF (all extractors produced poor quality): mark `needs_visual_read` and pass the PDF path to the subagent with the **Viewing a page** note (Step 0) and explicit instructions to view its pages
- If `splitmarks` finds no bookmarks: document stays intact, processed as-is
- If `splitmarks` output still contains large multi-item files: process as-is, but note in the manifest that granular splitting was not possible
- If >50% of documents fail text extraction: abandon parallel approach, fall back to viewing the pages in sequence
- **Never** let any fallback drop an essential document (order, judgment, key document, or a `dc-filing` bearing on preservation). A scanned or unsplittable essential document is read visually, not skipped; a missing one is escalated to the user (Step 2.5), not inferred from the briefs.
- If **Agent G (Step 2.6) fails or times out**, run the trace in main context — do not proceed without one. A failed trace is not the same as an unavailable one: `preservation_trace: unavailable` is reserved for the case where the district court filings genuinely are not in the materials, and it carries memo-visible disclosure and a confidence cap. Never set it to route around an agent failure.

## Important Rules

- **Read the essential documents — never guess them.** Every order, judgment, and key/highly-relevant document is read in full before analysis, regardless of length, scan quality, or token cost (see the Essential-Documents Rule and Step 2.5). Never infer an order's grounds or reasoning from the briefs; never hedge ("appears to," "seems") around a document you could read.
- **Preservation is a record fact, never a brief fact.** Never conclude that an issue was unpreserved, waived, or first raised on appeal from the appellate briefs. A brief's failure to cite where an argument was raised is evidence about the brief, not the record — the filing may exist and simply be uncited. Search the district court filings (Step 2.6) and cite what you find, or state that you searched and name what you searched, or state that the record is incomplete. The appellant bears the burden of establishing preservation and of providing an adequate record, so a searched-and-absent finding may be resolved against the appellant — but only after the search.
- **Write tight.** Read everything essential, then recount only what the issues require. ~8–12 pages is typical; prune unnecessary facts; over 18 pages must be justified by multiple or particularly complex issues.
- **Never fabricate citations; verify every citation.** Cite a case, statute, or rule only after confirming it exists and says what it is cited for — via the ndlaw MCP, the CourtListener MCP, or another authoritative source. This is an anti-fabrication and verification rule, **not** a briefs-only rule. The memo may and often should cite relevant authority the parties did not cite: identifying on-point cases, statutes, or rules the parties missed is part of assisting the Court in applying the correct law consistent with its own precedent, regardless of what the parties briefed. When citing authority neither party cited, verify it with extra care and make clear (in text or a parenthetical) that it was not cited by the parties, so the reader knows it is the memo's addition.
- **Assess the arguments the parties made; report the rest separately.** A point no party raised (Step 3.7) goes under its own label with the best answer to it, and never raises or lowers a strength assessment. The party it cuts against has not been heard on it.
- **Never use placeholder brackets** like [Date], [page], [County]. If information is unavailable, omit it or write "not specified in the record."
- **Be neutral; never recommend a disposition.** Present both sides fairly before offering analysis. The memo never states or implies a recommended disposition (no affirm/reverse/remand recommendation; never that the Court should rule a particular way) in any mode. In `strength_mode` (default), it may assess which side has the stronger argument and how well each position fits the text, precedent, and established interpretive principles — always with explicit qualifications, hedging, and confidence levels, and always leaving the disposition to the Court. In neutral mode it presents the strongest arguments for each position and leaves the assessment to the reader.
- **Record citations are mandatory** for every factual assertion in BACKGROUND.
- **Use "the Court"** when referring to the ND Supreme Court; **"the district court"** for the lower court.
- **Audit feedback is graded, not blindly applied** (Steps 6.5–6.6). Auto-apply only the audit's mechanical style edits. Substantive concerns are surfaced for the user. Any argument the audit prompts you to fill in must be drafted only when it is genuinely omitted (not waived, mooted, or already covered) and must be **flagged prominently** in the audit summary as a second-pass addition.

## Writ Proceedings

When the case is a writ proceeding (petition for supervisory writ, habeas corpus, etc.):

- Use **petitioner/respondent** instead of appellant/appellee
- Agent A reads the petition; Agent B reads the response
- The opening paragraph should identify the type of writ and the relief sought
- Add a **threshold section** before the merits issues: whether the Court should exercise its supervisory jurisdiction (for supervisory writs) or whether the petition states a prima facie case (for habeas). This is Issue I in the memo.
- The "district court ruling" framing becomes "the ruling or action the petitioner seeks to challenge"
- Standard of review may differ — writs often involve questions of jurisdiction or authority, reviewed de novo
