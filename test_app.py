"""Tests: rental history, fleet management (incl. damage records), the utilization report (Sprint 02),
rental extensions and the help center (Sprint 03).

Run with:  python -m unittest -v
"""
import io
import os
import tempfile
import unittest
from datetime import date, timedelta

DB_FILE = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["DATABASE"] = DB_FILE

import app as app_module  # noqa: E402  (DATABASE must be set first)
import db as database  # noqa: E402
import rentals  # noqa: E402

UPLOAD_DIR = tempfile.mkdtemp()
app_module.app.config["CAR_UPLOAD_DIR"] = UPLOAD_DIR  # keep test uploads out of static/
PNG = b"\x89PNG\r\n\x1a\n" + bytes(32)

TODAY = date.today()


def day(offset):
    return (TODAY + timedelta(days=offset)).isoformat()


class BaseCase(unittest.TestCase):
    def setUp(self):
        self.app = app_module.app
        self.app.config["TESTING"] = True
        with self.app.app_context():
            database.reset_db()
        self.client = self.app.test_client()

    def login(self, email):
        return self.client.post("/login", data={"email": email, "password": "password"})

    def query(self, sql, params=()):
        with self.app.app_context():
            return database.get_db().execute(sql, params).fetchall()


class RentalHistoryTests(BaseCase):
    def test_history_only_has_this_customers_past_rentals_newest_first(self):
        with self.app.app_context():
            rows = rentals.rental_history(database.get_db(), 1, TODAY)
        self.assertTrue(rows)
        user_ids = {r[0] for r in self.query(
            "SELECT user_id FROM reservations WHERE id IN (%s)" % ",".join(str(r["id"]) for r in rows))}
        self.assertEqual(user_ids, {1})
        self.assertTrue(all(r["return_date"] < TODAY.isoformat() or r["status"] == "cancelled" for r in rows))
        pickups = [r["pickup_date"] for r in rows]
        self.assertEqual(pickups, sorted(pickups, reverse=True))

    def test_history_includes_duration_vehicle_and_cost(self):
        with self.app.app_context():
            r = rentals.rental_history(database.get_db(), 1, TODAY)[0]
        for key in ("id", "name", "year", "pickup_date", "return_date", "days", "total"):
            self.assertIn(key, r)
        self.assertEqual(r["days"], (date.fromisoformat(r["return_date"])
                                     - date.fromisoformat(r["pickup_date"])).days)

    def test_history_page_shows_own_rentals(self):
        self.login("customer@example.com")
        page = self.client.get("/rentals").get_data(as_text=True)
        self.assertIn("Rental history", page)
        self.assertIn("Toyota Sienna", page)  # one of Alex's past rentals
        self.assertNotIn("Kia Sorento", page)  # Sam's rental, must not leak

    def test_history_requires_login(self):
        self.assertEqual(self.client.get("/rentals").status_code, 302)


