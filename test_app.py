import json
import unittest
import boto3
from moto import mock_aws
import app as app_module


class SmartStudyApiTests(unittest.TestCase):
    def setUp(self):
        app_module.reset_storage_state(stop_moto=True)
        self._mock = mock_aws()
        self._mock.start()

        dynamodb = boto3.resource("dynamodb", region_name=app_module.AWS_REGION)
        dynamodb.create_table(
            TableName=app_module.TABLE_NAME,
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        app_module._table = dynamodb.Table(app_module.TABLE_NAME)
        app_module._backend_label = "moto-dynamodb-emulator"
        app_module._storage_meta = {"status": "EMULATED", "last_error": None}
        self.client = app_module.app.test_client()

    def tearDown(self):
        app_module.reset_storage_state(stop_moto=False)
        self._mock.stop()

    def test_health_topics_status_crud_atomic_review_and_delete(self):
        health_resp = self.client.get("/health")
        self.assertEqual(health_resp.status_code, 200)
        self.assertEqual(health_resp.get_json()["status"], "ok")
        self.assertEqual(health_resp.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("X-Request-Id", health_resp.headers)

        self.assertEqual(self.client.get("/api/topics").status_code, 200)

        status_resp = self.client.get("/api/status")
        self.assertEqual(status_resp.status_code, 200)
        self.assertEqual(status_resp.get_json()["table_name"], "StudyHistory")
        self.assertEqual(status_resp.get_json()["item_count"], 0)

        bad_mode = self.client.post("/api/explain", json={"topic": "bfs", "mode": "Bogus"})
        self.assertEqual(bad_mode.status_code, 400)

        create_resp = self.client.post("/api/explain", json={"topic": "binary search", "mode": "Quiz"})
        self.assertEqual(create_resp.status_code, 201)
        created = create_resp.get_json()
        item_id = created["id"]
        self.assertEqual(int(created["practice_count"]), 1)

        second_resp = self.client.post("/api/explain", json={"topic": "binary search", "mode": "Quiz"})
        self.assertEqual(second_resp.status_code, 201)
        self.assertEqual(int(second_resp.get_json()["practice_count"]), 2)

        review_resp = self.client.post(f"/api/history/{item_id}/review")
        self.assertEqual(review_resp.status_code, 200)
        self.assertEqual(int(review_resp.get_json()["practice_count"]), 2)

        self.assertEqual(self.client.post("/api/history/missing-id/review").status_code, 404)

        stats_resp = self.client.get("/api/stats")
        self.assertEqual(stats_resp.status_code, 200)
        self.assertEqual(stats_resp.get_json()["total_items"], 2)

        self.assertEqual(self.client.delete(f"/api/history/{item_id}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/history/{item_id}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/history/{item_id}").status_code, 404)

    def test_cursor_pagination_and_filters(self):
        for i in range(4):
            resp = self.client.post(
                "/api/explain",
                json={"topic": f"topic-{i}", "mode": "Trace" if i % 2 == 0 else "ELI5"},
            )
            self.assertEqual(resp.status_code, 201)

        page1_resp = self.client.get("/api/history?limit=2")
        self.assertEqual(page1_resp.status_code, 200)
        page1 = page1_resp.get_json()
        self.assertEqual(page1["count"], 2)
        self.assertIsNotNone(page1["next_cursor"])

        page2_resp = self.client.get(f"/api/history?limit=2&cursor={page1['next_cursor']}")
        self.assertEqual(page2_resp.status_code, 200)
        page2 = page2_resp.get_json()
        self.assertEqual(page2["count"], 2)

        filtered = self.client.get("/api/history?mode=Trace&limit=10")
        self.assertEqual(filtered.status_code, 200)
        self.assertTrue(all(item["mode"] == "Trace" for item in filtered.get_json()["items"]))

        bad_cursor = self.client.get("/api/history?cursor=not-valid")
        self.assertEqual(bad_cursor.status_code, 400)

    def test_lambda_handler_status_and_post(self):
        status_resp = app_module.lambda_handler({"httpMethod": "GET", "path": "/api/status"}, None)
        self.assertEqual(status_resp["statusCode"], 200)
        self.assertEqual(json.loads(status_resp["body"])["table_name"], "StudyHistory")
        self.assertEqual(status_resp["headers"]["X-Content-Type-Options"], "nosniff")

        post_resp = app_module.lambda_handler(
            {
                "httpMethod": "POST",
                "path": "/api/explain",
                "headers": {"X-Request-Id": "req-test-123"},
                "body": json.dumps({"topic": "deadlock", "mode": "Trace"}),
            },
            None,
        )
        self.assertEqual(post_resp["statusCode"], 201)
        self.assertEqual(post_resp["headers"]["X-Request-Id"], "req-test-123")
        created_id = json.loads(post_resp["body"])["id"]
        self.assertEqual(self.client.delete(f"/api/history/{created_id}").status_code, 200)


if __name__ == "__main__":
    unittest.main()