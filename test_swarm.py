import unittest
from unittest.mock import patch

import hub_backend as hub


class SwarmTests(unittest.TestCase):
    def setUp(self):
        self.backend = hub.HubBackend()
        self.pipe = r"\\.\pipe\3dsmax-mcp-pid-101"

    def test_bad_inputs(self):
        for pid, action in [(True, "start"), (-2, "stop"), ("101", "preview"), (101, "script")]:
            self.assertFalse(self.backend.max_swarm(pid, action)["ok"])

    @patch.object(hub, "_read_max_instance_files")
    @patch.object(hub, "psutil")
    @patch.object(hub, "subprocess")
    def test_binding_and_status(self, proc, ps, instances):
        ps.Process.return_value.name.return_value = "3dsmax.exe"
        instances.return_value = {101: {"pipe": self.pipe + "1"}}
        self.assertFalse(self.backend.max_swarm(101, "start")["ok"])
        proc.run.assert_not_called()
        instances.return_value[101]["pipe"] = self.pipe
        proc.run.return_value.returncode = 0
        with patch.object(hub, "_probe_named_pipe", return_value=True), patch.object(
                hub, "_swarm_active", return_value=True), patch.object(hub, "MAX_RUNTIME"):
            self.assertTrue(self.backend.max_swarm(101, "start")["ok"])
            self.assertEqual(proc.run.call_args.kwargs["env"]["MCP_MAX_PIPE"], self.pipe)
            self.assertFalse(self.backend.max_swarm(101, "stop")["ok"])
