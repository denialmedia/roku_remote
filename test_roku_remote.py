import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import roku_remote


class FakeRoku:
    instances = []

    def __init__(self, host):
        self.host = host
        self.posts = []
        self.__class__.instances.append(self)

    def _post(self, path):
        self.posts.append(path)


class DeviceCacheTests(unittest.TestCase):
    def test_current_device_info_is_normalized_and_tv_power_is_detected(self):
        class DiscoveredDevice:
            host = "192.168.1.20"

            def _get(self, path):
                self.path = path
                return b"""<device-info>
                    <model-name>Roku TV 4K</model-name>
                    <serial-number>serial-1</serial-number>
                    <user-device-name>Living Room</user-device-name>
                    <is-tv>true</is-tv>
                    <is-stick>false</is-stick>
                </device-info>"""

        device = DiscoveredDevice()
        record = roku_remote._device_record(device, now=100)

        self.assertEqual(device.path, "/query/device-info")
        self.assertEqual(record["name"], "Living Room")
        self.assertEqual(record["model"], "Roku TV 4K")
        self.assertTrue(record["supports_power"])
        self.assertEqual(record["last_seen"], 100)

    def test_merge_updates_known_devices_and_expires_long_missing_devices(self):
        now = 1_000
        cached = [
            {
                "ip": "192.168.1.10",
                "name": "Living Room",
                "serial": "same-device",
                "last_seen": now - 10,
            },
            {
                "ip": "192.168.1.11",
                "name": "Bedroom",
                "serial": "recently-offline",
                "last_seen": now - 50,
            },
            {
                "ip": "192.168.1.12",
                "name": "Old Device",
                "serial": "expired",
                "last_seen": now - 500,
            },
        ]
        discovered = [
            {
                "ip": "192.168.1.25",
                "name": "Living Room",
                "serial": "same-device",
                "last_seen": now,
            }
        ]

        with patch.object(roku_remote, "DEVICE_STALE_SECONDS", 100):
            merged = roku_remote._merge_devices(cached, discovered, now)

        self.assertEqual(
            {device["ip"] for device in merged},
            {"192.168.1.11", "192.168.1.25"},
        )


class RemoteApiTests(unittest.TestCase):
    def setUp(self):
        FakeRoku.instances = []
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.cache_patch = patch.object(
            roku_remote,
            "CACHE_FILE",
            Path(self.temporary_directory.name) / "devices.json",
        )
        self.cache_patch.start()
        roku_remote._write_cache(
            {
                "last_refresh": time.time(),
                "devices": [
                    {
                        "ip": "192.168.1.20",
                        "name": "Living Room",
                        "serial": "tv",
                        "supports_power": True,
                        "last_seen": time.time(),
                    },
                    {
                        "ip": "192.168.1.21",
                        "name": "Streaming Stick",
                        "serial": "stick",
                        "supports_power": False,
                        "last_seen": time.time(),
                    },
                ],
            }
        )
        self.client = roku_remote.app.test_client()

    def tearDown(self):
        self.cache_patch.stop()
        self.temporary_directory.cleanup()

    @patch.object(roku_remote, "Roku", FakeRoku)
    def test_power_commands_are_sent_only_to_supported_tvs(self):
        response = self.client.post(
            "/command",
            json={"ip": "192.168.1.20", "command": "poweroff"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(FakeRoku.instances[-1].posts, ["/keypress/PowerOff"])

        response = self.client.post(
            "/command",
            json={"ip": "192.168.1.21", "command": "poweron"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("only available for Roku TVs", response.get_json()["message"])

    @patch.object(roku_remote, "Roku", FakeRoku)
    def test_native_roku_search_uses_direct_system_launch(self):
        response = self.client.post("/search/open", json={"ip": "192.168.1.21"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            FakeRoku.instances[-1].posts,
            ["/launch/562859?ui-location=search"],
        )

    @patch.object(roku_remote, "Roku", FakeRoku)
    def test_keyboard_text_is_sent_as_encoded_literal_keypresses(self):
        response = self.client.post(
            "/keypress", json={"ip": "192.168.1.20", "text": "A €"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            FakeRoku.instances[-1].posts,
            [
                "/keypress/Lit_A",
                "/keypress/Lit_%20",
                "/keypress/Lit_%E2%82%AC",
            ],
        )

    @patch.object(roku_remote, "Roku", FakeRoku)
    def test_instant_replay_uses_roku_replay_key(self):
        response = self.client.post(
            "/command",
            json={"ip": "192.168.1.20", "command": "instantreplay"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(FakeRoku.instances[-1].posts, ["/keypress/InstantReplay"])


if __name__ == "__main__":
    unittest.main()
