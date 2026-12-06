"""Extract completed Singapore rides from private Grab and Gojek email receipts."""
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


def parse_ride(sender, subject, html, aliases):
    text = ReceiptText()
    text.feed(html)
    lines = text.lines
    addr = parseaddr(sender)[1].lower()
    if addr == "no-reply@grab.com" and subject.strip() == "Your Grab E-Receipt":
        if "GrabFood" in lines and "Hope you enjoyed your food!" in lines:
            return None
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
        if row is not None:
            row["source_references"] = [{"kind": "email_receipt", "sha256": hashlib.sha256(raw).hexdigest()}]
        return row
    except (ValueError, IndexError, KeyError, TypeError, AttributeError):
        raise ValueError("Unrecognised or inconsistent ride receipt; review the private input.") from None
