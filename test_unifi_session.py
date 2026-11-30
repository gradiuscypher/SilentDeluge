"""Exercise the collector's HTTP exchange without a console or real credentials."""

from http.client import HTTPSConnection
from io import BytesIO
import json
import os
import ssl
import unittest
from unittest.mock import patch

from source_unifi import collect


CONFIG = {'enabled': True, 'base_url': 'https://console.example.test:8443', 'site': 'stage',
          'username_env': 'TEST_LOCAL_USER', 'password_env': 'TEST_LOCAL_PASS'}
EMPTY = b'{"meta":{"rc":"ok"},"data":[]}'


def response(body=b'', headers=(), status=200):
    lines = [f'HTTP/1.1 {status} Synthetic', f'Content-Length: {len(body)}', *headers, '', '']
    return '\r\n'.join(lines).encode() + body


class Wire:
    def __init__(self, answer):
        self.answer = answer
        self.request = bytearray()

    def sendall(self, chunk):
        self.request.extend(chunk)

    def makefile(self, mode):
        return BytesIO(self.answer)

    def close(self):
        pass


class LocalAccountTest(unittest.TestCase):
    def collect(self, *answers, config=CONFIG):
        wires = []
        pending = iter(answers)

        def connection(host, port, *, timeout, context):
            self.assertEqual((host, port), ('console.example.test', 8443))
            self.assertTrue(context.check_hostname)
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            conn = HTTPSConnection(host, port, context=context, timeout=timeout)
            answer = next(pending)
            if isinstance(answer, Exception):
                raise answer
            wire = Wire(answer)
            conn.sock = wire
            wires.append(wire)
            return conn

        with patch.dict(os.environ, {'TEST_LOCAL_USER': 'inventory-viewer', 'TEST_LOCAL_PASS': 'secret☃',
                                     'HTTPS_PROXY': 'https://elsewhere.invalid'}, clear=True), \
                patch('source_unifi.HTTPSConnection', side_effect=connection):
            sections = collect(config)
        self.assertIsNone(next(pending, None))
        return [s['outcome'] for s in sections], [bytes(wire.request) for wire in wires]

    def test_password_only_on_login_cookie_only_to_console(self):
        login = response(b'{}', ('Set-Cookie: TOKEN=abc.def; Path=/; HttpOnly; Secure',
                                  'Set-Cookie: other=private; Path=/', 'X-CSRF-Token: example'))
        outcomes, requests = self.collect(login, response(EMPTY), response(EMPTY), response(status=204))
        self.assertEqual(outcomes, ['complete', 'complete'])
        self.assertEqual([r.split(b'\r\n')[0] for r in requests], [
            b'POST /api/auth/login HTTP/1.1', b'GET /proxy/network/api/s/stage/stat/device HTTP/1.1',
            b'GET /proxy/network/api/s/stage/stat/sta HTTP/1.1', b'POST /api/auth/logout HTTP/1.1'])
        self.assertEqual(json.loads(requests[0].split(b'\r\n\r\n')[1]),
                         {'username': 'inventory-viewer', 'password': 'secret☃', 'rememberMe': False})
        for wire in requests[1:]:
            self.assertIn(b'\r\nCookie: TOKEN=abc.def\r\n', wire)
            self.assertIn(b'\r\nX-CSRF-Token: example\r\n', wire)
            self.assertNotIn(b'other=', wire)
            self.assertNotIn(b'secret', wire)

    def test_rejected_login_never_fetches_inventory_or_follows_redirect(self):
        for answer in (response(status=401), response(headers=('Set-Cookie: other=nope',)),
                       response(headers=('Location: https://elsewhere.invalid/',), status=307),
                       ssl.SSLCertVerificationError()):
            with self.subTest(answer=answer):
                outcomes, _ = self.collect(answer)
                self.assertEqual(outcomes, ['failed', 'failed'])

    def test_disabled_key_only_or_incomplete_local_config_never_connects(self):
        for changes in ({'enabled': False}, {'username_env': 'UNSET'}, {'password_env': ''},
                        {'base_url': 'http://console.example.test'}, {'site': '../other'},
                        {'site': None, 'api_key_env': 'OLD_KEY', 'site_id': 'old-id'}):
            with self.subTest(changes=changes):
                self.assertEqual(self.collect(config={**CONFIG, **changes}), (['failed', 'failed'], []))
