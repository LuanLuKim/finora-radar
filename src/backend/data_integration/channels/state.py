"""One optimistic Z1 head per shop. SQLite also retains previous observations and decisions."""


def load(store, mid):
    row = store.get_artifact(mid,'Z1','ChannelState','channels')
    return (row['version'],row['payload']) if row else (0,{})


def save(store, mid, version, state, release_id):
    store.put_artifact(mid,'Z1','ChannelState','channels',dict(author='data_integration',payload=state,
                       expected_version=version,expected_release_id=release_id))
