"""Extract paid Singapore rides and GrabFood orders from private email receipts."""
import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
from html.parser import HTMLParser

from import_grab_pdf import _service
from journey import possible_multistop
from normalization import normalize_location


class ReceiptText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.lines = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"style", "script", "head"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in {"style", "script", "head"}:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        line = " ".join(data.split())
        if line and not self.hidden:
            self.lines.append(line)


def one(pattern, lines):
    matches = [m for line in lines if (m := re.fullmatch(pattern, line, re.I))]
    if len(matches) != 1:
        raise ValueError("Expected one matching receipt field")
    return matches[0]


def checked_total(lines, *, grab=False):
    money = r"(\d+(?:,\d{3})*\.\d{2})"
    labels = [i for i, line in enumerate(lines) if line.casefold() == "total paid"]
    if grab and len(labels) == 2:
        first, last = labels
    elif not grab and len(labels) == 1 and lines.count("Total payment") == 1:
        first, last = labels[0], lines.index("Total payment")
    else:
        raise ValueError("Missing or ambiguous final payment")
    top = re.fullmatch(r"S\$\s*" + money, lines[first + 1])
    bottom = re.fullmatch((r"(?:S\$\s*)?" if grab else r"S\$\s*") + money, lines[last + 1])
    if not top or not bottom or first >= last:
        raise ValueError("Unsupported final payment or currency")
    amount = Decimal(top[1].replace(",", ""))
    if amount != Decimal(bottom[1].replace(",", "")):
        raise ValueError("Final paid amounts disagree")
    return float(amount)


def food_money(value):
    match = re.fullmatch(r"(-\s*)?S\$\s*(\d+(?:,\d{3})*\.\d{2})", value)
    if not match:
        raise ValueError("Unrecognised SGD amount")
    amount = Decimal(match[2].replace(",", ""))
    return -amount if match[1] else amount


def parse_food(lines, aliases):
    def following(label):
        if lines.count(label) != 1:
            raise ValueError("Expected a unique food receipt field")
        return lines[lines.index(label) + 1]

    if following("Vehicle type:") != "GrabFood":
        raise ValueError("Unrecognised food service")
    total = food_money(following("TOTAL"))
    if total < 0 or food_money(following("TOTAL (INCL. TAX)")) != total:
        raise ValueError("Food receipt totals disagree")
    pickup = datetime.strptime(following("Pickup time:"), "%d %b %y %H:%M %z")
    if pickup.strftime("%z") != "+0800":
        raise ValueError("Unexpected receipt timezone")
    code = following("Booking code")
    if not re.fullmatch(r"A-[A-Z0-9-]+", code):
        raise ValueError("Invalid food booking reference")
    merchant = following("Order from:")
    # Quantities and item prices precede any unpriced choices. Fees may appear
    # on either side of the subtotal, which covers the food items alone.
    body = lines[lines.index("Amount:") + 1:lines.index("TOTAL (INCL. TAX)")]
    items, adjustments = [], []
    subtotal = None
    i = 0
    while i < len(body):
        label = body[i]
        quantity = re.fullmatch(r"([1-9]\d*)x", label)
        if quantity:
            name, amount = body[i + 1], food_money(body[i + 2])
            items.append({"quantity": int(quantity[1]), "name": name, "line_total": float(amount)})
            i += 3
        elif i + 1 < len(body) and re.match(r"^(?:-\s*)?S\$", body[i + 1]):
            amount = food_money(body[i + 1])
            if label == "Subtotal":
                if subtotal is not None:
                    raise ValueError("Ambiguous food subtotal")
                subtotal = amount
            else:
                adjustments.append({"label": label, "amount": float(amount)})
            i += 2
        elif items and subtotal is None and not re.search(r"S\$", label):
            items[-1].setdefault("choices", []).append(label)
            i += 1
        else:
            raise ValueError("Unrecognised food receipt breakdown")
    item_total = sum((Decimal(str(x["line_total"])) for x in items), Decimal(0))
    adjustments_total = sum((Decimal(str(x["amount"])) for x in adjustments), Decimal(0))
    if not items or item_total != subtotal or subtotal + adjustments_total != total:
        raise ValueError("Food receipt breakdown does not reconcile")

    return {
        "datetime": pickup.replace(tzinfo=None).isoformat(timespec="minutes"),
        "provider": "Grab", "service": "GrabFood", "category": "food",
        "booking_code": code, "currency": "SGD", "amount": float(total),
        "fare_basis": "receipt_total", "origin": normalize_location(merchant, aliases),
        "destination": normalize_location(following("Delivery location:"), aliases),
        "food_details": {"merchant": merchant, "items": items, "subtotal": float(subtotal),
                         "adjustments": adjustments},
    }


