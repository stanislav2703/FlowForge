import os
import time
from uuid import uuid4

from gevent import sleep
from locust import HttpUser, between, task


class HealthMonitorUser(HttpUser):
    wait_time = between(0.5, 1.0)

    def on_start(self) -> None:
        with self.client.post(
            "/api/v1/auth/login",
            name="POST login",
            headers={"Origin": self.host},
            json={"email": os.environ["DEMO_EMAIL"], "password": os.environ["DEMO_PASSWORD"]},
            catch_response=True,
        ) as response:
            if response.status_code != 200:
                response.failure("Login failed")
                raise RuntimeError("Login failed")

    @task
    def monitor(self) -> None:
        started = time.monotonic()
        with self.client.post(
            os.environ["FLOWFORGE_BENCH_WEBHOOK"],
            name="POST webhook",
            headers={
                "X-Webhook-Token": os.environ["DEMO_WEBHOOK_TOKEN"],
                "Idempotency-Key": str(uuid4()),
            },
            json={"source": "locust", "trial": os.getenv("FLOWFORGE_BENCH_TRIAL", "pilot")},
            catch_response=True,
        ) as response:
            if response.status_code != 202:
                response.failure(f"Expected 202, got {response.status_code}")
                return
            execution_id = response.json()["id"]

        error = RuntimeError("Execution deadline exceeded")
        for _ in range(50):
            sleep(0.4)
            with self.client.get(
                f"/api/v1/executions/{execution_id}",
                name="GET execution",
                catch_response=True,
            ) as response:
                if response.status_code != 200:
                    response.failure(f"Expected 200, got {response.status_code}")
                    error = RuntimeError("Execution status unavailable")
                    break
                status = response.json()["status"]
                if status in ("succeeded", "failed"):
                    if status == "succeeded":
                        error = None
                    else:
                        error = RuntimeError("Execution failed")
                    break
        self.environment.events.request.fire(
            request_type="WORKFLOW",
            name="Execution completion",
            response_time=(time.monotonic() - started) * 1000,
            response_length=0,
            exception=error,
            context={},
        )
