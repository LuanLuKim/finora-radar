"""Version fence exposed by C10 for owner strategy commands and reads."""
from backend.channel_review.artifacts import recommendation_version


def strategy_version(store, mid):
    revision = store.get_entry('Z10', 'strategy_revision', mid, 'current')
    return recommendation_version(store, mid) + (revision['version'] if revision else 0)
