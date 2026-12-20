from unittest.mock import patch

from django.db import OperationalError
from django.test import TestCase
from django.urls import reverse


class HealthCheckTests(TestCase):
    def test_readiness_queries_the_database(self):
        with self.assertNumQueries(1):
            response = self.client.get(reverse("ready_check"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_database_outage_fails_readiness_but_not_liveness(self):
        with patch("splashcat.views.connection.cursor", side_effect=OperationalError("unavailable")):
            readiness = self.client.get(reverse("ready_check"))
            liveness = self.client.get(reverse("health_check"))

        self.assertEqual(readiness.status_code, 503)
        self.assertEqual(liveness.status_code, 200)
