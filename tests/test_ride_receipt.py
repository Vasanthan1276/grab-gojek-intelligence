import json
import sys
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_analytics import build
from import_ride_receipt import import_receipt, parse_ride
from refresh_history import merge_records, normalize_record, reconcile_food_backfill, private_food_orders

GRAB = "no-reply@grab.com"
GOJEK = "no-reply@invoicing.gojek.com"
GRAB_SUBJECT = "Your Grab E-Receipt"
GOJEK_SUBJECT = "Your trip with Gojek on Monday, 5 January 2026"
GRAB_BODY = """Standard | Car or taxi
Hope you enjoyed your ride!
Picked up on 05 January 2026
Booking ID: A-TEST1
Total Paid
S$12.30
Breakdown
Fare
10.00
Total Paid
12.30
Your Trip
10 km • 20 mins
⋮
HOME
7:00AM
OFFICE
7:20AM
Grab Singapore"""
GOJEK_BODY = """Order ID: RB-1000-0001
Total paid
S$15.30
Payment details
Trip fare
S$18.00
Discount
-S$2.70
Total payment
S$15.30
Distance 9.4 km
Picked up on 5 January 2026 at 17:01 from
OFFICE
Test street
Arrived on 5 January 2026 at 17:30 at
HOME
Test avenue
Help"""


def html(text):
    return "<html><head><style>ignored</style></head><body>" + "".join(
        f"<p>{line}</p>" for line in text.splitlines()) + "</body></html>"


class ReceiptTests(unittest.TestCase):
    def test_grab_pickup_and_final_paid(self):
        row = parse_ride(GRAB, GRAB_SUBJECT, html(GRAB_BODY), [])
        self.assertEqual((row["datetime"], row["amount"], row["pricing_type"]),
                         ("2026-01-05T07:00", 12.3, "Fixed"))
        self.assertEqual(row["receipt_distance_km"], 10)
        self.assertEqual(row["route_status"], "stop_coverage_unknown")

    def test_gojek_net_fare_and_endpoints(self):
        row = parse_ride(GOJEK, GOJEK_SUBJECT, html(GOJEK_BODY), [])
        self.assertEqual((row["amount"], row["origin"], row["destination"]), (15.3, "OFFICE", "HOME"))
        self.assertEqual(row["receipt_distance_km"], 9.4)
        self.assertEqual(row["datetime"], "2026-01-05T17:01")

    def test_unknown_formats_fail(self):
        for sender, subject, body in [
            ("example@example.com", GRAB_SUBJECT, GRAB_BODY),
            (GRAB, GRAB_SUBJECT, GRAB_BODY.replace("S$12.30", "US$12.30")),
            (GOJEK, GOJEK_SUBJECT, GOJEK_BODY.replace("Total payment\nS$15.30", "Total payment\nS$12.30")),
            (GOJEK, GOJEK_SUBJECT, GOJEK_BODY.replace("Test street", "Test street\nAnother stop")),
        ]:
            with self.subTest(sender=sender), self.assertRaises(ValueError):
                parse_ride(sender, subject, html(body), [])

    def test_grabfood_breakdown_and_private_export(self):
        lines = ["Hope you enjoyed your food!", "TOTAL", "S$ 13.50", "Pickup time:",
                 "05 Jan 26 13:00 +0800", "Vehicle type:", "GrabFood", "Booking code", "A-FOOD1",
                 "Order from:", "Test Kitchen", "Delivery location:", "Home", "Amount:", "2x",
                 "Noodles", "S$ 12.00", "No chilli", "Platform fee", "S$ 0.50", "Subtotal",
                 "S$ 12.00", "Delivery fee", "S$ 3.00", "Discount", "- S$ 2.00", "TOTAL (INCL. TAX)", "S$ 13.50"]
        def parse(parts):
            return normalize_record(parse_ride(GRAB, GRAB_SUBJECT, html("\n".join(parts)), []), [])
        food = parse(lines)
        self.assertEqual((food["category"], food["datetime"], food["amount"]), ("food","2026-01-05T13:00",13.5))
        private = private_food_orders([food])["orders"][0]
        self.assertEqual(private["merchant"], "Test Kitchen")
        self.assertEqual(private["items"], [{"quantity":2,"name":"Noodles","line_total":12.0,"choices":["No chilli"]}])
        self.assertNotIn("booking_code", private)
        with self.assertRaises(ValueError):
            parse(lines[:-1] + ["S$ 24.00"])
        with self.assertRaises(ValueError):
            parse(["S$ 13.00" if x == "S$ 12.00" else x for x in lines])

        food["source_references"] = [{"kind": "email_receipt"}]
        ride = normalize_record(parse_ride(GRAB, GRAB_SUBJECT, html(GRAB_BODY), []), [])
        existing = [ride]
        current = {"source_summary":{"Grab":{"period":"2026-01-01 to 2026-01-31","transactions":1}},
                   "providers":{"Grab":{"spend_sgd":12.30}}}
        merged, _, _ = merge_records(existing, [food])
        checks, backfill = reconcile_food_backfill(existing, merged, [food], current)
        self.assertTrue(checks[0]["matches"])
        self.assertEqual(backfill, [food])
        with self.assertRaises(ValueError):
            reconcile_food_backfill([], [food], [food], current)
        self.assertEqual(merge_records(merged, [food])[2], 0)
        self.assertNotIn("email_orders",build([food])["food"])

    def test_intermediate_stops_are_quarantined(self):
        row = parse_ride(GRAB, GRAB_SUBJECT, html(GRAB_BODY.replace("OFFICE\n7:20AM", "JEM\n7:10AM\nOFFICE\n7:20AM")), [])
        self.assertEqual(row["route_status"], "needs_review")
        self.assertEqual(row["stops"], ["HOME", "JEM", "OFFICE"])

    def test_eml_and_connector_copy_deduplicate(self):
        with tempfile.TemporaryDirectory() as folder:
            payload = html(GRAB_BODY)
            msg = EmailMessage()
            msg["From"], msg["Subject"] = GRAB, GRAB_SUBJECT
            msg.set_content(payload, subtype="html")
            first, second = Path(folder) / "a.eml", Path(folder) / "b.json"
            first.write_bytes(msg.as_bytes())
            second.write_text(json.dumps({"from": GRAB, "subject": GRAB_SUBJECT, "html": payload}))
            rows = [normalize_record(import_receipt(p, []), []) for p in [first, second]]
            merged, repeats, additions = merge_records([], rows)
            self.assertEqual((len(merged), repeats, additions), (1, 1, 1))
            self.assertEqual(len(merged[0]["source_references"]), 2)
            self.assertEqual(merge_records(merged, rows)[2], 0)

    def test_provider_threshold_and_unique_covered_rides(self):
        row = normalize_record(parse_ride(GRAB, GRAB_SUBJECT, html(GRAB_BODY), []), [])
        row["source_references"] = [{"kind": "email_receipt"}, {"kind": "email_receipt"}]
        rows = [dict(row, date=f"2026-01-{day:02}") for day in range(1, 6)]
        self.assertFalse(build(rows[:4])["ride_receipt_coverage"])
        self.assertEqual(build(rows)["ride_receipt_coverage"]["Grab"], {
            "count": 5, "total_spend": 61.5, "start": "2026-01-01", "end": "2026-01-05"})