class FleetManagementTests(BaseCase):
    NEW_CAR = {"make": "Hyundai", "model": "Elantra", "year": "2024", "plate": "dfgh 101", "type": "Sedan",
               "seats": "5", "daily_rate": "52.50", "transmission": "Automatic", "fuel": "Gasoline",
               "status": "active"}

    def setUp(self):
        super().setUp()
        self.login("staff@example.com")

    def test_add_vehicle_appears_to_customers(self):
        resp = self.client.post("/staff/vehicles/new", data=self.NEW_CAR)
        self.assertEqual(resp.status_code, 302)
        row = self.query("SELECT * FROM vehicles WHERE plate = 'DFGH 101'")[0]
        self.assertEqual((row["name"], row["year"], row["seats"], row["daily_rate"]), ("Hyundai Elantra", 2024, 5, 52.5))
        with self.app.app_context():
            ids = [c["id"] for c in rentals.search_vehicles(database.get_db(), TODAY + timedelta(days=1),
                                                            TODAY + timedelta(days=2))]
        self.assertIn(row["id"], ids)

    def test_add_vehicle_rejects_bad_input_and_duplicate_plate(self):
        self.client.post("/staff/vehicles/new", data={**self.NEW_CAR, "seats": "0"})
        self.client.post("/staff/vehicles/new", data={**self.NEW_CAR, "daily_rate": "52.555"})
        self.client.post("/staff/vehicles/new", data={**self.NEW_CAR, "plate": "CPDX 318"})  # Corolla's plate
        self.assertEqual(self.query("SELECT COUNT(*) FROM vehicles WHERE make = 'Hyundai'")[0][0], 0)

    def test_edit_vehicle_saves_changes(self):
        data = {**self.NEW_CAR, "make": "Toyota", "model": "Corolla", "plate": "CPDX 318", "daily_rate": "60"}
        self.client.post("/staff/vehicles/3/edit", data=data)
        row = self.query("SELECT * FROM vehicles WHERE id = 3")[0]
        self.assertEqual((row["daily_rate"], row["year"]), (60, 2024))

    def photo(self, data=PNG, name="car.png"):
        return {"photo": (io.BytesIO(data), name)}

    def test_add_vehicle_with_uploaded_photo(self):
        self.client.post("/staff/vehicles/new", data={**self.NEW_CAR, **self.photo()},
                         content_type="multipart/form-data")
        image = self.query("SELECT image FROM vehicles WHERE plate = 'DFGH 101'")[0]["image"]
        self.assertTrue(image.startswith("uploads/") and image.endswith(".png"))
        with open(os.path.join(UPLOAD_DIR, image.removeprefix("uploads/")), "rb") as f:
            self.assertEqual(f.read(), PNG)

    def test_add_vehicle_rejects_non_image_photo(self):
        self.client.post("/staff/vehicles/new", data={**self.NEW_CAR, **self.photo(b"not an image", "car.png")},
                         content_type="multipart/form-data")
        self.assertEqual(self.query("SELECT COUNT(*) FROM vehicles WHERE plate = 'DFGH 101'")[0][0], 0)

    def test_edit_vehicle_replaces_photo_and_keeps_it_otherwise(self):
        data = {**self.NEW_CAR, "make": "Toyota", "model": "Corolla", "plate": "CPDX 318"}
        self.client.post("/staff/vehicles/3/edit", data={**data, **self.photo()}, content_type="multipart/form-data")
        image = self.query("SELECT image FROM vehicles WHERE id = 3")[0]["image"]
        self.assertTrue(image.startswith("uploads/"))
        self.client.post("/staff/vehicles/3/edit", data=data)  # no new photo chosen
        self.assertEqual(self.query("SELECT image FROM vehicles WHERE id = 3")[0]["image"], image)

    def test_retire_vehicle_hides_it_from_customers(self):
        self.client.post("/staff/vehicles/2/retire", data={"action": "retire"})  # Kia Rio, no bookings
        self.assertEqual(self.query("SELECT status FROM vehicles WHERE id = 2")[0][0], "retired")
        self.login("customer@example.com")
        self.assertEqual(self.client.get(f"/vehicles/2?pickup={day(1)}&dropoff={day(2)}").status_code, 404)

    def test_cannot_retire_vehicle_with_upcoming_booking(self):
        self.client.post("/staff/vehicles/8/retire", data={"action": "retire"})  # Sorento booked tomorrow
        self.assertEqual(self.query("SELECT status FROM vehicles WHERE id = 8")[0][0], "active")

    def test_damage_records_are_created_and_retrieved_for_correct_vehicle(self):
        self.client.post("/staff/vehicles/2/damage", data={"area": "Hood", "kind": "Dent", "description": "Hail"})
        rows = self.query("SELECT vehicle_id, area, kind FROM damage_reports WHERE description = 'Hail'")
        self.assertEqual([tuple(r) for r in rows], [(2, "Hood", "Dent")])
        page = self.client.get("/staff/fleet?vehicle=2").get_data(as_text=True)
        self.assertIn("Hail", page)
        self.assertNotIn("Hail", self.client.get("/staff/fleet?vehicle=3").get_data(as_text=True))

    def test_customers_cannot_manage_fleet(self):
        self.login("customer@example.com")
        self.client.post("/staff/vehicles/new", data=self.NEW_CAR)
        self.assertEqual(self.query("SELECT COUNT(*) FROM vehicles WHERE make = 'Hyundai'")[0][0], 0)


