# T10: semantic layer validation and data-steward fixes

Date: 2026-12-22. Scope: the 54 YAML files for the 8 tuning databases. Held-out databases were
not touched. The audit used SELECT queries only (the full finding list with queries is in the
validator report; the numbers below are from it and from my own spot checks).

## 1. What the validator found

| check | result |
|---|---|
| Files that pass the Pydantic model | 54 of 54 |
| YAML table and column names vs the live database | 0 missing, 0 extra |
| Value-map keys that never occur in the data | 0 of 101 maps |
| Metric queries that run | 151 of 151 |
| Declared joins that hold | 74 of 76 |
| Numeric and format claims checked | about 190, almost all true |
| WRONG entries | 11 |
| Entries that outside knowledge alone supports | about 115 |
| Undocumented facts (MISSING) | 60 |
| Filler entries (NOISE) | at least 218 |

## 2. Fixes applied (43 edits to 41 entries, all AI-proposed)

Every change went through `ReviewService.decide` as reviewer `Claude (AI assistant)`
(role `ai_assistant`). By a rule added in `src/analyst/review/service.py`, such an edit sets the
entry back to `llm_draft`, so it shows as **unreviewed** in the review UI until a human accepts
it. The audit chain stays valid (827 events). Each audit note names the finding.

Corrected from the data:
- `european_football_2.team_attributes.team_fifa_api_id`: team.team_fifa_api_id is not unique, so
  the documented join adds 15 rows. The note now says to join on team_api_id.
- `formula_1.results.grid` 0: 86% of those rows are Did not qualify or Did not prequalify.
- `formula_1.constructorresults.status` D: all 17 rows score 8 to 18 points, so it is not
  "disqualified". The meaning is now stated as unknown.
- `financial.trans.operation`: VYBER counts are 16,666 (type) and 434,918 (operation), not
  "slightly different".
- Orphan rows noted on `constructorresults`, `constructorstandings`, `driverstandings` (raceid)
  and `legalities.uuid`.
- `debit_card_specializing.yearmonth`: range is 201112 to 201311, and 201112 is a stub month.
- `student_club.member.phone`: 3 of 33 rows are not in the 555 format.
- F1 wins and points metrics: two sources disagree (driver 30: 87 vs 91 wins), now stated.
- `card_games.legalities.restricted_cards`: added DISTINCT.
- Negative values noted on `trans.balance` and `yearmonth.consumption`.
- 16 notes that leaked pipeline text ("the profile shows ...") were rewritten.

Settled by the database, not by documentation:
- `formula_1.results.positiontext`: the letter codes D, E, F, N, R, W each match the status table
  (for example D rows are all status Disqualified, 129 rows). The map now lists all of them.
- `formula_1.results.fastestlapspeed`: values run from 89.5 to 257.3, consistent with km/h.
- `thrombosis_prediction.examination.thrombosis`: the note said the meaning of 1 to 3 is not in
  the data, but the symptoms text of those rows supports the map (1: AMI, DVT, brain infarction,
  8 rows; 2: CNS lupus, 3 rows; 3: thrombocytopenia, 1 row). The note now says so, with counts.

## 3. Outside knowledge: what I could and could not confirm

| area | source | result |
|---|---|---|
| financial: loan.status, disp.type, order and trans codes, account.frequency, card.type, district A2 to A16 | PKDD'99 data description, read through a course-site mirror (charlotte.edu, ITCS6265). The original Berka page was unreachable. | **Confirmed.** The meanings in the YAML match. Year-specific hedges ("likely 1995") were removed. |
| european_football_2: bookmaker codes (B365, BW, IW, LB, PS, WH, SJ, VC, GB, BS) | football-data.co.uk notes file | **Confirmed**, including suffix H, D, A. No YAML change was needed. |
| card_games (MTGJSON) | mtgjson.com data-model pages | **Partly.** Field meanings (isReserved, isAlternative, hasAlternativeDeckLimit and others) match. The pages list no allowed values for frameVersion, layout, availability or set type, so those maps remain unconfirmed. |
| formula_1 (Ergast) | Ergast user guide | **Not reached** (404, preview only). Codes were checked against the data instead (above). |
| thrombosis_prediction (PKDD 2001) | PDF description | **Not read.** The PDF text is not machine readable here and `pdftotext` is not installed. Lab units and disease expansions are still unconfirmed. |
| toxicology | CTU relational page | **Not reached** (timed out twice). Bond symbols and atom symbols are standard chemistry notation. The meaning of `label` '+' is unconfirmed. |

## 4. Still open, for the owner

1. **About 80 entries remain unconfirmed.** Mostly lab units and disease expansions
   (thrombosis_prediction), MTG value maps, toxicology labels and some F1 notes. They are
   hedged in the YAML where the draft hedged them. Options: supply the PKDD 2001 text and the
   Ergast guide (paste or save as files) so I can confirm them, or accept them as unconfirmed.
2. **Undeclared joins are not added.** Joins are not editable in the review service (they come
   from the schema's foreign keys). Data shows 3 joins on `transactions_1k`, `match` to
   `country` and `league`, `cards.setcode` to `sets.code` and `sets.parentcode`, with 0
   orphans, that the schema does not declare.
3. **The 41 edited entries are unreviewed.** Accept them in the review UI after reading them.
4. **A source-quality note.** The Berka confirmation is a 2002 course page that reproduces the
   dataset description. It matches the known description, but it is not the original page.
5. **Leakage.** Confirming a meaning from the original dataset's public documentation is
   different from using BIRD's own evidence hints. I used only the former, and no BIRD
   evidence or gold SQL went into any edit.
