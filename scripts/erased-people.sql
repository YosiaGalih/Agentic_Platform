-- Who was erased: one JSON line for each, without a name (read by `python -m app.cli privacy-reapply`).
SELECT json_build_object('kind', kind, 'id', id, 'erased_at', erased_at, 'erased_by', erased_by)
FROM (
    SELECT 'KOPI_CUSTOMER' AS kind, id, erased_at, erased_by FROM app.kopi_customers
    UNION ALL
    SELECT 'CLIENT', id, erased_at, erased_by FROM app.clients
) AS people
WHERE erased_at IS NOT NULL
ORDER BY erased_at, id;
