"""Read workload for a disposable instance. Seed once, then set LOAD_USER and LOAD_PASSWORD."""

import os

from locust import HttpUser, between, task


class Student(HttpUser):
    wait_time = between(1, 4)

    def on_start(self):
        self.client.headers.update({"X-Recall": "1"})
        self.client.post(
            "/api/session",
            json={
                "name": os.environ["LOAD_USER"],
                "password": os.environ["LOAD_PASSWORD"],
            },
        ).raise_for_status()

    @task
    def review(self):
        response = self.client.get("/api/decks")
        for deck in response.json()["decks"]:
            if deck["state"] == "ready":
                self.client.get("/api/decks/" + deck["id"], name="/api/decks/:id")
                break
