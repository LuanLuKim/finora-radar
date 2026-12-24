"""Append one observed comparison for an exact trial, source and post-release."""
from backend.common.canonical import digest
from backend.shared_state.errors import VersionConflict


def publish_observation(store, release, event, trial, metrics):
    mid = release.merchant_id
    observation = dict(merchant_id=mid, event_id=event['event_id'], source_refs=event['subject_refs'],
                       initial_release_id=trial['initial_release_id'], release_id=release.release_id,
                       snapshot_digest=release.input_versions['snapshot_digest'],
                       selection_version=trial['selection_version'], trial_version=trial['version'],
                       channel=trial['channel'], method=trial['method'], decision=trial['decision'],
                       start=trial['start'], days=trial['days'], measured_on=release.as_of[:10], metrics=metrics)
    key = digest([event['event_id'], trial['channel']])
    try:
        store.put('Z7b', 'MonitoringComparison', mid, key, observation, 'channel_review', 0,
                  expected_release_id=release.release_id)
    except VersionConflict:
        if store.get('Z7b', 'MonitoringComparison', mid, key) != observation:
            raise
    return observation