class UtilizationReportTests(BaseCase):
    def test_overlap_days_clips_to_range(self):
        d = date(2026, 1, 10)
        self.assertEqual(rentals.overlap_days(d, d + timedelta(days=5), d, d + timedelta(days=9)), 5)
        self.assertEqual(rentals.overlap_days(d - timedelta(days=3), d + timedelta(days=2), d, d + timedelta(days=9)), 2)
        self.assertEqual(rentals.overlap_days(d + timedelta(days=8), d + timedelta(days=20), d, d + timedelta(days=9)), 2)
        self.assertEqual(rentals.overlap_days(d - timedelta(days=5), d, d, d + timedelta(days=9)), 0)

    def test_report_counts_match_hand_calculation(self):
        with self.app.app_context():
            db = database.get_db()
            for table in ("extension_requests", "support_messages", "vehicle_returns", "reservations"):
                db.execute(f"DELETE FROM {table}")
            db.executemany(
                "INSERT INTO reservations (user_id, vehicle_id, pickup_date, return_date, branch, total, status)"
                " VALUES (1, ?, ?, ?, 'x', 0, ?)",
                [(6, "2026-03-01", "2026-03-05", "confirmed"),   # SUV, 4 days in range
                 (7, "2026-02-27", "2026-03-03", "confirmed"),   # SUV, 2 days in range (Mar 1-2)
                 (3, "2026-03-09", "2026-03-15", "confirmed"),   # Sedan, 2 days in range (Mar 9-10)
                 (4, "2026-03-02", "2026-03-04", "cancelled"),   # ignored
                 (11, "2026-04-01", "2026-04-03", "confirmed")])  # outside range
            db.commit()
            report = rentals.utilization(db, date(2026, 3, 1), date(2026, 3, 10))
        by_type = {r["type"]: r for r in report["rows"]}
        self.assertEqual(report["range_days"], 10)
        self.assertEqual((by_type["SUV"]["rentals"], by_type["SUV"]["rental_days"], by_type["SUV"]["fleet"]), (2, 6, 4))
        self.assertEqual(by_type["SUV"]["utilization"], 15.0)  # 6 / (4 cars * 10 days)
        self.assertEqual(by_type["SUV"]["avg_length"], 4.0)
        self.assertEqual((by_type["Sedan"]["rentals"], by_type["Sedan"]["rental_days"], by_type["Sedan"]["fleet"]), (1, 2, 2))
        self.assertEqual(by_type["Van"]["rentals"], 0)
        self.assertEqual(report["totals"]["rentals"], 3)

    def test_rejects_reversed_range(self):
        with self.app.app_context(), self.assertRaises(ValueError):
            rentals.utilization(database.get_db(), date(2026, 3, 10), date(2026, 3, 1))

    def test_report_page(self):
        self.login("staff@example.com")
        page = self.client.get(f"/staff/reports?start={day(-60)}&end={day(0)}").get_data(as_text=True)
        self.assertIn("Vehicle utilization report", page)
        self.assertIn("SUV", page)
        self.login("customer@example.com")
        self.assertEqual(self.client.get("/staff/reports").status_code, 302)


