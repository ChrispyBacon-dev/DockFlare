"""Run with PYTHONPATH=dockflare python -m unittest discover -s tests."""

import os
import unittest
from unittest.mock import patch

from docker.errors import NotFound

# Importing the Flask app normally connects to the local Docker daemon.
with patch("docker.from_env"), patch.dict(os.environ, {}, clear=True):
    from app import app
    from app.core import tunnel_manager as manager


class CloudflaredEdgeIPTests(unittest.TestCase):
    def setUp(self):
        self.client = self.enterContext(patch.object(manager, "docker_client"))
        self.enterContext(patch.object(manager, "time"))
        self.enterContext(patch.dict(manager.tunnel_state, token="test-token"))
        self.enterContext(patch.dict(manager.cloudflared_agent_state))
        self.enterContext(patch.dict(app.config, CLOUDFLARED_CONTAINER_NAME="test"))
        self.config = self.enterContext(patch.object(manager, "config"))
        self.config.USE_EXTERNAL_CLOUDFLARED = False
        self.config.CLOUDFLARED_NETWORK_NAME = "test-net"
        self.config.CLOUDFLARED_IMAGE = "cloudflare/cloudflared:latest"
        self.config.CLOUDFLARED_METRICS_PORT = "2000"
        self.container = self.client.containers.get.return_value
        self.container.status = "running"
        self.container.image.tags = [self.config.CLOUDFLARED_IMAGE]
        self.container.attrs = {
            "HostConfig": {"NetworkMode": "test-net", "PortBindings": {"2000/tcp": []}},
            "Config": {
                "Labels": {"managed-by": "dockflare"},
                "Env": ["OTHER=value=1", "TUNNEL_EDGE_IP_VERSION_EXTRA=6"],
            },
        }

    def reconcile(self, version):
        self.config.CLOUDFLARED_EDGE_IP_VERSION = version
        return manager.start_cloudflared_container()

    def test_create(self):
        self.client.containers.get.side_effect = NotFound("missing")
        for version in (None, "4", "6", "auto"):
            with self.subTest(version=version):
                self.assertTrue(self.reconcile(version))
                params = self.client.containers.run.call_args.kwargs
                if version is None:
                    self.assertNotIn("environment", params)
                else:
                    self.assertEqual(
                        params["environment"], {"TUNNEL_EDGE_IP_VERSION": version}
                    )
                self.assertEqual(params["labels"]["managed-by"], "dockflare")
                self.assertEqual(params["ports"], {"2000/tcp": 2000})
                self.assertEqual(params["command"][-2:], ["--token", "test-token"])

    def test_matching_container_is_reused(self):
        self.assertTrue(self.reconcile(None))
        self.container.attrs["Config"]["Env"].append("TUNNEL_EDGE_IP_VERSION=6")
        self.assertTrue(self.reconcile("6"))
        self.container.remove.assert_not_called()
        self.client.containers.run.assert_not_called()

    def test_change_and_removal_recreate_once(self):
        for old, new in ((None, "auto"), ("4", "6"), ("auto", None)):
            with self.subTest(old=old, new=new):
                self.client.reset_mock()
                config = self.container.attrs["Config"]
                config["Env"] = [f"TUNNEL_EDGE_IP_VERSION={old}"] if old else None
                self.assertTrue(self.reconcile(new))
                params = self.client.containers.run.call_args.kwargs
                env = params.get("environment", {})
                config["Env"] = [f"{key}={value}" for key, value in env.items()]
                self.assertTrue(self.reconcile(new))
                self.container.remove.assert_called_once_with(force=True)
                self.client.containers.run.assert_called_once()

    def test_unowned_container_survives_override_removal(self):
        config = self.container.attrs["Config"]
        config["Env"].append("TUNNEL_EDGE_IP_VERSION=6")
        for labels in (None, {}, {"managed-by": "other"}):
            with self.subTest(labels=labels):
                config["Labels"] = labels
                with self.assertLogs(level="ERROR"):
                    self.assertFalse(self.reconcile(None))
                self.assertIn(
                    "managed-by=dockflare",
                    manager.cloudflared_agent_state["last_action_status"],
                )
        self.container.remove.assert_not_called()
        self.client.images.pull.assert_not_called()
        self.client.containers.run.assert_not_called()

    def test_unowned_container_is_not_started_or_stopped(self):
        del self.container.attrs["Config"]["Labels"]
        with self.assertLogs(level="ERROR"):
            self.container.status = "exited"
            self.assertFalse(self.reconcile(None))
            self.container.status = "running"
            self.assertFalse(manager.stop_cloudflared_container())
        self.container.start.assert_not_called()
        self.container.stop.assert_not_called()

    def test_unowned_container_does_not_report_a_running_connector(self):
        self.container.attrs["Config"]["Labels"] = {}
        manager.cloudflared_agent_state["container_status"] = "unknown"
        manager.update_cloudflared_container_status()
        self.assertEqual(
            manager.cloudflared_agent_state["container_status"], "not_found"
        )

    def test_invalid_setting_preserves_container(self):
        for value in ("", "invalid"):
            with self.assertLogs(level="ERROR") as logs:
                self.assertFalse(self.reconcile(value))
            self.assertIn("CLOUDFLARED_EDGE_IP_VERSION", logs.output[0])
            self.assertNotIn("invalid", logs.output[0])
        self.assertEqual(self.client.mock_calls, [])

    def test_external_mode_ignores_setting(self):
        self.config.USE_EXTERNAL_CLOUDFLARED = True
        with self.assertNoLogs(level="ERROR"):
            self.assertFalse(self.reconcile("invalid"))
        self.assertEqual(self.client.mock_calls, [])
