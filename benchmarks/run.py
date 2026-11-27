"""Run identical Locust profiles across worker counts and save real telemetry."""

import argparse
import csv
import json
import os
import platform
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import requests

ROOT = Path(__file__).resolve().parent.parent


def compose(*args: str) -> str:
    return subprocess.check_output(
        ["docker", "compose", *args],
        cwd=ROOT,
        text=True,
        encoding="utf-8",
    ).strip()


def sql(statement: str) -> str:
    return compose(
        "exec", "-T", "postgres", "psql", "-U", "flowforge", "-d", "flowforge", "-Atc", statement
    )


def wait_for_idle() -> None:
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        remaining = sql(
            "SELECT count(*) FROM executions WHERE status IN ('pending','running') "
            "AND input->>'source' = 'locust';"
        )
        if int(remaining) == 0:
            return
        time.sleep(1)
    raise TimeoutError("Work from the preceding load trial did not settle")


def completed_executions(trial: str) -> dict[str, int | float | None]:
    latency = "extract(epoch from (finished_at - created_at)) * 1000"
    data = sql(
        "SELECT count(*), count(*) FILTER (WHERE status = 'succeeded'), "
        "count(*) FILTER (WHERE status = 'failed'), "
        + ", ".join(
            f"percentile_cont({p}) WITHIN GROUP (ORDER BY {latency})" for p in (0.50, 0.95, 0.99)
        )
        + f" FROM executions WHERE input->>'trial' = '{trial}';"
    ).split("|")
    return {
        "accepted": int(data[0]),
        "succeeded": int(data[1]),
        "failed": int(data[2]),
        **{
            f"p{p}_ms": round(float(value), 2) if value else None
            for p, value in zip((50, 95, 99), data[3:], strict=True)
        },
    }


def snapshot(target: Path, seconds: float) -> None:
    container_ids = compose("ps", "-q").splitlines()
    raw = subprocess.check_output(
        ["docker", "stats", "--no-stream", "--format", "{{json .}}", *container_ids],
        text=True,
        encoding="utf-8",
    )
    queues = compose(
        "exec",
        "-T",
        "rabbitmq",
        "rabbitmqctl",
        "-q",
        "list_queues",
        "name",
        "messages_ready",
        "messages_unacknowledged",
    )
    with target.open("a", encoding="utf-8") as stream:
        stream.write(
            json.dumps(
                {
                    "elapsed_sec": round(seconds, 2),
                    "containers": [json.loads(line) for line in raw.splitlines() if line.strip()],
                    "rabbitmq_queues": queues.splitlines(),
                }
            )
            + "\n"
        )


def profile(target: Path, workers: int, users: int, seconds: int, origin: str) -> int:
    wait_for_idle()
    trial = uuid4().hex
    start = datetime.now(UTC)
    command = [
        sys.executable,
        "-m",
        "locust",
        "-f",
        str(ROOT / "benchmarks" / "locustfile.py"),
        "--host",
        origin,
        "--headless",
        "--users",
        str(users),
        "--spawn-rate",
        str(users),
        "--run-time",
        f"{seconds}s",
        "--stop-timeout",
        "15",
        "--csv",
        str(target),
        "--csv-full-history",
        "--exit-code-on-error",
        "1",
    ]
    clock = time.monotonic()
    with target.with_suffix(".log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            command,
            stdout=log,
            stderr=subprocess.STDOUT,
            cwd=ROOT,
            env={**os.environ, "FLOWFORGE_BENCH_TRIAL": trial},
        )
        try:
            while process.poll() is None:
                snapshot(target.with_suffix(".resources.jsonl"), time.monotonic() - clock)
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)

    finished = datetime.now(UTC)
    wait_for_idle()
    settled = datetime.now(UTC)
    retry_count = sql(
        "SELECT count(*) FROM execution_events JOIN executions ON executions.id = execution_events.execution_id "
        f"WHERE kind = 'node.retry_scheduled' AND executions.input->>'trial' = '{trial}';"
    )
    with target.with_name(target.name + "_stats.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    summary = {
        "started_at": start.isoformat(),
        "finished_at": finished.isoformat(),
        "settled_at": settled.isoformat(),
        "workers": workers,
        "users": users,
        "seconds": seconds,
        "retries": int(retry_count),
        "locust_exit_code": process.returncode,
        "requests": rows,
        "persisted_executions": completed_executions(trial),
    }
    target.with_suffix(".json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return process.returncode


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", nargs="+", type=int, default=[10, 50, 100])
    parser.add_argument("--workers", nargs="+", type=int, default=[1, 3])
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    if min(*options.users, *options.workers, options.seconds) < 1:
        parser.error("Users, workers and seconds must be positive.")
    output = options.output.resolve()
    output.mkdir(parents=True, exist_ok=False)

    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
        key, equals, value = line.partition("=")
        if equals:
            os.environ.setdefault(key, value)
    origin = os.environ["FLOWFORGE_ORIGIN"]
    with requests.Session() as client:
        response = client.post(
            f"{origin}/api/v1/auth/login",
            headers={"Origin": origin},
            json={"email": os.environ["DEMO_EMAIL"], "password": os.environ["DEMO_PASSWORD"]},
            timeout=10,
        )
        response.raise_for_status()
        response = client.get(f"{origin}/api/v1/workflows", timeout=10)
        response.raise_for_status()
        demo = next(item for item in response.json() if item["name"] == "Service Health Monitor")
        os.environ["FLOWFORGE_BENCH_WEBHOOK"] = f"/webhooks/{demo['webhook']['id']}"

    environment = {
        "host": platform.platform(),
        "host_cpus": os.cpu_count(),
        "docker": json.loads(
            subprocess.check_output(
                [
                    "docker",
                    "info",
                    "--format",
                    '{"cores":{{.NCPU}},"memory_bytes":{{.MemTotal}},"version":"{{.ServerVersion}}"}',
                ],
                text=True,
            )
        ),
        "profiles": options.users,
        "workers": options.workers,
        "seconds": options.seconds,
    }
    (output / "environment.json").write_text(
        json.dumps(environment, indent=2) + "\n", encoding="utf-8"
    )
    initial_workers = len(compose("ps", "-q", "worker").splitlines())
    codes = []
    try:
        for workers in options.workers:
            compose("up", "-d", "--no-build", "--no-deps", "--scale", f"worker={workers}", "worker")
            time.sleep(3)
            for users in options.users:
                print(f"Workers {workers}, users {users}", flush=True)
                codes.append(
                    profile(
                        output / f"workers-{workers}-users-{users}",
                        workers,
                        users,
                        options.seconds,
                        origin,
                    )
                )
    finally:
        compose(
            "up", "-d", "--no-build", "--no-deps", "--scale", f"worker={initial_workers}", "worker"
        )
    if any(codes):
        raise SystemExit(f"Locust reported errors. See the CSV and logs in {output}")


if __name__ == "__main__":
    main()
