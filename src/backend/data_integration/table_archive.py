"""C01 owns the original columns. Archived rows do not enter a financial release."""


def archive(store, mid, actor, record, rows):
    key = record['id']
    if record['merchant_id'] != mid:
        raise PermissionError('archive scope mismatch')
    stored = store.get('Z1', 'table_file', mid, key)
    if not stored:
        with store.transaction(mid):
            if not store.get('Z1', 'table_values', mid, key):
                store.put('Z1', 'table_values', mid, key, dict(merchant_id=mid, rows=rows),
                          'data_integration', expected_version=0)
            store.put('Z1', 'table_file', mid, key, record, 'data_integration', expected_version=0)
            store.audit(mid, actor, 'table_archived', key,
                        dict(rows=len(rows), columns=len(record['headers']), unmapped=len(record['extra'])))
    return dict(merchant_id=mid, file=stored or record, duplicate=bool(stored))
