"""The mobile-line service view over products and their network command history."""

from app.repository._sql import fetch_all


def product_ids(conn, ids):
    rows = fetch_all(
        conn,
        "SELECT DISTINCT product_id FROM network_command WHERE product_id = ANY(%s)",
        (ids,),
    )
    return {row["product_id"] for row in rows}


def page(conn, where, offset, limit):
    rows = fetch_all(
        conn,
        """
        SELECT v.* FROM (
            SELECT p.id, a.customer_id, c.name AS customer_name, latest.request,
                   dates.start_date, dates.end_date, resources.refs,
                   CASE
                     WHEN p.status = 'aborted' OR latest.kind = 'deactivate' THEN 'terminated'
                     WHEN latest.kind = 'suspend' THEN 'suspended'
                     WHEN latest.kind IS NULL THEN 'designed'
                     ELSE 'active'
                   END AS state
            FROM product p
            JOIN billing_account a ON a.id = p.billing_account_id
            JOIN customer c ON c.id = a.customer_id
            LEFT JOIN LATERAL (
                SELECT n.kind, n.request FROM network_command n
                WHERE n.product_id = p.id AND n.state = 'confirmed'
                ORDER BY n.due_date DESC, n.confirmed_at DESC, n.created_at DESC, n.id DESC
                LIMIT 1
            ) latest ON true
            JOIN LATERAL (
                SELECT min(n.confirmed_at) FILTER (WHERE n.kind = 'activate') AS start_date,
                       max(n.confirmed_at) FILTER (WHERE n.kind = 'deactivate') AS end_date
                FROM network_command n
                WHERE n.product_id = p.id
                HAVING count(*) > 0
            ) dates ON true
            LEFT JOIN LATERAL (
                SELECT jsonb_agg(jsonb_build_object('id', n.id, 'sim_type', n.sim_type)
                                 ORDER BY n.resource_specification_id DESC, n.id) AS refs
                FROM subscriber_number n
                WHERE (
                    (n.resource_specification_id = 'msisdn' AND n.value = latest.request->>'msisdn')
                    OR (n.resource_specification_id = 'imsi'
                        AND n.value = coalesce(latest.request->>'newImsi', latest.request->>'imsi'))
                )
                AND (
                    EXISTS (
                        SELECT FROM number_assignment na
                        WHERE na.product_id = p.id AND na.subscriber_number_id = n.id
                          AND na.cancelled_at IS NULL
                    )
                    OR (n.sim_product_id = p.id AND n.value = latest.request->>'newImsi')
                )
            ) resources ON true
            WHERE (%(id)s::uuid IS NULL OR p.id = %(id)s)
              AND (%(customer_id)s::uuid IS NULL OR a.customer_id = %(customer_id)s)
        ) v
        WHERE (%(state)s::text IS NULL OR v.state = %(state)s)
          AND (%(resource_id)s::uuid IS NULL
               OR v.refs @> jsonb_build_array(jsonb_build_object('id', %(resource_id)s::uuid)))
        ORDER BY v.id
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        {
            "id": where.get("id"),
            "customer_id": where.get("customer_id"),
            "state": where.get("state"),
            "resource_id": where.get("resource_id"),
            "limit": limit + 1,
            "offset": offset,
        },
    )
    return rows[:limit], len(rows) > limit