def parse_ride(sender, subject, html, aliases):
    text = ReceiptText()
    text.feed(html)
    lines = text.lines
    addr = parseaddr(sender)[1].lower()
    if addr == "no-reply@grab.com" and subject.strip() == "Your Grab E-Receipt":
        if "GrabFood" in lines and "Hope you enjoyed your food!" in lines:
            return parse_food(lines, aliases)
        marker = lines.index("Hope you enjoyed your ride!")
        service, _, pricing = _service(lines[marker - 1])
        date = one(r"Picked up on (\d{1,2} [A-Za-z]+ \d{4})", lines)[1]
        code = one(r"Booking ID:\s*(A-[A-Z0-9-]+)", lines)[1]
        amount = checked_total(lines, grab=True)
        start = lines.index("Your Trip") + 1
        trip = [s for s in lines[start:lines.index("Grab Singapore", start)] if s != "⋮"]
        time_pattern = r"\d{1,2}:\d{2}\s*[AP]M"
        times = [i for i, s in enumerate(trip) if re.fullmatch(time_pattern, s, re.I)]
        # Each displayed stop must have its own place and time after the trip summary.
        if (len(times) < 2 or times != list(range(2, len(trip), 2))
                or times[-1] != len(trip) - 1):
            raise ValueError("Unrecognised itinerary")
        places = [trip[i - 1] for i in times]
        distance = re.fullmatch(r"(\d+(?:\.\d+)?) km\s*•.*", trip[0], re.I)
        clock = trip[times[0]].replace(" ", "")
        pickup = datetime.strptime(f"{date} {clock}", "%d %B %Y %I:%M%p")
        provider = "Grab"
    elif addr == "no-reply@invoicing.gojek.com" and subject.startswith("Your trip with Gojek on "):
        code = one(r"Order ID:\s*(RB-\d+-\d+)", lines)[1]
        amount = checked_total(lines)
        picked = one(r"Picked up on (\d{1,2} [A-Za-z]+ \d{4} at \d{2}:\d{2}) from", lines)
        arrived = one(r"Arrived on (\d{1,2} [A-Za-z]+ \d{4} at \d{2}:\d{2}) at", lines)
        pickup = datetime.strptime(picked[1], "%d %B %Y at %H:%M")
        dropoff = datetime.strptime(arrived[1], "%d %B %Y at %H:%M")
        first, last = lines.index(picked[0]), lines.index(arrived[0])
        if dropoff < pickup or last != first + 3 or lines[last + 3] != "Help":
            raise ValueError("Unrecognised itinerary")
        places = [lines[first + 1], lines[last + 1]]
        distance = next((m for s in lines if (m := re.fullmatch(
            r"Distance (\d+(?:\.\d+)?) km", s, re.I))), None)
        provider, service, pricing = "Gojek", "Gojek", None
    else:
        raise ValueError("Unrecognised ride receipt sender or subject")

    row = {
        "datetime": pickup.isoformat(timespec="minutes"), "provider": provider,
        "category": "ride", "service": service, "booking_code": code,
        "currency": "SGD", "amount": amount, "fare_basis": "receipt_total",
        "origin": normalize_location(places[0], aliases),
        "destination": normalize_location(places[-1], aliases),
        "route_status": "needs_review" if possible_multistop(*places) else "stop_coverage_unknown",
    }
    if distance and float(distance[1]) > 0:
        row["receipt_distance_km"] = float(distance[1])
    if len(places) > 2:
        row["stops"] = [normalize_location(place, aliases) for place in places]
        row["route_status"] = "needs_review"  # review intermediate stops before using a route benchmark
    if pricing:
        row["pricing_type"] = pricing
    return row


def import_receipt(path, aliases):
    raw = path.read_bytes()
    try:
        if path.suffix.lower() == ".eml":
            msg = BytesParser(policy=policy.default).parsebytes(raw)
            part = msg.get_body(preferencelist=("html",))
            if part is None:
                raise ValueError("Missing HTML receipt")
            sender, subject, html = str(msg["From"]), str(msg["Subject"]), part.get_content()
        else:
            msg = json.loads(raw)
            sender, subject, html = msg["from"], msg["subject"], msg["html"]
        row = parse_ride(sender, subject, html, aliases)
        row["source_references"] = [{"kind": "email_receipt", "sha256": hashlib.sha256(raw).hexdigest()}]
        return row
    except (ValueError, IndexError, KeyError, TypeError, AttributeError):
        raise ValueError("Unrecognised or inconsistent provider receipt; review the private input.") from None
