# SPDX-License-Identifier: GPL-3.0-or-later
"""Read snapd state over its local API socket."""

import http.client
import json
import socket


class SnapdConnection(http.client.HTTPConnection):
    def __init__(self):
        super().__init__('localhost', timeout=60)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect('/run/snapd.socket')


def snapd_get(path):
    conn = SnapdConnection()
    try:
        conn.request('GET', path)
        response = conn.getresponse()
        body = response.read()
    finally:
        conn.close()
    if response.status != 200:
        raise RuntimeError(f'GET {path}: HTTP {response.status}: {body[:300]!r}')
    return body


def snapd_json(path):
    return json.loads(snapd_get(path))['result']