class RentalExtensionTests(BaseCase):
    # Seed data: Alex (user 1) has booking 5 (Mirage, day -1 -> day 2, nothing after it)
    # and booking 6 (Corolla, day 6 -> day 9). Sam has the Corolla from day 10 (booking 4).
    MIRAGE, COROLLA = 5, 6

    def setUp(self):
        super().setUp()
        self.login("customer@example.com")

    def booking(self, rid):
        return self.query("SELECT * FROM reservations WHERE id = ?", [rid])[0]

    def extend(self, rid, new_return):
        return self.client.post(f"/rentals/{rid}/extend", data={"return_date": new_return})

    def test_seed_bookings_are_alexs(self):
        for rid in (self.MIRAGE, self.COROLLA):
            self.assertEqual(self.booking(rid)["user_id"], 1)

    def test_extension_approved_moves_return_date_and_adds_cost(self):
        before = self.booking(self.MIRAGE)
        self.extend(self.MIRAGE, day(4))
        after = self.booking(self.MIRAGE)
        self.assertEqual(after["return_date"], day(4))
        self.assertAlmostEqual(after["total"], before["total"] + round(39 * 2 * 1.13, 2), places=2)
        req = self.query("SELECT * FROM extension_requests WHERE reservation_id = ?", [self.MIRAGE])[0]
        self.assertEqual((req["status"], req["old_return_date"]), ("approved", day(2)))

    def test_extension_denied_when_car_booked_by_someone_else(self):
        resp = self.extend(self.COROLLA, day(12))  # Sam picks the Corolla up on day 10
        self.assertEqual(self.booking(self.COROLLA)["return_date"], day(9))
        self.assertIn("latest you can extend to is " + day(10),
                      self.client.get(resp.headers["Location"]).get_data(as_text=True))
        req = self.query("SELECT status FROM extension_requests WHERE reservation_id = ?", [self.COROLLA])
        self.assertEqual(req[0]["status"], "denied")

    def test_extension_up_to_next_pickup_is_allowed(self):
        self.extend(self.COROLLA, day(10))  # returning the morning Sam picks it up is fine
        self.assertEqual(self.booking(self.COROLLA)["return_date"], day(10))

    def test_extension_rejects_earlier_date_and_max_length(self):
        self.extend(self.MIRAGE, day(1))
        self.extend(self.MIRAGE, day(-1 + rentals.MAX_RENTAL_DAYS + 1))
        self.assertEqual(self.booking(self.MIRAGE)["return_date"], day(2))
        self.extend(self.MIRAGE, day(-1 + rentals.MAX_RENTAL_DAYS))
        self.assertEqual(self.booking(self.MIRAGE)["return_date"], day(-1 + rentals.MAX_RENTAL_DAYS))

    def test_extension_denied_when_vehicle_in_maintenance(self):
        with self.app.app_context():
            db = database.get_db()
            db.execute("UPDATE vehicles SET status = 'maintenance' WHERE id = 1")
            db.commit()
        self.extend(self.MIRAGE, day(4))
        self.assertEqual(self.booking(self.MIRAGE)["return_date"], day(2))

    def test_cannot_extend_someone_elses_or_past_booking(self):
        self.assertEqual(self.extend(1, day(6)).status_code, 404)  # Sam's Civic
        self.assertEqual(self.booking(1)["return_date"], day(3))
        past = self.query("SELECT id FROM reservations WHERE user_id = 1 AND return_date < ?", [day(0)])[0]["id"]
        self.extend(past, day(3))
        self.assertLess(self.booking(past)["return_date"], day(0))

    def test_extension_limit_shown_on_my_rentals(self):
        page = self.client.get("/rentals").get_data(as_text=True)
        self.assertIn("Extend rental", page)
        self.assertIn(f'max="{day(10)}"', page)  # Corolla capped at Sam's pickup


class HelpCenterTests(BaseCase):
    def test_help_page_is_public_and_lists_faq(self):
        page = self.client.get("/help").get_data(as_text=True)
        self.assertIn("Help &amp; FAQ", page)
        self.assertIn("Can I keep the car longer?", page)

    def test_faq_uses_live_business_rules(self):
        page = self.client.get("/help").get_data(as_text=True)
        self.assertIn(f"Up to {rentals.MAX_RENTAL_DAYS} days", page)
        self.assertIn(f"{rentals.TAX_RATE * 100:.0f}% tax", page)

    def test_help_tab_enabled_for_customers(self):
        self.login("customer@example.com")
        page = self.client.get("/search").get_data(as_text=True)
        self.assertIn('href="/help"', page)


