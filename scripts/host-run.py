#!/usr/bin/env python3
"""Run a shell command on the Solrise EC2 host over AWS Systems Manager.

Port 22 is not reachable from every network that has the AWS credentials, but
SSM is: the instance role already carries AmazonSSMManagedInstanceCore, so
`send-command` reaches the host when `ssh ubuntu@<ip>` times out. That is what
this is for - a deploy or a diagnosis when SSH is not an option.

    scripts/host-run.py 'uptime'
    scripts/host-run.py --as-ubuntu 'podman ps'
    scripts/host-run.py --timeout 1800 --file infra/ansible/... /dev/null

The command runs as root unless --as-ubuntu is given; the containers are rootless
and live in ubuntu's user session, so anything touching `podman` must use
--as-ubuntu. Exit status mirrors the remote one: a non-zero remote exit, or a
failed/aborted command, exits non-zero here.

This is a convenience wrapper around `aws ssm send-command`. It exists because
`aws ssm send-command` itself is unusable with this CLI build: it aborts with
"badly formed help string" before it ever reaches AWS (its --parameters help text
trips the argument parser), which is why this goes through boto3 directly.
"""
from __future__ import annotations

import argparse
import base64
import sys
import time

import boto3
from botocore.exceptions import ClientError

INSTANCE_ID = "i-01c42248edf12fd9e"
REGION = "us-east-1"
TERMINAL = {"Success", "Failed", "Cancelled", "TimedOut"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", help="shell snippet to run on the host")
    parser.add_argument(
        "--as-ubuntu",
        action="store_true",
        help="run inside ubuntu's login shell (needed for podman / the rootless stack)",
    )
    parser.add_argument("--instance", default=INSTANCE_ID)
    parser.add_argument("--region", default=REGION)
    parser.add_argument("--timeout", type=int, default=600, help="seconds to wait")
    parser.add_argument("--tail", type=int, default=400, help="lines of output to show")
    parser.add_argument(
        "--put",
        nargs=2,
        action="append",
        default=[],
        metavar=("LOCAL", "REMOTE"),
        help="copy a local file to the host before running the command (repeatable)",
    )
    args = parser.parse_args()

    # Every command - uploads included - runs through the same wrapper, so a file
    # meant for ubuntu is not written as root by the untouched redirect.
    def wrap(cmd: str) -> str:
        if not args.as_ubuntu:
            return cmd
        # XDG_RUNTIME_DIR is what finds the rootless podman socket; a login shell
        # alone is not enough under send-command, which has no user session.
        return (
            "sudo -u ubuntu -i bash -lc "
            + _quote("export XDG_RUNTIME_DIR=/run/user/1000; " + cmd)
        )

    # Uploads go first, as their own commands. They travel base64-encoded because
    # the AWS-RunShellScript document loses the newlines inside a command, which
    # silently flattens anything multi-line. Writing beside the target and moving
    # into place sidesteps ownership: `>` cannot truncate a root-owned file, but
    # the directory is ubuntu's and `mv` only needs write access to that.
    commands = []
    for local, remote in args.put:
        with open(local, "rb") as handle:
            payload = base64.b64encode(handle.read()).decode("ascii")
        commands.append(
            wrap(f"printf %s {_quote(payload)} | base64 -d > {_quote(remote)}.slnew "
                 f"&& mv -f {_quote(remote)}.slnew {_quote(remote)}")
        )

    commands.append(wrap(args.command))

    ssm = boto3.client("ssm", region_name=args.region)
    # The document echoes the snippet, so the output shows what actually ran.
    response = ssm.send_command(
        InstanceIds=[args.instance],
        DocumentName="AWS-RunShellScript",
        # The document runs the snippet with `sh`, which is dash here: no
        # `set -o pipefail` and no bashisms. Keep the snippet portable.
        Parameters={"commands": commands},
        TimeoutSeconds=min(args.timeout, 2592000),
        Comment="solrise host-run",
    )
    command_id = response["Command"]["CommandId"]

    deadline = time.time() + args.timeout
    invocation = {}
    while time.time() < deadline:
        # SendCommand returns before the instance has registered the invocation;
        # GetCommandInvocation raises InvocationDoesNotExist for that short
        # window. Keep polling until the command shows up or the deadline passes.
        try:
            invocation = ssm.get_command_invocation(
                CommandId=command_id, InstanceId=args.instance
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "InvocationDoesNotExist":
                time.sleep(2)
                continue
            raise
        if invocation["Status"] in TERMINAL:
            break
        time.sleep(2)
    else:
        print(f"host-run: timed out after {args.timeout}s (command {command_id})",
              file=sys.stderr)
        return 124

    if invocation.get("StandardOutputContent"):
        print(_tail(invocation["StandardOutputContent"], args.tail))
    if invocation.get("StandardErrorContent"):
        print("--- stderr ---", file=sys.stderr)
        print(_tail(invocation["StandardErrorContent"], args.tail), file=sys.stderr)

    status = invocation["Status"]
    code = invocation.get("ResponseCode", 1)
    print(f"[host-run] {status} (exit {code})", file=sys.stderr)
    return 0 if status == "Success" and code == 0 else 1


def _quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def _tail(text: str, lines: int) -> str:
    parts = text.rstrip("\n").split("\n")
    if len(parts) <= lines:
        return "\n".join(parts)
    return "\n".join([f"... ({len(parts) - lines} earlier line(s) omitted)"] +
                     parts[-lines:])


if __name__ == "__main__":
    raise SystemExit(main())
