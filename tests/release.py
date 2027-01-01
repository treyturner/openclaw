"""Replay the OpenClaw updater and PR evidence without a registry or release dispatch."""
import base64
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from contextlib import chdir
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
helper = runpy.run_path(str(ROOT / ".github/scripts/release.py"))
resolve = runpy.run_path(str(ROOT / "tests/resolve-base.py"))["RESOLVER"]
repo = "treyturner/openclaw"
version = "2026.12.25"


class Evidence(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(self.root))
        self.pin = Path(helper["PIN"])
        self.pin.parent.mkdir()
        self.pin.write_text(version + "\n")
        self.env = dict(os.environ, GITHUB_OUTPUT=str(self.root / "output"), GITHUB_WORKSPACE=str(self.root),
                        PR_SOURCE_DIR=str(self.root), IMAGE_ROLE="sandbox-browser")
        self.enterContext(patch.dict(os.environ, self.env))

    def test_update(self):
        git = helper["git"]
        git("init", "-q")
        self.pin.write_text("2026.12.23\n")
        git("add", ".github/openclaw-version")

        def save():
            git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qam", "pin")
            return git("rev-parse", "HEAD").decode().strip()

        base = save()
        self.pin.write_text(version + "\n")
        head = save()
        env = dict(GITHUB_SHA=base, HEAD_SHA=head, RELEASE=version, PR_NUMBER="52", GITHUB_REPOSITORY=repo,
                   GITHUB_REPOSITORY_ID="1186495339", GITHUB_EVENT_NAME="schedule", GITHUB_RUN_ID="52992272158",
                   GITHUB_RUN_ATTEMPT="1", GATEWAY_DIGEST="sha256:" + "a" * 64)
        pr = dict(number=52, state="open", draft=False,
                  head=dict(ref="ci/openclaw-" + version, repo=dict(full_name=repo), sha=head),
                  base=dict(ref="main", repo=dict(full_name=repo), sha=base))
        release = dict(id=123, tag_name="v" + version, draft=False, prerelease=False, sha="c"*40)
        request = helper["request"]
        with patch.dict(request.__globals__, api=lambda path: pr if "/pulls/" in path else release):
            self.assertEqual(request(env)["release"]["commit"], "c"*40)
            git("checkout", "-q", "--detach", base)
            Path("README.md").touch()
            git("add", "README.md")
            env["GITHUB_SHA"] = pr["base"]["sha"] = save()
            self.assertEqual(request(env)["base"], base)
            self.pin.write_text("2026.12.24\n")
            env["GITHUB_SHA"] = pr["base"]["sha"] = save()
            with self.assertRaises(subprocess.CalledProcessError):
                request(env)
            env["GITHUB_SHA"] = pr["base"]["sha"] = base
            git("checkout", "-q", "--detach", head)
            with patch.dict(release, prerelease=True), self.assertRaises(ValueError):
                request(env)
            Path("repair").touch()
            git("add", "repair")
            env["HEAD_SHA"] = pr["head"]["sha"] = save()
            with self.assertRaises(ValueError):
                request(env)

    def test_browser_source(self):
        data = b"FROM unsupported:1\n"
        blob = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        obj = dict(type="file", encoding="base64", sha=blob, size=len(data), content=base64.b64encode(data))
        source = helper["source"]
        marker = Path("container-failure-sandbox-browser")

        def api(path):
            if "/commits/" in path:
                return {"sha": "c"*40}
            self.assertTrue(path.endswith("?ref=" + "c"*40))
            return obj

        with patch.dict(source.__globals__, api=api):
            with patch.dict(obj, size=500), self.assertRaises(ValueError):
                source("sandbox-browser", self.root)
            self.assertFalse(marker.exists())
            source("sandbox-browser", self.root)
        result = subprocess.run(["bash", "-euo", "pipefail", "-c", resolve], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(marker.read_bytes(), b"source\n")

    def test_gateway_metadata(self):
        marker = self.root / "failure"
        fake = self.root / "docker"
        fake.write_text('#!/bin/bash\nif [[ "$1" = image ]]; then echo "$CONFIG"; else exit 125; fi\n')
        fake.chmod(0o700)
        for config, classify in [("", False), ('{"User":"root","Env":[]}', True),
                                 ('{"User":"node","Env":["MCPORTER_CONFIG=/etc/mcporter/mcporter.json"]}', False)]:
            marker.unlink(missing_ok=True)
            env = dict(os.environ, CONTAINER_ASSERTION_FILE=str(marker), CONFIG=config,
                       PATH=str(self.root) + ":" + os.environ["PATH"])
            smoke = subprocess.run(["bash", ROOT / "tests/image-smoke.sh", "gateway", "fixture"],
                                   env=env, capture_output=True)
            self.assertNotEqual(smoke.returncode, 0)
            self.assertEqual(marker.exists(), classify, smoke.stderr)


if __name__ == "__main__":
    unittest.main()
