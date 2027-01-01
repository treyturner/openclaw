"""Bind PR evidence to the release and record the initial clean updater request."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

PIN = ".github/openclaw-version"
UPSTREAM = "repos/openclaw/openclaw"
VERSION = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"


def require(ok):
    if not ok:
        raise ValueError("unexpected release or PR evidence")


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", path]))


def git(*args):
    return subprocess.check_output(["git", *args])


def commit(version):
    require(re.fullmatch(r"[0-9]{4}\.[0-9]+\.[0-9]+([.-][a-zA-Z0-9.-]+)?", version))
    sha = api(f"{UPSTREAM}/commits/refs/tags/v{version}")["sha"]
    require(re.fullmatch("[a-f0-9]{40}", sha))
    return sha


def source(role, root):
    version = Path(PIN).read_text().strip()
    sha = commit(version)
    evidence = {"commit": sha}
    if role == "sandbox-browser":
        # Classify an incompatible format only after verifying the complete Git blob.
        obj = api(f"{UPSTREAM}/contents/scripts/docker/sandbox/Dockerfile.browser?ref={sha}")
        contents = base64.b64decode(obj["content"])
        blob = hashlib.sha1(f"blob {len(contents)}\0".encode() + contents).hexdigest()
        require(obj["type"] == "file" and obj["encoding"] == "base64" and
                0 < len(contents) == obj["size"] and blob == obj["sha"])
        evidence["blob"] = blob
        (root / "Dockerfile.browser").write_bytes(contents)
    (root / f"container-source-{role}.json").write_text(json.dumps(evidence))
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"version={version}", file=output)


def request(env):
    producer, head, version = env["GITHUB_SHA"], env["HEAD_SHA"], env["RELEASE"]
    number, repo = int(env["PR_NUMBER"]), env["GITHUB_REPOSITORY"]
    require(re.fullmatch(VERSION, version) and re.fullmatch("[a-f0-9]{40}", head))
    pr = api(f"repos/{repo}/pulls/{number}")
    require(pr["number"] == number and pr["state"] == "open" and pr["draft"] is False
            and pr["head"]["repo"]["full_name"] == repo == pr["base"]["repo"]["full_name"]
            and pr["head"]["ref"] == "ci/openclaw-" + version and pr["head"]["sha"] == head
            and pr["base"]["ref"] == "main" and pr["base"]["sha"] == producer)
    # A previous clean proposal can predate unrelated changes on main.
    # Never refresh intent for a second commit or a changed base pin.
    base = git("show", "-s", "--format=%P", head).decode().strip()
    require(re.fullmatch("[0-9a-f]{40}", base))
    require(git("diff", "--name-only", base, head) == (PIN + "\n").encode())
    git("merge-base", "--is-ancestor", base, producer)
    git("diff", "--exit-code", base, producer, "--", PIN)
    for rev in (base, head):
        require(git("ls-tree", rev, PIN).startswith(b"100644 blob "))
    old = git("show", f"{base}:{PIN}").decode()
    require(re.fullmatch(VERSION + "\n", old) and
            tuple(map(int, old.split("."))) < tuple(map(int, version.split("."))) and
            git("show", f"{head}:{PIN}") == (version + "\n").encode())
    release = api(f"{UPSTREAM}/releases/tags/v{version}")
    require(release["tag_name"] == "v" + version and not release["prerelease"] and not release["draft"]
            and re.fullmatch("sha256:[a-f0-9]{64}", env["GATEWAY_DIGEST"]))
    return dict(repository=env["GITHUB_REPOSITORY_ID"], base=base, producer=producer,
                event=env["GITHUB_EVENT_NAME"], run=int(env["GITHUB_RUN_ID"]),
                attempt=int(env["GITHUB_RUN_ATTEMPT"]), pr=number, head=head,
                old=old.strip(), new=version, gateway_digest=env["GATEWAY_DIGEST"],
                release=dict(id=release["id"], tag="v" + version, commit=commit(version)))


if __name__ == "__main__":
    root = Path(os.environ["RUNNER_TEMP"])
    if sys.argv[1] == "request":
        (root / "request.json").write_text(json.dumps(request(os.environ)))
    else:
        source(sys.argv[1], root)