class HelpCenterContentTests(BaseCase):
    def test_faq_covers_returns_payment_and_has_no_placeholder_text(self):
        page = self.client.get("/help").get_data(as_text=True)
        self.assertIn("How do I return the car?", page)
        self.assertIn("No payment is taken in the app", page)
        self.assertNotIn("coming in the final release", page)
        self.assertNotIn("{tax}", page)
        self.assertNotIn("nothing changes after you book", page)

    def test_signed_out_visitors_are_asked_to_sign_in_to_message_staff(self):
        page = self.client.get("/help").get_data(as_text=True)
        self.assertIn("to send staff a message", page)
        self.assertNotIn('name="body"', page)
        self.assertEqual(self.client.post("/help/messages", data={"subject": "x", "body": "y"}).status_code, 302)
        self.assertEqual(self.query("SELECT COUNT(*) FROM support_messages")[0][0], 2)  # only the seed messages


class SupportMessageTests(BaseCase):
    def send(self, **overrides):
        data = {"subject": "Late pick-up", "body": "Can I pick up after 6pm?", "reservation_id": "6"}
        return self.client.post("/help/messages", data={**data, **overrides})

    def test_customer_sends_message_and_sees_it_on_help_page(self):
        self.login("customer@example.com")
        self.send()
        msg = self.query("SELECT * FROM support_messages WHERE subject = 'Late pick-up'")[0]
        self.assertEqual((msg["user_id"], msg["reservation_id"], msg["status"]), (1, 6, "open"))
        page = self.client.get("/help").get_data(as_text=True)
        self.assertIn("Late pick-up", page)
        self.assertIn("Waiting for staff", page)

    def test_message_validation(self):
        self.login("customer@example.com")
        self.send(subject="  ")
        self.send(body="x" * 1001)
        self.send(reservation_id="1")  # Sam's booking
        self.assertEqual(self.query("SELECT COUNT(*) FROM support_messages WHERE user_id = 1")[0][0], 1)  # seed only
        self.send(reservation_id="")
        self.assertIsNone(self.query("SELECT reservation_id FROM support_messages WHERE subject = 'Late pick-up'")[0][0])

    def test_staff_reply_reaches_customer_with_unread_dot(self):
        self.login("staff@example.com")
        inbox = self.client.get("/staff/messages").get_data(as_text=True)
        self.assertIn("Child seat for my Corolla booking", inbox)  # seeded open message from Alex
        msg_id = self.query("SELECT id FROM support_messages WHERE status = 'open'")[0][0]
        self.client.post(f"/staff/messages/{msg_id}/reply", data={"reply": "Added, see you on pick-up day."})
        msg = self.query("SELECT * FROM support_messages WHERE id = ?", [msg_id])[0]
        self.assertEqual((msg["status"], msg["replied_by"], msg["customer_seen"]), ("answered", 3, 0))
        self.assertIn("Added, see you on pick-up day.",
                      self.client.get("/staff/messages?show=answered").get_data(as_text=True))
        # A second reply to an answered message is refused, so the first one isn't overwritten.
        self.client.post(f"/staff/messages/{msg_id}/reply", data={"reply": "Changed"})
        self.assertEqual(self.query("SELECT reply FROM support_messages WHERE id = ?", [msg_id])[0][0],
                         "Added, see you on pick-up day.")

        self.login("customer@example.com")
        self.assertIn('class="dot"', self.client.get("/search").get_data(as_text=True))
        self.assertIn("Added, see you on pick-up day.", self.client.get("/help").get_data(as_text=True))
        self.assertNotIn('class="dot"', self.client.get("/search").get_data(as_text=True))  # read now

    def test_empty_reply_is_rejected_and_customers_cannot_reply(self):
        self.login("staff@example.com")
        self.client.post("/staff/messages/1/reply", data={"reply": "   "})
        self.assertEqual(self.query("SELECT status FROM support_messages WHERE id = 1")[0][0], "open")
        self.login("customer@example.com")
        self.assertEqual(self.client.get("/staff/messages").status_code, 302)
        self.client.post("/staff/messages/1/reply", data={"reply": "hi"})
        self.assertEqual(self.query("SELECT status FROM support_messages WHERE id = 1")[0][0], "open")


