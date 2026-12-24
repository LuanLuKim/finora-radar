"""One versioned review per shop. Its version moves only when the content changes."""
from backend.shared_state.zones import ZoneStore

RUN_KIND = 'ChannelReviewRun'
RUN_KEY = 'current'
# Written by the earlier AI versions. Their content is never read again. Their version numbers
# still count, so an expected_version issued before the upgrade cannot match a newer review.
_LEGACY_RUN_KINDS = ('OptimizationRun', 'PreventionRun')


def publish(store: ZoneStore, merchant_id: str, release_id: str, key: str, rows: list[dict], *, context_guard) -> None:
    """The caller holds the merchant lock."""
    entry = store.get_entry('Z7a', RUN_KIND, merchant_id, RUN_KEY)
    if entry and entry['payload']['input_key'] == key:
        return
    store.put('Z7a', RUN_KIND, merchant_id, RUN_KEY, dict(input_key=key, release_id=release_id, rows=rows),
              'channel_review', entry['version'] if entry else 0, active_guard=context_guard,
              expected_release_id=release_id)


def recommendation_version(store: ZoneStore, merchant_id: str) -> int:
    return sum(entry['version'] for kind in (*_LEGACY_RUN_KINDS, RUN_KIND)
               if (entry := store.get_entry('Z7a', kind, merchant_id, RUN_KEY)))
