"""Optional pytest plugin for simultaneous isolated workers. Set FINORA_TEST_PORTS=first-last."""
import errno
import os
import socketserver


def ports(start, stop):
    """Explicit isolated range shared by local mock servers and legacy test fixtures."""
    limits = os.getenv('FINORA_TEST_PORTS')
    if not limits:
        return range(start, stop)
    first, last = map(int, limits.split('-'))
    if not 1024 <= first <= last <= 65535:
        raise ValueError('Invalid test port range')
    return range(first, last + 1)


def pytest_configure(config):
    limits = os.getenv('FINORA_TEST_PORTS')
    if not limits:
        return
    allowed = ports(0, 0)
    bind = socketserver.TCPServer.server_bind

    def bind_local(server):
        if server.server_address not in (('localhost', 0), ('127.0.0.1', 0)):
            return bind(server)
        for port in allowed:
            server.server_address = ('127.0.0.1', port)
            try:
                return bind(server)
            except OSError as error:
                if error.errno != errno.EADDRINUSE:
                    raise
        raise OSError('No free loopback port in test range')

    socketserver.TCPServer.server_bind = bind_local
    config.add_cleanup(lambda: setattr(socketserver.TCPServer, 'server_bind', bind))