class FaqEditorTests(BaseCase):
    def entry(self, question):
        return self.query("SELECT * FROM faq_entries WHERE question = ?", [question])[0]

    def test_staff_edit_shows_on_help_page_with_rules_filled_in(self):
        self.login("staff@example.com")
        entry = self.entry("How long can I rent a car for?")
        self.client.post(f"/staff/faq/{entry['id']}", data={
            "topic": "Booking", "question": "What is the longest rental?",
            "answer": "{max_days} days, plus {tax} tax on everything. {unknown} stays as typed."})
        page = self.client.get("/help").get_data(as_text=True)
        self.assertIn("What is the longest rental?", page)
        self.assertIn(f"{rentals.MAX_RENTAL_DAYS} days, plus {rentals.TAX_RATE * 100:.0f}% tax", page)
        self.assertIn("{unknown} stays as typed.", page)
        self.assertNotIn("How long can I rent a car for?", page)

    def test_staff_add_and_delete_question(self):
        self.login("staff@example.com")
        self.client.post("/staff/faq", data={"topic": "Accessibility", "question": "Do you have hand controls?",
                                              "answer": "Ask at the {branch} counter."})
        page = self.client.get("/help").get_data(as_text=True)
        self.assertIn("Accessibility", page)
        self.assertIn(f"Ask at the {rentals.BRANCH} counter.", page)
        entry = self.entry("Do you have hand controls?")
        self.client.post(f"/staff/faq/{entry['id']}", data={"action": "delete"})
        self.assertNotIn("Do you have hand controls?", self.client.get("/help").get_data(as_text=True))

    def test_faq_validation_and_access(self):
        self.login("staff@example.com")
        count = self.query("SELECT COUNT(*) FROM faq_entries")[0][0]
        self.client.post("/staff/faq", data={"topic": "Booking", "question": "", "answer": "x"})
        self.client.post("/staff/faq", data={"topic": "Booking", "question": "Q?", "answer": "x" * 1001})
        self.assertEqual(self.query("SELECT COUNT(*) FROM faq_entries")[0][0], count)
        self.login("customer@example.com")
        self.assertEqual(self.client.get("/staff/faq").status_code, 302)
        self.client.post("/staff/faq", data={"topic": "Booking", "question": "Hacked?", "answer": "x"})
        self.assertEqual(self.query("SELECT COUNT(*) FROM faq_entries")[0][0], count)


class StaffReservationsTests(BaseCase):
    SORENTO = 3  # Sam's Sorento, picked up tomorrow

    def setUp(self):
        super().setUp()
        self.login("staff@example.com")

    def test_lists_bookings_and_extension_requests(self):
        page = self.client.get("/staff/reservations").get_data(as_text=True)
        self.assertIn("Sam Lee", page)
        self.assertIn("Extended", page)  # Sam's Civic was extended in the seed data
        self.assertIn("Denied", page)
        self.assertIn("Another customer has booked this car from", page)

    def test_customer_extension_shows_up_for_staff(self):
        self.login("customer@example.com")
        self.client.post("/rentals/5/extend", data={"return_date": day(4)})
        self.login("staff@example.com")
        self.assertIn(f"{day(2)} → {day(4)}", self.client.get("/staff/reservations").get_data(as_text=True))

    def test_search_and_views(self):
        page = self.client.get("/staff/reservations?view=past&q=Alex").get_data(as_text=True)
        self.assertIn("Alex Morgan", page)
        self.assertNotIn("sam@example.com", page)  # emails only appear in the bookings table
        self.assertIn("Cancelled", self.client.get("/staff/reservations?view=cancelled").get_data(as_text=True))

    def test_cancel_upcoming_booking_frees_the_car(self):
        self.client.post(f"/staff/reservations/{self.SORENTO}/cancel")
        self.assertEqual(self.query("SELECT status FROM reservations WHERE id = ?", [self.SORENTO])[0][0], "cancelled")
        with self.app.app_context():
            self.assertTrue(rentals.is_available(database.get_db(), 8, TODAY + timedelta(days=1),
                                                 TODAY + timedelta(days=5)))

    def test_cannot_cancel_rental_already_picked_up_and_customers_have_no_access(self):
        self.client.post("/staff/reservations/1/cancel")  # Sam's Civic is on rent
        self.assertEqual(self.query("SELECT status FROM reservations WHERE id = 1")[0][0], "confirmed")
        self.login("customer@example.com")
        self.assertEqual(self.client.get("/staff/reservations").status_code, 302)
        self.client.post(f"/staff/reservations/{self.SORENTO}/cancel")
        self.assertEqual(self.query("SELECT status FROM reservations WHERE id = ?", [self.SORENTO])[0][0], "confirmed")

