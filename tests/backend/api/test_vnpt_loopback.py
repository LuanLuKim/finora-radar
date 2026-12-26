def test_configurable_worker_ports(monkeypatch):
    from scripts.vnpt.test_ports import ports

    monkeypatch.setenv('FINORA_TEST_PORTS', '18073-18076')
    assert list(ports(18100,18200))==[18073,18074,18075,18076]
    monkeypatch.delenv('FINORA_TEST_PORTS')
    assert list(ports(18100,18200))==list(range(18100,18200))
