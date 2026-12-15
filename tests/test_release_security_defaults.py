"""Offline checks for security-sensitive desktop and Compose defaults."""

import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


class ComposeSecurityDefaultsTests(unittest.TestCase):
    def test_published_development_ports_bind_loopback(self):
        compose = yaml.safe_load((ROOT / "docker-compose.yaml").read_text())
        ports = [port for service in compose["services"].values() for port in service.get("ports", [])]
        self.assertTrue(ports)
        for port in ports:
            with self.subTest(port=port):
                self.assertTrue(str(port).startswith("127.0.0.1:"))


class ElectronSecurityDefaultsTests(unittest.TestCase):
    def test_main_process_does_not_disable_chromium_sandbox(self):
        source = (ROOT / "desktop/electron/main.cjs").read_text()
        self.assertNotIn('appendSwitch("no-sandbox")', source)
        self.assertNotIn("disableSandbox(", source)


if __name__ == "__main__":
    unittest.main()
