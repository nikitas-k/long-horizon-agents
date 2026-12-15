# Long-horizon, multi-agent evidence runs: architecture, audit gates and failure modes

> **TL;DR / Key findings**
>
> - **What ran:** four parallel workers on one public-source evidence review: 72 worker-minutes in 20.3 minutes of wall-clock (about 3.6x), at roughly 100 to 135 tool operations per worker (self-reported by three of four).
> - **What broke:** 2 of 12 spot-checked claim groups were wrong: a date one day off, and an attribution stronger than its source. No verbatim-quote or numeric group failed. The sample is small, so this shows where errors cluster, not a rate.
> - **What was built:** deterministic gates `G0` to `G6` in `ledger_check.py` (schema, SHA-256 snapshot pinning, verbatim quote, number, date, conflict and inference-basis checks), running in 0.8 s. They were built after the run and executed only on fictional data. The real run had manual spot-checks only.
> - **Takeaway:** move state and verification into code, and reserve human review for the one thing code cannot check: whether a genuine quote supports the claim, which in the run meant attribution. This is a design conclusion from one run, not a validated result.

Engineering notes from one 20-minute, four-worker research run, de-identified. The subject matter, organisations, people and deliverables are removed on purpose; what remains is the workload shape, the control structure and what went wrong.

**Status: one run (n=1).** Three labels are used throughout:

| Label | Meaning |
|---|---|
| **[Observed]** | Happened in the run. Counts marked *self-reported* came from the workers' own reports, not an audit of tool logs. |
| **[Specified]** | Designed after the run to close an observed failure. Not validated at scale. |
| **[Executed on toy data]** | Code in this folder. Run only against the fictional data in `examples/`, never against the real run. |

Token usage and cost were **not measured** in the run. Nothing below claims a cost figure.

