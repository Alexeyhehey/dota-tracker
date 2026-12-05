import contextlib
import io
import json
import subprocess
import unittest
from unittest.mock import patch

from tracker import mcp_server as mcp


class McpTest(unittest.TestCase):
    def message(self, request):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            mcp.dispatch(request)
        return json.loads(out.getvalue())

    def request(self, method, params):
        return self.message({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    def test_unsupported_version_gets_the_server_version(self):
        reply = self.request("initialize", {"protocolVersion": "2099-01-01"})
        self.assertEqual(reply["result"]["protocolVersion"], mcp.PROTOCOL_VERSION)

    def test_invalid_request_preserves_session(self):
        self.assertEqual(self.message([])["error"]["code"], -32600)
        self.assertEqual(self.request("ping", {})["result"], {})

    @patch.object(mcp.draft, "main")
    def test_draft_reports_picks_without_shell_or_cli(self, cli):
        reply = self.request("tools/call", {"name": "dota_draft", "arguments": {"enemies": "axe lion"}})
        cli.assert_not_called()
        self.assertFalse(reply["result"]["isError"])
        self.assertIn("Axe", reply["result"]["content"][0]["text"])

    @patch.object(mcp.subprocess, "run")
    def test_refresh_reports_subprocess_failure(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, stdout="", stderr="temporary")
        reply = self.request("tools/call", {"name": "dota_refresh", "arguments": {}})
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(reply["result"]["content"][0]["text"], "temporary")
