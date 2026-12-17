"""Regression test for transient failures in the ECS metrics poller."""

import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "curl-cloudwatch.sh"


class CurlCloudwatchTests(unittest.TestCase):
    def test_transient_curl_failure_does_not_stop_later_scrapes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            curl_calls = root / "curl-calls"
            sleep_calls = root / "sleep-calls"
            curl = root / "curl"
            curl.write_text(
                "#!/usr/bin/env python3\n"
                "import os, pathlib, sys\n"
                "calls = pathlib.Path(os.environ['CURL_CALLS'])\n"
                "count = int(calls.read_text()) if calls.exists() else 0\n"
                "calls.write_text(str(count + 1))\n"
                "if count == 0:\n"
                "    print('curl: (7) connection refused', file=sys.stderr)\n"
                "    sys.exit(7)\n"
                "print('openclaw_message_delivery_total{status=\\\"ok\\\"} 1')\n"
                "print('unrelated_metric 99')\n"
            )
            curl.chmod(0o755)
            sleep = root / "sleep"
            sleep.write_text(
                "#!/usr/bin/env python3\n"
                "import os, pathlib, time\n"
                "calls = pathlib.Path(os.environ['SLEEP_CALLS'])\n"
                "count = int(calls.read_text()) if calls.exists() else 0\n"
                "calls.write_text(str(count + 1))\n"
                "time.sleep(0.02)\n"
            )
            sleep.chmod(0o755)

            env = os.environ.copy()
            env.update({
                "PATH": f"{root}{os.pathsep}{env['PATH']}",
                "CURL_CALLS": str(curl_calls),
                "SLEEP_CALLS": str(sleep_calls),
                "OPENCLAW_PROMETHEUS_URL": "http://localhost:18789/api/diagnostics/prometheus",
                "POLL_INTERVAL_SECONDS": "60",
            })
            process = subprocess.Popen(
                ["/bin/sh", str(SCRIPT)],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        self.fail("poller exited before retrying the failed scrape")
                    if sleep_calls.exists() and int(sleep_calls.read_text()) >= 2:
                        break
                    time.sleep(0.01)
                else:
                    self.fail("poller did not complete a second polling iteration")
            finally:
                process.terminate()
                try:
                    stdout, stderr = process.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    stdout, stderr = process.communicate(timeout=2)

            self.assertGreaterEqual(int(curl_calls.read_text()), 2)
            self.assertIn("openclaw_message_received_total{} 0", stdout)
            self.assertIn('openclaw_message_delivery_total{status="ok"} 1', stdout)
            self.assertNotIn("unrelated_metric", stdout)
            self.assertIn("curl-cloudwatch: scrape failed (curl exit 7)", stderr)


if __name__ == "__main__":
    unittest.main()
