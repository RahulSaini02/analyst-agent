-- Checks for the other low-confidence entries in semantic_layer. Read-only.
-- Usage: docker exec -i local-postgres psql -U postgres -d bird_mini_dev < scripts/review_other_dbs.sql
\pset pager off
SET default_transaction_read_only = on;

\echo '== card_games.cards.isstarter: share, and which kinds of cards'
SELECT isstarter, count(*) AS cards, round(100.0 * count(*) / sum(count(*)) OVER (), 1) AS pct
FROM cards GROUP BY 1 ORDER BY 1;
SELECT isstarter, count(*) FILTER (WHERE rarity = 'common') AS common,
       count(*) FILTER (WHERE rarity = 'rare') AS rare, count(*) FILTER (WHERE hasfoil = 1) AS foil
FROM cards GROUP BY 1 ORDER BY 1;

\echo '== debit_card_specializing: is price a line total? price per unit should vary with amount'
SELECT amount, count(*) AS rows, round(avg(price)::numeric, 2) AS avg_price,
       round(avg(price / NULLIF(amount, 0))::numeric, 2) AS avg_price_per_unit
FROM transactions_1k GROUP BY 1 ORDER BY 1 LIMIT 12;
SELECT productid, count(DISTINCT round((price / NULLIF(amount, 0))::numeric, 1)) AS distinct_unit_prices,
       count(*) AS rows
FROM transactions_1k WHERE amount > 0 GROUP BY 1 ORDER BY 3 DESC LIMIT 5;

\echo '== yearmonth.consumption vs the sum of transactions_1k.price for the same customer and month'
SELECT y.customerid, y.date, round(y.consumption::numeric, 2) AS consumption,
       round(sum(t.price)::numeric, 2) AS transactions_price_sum
FROM yearmonth y JOIN transactions_1k t
  ON t.customerid = y.customerid AND to_char(t.date, 'YYYYMM') = y.date
GROUP BY 1, 2, 3 ORDER BY 1, 2 LIMIT 8;

\echo '== formula_1.circuits.alt: null count and sample'
SELECT count(*) AS circuits, count(alt) AS with_alt, min(alt) AS min_alt, max(alt) AS max_alt FROM circuits;
\echo '== formula_1.constructorresults.status'
SELECT status, count(*) FROM constructorresults GROUP BY 1 ORDER BY 2 DESC;
SELECT r.raceid, r.year, c.constructorid, c.points FROM constructorresults c
JOIN races r USING (raceid) WHERE c.status = 'D' ORDER BY r.year LIMIT 8;

\echo '== thrombosis_prediction.laboratory: null rate and values of the sparse columns'
SELECT count(*) AS rows, count(pic) AS pic, count(tat) AS tat, count(tat2) AS tat2,
       count(dna) AS dna, count("DNA-II") AS dna_ii, count("U-PRO") AS u_pro,
       count(rnp) AS rnp, count(sm) AS sm, count(sc170) AS sc170, count(ssa) AS ssa,
       count(ssb) AS ssb, count(centromea) AS centromea
FROM laboratory;
SELECT "U-PRO" AS u_pro, count(*) FROM laboratory GROUP BY 1 ORDER BY 2 DESC;
SELECT rnp AS rnp, count(*) FROM laboratory GROUP BY 1 ORDER BY 2 DESC;
SELECT dna AS dna, count(*) FROM laboratory GROUP BY 1 ORDER BY 2 DESC LIMIT 6;

\echo '== thrombosis_prediction.patient.description vs first visit and admission dates'
SELECT count(*) AS patients, count(description) AS with_description,
       count(*) FILTER (WHERE description = "First Date") AS same_as_first_date,
       count(*) FILTER (WHERE description < "First Date") AS before_first_date,
       count(*) FILTER (WHERE description > "First Date") AS after_first_date
FROM patient;
SELECT id, description, "First Date", birthday FROM patient WHERE description IS NOT NULL ORDER BY id LIMIT 6;
