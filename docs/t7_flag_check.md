# T7.7 profiler flag check

10 flags from tuning databases, checked against `bird_mini_dev` on 2026-12-20.
Columns and verdicts were picked by Claude (AI), not checked by hand by the owner.
The columns were chosen to cover flag types, so these counts are not an error rate.

| # | column | flag | verdict | reason |
|---|---|---|---|---|
| 1 | card_games.cards.power | number_stored_as_text, placeholder_nulls `?` | partly | A plain numeric cast fails on `*`, `1+*`, `?`; these are card values, not missing data |
| 2 | card_games.cards.number | mostly_numeric_with_text, inconsistent_casing | real | Holds codes such as `A80`; the casing case (`2018a`/`2018A`) is minor |
| 3 | card_games.cards.types | inconsistent_casing | real | One row is `instant`; a case-sensitive filter on `Instant` misses it |
| 4 | toxicology.atom.element | placeholder_nulls `na` | false alarm | `na` is sodium |
| 5 | toxicology.bond.bond_type | placeholder_nulls `-` | false alarm | `-` is a single bond |
| 6 | european_football_2.team.team_short_name | placeholder_nulls `NAN` | false alarm | Code of FC Nantes and AS Nancy-Lorraine |
| 7 | european_football_2.player.birthday | date_stored_as_text | real | All values are `YYYY-MM-DD 00:00:00` text |
| 8 | financial.trans.k_symbol | placeholder_nulls, surrounding_whitespace | real | `' '` is a blank beside real NULLs; the two flags describe the same rows |
| 9 | financial.district.a4 | number_stored_as_text | real | Integers stored as text |
| 10 | formula_1.results.time | mostly_numeric_with_text | partly | 4839 values are gaps (`+...`) and 950 are clock times; the flag name misleads |

## False alarms to fix before or during T8

All three are placeholder flags on short-code columns, where the token is a real value.
Possible fix: skip the placeholder flag when the column has few distinct values or
fixed-length codes, or let the semantic layer draft overrule it using value meanings.
