"""Offline regressions for WebUI state sync / rollback consistency (no window, mic, network or real keys)."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config
import model_client
import webui


class WebUIStateSyncRegressions(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = root
        cfg = config.default_config()
        cfg.update(data_dir=str(root))
        cfg['model']['cloud']['ai_config_path'] = str(root / 'ai-config.json')
        self.agent = self.enterContext(mock.patch.object(webui, 'DesktopAgent')).return_value
        self.agent.paths = {}
        self.agent.stop.event.is_set.return_value = False
        self.agent.stop.check.return_value = False
        self.enterContext(mock.patch.object(webui.threading, 'Thread'))
        self.enterContext(mock.patch.object(webui.script_recorder, 'cached_status', return_value={}))
        self.enterContext(mock.patch.object(webui, 'user32'))
        self.enterContext(mock.patch.object(webui, '_work_area_for_hwnd', return_value=(0, 0, 1920, 1020)))
        self.enterContext(mock.patch.object(webui, '_error_log'))
        self.api = webui.DesktopWebApi(cfg, str(root / 'agent-config.json'))
        self.api._bubble = mock.Mock()
        self.api._sync_overlay_anchor = mock.Mock()

    def _write_shared(self, model_name='shared-old'):
        p = Path(self.api.cfg['model']['cloud']['ai_config_path'])
        payload = {"baseUrl": "https://api.example.invalid/v1", "apiKey": "sk-fake-test-key", "model": model_name, "timeoutSec": 30}
        raw = b'\xef\xbb\xbf' + (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode('utf-8')
        p.write_bytes(raw)
        return p, raw

    def test_cloud_model_rollback_on_save_error_restores_memory_and_bytes(self):
        api = self.api
        p, raw = self._write_shared()
        cloud = api.cfg['model']['cloud']
        cloud['model_override'] = 'old-override'
        with mock.patch.object(webui, 'save_config', side_effect=OSError('simulated disk full')):
            r = api.set_cloud_model('new-model')
        self.assertFalse(r['ok'])
        self.assertEqual(cloud.get('model_override'), 'old-override')
        self.assertEqual(p.read_bytes(), raw)
        self.assertEqual(model_client._cloud_target(api.cfg)[1], 'old-override')

    def test_cloud_model_rollback_on_verify_mismatch_restores_memory_and_bytes(self):
        api = self.api
        p, raw = self._write_shared()
        cloud = api.cfg['model']['cloud']
        cloud['model_override'] = 'old-override'
        url = 'https://api.example.invalid/v1/chat/completions'
        calls = [
            (url, 'old-override', 'sk-fake-test-key', 30, str(p)),
            (url, 'wrong-model', 'sk-fake-test-key', 30, str(p)),
        ]
        with mock.patch.object(model_client, '_cloud_target', side_effect=calls), \
                mock.patch.object(webui, 'save_config', side_effect=lambda c, _path: None):
            r = api.set_cloud_model('new-model')
        self.assertFalse(r['ok'])
        self.assertEqual(cloud.get('model_override'), 'old-override')
        self.assertEqual(p.read_bytes(), raw)

    def test_restore_edge_hidden_keeps_saved_rect_until_geometry_succeeds(self):
        api = self.api
        api._edge_hide_saved = (10, 20, 600, 100)
        api.state['edge_hidden'] = True
        api._set_geometry = mock.Mock(return_value=False)
        self.assertFalse(api._restore_edge_hidden())
        self.assertEqual(api._edge_hide_saved, (10, 20, 600, 100))
        self.assertTrue(api.state['edge_hidden'])

        api._set_geometry.return_value = True
        self.assertTrue(api._restore_edge_hidden())
        self.assertIsNone(api._edge_hide_saved)
        self.assertFalse(api.state['edge_hidden'])

    def test_edge_auto_hide_marks_hidden_only_when_geometry_succeeds(self):
        api = self.api
        api._ui_settings()['edge_auto_hide'] = True
        api.state.update(mini=False, busy=False, continuous=False, voice_review=False, phase='idle', edge_hidden=False)
        api._edge_hide_saved = None
        api._edge_hide_last_activity = time.time() - 10
        api.hwnd = 42
        api._resolve_hwnd = mock.Mock(return_value=42)
        api._rect = mock.Mock(return_value=(0, 200, 600, 100))
        api._set_geometry = mock.Mock(return_value=False)
        with mock.patch.object(webui, '_cursor_pos', return_value=(1200, 800)):
            api._edge_auto_hide_tick()
        self.assertIsNone(api._edge_hide_saved)
        self.assertFalse(api.state.get('edge_hidden'))

    def test_accept_transcript_unexpected_error_reschedules_continuous_relisten(self):
        api = self.api
        api.state.update(continuous=True, voice_busy=True, phase='thinking', voice_review=False, listening_paused=False)
        api._continuous_epoch = 5
        api._schedule_continuous_relisten = mock.Mock()
        with mock.patch.object(api, 'submit', side_effect=RuntimeError('simulated submit crash')), \
                mock.patch.object(api, '_display_command', return_value=None):
            api._accept_transcript({'route': 'local'}, 1.0, False, '打开计算器', {}, api._voice_generation)
        self.assertFalse(api.state['voice_busy'])
        self.assertTrue(api.state['continuous'])
        self.assertEqual(api._schedule_continuous_relisten.call_count, 1)
        self.assertEqual(api._schedule_continuous_relisten.call_args[0], (5,))


if __name__ == '__main__':
    unittest.main(verbosity=2)