class StaffEditBookingTests(BaseCase):
    ALEX_MIRAGE = 5   # Alex's Mirage on rent, 3 days at $39, no extras, total 132.21
    SORENTO = 3       # Sam's Sorento, picked up tomorrow

    def setUp(self):
        super().setUp()
        self.login("staff@example.com")

    def booking(self, rid):
        return self.query("SELECT extras, total FROM reservations WHERE id = ?", [rid])[0]

    def test_staff_add_child_seat_updates_extras_and_total(self):
        self.client.post(f"/staff/reservations/{self.ALEX_MIRAGE}/extras", data={"extras": ["child_seat"]})
        row = self.booking(self.ALEX_MIRAGE)
        self.assertEqual(row["extras"], "child_seat")
        # 3 days: (39 + 8) * 3 = 141, plus 13% tax = 159.33
        self.assertEqual(row["total"], 159.33)

    def test_staff_remove_extra_restores_the_total(self):
        url = f"/staff/reservations/{self.ALEX_MIRAGE}/extras"
        self.client.post(url, data={"extras": ["child_seat", "insurance"]})
        self.client.post(url, data={})
        row = self.booking(self.ALEX_MIRAGE)
        self.assertEqual((row["extras"], row["total"]), ("", 132.21))

    def test_reservations_page_shows_extras_form_and_current_extras(self):
        page = self.client.get("/staff/reservations").get_data(as_text=True)
        self.assertIn("Update booking", page)
        self.assertNotIn("+ Child seat", page)
        self.client.post(f"/staff/reservations/{self.ALEX_MIRAGE}/extras", data={"extras": ["child_seat"]})
        page = self.client.get("/staff/reservations").get_data(as_text=True)
        self.assertIn("+ Child seat", page)
        self.assertIn("159.33", page)

    def test_unknown_extra_rejected(self):
        self.client.post(f"/staff/reservations/{self.ALEX_MIRAGE}/extras", data={"extras": ["jetpack"]})
        row = self.booking(self.ALEX_MIRAGE)
        self.assertEqual((row["extras"], row["total"]), ("", 132.21))

    def test_cannot_edit_cancelled_or_returned_booking(self):
        self.client.post(f"/staff/reservations/{self.SORENTO}/cancel")
        before = self.booking(self.SORENTO)["total"]
        self.client.post(f"/staff/reservations/{self.SORENTO}/extras", data={"extras": ["child_seat"]})
        self.assertEqual(self.booking(self.SORENTO)["total"], before)
        with self.app.app_context():  # Alex's Mirage is returned and awaiting inspection
            database.get_db().execute(
                "INSERT INTO vehicle_returns (reservation_id, vehicle_id, customer_id, odometer, fuel_level,"
                " vehicle_condition) VALUES (?, 1, 1, 1000, 50, 'good')", [self.ALEX_MIRAGE])
            database.get_db().commit()
        self.client.post(f"/staff/reservations/{self.ALEX_MIRAGE}/extras", data={"extras": ["child_seat"]})
        self.assertEqual(self.booking(self.ALEX_MIRAGE)["extras"], "")

    def test_customers_cannot_edit_bookings(self):
        self.login("customer@example.com")
        self.client.post(f"/staff/reservations/{self.ALEX_MIRAGE}/extras", data={"extras": ["child_seat"]})
        self.assertEqual(self.booking(self.ALEX_MIRAGE)["extras"], "")

    def test_later_extension_is_priced_with_the_new_extras(self):
        self.client.post(f"/staff/reservations/{self.ALEX_MIRAGE}/extras", data={"extras": ["child_seat"]})
        self.login("customer@example.com")
        self.client.post(f"/rentals/{self.ALEX_MIRAGE}/extend", data={"return_date": day(3)})
        # 1 extra day at (39 + 8) plus tax = 53.11 on top of 159.33
        self.assertEqual(self.booking(self.ALEX_MIRAGE)["total"], 212.44)

