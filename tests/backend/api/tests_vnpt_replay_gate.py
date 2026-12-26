"""Standalone gate for the receiver owner. Run explicitly in A, then again after integration."""
from test_vnpt_mock_accounting import sample, send, session  # noqa: F401


def test_old_document_after_cancel(session, tmp_path):
    track = send(session, sample(tmp_path/'cases',200000,100000),'gui_ban_cu')['track']
    print(track)
    assert (track[-1]['open'], track[-1]['version']) == (150000, 2)
