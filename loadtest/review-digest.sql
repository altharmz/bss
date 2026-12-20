-- The outcome of the full prepaid review of the business date :'day' in the time zone :'tz'
-- without the ids of what it created or wall times (#783, #404's comparison set): the
-- prepaid products' statuses, the lifecycle attempts of the date, the zero-balance dates,
-- and the hub events and customer messages of the date, as counts and one md5 each. The
-- same review of the same restored dataset must give the same digest at 1, 2 and 4
-- workers, whichever drainer evaluated an account.
WITH products AS (
  SELECT p.id::text || p.status::text || coalesce(p.lifecycle_suspended, false)::text
         || coalesce(p.manually_suspended, false)::text
         || coalesce(p.termination_date::text, '') AS line
    FROM product p JOIN billing_account a ON a.id = p.billing_account_id
   WHERE a.rating_type = 'prepaid'),
attempts AS (
  SELECT e.product_id::text || e.billing_account_id::text || e.action || e.outcome
         || coalesce(e.reason, '') || (e.product_order_id IS NOT NULL)::text AS line
    FROM prepaid_lifecycle_event e WHERE e.business_date = :'day'),
zero AS (
  SELECT a.id::text || coalesce(a.balance_zero_since::text, '') AS line
    FROM billing_account a WHERE a.rating_type = 'prepaid'),
-- an event about a product keeps the product's id; the id of a resource the review created
-- (an order, a lifecycle attempt) is new in every run
events AS (
  SELECT e.api || e.event_type || e.resource
         || CASE WHEN e.resource = 'product' THEN e.resource_id ELSE '' END AS line
    FROM event e WHERE (e.occurred_at AT TIME ZONE :'tz')::date = :'day'),
-- a message by its account, product, event and channel, and the kind of its dedupe key (the
-- rest of the key can be the id of a lifecycle attempt or a command made in the run)
messages AS (
  SELECT coalesce(m.billing_account_id::text, '') || coalesce(m.product_id::text, '')
         || m.event_type || m.channel || coalesce(split_part(m.dedupe_key, ':', 1), '') AS line
    FROM notification_message m WHERE (m.created_at AT TIME ZONE :'tz')::date = :'day')
SELECT 'products', count(*), md5(coalesce(string_agg(line, '|' ORDER BY line), '')) FROM products
UNION ALL
SELECT 'attempts', count(*), md5(coalesce(string_agg(line, '|' ORDER BY line), '')) FROM attempts
UNION ALL
SELECT 'zero', count(*), md5(coalesce(string_agg(line, '|' ORDER BY line), '')) FROM zero
UNION ALL
SELECT 'events', count(*), md5(coalesce(string_agg(line, '|' ORDER BY line), '')) FROM events
UNION ALL
SELECT 'messages', count(*), md5(coalesce(string_agg(line, '|' ORDER BY line), '')) FROM messages;