class DashboardInspectionTests(BaseCase):
    def test_returned_car_counts_as_awaiting_inspection_not_on_rent(self):
        self.login("staff@example.com")  # adds the demo return waiting for inspection
        with self.app.app_context():
            rows = rentals.inventory(database.get_db(), TODAY)
        self.assertEqual(sum(r["state"] == "Awaiting inspection" for r in rows), 1)
        page = self.client.get("/staff?state=Awaiting+inspection").get_data(as_text=True)
        self.assertIn('class="badge b-awaitinginspection"', page)

    def test_sidebar_has_each_page_once(self):
        self.login("staff@example.com")
        page = self.client.get("/staff").get_data(as_text=True)
        self.assertEqual(page.count('href="/staff/returns"'), 1)
        for link in ("/staff/reservations", "/staff/messages", "/staff/faq"):
            self.assertIn(f'href="{link}"', page)


class VehicleReturnTests(BaseCase):
    MIRAGE = 5  # Alex's Mirage, on rent since yesterday

    def submit(self, rid=MIRAGE, **overrides):
        data = {"odometer": "12345", "fuel_level": "80", "vehicle_condition": "good", "customer_notes": "All good"}
        return self.client.post(f"/rentals/{rid}/return", data={**data, **overrides})

    def test_customer_return_then_staff_inspection(self):
        self.login("customer@example.com")
        self.assertIn("Return vehicle", self.client.get("/rentals").get_data(as_text=True))
        self.assertEqual(self.client.get(f"/rentals/{self.MIRAGE}/return").status_code, 200)
        self.submit()
        ret = self.query("SELECT * FROM vehicle_returns WHERE reservation_id = ?", [self.MIRAGE])[0]
        self.assertEqual((ret["odometer"], ret["inspection_status"]), (12345, "pending"))
        # Returned bookings can no longer be extended
        self.client.post(f"/rentals/{self.MIRAGE}/extend", data={"return_date": day(4)})
        self.assertEqual(self.query("SELECT return_date FROM reservations WHERE id = ?", [self.MIRAGE])[0][0], day(2))

        self.login("staff@example.com")
        self.assertIn("Mitsubishi Mirage", self.client.get("/staff/returns").get_data(as_text=True))
        self.client.post(f"/staff/returns/{ret['id']}/inspect", data={"outcome": "passed"})
        self.assertEqual(self.query("SELECT inspection_status FROM vehicle_returns")[0][0], "passed")
        with self.app.app_context():  # returned early and passed, so the car is free again
            self.assertTrue(rentals.is_available(database.get_db(), 1, TODAY, TODAY + timedelta(days=1)))

    def test_staff_always_have_a_pending_return_to_inspect(self):
        self.login("staff@example.com")
        self.assertEqual(self.query("SELECT COUNT(*) FROM vehicle_returns WHERE inspection_status = 'pending'")[0][0], 1)
        self.login("staff@example.com")  # one is already waiting, so no extra return is made
        pending = self.query("SELECT * FROM vehicle_returns WHERE inspection_status = 'pending'")
        self.assertEqual(len(pending), 1)
        self.client.post(f"/staff/returns/{pending[0]['id']}/inspect", data={"outcome": "passed"})
        self.login("staff@example.com")  # inspected, so a new one shows up on the next login
        self.assertEqual(self.query("SELECT COUNT(*) FROM vehicle_returns WHERE inspection_status = 'pending'")[0][0], 1)

    def test_return_rejects_bad_input_and_other_customers(self):
        self.login("customer@example.com")
        self.submit(fuel_level="150")
        self.assertEqual(self.query("SELECT COUNT(*) FROM vehicle_returns")[0][0], 0)
        self.assertEqual(self.submit(rid=1).status_code, 404)  # Sam's Civic


if __name__ == "__main__":
    unittest.main()