Contents: [1 Problem](#1-problem--horizon-constraints) · [2 Architecture](#2-system-architecture) · [3 Gates](#3-deterministic-verification--audit-gates) · [4 Failures and evaluation](#4-failure-modes--evaluation-harness) · [5 Trade-offs](#5-production-trade-offs) · [Limitations](#limitations)

---

## 0. The workload

A public-source evidence review for commercial due-diligence. One operator question, four parallel workers, each told to treat every conclusion as a hypothesis and to look for disconfirming evidence before keeping it. Workers searched eight source families: standards-body and government documents, public registries, conference abstracts, journal papers, corporate filings, call transcripts, disclosure statements, and patents or news. Every claim in a worker's report had to be labelled `VERIFIED` (URL, date, quote) or `INFERENCE` (with a confidence level).

| Fact | Value | Basis |
|---|---|---|
| Workers | 4, launched in one batch, running in the background | harness |
| Worker wall-clock | 943 s, 991 s, 1174 s, 1220 s | harness elapsed time |
| Total worker time vs wall-clock | 72.1 min vs 20.3 min, about 3.6x | derived from the above |
| Tool operations per worker | about 100 to 135 for three workers; the fourth gave no count | self-reported |
| Harness counter, one worker, mid-run | 50 tool calls after 243 s | harness |
| Report size | 21 to 30 KB each; all four exceeded the inline output limit | measured |
| Operator input between launch and first report | none | observed |
| Orchestrator direct calls | a few dozen: registry APIs, page fetches, spot-checks | approximate |
| Tokens, cost | not measured | |

---

## 1. Problem & horizon constraints

"Long-horizon" here means all of: more than 15 minutes of wall-clock, more than 100 tool operations per worker, more than one context window of fetched text across the run, and a result a human must be able to audit.

### Why single-shot prompts and short loops break

| Mechanism | How it bites at 20+ minutes | In this run |
|---|---|---|
| **Context drift** | Fetched text fills the window; early constraints (falsify first, label every claim, log empty searches) lose weight, and the run reverts to confirming the first plausible narrative. | **[Observed]** partly. All four workers kept the output contract, including "rejected hypotheses" and "searches that returned nothing". The orchestrator did not: a mid-run note asserted an inference about a party's motives that later evidence downgraded to a stated aspiration. |
| **Compounding tool errors** | A failed fetch is replaced by a search snippet, which is then cited as if the page had been read. One bad source seeds later reasoning. | **[Observed]** many tool failures: HTTP 403, 429, 500, a 999-style block, search throttling, a JavaScript page that returned a 5 KB shell, one query-dialect error. Workers listed them as gaps. I did not audit exhaustively for unflagged substitution. |
| **Silent hallucination** | Errors are plausible, not malformed: a date one day off, an attribution stronger than its source. | **[Observed]** both. See section 4. |
| **Auditability** | A 25 KB report with about 40 links cannot be verified end to end in reasonable time. Without per-claim quotes, auditing means redoing the research. | **[Observed]** only 12 claim groups could be re-checked by hand. |
| **Single-shot baseline** | A single-turn assistant without agent tooling can only reason over retrieved snippets. | **[Observed]** on one occasion such an assistant declined the full protocol, said its coverage was insufficient, and labelled its inferences. That is a capability bound, not a quality judgement. |

### Requirements this implies

1. Restate constraints per worker, in the brief, not only in the operator's first message.
2. Isolate worker contexts so one worker's detours cannot contaminate another's.
3. Store evidence, do not summarise it. A claim without a stored source cannot be audited.
4. Make labels machine-checkable.
5. Treat failure as data: blocked sources and empty searches go in the report.
6. Spend human attention on the risky few percent, not on everything.

---

## 2. System architecture

### 2.1 Roles and decomposition **[Observed]**

```mermaid
flowchart TB
    OP(["Operator<br/>question + method contract"]) --> PRE
    subgraph ORCH["Orchestrator"]
        direction TB
        PRE["1 Preflight<br/>list local assumptions to test"] --> FAN["2 Fan-out<br/>four scoped briefs"]
        FAN --> DIRECT["3 Direct pulls<br/>registry APIs, primary documents"]
        DIRECT --> BAR["4 Barrier<br/>wait for completion notifications"]
        BAR --> ING["5 Ingest reports<br/>offloaded to files, ranged reads"]
        ING --> CHK["6 Spot-check<br/>selected claims vs primary text"]
        CHK --> SYN["7 Synthesis<br/>VERIFIED / INFERENCE labels"]
    end
    FAN -. "background, parallel" .-> W1
    FAN -. "background, parallel" .-> W2
    FAN -. "background, parallel" .-> W3
    FAN -. "background, parallel" .-> W4
    subgraph WORKERS["Workers: isolated contexts"]
        W1["Worker 1<br/>entity A"]
        W2["Worker 2<br/>entity B"]
        W3["Worker 3<br/>actors and vendors"]
        W4["Worker 4<br/>cross-cutting problem taxonomy"]
    end
    W1 --> RPT[("Reports<br/>fixed 7-section contract")]
    W2 --> RPT
    W3 --> RPT
    W4 --> RPT
    RPT --> BAR
    SYN --> OP
```

**Decomposition rule.** Split by source axis and question, not by arbitrary chunk: one worker per entity of interest, one for the surrounding landscape, one for a cross-cutting taxonomy of known problems. Overlap is deliberate.

**Method contract, identical for all workers:**
- Every finding is a hypothesis. Search for disconfirming evidence before keeping it.
- Report which source families were covered and a minimum number of distinct searches.
- `VERIFIED` needs URL, date and quote. Everything else is `INFERENCE` with a confidence level and a falsifier.
- Mandatory sections: bottom line, ranked findings with what would falsify each, timeline, named entities, rejected or unverified hypotheses, searches that returned nothing, source list.
- Say prominently if the premise is contradicted.

**What the overlap bought.** Two workers independently quoted the same primary document, and their metadata disagreed by one day. Redundancy surfaced the conflict. Neither worker noticed it.

### 2.2 Run timeline **[Observed]**

```mermaid
sequenceDiagram
    participant O as Operator
    participant C as Orchestrator
    participant W as Workers x4
    participant S as Primary sources
    O->>C: question + method contract
    C->>C: preflight, read local state, list assumptions
    C->>W: launch 4 briefs in the background
    par workers, 16 to 20 min wall-clock
        W->>S: searches, fetches, API queries
    and orchestrator, in parallel
        C->>S: registry API pulls, page fetches
    end
    C-->>W: wait for notifications, no polling loop
    W-->>C: report, 21 to 30 KB, saved to file
    C->>S: spot-check selected claims against primary text
    C->>O: synthesis with labels, gaps, rejected hypotheses
    O->>C: follow-up: check a premise
    C->>S: fetch disclosure statements
    C->>O: corrected wording, one overstatement withdrawn
```

### 2.3 State and checkpointing

**[Observed]** State was implicit:
- the orchestrator's transcript;
- harness-held worker state (running, idle, completed), retrievable by worker id;
- oversized tool output, saved by the harness to files;
- raw API responses, saved as local JSON.

There was no explicit checkpoint. A crash mid-run would have meant relaunching the workers. A task-tracking table existed and was not used.

**[Specified]** An explicit run directory. See [5.4](#54-folder-structure-instead-of-re-learning-context).

### 2.4 Tool and skill interfaces **[Observed]**

| Interface | Contract | Failure signal | Handling |
|---|---|---|---|
| Grounded web search | query to ranked snippets | snippets only, no page read | a lead, never evidence |
| Page fetch | URL, offset, length to text | truncation note; suspiciously small content | continue by offset; switch fetcher |
| Shell and HTTP | any API or CLI | non-zero exit, 4xx or 5xx | retry once, try another source, log the gap |
| File view and grep | path, line range | "too large" notice | ranged reads |
| Background sub-agent | brief in, report out, read by id | a timed-out wait looks like failure but is not | wait for the notification; do not poll |
| Session-store query | SQL | dialect error | fix the dialect; it happened once |

Principle: tools are thin and return text. Judgement stays in the agent. Anything checkable by code moves to code (section 3).

### 2.5 Context compaction **[Observed]**

1. **Isolation.** Each worker has its own context. Only its final report returns.
2. **Offloading.** All four reports exceeded the inline limit and were saved to files. The orchestrator read them in line ranges of about 100 to 130 lines.
3. **Reports as the interface.** The orchestrator never ingested workers' raw sources. It saw only their reports.
4. **Summary by contract.** The fixed section list means compaction is lossless for what matters (findings, falsifiers, gaps, sources) and lossy only for narrative.

Not used: follow-up messages to idle workers, and any mid-run summarisation inside workers. How workers compacted internally is unknown.

---

## 3. Deterministic verification & audit gates

### 3.1 What existed in the run **[Observed]**

- The label contract (`VERIFIED` needs URL, date, quote).
- Mandatory gap sections, which all four workers filled.
- Manual spot-checks by the orchestrator against primary text.

There were no automated gates. Section 4.2 lists what was re-checked and what was not.

### 3.2 Gate pipeline **[Specified]**, implemented in `ledger_check.py` **[Executed on toy data]**

```mermaid
flowchart LR
    L[("ledger.jsonl<br/>one claim per row")] --> G0{"G0<br/>schema"}
    G0 -->|fail| U["UNVERIFIED"]
    G0 -->|pass| G1{"G1<br/>snapshot stored, pinned,<br/>not a fetch shell"}
    G1 -->|fail| U
    G1 -->|pass| G2{"G2<br/>quote is verbatim<br/>in snapshot"}
    G2 -->|fail| U
    G2 -->|pass| G3{"G3<br/>numbers in claim<br/>appear in quote"}
    G3 -->|fail| U
    G3 -->|pass| G4{"G4<br/>event date appears<br/>in snapshot"}
    G4 -->|fail| U
    G4 -->|pass| G5{"G5<br/>same key, different value<br/>across rows?"}
    G5 -->|"single survivor wins"| V["VERIFIED"]
    G5 -->|"unresolved"| D["DISPUTED"]
    V --> G6{"G6 inferences:<br/>basis rows verified?"}
    G6 --> A[["audit.md<br/>human-readable"]]
    U --> A
    D --> A
    V --> R(["human review queue<br/>attribution and date claims"])
```

| Gate | Checks | Catches | Cannot catch |
|---|---|---|---|
| G0 | JSON Schema: label, type, quote and source required for `VERIFIED`; confidence and basis required for `INFERENCE` | missing evidence, unlabelled inference | |
| G1 | snapshot exists, hash matches manifest, size at least 500 bytes | tampering, login walls, JavaScript shells | a snapshot that is the wrong page but long enough |
| G2 | normalised quote is a substring of the snapshot | paraphrase presented as quote, invented quote | **a verbatim quote that does not support the claim** |
| G3 | each number in the claim appears in the quote or is declared derived | transposed or invented figures | wrong units, correct digits |
| G4 | event date, in four formats, appears in the snapshot | date errors | a date that appears elsewhere on the page |
| G5 | same `key`, different `value` across rows | cross-worker conflicts | conflicts with no shared key |
| G6 | an inference's basis rows are themselves verified after gating | narrative resting on failed claims | inference drawn badly from sound facts |

**The central limit.** Gates check that evidence exists and matches. They cannot check that evidence *means* what the claim says. Toy row `c6` passes G2 because the quote is genuine, yet the source page says listing does not imply funding. Only the human queue, triggered by claim type, catches that. This is exactly the shape of the real run's attribution defect.

**Not implemented:**
- **G7 coverage accounting:** required source families against hits, with gaps becoming follow-up tasks.
- **G8 read-scope manifest:** every local file the agent could read, listed beside every outbound query.
- **G9 publication lint:** a denylist check before a document leaves the building. This README and its examples were checked against one; the first pass flagged only generic words in fictional data, which were reworded, and the final pass had no hits. The denylist is kept private because it would itself reveal what was removed.

### 3.3 Claim lifecycle **[Specified]**

```mermaid
stateDiagram-v2
    [*] --> Proposed: worker emits ledger row
    Proposed --> Unverified: G0 to G4 fail
    Proposed --> Checked: G0 to G4 pass
    Checked --> Disputed: G5 conflict unresolved
    Checked --> Verified: no conflict, or single survivor
    Verified --> HumanReview: high-impact type, manual step
    HumanReview --> Published: reviewer confirms support
    HumanReview --> Withdrawn: reviewer rejects
    Verified --> Published: low-impact type
    Disputed --> [*]
    Unverified --> [*]
    Published --> [*]
    Withdrawn --> [*]
```

### 3.4 Human-readable audit log **[Executed on toy data]**

`python ledger_check.py --run examples` writes `examples/audit.md`. The data is fictional. Each row seeds one failure mode.

| id | agent | type | declared | effective | review | G0 | G1 | G2 | G3 | G4 | G5 | G6 | notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| c1 | worker-a | number | VERIFIED | VERIFIED |  | pass | pass | pass | pass | - | - | - |  |
| c2 | worker-b | date | VERIFIED | UNVERIFIED | human | pass | pass | pass | pass | FAIL | FAIL | - | G4: 2026-11-05 not present in source; G5: conflicts on q3_call.date |
| c3 | worker-b | quote | VERIFIED | UNVERIFIED |  | pass | pass | FAIL | pass | - | - | - | G2: quote not found verbatim |
| c4 | orchestrator | fact | INFERENCE | UNVERIFIED |  | pass | - | - | - | - | - | FAIL | G6: basis not verified: ['c3'] |
| c5 | worker-a | fact | INFERENCE | UNVERIFIED |  | FAIL | - | - | - | - | - | - | G0: 'basis' is a required property |
| c6 | worker-a | attribution | VERIFIED | VERIFIED | human | pass | pass | pass | pass | - | - | - |  |
| c7 | worker-a | date | VERIFIED | VERIFIED | human | pass | pass | pass | pass | pass | pass | - |  |
| c8 | worker-b | fact | VERIFIED | UNVERIFIED |  | pass | FAIL | pass | pass | - | - | - | G1: snapshot only 37 bytes (failed fetch?) |
| c9 | worker-b | fact | VERIFIED | VERIFIED |  | pass | pass | pass | pass | - | - | - |  |
| c10 | orchestrator | fact | INFERENCE | INFERENCE |  | pass | - | - | - | - | - | pass |  |

Conflicts: `q3_call.date`: c2, c7 resolved by gates in favour of c7. Claims downgraded by gates: 5.

Also tested: changing one figure in a pinned snapshot made all five rows that cite it fail G1.

### 3.5 Reproduce

```bash
pip install jsonschema
python ledger_check.py --run examples --write-manifest   # pin sources by SHA-256
python ledger_check.py --run examples                    # exit 1 is expected: rows are seeded to fail
```

---

## 4. Failure modes & evaluation harness

### 4.1 What broke

| # | Failure **[Observed]** | How it was found | Architectural fix **[Specified]** | Gate |
|---|---|---|---|---|
| F1 | An attribution stronger than its source. A listing on one party's programme plus its employees as co-authors was reported as "funded by" that party. | Operator-triggered claim check against the primary text | Attribution is a high-impact claim type that goes to human review. The claim must quote the sentence that asserts the relationship. A missing statement is recorded as a gap. | review queue |
| F2 | A date one day off in one worker; the other worker was right. | Orchestrator read the primary document | Date claims carry `event_date`. G4 searches the snapshot. G5 resolves conflicts. | G4, G5 (toy c2, c7) |
| F3 | A premature narrative from the orchestrator mid-run, stated as if known. | Later worker evidence downgraded it | `INFERENCE` rows must name basis rows that pass gating. Synthesis sentences must cite ledger ids. | G6 |
| F4 | A fetch returned a 5 KB JavaScript shell. | Size noticed by the orchestrator | Minimum size check. Fall back to a second fetcher. Paginate. | G1 |
| F5 | Blocked or throttled sources: 403, 429, 500, 999-style, search throttling. | Workers' own gap lists | Required gaps section. Coverage accounting by source family. Gaps become follow-up tasks, not silent omissions. | G7, not implemented |
| F6 | Secondary sources disagreed or mis-cited: a news item mislabelled an identifier; two renderings of one abstract differed in author lists and numbers. | Workers flagged it | Prefer primary sources. Record the discrepancy as a ledger conflict instead of resolving it silently. | G5 |
| F7 | Reports too large to read inline. | Harness notice | Offload to files. A fixed section schema makes ranged reads predictable. | none needed |
| F8 | Read scope differed from query scope. The orchestrator read local project files at preflight while its web queries contained only public terms, and the first description of the run covered only the latter. | Operator-facing review | The audit log lists every local file the agent could read, beside every outbound query. | G8, not implemented |
| F9 | A query-dialect mismatch in a session-store query. | Tool error | Fixed in one call. Low impact. | none |

An operator-supplied premise failed the same way: it said a party "was employed by" an organisation, and the disclosures supported only "paid consultant". Gates should apply to operator premises as well as worker claims.

### 4.2 How reliability was measured **[Observed]**

There was **no evaluation harness**. What exists is a manual spot-check, tabulated here.

| # | Claim group (generic) | Checked against | Result |
|---|---|---|---|
| 1 | Fields of about ten public registry records | direct API pulls | matched workers' descriptions |
| 2 | Numeric values in abstract A | abstract text | matched |
| 3 | Numeric statement in abstract B | abstract text | matched |
| 4 | A quoted statement about whether a measure is accepted | full call transcript | matched |
| 5 | A question-and-answer exchange about a confounder | full call transcript | matched |
| 6 | Date of the call | transcript header | one worker right, one off by a day |
| 7 | "Funded by" attribution of two abstracts | programme listing and co-author affiliations | **not supported**: listing plus employee co-authors, no funding statement |
| 8 to 11 | Four disclosure statements, 2022 to 2026 | statements' own text | matched workers' quotes |
| 12 | Employer affiliations of co-authors | abstract affiliation block | matched |

**Reading it.** Two of 12 groups were defective. Both were metadata or attribution. None of the verbatim-quote or numeric groups failed. With n this small it suggests where gates and human review should concentrate; it does not measure a defect rate.

**Not re-checked, so agent-reported only:** page-level citations into long official documents, agency assessment documents, and the text of annual filings. Most claims in the final synthesis were never independently re-read.

Other figures are descriptive: wall-clock and harness call counters (section 0), and the cross-worker date conflict (F2).

### 4.3 Evaluation harness **[Specified]**

| Metric | Protocol |
|---|---|
| Defect rate per 100 `VERIFIED` claims, by claim type | A blind human re-check of a random sample, stratified by type (number, quote, date, attribution) |
| Gate yield and false positives | Share of defects caught by code against by humans. Share of valid claims wrongly downgraded, for example by quote normalisation |
| Seeded-defect regression | Inject known-bad rows, as in the toy ledger, into real ledgers. The checker must catch all of them on every change to the checker |
| Coverage | Required source families hit, over required. Gaps logged |
| Redundancy agreement | Share of overlapping claims on which workers agree |
| Run-to-run variance | Rerun the same brief k times. Compare verified-claim key sets (Jaccard) |
| Cost | Tokens, tool calls, wall-clock and operator minutes per verified claim |

No acceptance thresholds are set. Set them only after a baseline of at least three runs.

---

## 5. Production trade-offs

### 5.1 Latency

- Parallelism gave about 3.6x: 72 worker-minutes in a 20-minute run **[Observed, derived]**.
- The critical path is the slowest worker (1220 s). The orchestrator's direct pulls and spot-checks fit inside worker time, so they added no wall-clock.
- Gates ran in 0.8 s on the toy data, including interpreter start-up and the schema-library import. They scale with snapshot size, not with model latency. That is minutes of agent time replaced by seconds of code for the checks they cover.

### 5.2 Token cost against accuracy

Not measured. Qualitatively **[Observed]**:
- Four workers re-read overlapping primary documents. That duplicate cost bought the cross-check that exposed the date conflict.
- The orchestrator's spot-checks cost little beside the workers' and found both defects.

**Hypothesis, untested:** pay for redundancy where a claim is high-impact (attributions, dates, headline numbers) and read once elsewhere. Test it by measuring tokens per verified claim and defects caught per additional worker.

### 5.3 Where deterministic code should replace agentic reasoning

```mermaid
flowchart TD
    Q{"Can a script decide<br/>this step correctly?"} -->|yes| CODE["Deterministic code"]
    Q -->|no| R{"Can a script check<br/>the output afterwards?"}
    R -->|yes| AG["Agent step plus gate"]
    R -->|no| H{"High impact?"}
    H -->|yes| HUM["Human decides"]
    H -->|no| AGL["Agent step, labelled INFERENCE"]
```

| Step | Today | Move to | Why |
|---|---|---|---|
| Fetch, paginate, cache, hash | agent | code: a fetch layer writes snapshots and returns path plus hash | removes shell-page and substitution failures; evidence becomes stored |
| URL de-duplication, source-family accounting | agent | code | counting, not judgement |
| Quote, number and date matching | agent or human | code (G2 to G4) | exact, cheap, repeatable |
| Report assembly | agent | code, rendered from the ledger | the report cannot drift from the evidence |
| Query formulation, relevance, hypothesis and falsification design | agent | stay with the agent | open-ended |
| Whether a quote supports a claim | agent | agent, plus human for high-impact types | semantic; code cannot decide |
| Final synthesis wording | agent | stay, constrained to cite ledger ids | judgement, bounded by gates |

### 5.4 Folder structure instead of re-learning context

**Short answer: yes, for most of the re-learning.** Much of what a drifting agent re-derives is state. Put state in files with fixed names, and context can be dropped and rebuilt instead of carried.

```text
runs/<run-id>/
  STATE.md            regenerated by code from ledger and queue; at most 40 lines
  brief.md            the question and the method contract, never edited by agents
  plan.json           workers, scopes, source families required
  ledger.jsonl        append-only; one claim per row
  manifest.json       source id to url, fetched_at, sha256, bytes
  sources/s001.txt    immutable snapshots
  workers/w1/
    brief.md          scope, budget, output schema
    notes.md          worker scratch; never read by other agents
    report.md         the fixed 7-section report
  review/queue.md     high-impact claims awaiting a human
  audit.md            rendered by code from ledger and gates
```

```mermaid
flowchart LR
    S(["Agent starts, or context was reset"]) --> A["Read STATE.md<br/>at most 40 lines"]
    A --> B["Read own brief.md"]
    B --> C["Grep ledger by key<br/>instead of re-reading history"]
    C --> D["Work: search, fetch"]
    D --> E["Fetch layer writes snapshot and manifest row"]
    E --> F["Append ledger rows with source ids"]
    F --> G["Code regenerates STATE.md and audit.md"]
    G --> H{"Budget or scope done?"}
    H -->|no| C
    H -->|yes| I["Write report.md"]
```

**Rules:**
1. **One writer per file.** Agents write only inside their own worker directory and append to the ledger.
2. **STATE.md is generated by code, not by an agent.** A summary an agent writes about itself is where drift hides.
3. **Facts live in ledger rows with snapshot pointers.** After a context reset, `grep` rebuilds what an agent needs.
4. **Names encode scope.** Source ids, claim ids and worker directories are stable and greppable.
5. **Budgets are in the brief,** so a worker knows when to stop without having to remember.

**Caveats:**
- Conventions need enforcement. Restrict write paths in the tool layer, because agents ignore etiquette under pressure.
- State goes stale unless code regenerates it.
- It adds I/O and path-handling failure modes.
- It does not remove judgement. The semantic gap in 3.2 remains.
- **Untested in this form.** The only supporting evidence from the run is that offloading oversized output to files and reading it by range worked.

### 5.5 Suggested build order

1. Fetch layer with snapshots and manifest.
2. Ledger and gates G0 to G4.
3. Generated `STATE.md` and `audit.md`.
4. Human queue for attribution, date and headline-number claims.
5. Seeded-defect regression suite for the checker.
6. Coverage accounting (G7), read-scope manifest (G8) and publication lint (G9).
7. Path-restriction hooks for worker writes.

---

## Limitations

- One run. Nothing here is a benchmark.
- Operation counts are self-reported by workers.
- No token or cost accounting.
- The gates ran only on fictional data. Their false-positive rate on real ledgers is unknown.
- De-identification means a reader cannot check the underlying findings, only the structure.
- The single-turn baseline comparison is one occasion on one tool configuration.

## Files

| File | Purpose |
|---|---|
| `ledger.schema.json` | JSON Schema for one ledger row |
| `ledger_check.py` | Gates G0 to G6; writes `audit.md` |
| `examples/ledger.jsonl` | Fictional claims, each seeded with one failure mode |
| `examples/sources/` | Fictional source snapshots, one of them a fetch shell |
| `examples/manifest.json` | Pinned hashes, generated by `--write-manifest` |
| `examples/audit.md` | Output of the checker on the example |
