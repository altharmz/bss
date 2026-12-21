-- The rows of every table of the database, exactly (#786, K-17): one line per table,
-- "name<TAB>rows", in name order. Two prepared runs start from identical states when
-- these counts, make reconcile's checks and its billing digest are equal
-- (loadtest/bench.py). Exact counts, not the planner's estimates: a copied database
-- carries the template's statistics, which would hide a difference.
SELECT c.relname,
       (xpath('/row/n/text()',
              query_to_xml(format('SELECT count(*) AS n FROM %I.%I', n.nspname, c.relname),
                           false, true, '')))[1]::text::bigint
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition
 ORDER BY c.relname;
