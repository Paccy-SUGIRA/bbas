from locust import HttpUser, task, between
import random

SESSION_ID = "f9e24a95-e7e9-48f4-a730-c8ca1d341318"
ATTENDANCE_PATH = f"/api/attendance/session/{SESSION_ID}/attendance/"

CREDENTIALS = [
    {"username": "erneste", "password": "TestPass123!"}
]

class BBASUser(HttpUser):
    wait_time = between(1, 2)

    def on_start(self):
        creds = random.choice(CREDENTIALS)
        response = self.client.post("/api/auth/login/", json=creds)
        if response.status_code == 200:
            self.token = response.json().get("access")
        else:
            self.token = None

    @task(3)
    def get_session_attendance(self):
        if not self.token:
            return
        self.client.get(
            ATTENDANCE_PATH,
            headers={"Authorization": f"Bearer {self.token}"},
        )

    @task(1)
    def refresh_token(self):
        creds = random.choice(CREDENTIALS)
        self.client.post("/api/auth/login/", json=creds)
