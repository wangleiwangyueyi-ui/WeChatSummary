import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import liquid_backend as lb


class LiquidBackendTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {
            'wechat_dir': '',
            'export_dir': '',
            'proxy_url': '',
            'model': 'gemini-3.5-flash-lite',
            'enable_image_ocr': True,
            'enable_voice_asr': False,
            'max_api_calls': 100,
            'enabled': False,
            'schedule_times': '17:50',
            'selected_groups': {'12345@chatroom': '研发核心群'},
        }
        self.secrets = {'db_keys': {'contact': 'aa' * 32}, 'image_key_hex': 'bb' * 16}
        self.p_cfg = patch.object(lb, 'load_config', return_value=dict(self.cfg))
        self.p_sec = patch.object(lb, 'load_secrets', return_value=dict(self.secrets))
        self.p_save_cfg = patch.object(lb, 'save_config')
        self.p_save_sec = patch.object(lb, 'save_secrets')
        self._tmpdir = tempfile.TemporaryDirectory()
        self.p_data_dir = patch.object(lb, 'DATA_DIR', Path(self._tmpdir.name))
        self.p_data_dir.start()
        self.p_cfg.start()
        self.p_sec.start()
        self.mock_save_cfg = self.p_save_cfg.start()
        self.p_save_sec.start()
        self.backend = lb.LiquidBackend()
        self.server = lb.LiquidHTTPServer(self.backend)
        self.base_url = self.server.start().rstrip('/')

    def tearDown(self):
        self.backend.closing = True
        self.server.stop()
        self.p_cfg.stop()
        self.p_sec.stop()
        self.p_save_cfg.stop()
        self.p_save_sec.stop()
        self.p_data_dir.stop()
        self._tmpdir.cleanup()

    def _request(self, method: str, path: str, body: dict | None = None, token: str | None = 'auto'):
        headers = {}
        if token == 'auto':
            headers['X-Liquid-Token'] = self.backend.token
        elif token:
            headers['X-Liquid-Token'] = token
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(self.base_url + path, data=data, headers=headers, method=method)
        opener = build_opener(ProxyHandler({}))
        with opener.open(req, timeout=5) as resp:
            return resp.status, resp.read().decode('utf-8')

    def test_auth_token_guard_and_index_injection(self):
        with self.assertRaises(HTTPError) as ctx:
            self._request('GET', '/api/state', token=None)
        self.assertEqual(ctx.exception.code, 403)

        status, raw = self._request('GET', '/api/state')
        self.assertEqual(status, 200)
        state = json.loads(raw)
        self.assertEqual(state['version'], lb.VERSION)
        self.assertTrue(state['hasDbKeys'])
        self.assertTrue(state['hasImageKey'])

        status_html, html = self._request('GET', '/', token=None)
        self.assertEqual(status_html, 200)
        self.assertIn('window.__LIQUID_TOKEN__=', html)
        self.assertIn(self.backend.token, html)

    def test_unified_chats_default_active_vs_full_search_blob(self):
        # Simulate 2 groups + 2500 personal friends where only 3 personal friends are recently active
        catalog = {
            '12345@chatroom': '研发核心群',
            '67890@chatroom': '产品讨论群',
        }
        aliases = {}
        for i in range(2500):
            uid = f'wxid_friend_{i:04d}'
            catalog[uid] = f'好友备注_{i:04d}'
            aliases[uid] = [f'昵称_{i:04d}', f'alias_{i:04d}']
        active = {'wxid_friend_0001', 'wxid_friend_0002', 'wxid_friend_0003'}

        with self.backend.lock:
            self.backend.groups = catalog
            self.backend.group_aliases = aliases
            self.backend.active_personal = active

        _, raw = self._request('GET', '/api/chats')
        payload = json.loads(raw)
        self.assertEqual(payload['groupTotal'], 2)
        self.assertEqual(payload['personTotal'], 2500)
        self.assertEqual(payload['activePersonalTotal'], 3)
        self.assertTrue(payload['hasActiveFilter'])

        default_visible = [it for it in payload['items'] if it['defaultVisible']]
        # Only 2 groups + 3 active personal contacts should be visible by default
        self.assertEqual(len(default_visible), 5)
        # All 2500 friends remain searchable when user types in search box
        deep_friend = next(it for it in payload['items'] if it['id'] == 'wxid_friend_1999')
        self.assertFalse(deep_friend['defaultVisible'])
        self.assertIn('alias_1999', deep_friend['searchBlob'])

    def test_daily_schedule_strictly_group_only(self):
        with self.backend.lock:
            self.backend.groups = {
                '12345@chatroom': '研发核心群',
                'wxid_alice': 'Alice',
            }

        # Pure personal contact selection must be rejected for daily schedule
        with self.assertRaises(HTTPError) as ctx:
            self._request(
                'POST',
                '/api/schedule/save',
                {'rooms': ['wxid_alice'], 'schedule_times': '18:00'},
            )
        self.assertEqual(ctx.exception.code, 400)

        # Mixed selection keeps only @chatroom and reports ignoredPersonal = 1
        status, raw = self._request(
            'POST',
            '/api/schedule/save',
            {'rooms': ['12345@chatroom', 'wxid_alice'], 'schedule_times': '09:30, 18:00'},
        )
        self.assertEqual(status, 200)
        res = json.loads(raw)
        self.assertTrue(res['ok'])
        self.assertEqual(res['ignoredPersonal'], 1)
        self.assertEqual(list(self.backend.cfg['selected_groups'].keys()), ['12345@chatroom'])


if __name__ == '__main__':
    unittest.main()
