-- Checks for the low-confidence entries in semantic_layer/financial. Read-only.
\pset pager off
SET default_transaction_read_only = on;

\echo '== a4 to a9 and a16: types and sample rows'
SELECT column_name, data_type FROM information_schema.columns
WHERE table_name = 'district' AND column_name IN ('a4','a5','a6','a7','a8','a9','a16')
ORDER BY ordinal_position;
SELECT district_id, a2, a4, a5, a6, a7, a8, a9, a16
FROM district ORDER BY a4::int DESC LIMIT 8;

\echo '== a5..a8 as size bands: estimated minimum population should not exceed a4'
SELECT count(*) AS districts,
       count(*) FILTER (
         WHERE a6::int * 500 + a7::int * 2000 + a8::int * 10000 > a4::int
       ) AS breaks_the_reading
FROM district;

\echo '== a16 per inhabitant: the range should look like a crime rate'
SELECT round(min(a16::numeric / a4::int), 4) AS low,
       round(max(a16::numeric / a4::int), 4) AS high
FROM district;

\echo '== loan status: finished loans should end by 1998, running ones later'
SELECT status, count(*) AS loans,
       min((date + duration * interval '1 month')::date) AS first_end,
       max((date + duration * interval '1 month')::date) AS last_end
FROM loan GROUP BY status ORDER BY status;

\echo '== loan status: share of accounts with a negative-balance penalty'
SELECT l.status, count(*) AS loans,
       count(*) FILTER (WHERE EXISTS (
         SELECT 1 FROM trans t
         WHERE t.account_id = l.account_id AND t.k_symbol = 'SANKC. UROK'
       )) AS with_penalty
FROM loan l GROUP BY l.status ORDER BY l.status;
