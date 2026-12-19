from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Iterable

import numpy as np
from normalization import SAFE_LOCATIONS
from journey import journey, pricing_type, valid_amount
from publication import MIN_PUBLIC_SAMPLE, public_analytics

TIMING_MINIMUM_RELIABLE_SAMPLE = 5
CORE_ROUTE_KEYS = [
    "HOME__OFFICE",
    "OFFICE__HOME",
    "OFFICE__V_PLACE",
    "V_PLACE__HOME",
    "HOME__V_PLACE",
]


def _stats(values: Iterable[float]) -> dict[str, Any] | None:
    vals = np.array([float(v) for v in values], dtype=float)
    if len(vals) == 0:
        return None
    return {
        "count": int(len(vals)),
        "average": round(float(vals.mean()), 2),
        "median": round(float(np.median(vals)), 2),
        "min": round(float(vals.min()), 2),
        "max": round(float(vals.max()), 2),
        "p10": round(float(np.percentile(vals, 10)), 2),
        "p25": round(float(np.percentile(vals, 25)), 2),
        "p75": round(float(np.percentile(vals, 75)), 2),
        "p90": round(float(np.percentile(vals, 90)), 2),
    }


def _row_stats(rows):
    rows = list(rows)
    result = _stats(row["amount"] for row in rows)
    if result:
        dates = sorted(str(row["date"]) for row in rows if row.get("date"))
        result["date_range"] = {"start": dates[0], "end": dates[-1]} if dates else None
    return result


def _time_bucket(hour: int) -> str:
    if hour < 5:
        return "Overnight (00-05)"
    if hour < 7:
        return "Early morning (05-07)"
    if hour < 10:
        return "Morning peak (07-10)"
    if hour < 14:
        return "Midday (10-14)"
    if hour < 17:
        return "Afternoon (14-17)"
    if hour < 21:
        return "Evening (17-21)"
    return "Night (21-24)"


def _day_type(weekday: str) -> str:
    return "Weekend" if weekday in {"Saturday", "Sunday"} else "Weekday"


def _pricing_type(row: dict[str, Any]) -> str | None:
    explicit = str(row.get("pricing_type") or "").strip()
    if explicit:
        return explicit

    if row.get("provider") != "Grab" or row.get("category") != "ride":
        return None

    return pricing_type(row.get("raw_service") or row.get("service"))


def _hour_key(row: dict[str, Any]) -> str:
    return f"{int(row.get('hour', 0)):02d}"


def _group_stats(rows: list[dict[str, Any]], key_fn) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        key = key_fn(row)
        if key is None or key == "":
            continue
        groups[str(key)].append(row)
    return {key: _row_stats(vals) for key, vals in sorted(groups.items()) if vals}


def _timing_choice(grouped: dict[str, dict[str, Any]], label_fn) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    reliable = [
        (key, stats)
        for key, stats in grouped.items()
        if int(stats.get("count", 0)) >= TIMING_MINIMUM_RELIABLE_SAMPLE
    ]
    if not reliable:
        return None, None

    best_key, best_stats = min(reliable, key=lambda item: float(item[1]["average"]))
    worst_key, worst_stats = max(reliable, key=lambda item: float(item[1]["average"]))

    def pack(key: str, stats: dict[str, Any]) -> dict[str, Any]:
        return {"key": key, "label": label_fn(key), "stats": deepcopy(stats)}

    return pack(best_key, best_stats), pack(worst_key, worst_stats)


def _hour_label(key: str) -> str:
    return f"{key}:00–{key}:59"


def is_publishable_location(value: str) -> bool:
    """
    Return True only when a location label is safe enough for public analytics.

    Historical trust never bypasses this privacy check.
    """
    return str(value or "").strip() in SAFE_LOCATIONS


def _route_allowed(
    key: str,
    origin: str,
    destination: str,
    count: int,
    trusted_route_keys: set[str],
) -> bool:
    # Privacy is evaluated before historical trust.
    if not (
        is_publishable_location(origin)
        and is_publishable_location(destination)
    ):
        return False

    return count >= 5


def _build_route(rows: list[dict[str, Any]], origin: str, destination: str) -> dict[str, Any]:
    overall = _row_stats(rows)
    providers: dict[str, Any] = {}
    for provider in ("Grab", "Gojek"):
        provider_rows = [row for row in rows if row["provider"] == provider]
        if provider_rows:
            providers[provider] = _row_stats(provider_rows)

    time_buckets = _group_stats(rows, lambda row: _time_bucket(int(row["hour"])))
    weekdays = _group_stats(rows, lambda row: row["weekday"])
    hourly = _group_stats(rows, _hour_key)
    day_types = _group_stats(rows, lambda row: _day_type(row["weekday"]))

    provider_hourly: dict[str, Any] = {}
    provider_weekdays: dict[str, Any] = {}
    provider_day_types: dict[str, Any] = {}
    for provider in providers:
        provider_rows = [row for row in rows if row["provider"] == provider]
        provider_hourly[provider] = _group_stats(provider_rows, _hour_key)
        provider_weekdays[provider] = _group_stats(provider_rows, lambda row: row["weekday"])
        provider_day_types[provider] = _group_stats(provider_rows, lambda row: _day_type(row["weekday"]))

    provider_comparison = None
    if "Grab" in providers and "Gojek" in providers:
        grab_average = float(providers["Grab"]["average"])
        gojek_average = float(providers["Gojek"]["average"])
        cheaper = "Grab" if grab_average < gojek_average else "Gojek"
        provider_comparison = {
            "cheaper": cheaper,
            "average_saving": round(abs(grab_average - gojek_average), 2),
            "grab_average": round(grab_average, 2),
            "gojek_average": round(gojek_average, 2),
        }

    reliable_buckets = [
        (name, stats)
        for name, stats in time_buckets.items()
        if int(stats["count"]) >= TIMING_MINIMUM_RELIABLE_SAMPLE
    ]
    best_time_bucket = (
        min(reliable_buckets, key=lambda item: float(item[1]["average"]))[0]
        if reliable_buckets
        else None
    )

    best_hour, worst_hour = _timing_choice(hourly, _hour_label)
    best_weekday, worst_weekday = _timing_choice(weekdays, lambda key: key)
    by_provider: dict[str, Any] = {}
    for provider, grouped in provider_hourly.items():
        p_best, p_worst = _timing_choice(grouped, _hour_label)
        by_provider[provider] = {"best_hour": p_best, "worst_hour": p_worst}

    grab_rows = [row for row in rows if row["provider"] == "Grab"]
    grab_services = _group_stats(grab_rows, lambda row: row.get("service") or "Standard")

    pricing_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in grab_rows:
        pricing = _pricing_type(row)
        if pricing:
            pricing_rows[pricing].append(row)

    grab_pricing_types = {
        pricing: _row_stats(pricing_group)
        for pricing, pricing_group in sorted(pricing_rows.items())
    }
    grab_pricing_hourly = {
        pricing: _group_stats(pricing_group, _hour_key)
        for pricing, pricing_group in sorted(pricing_rows.items())
    }
    grab_pricing_weekdays = {
        pricing: _group_stats(pricing_group, lambda row: row["weekday"])
        for pricing, pricing_group in sorted(pricing_rows.items())
    }

    dates = sorted(str(row["date"]) for row in rows if row.get("date"))
    return {
        "date_range": {"start": dates[0], "end": dates[-1]} if dates else None,
        "fare_basis": ("paid_total_components_unanalysed" if any(r.get("fare_basis") == "receipt_total" for r in rows)
                       else "statement_total_components_unavailable"),
        "key": f"{origin}__{destination}",
        "origin": origin,
        "destination": destination,
        "overall": overall,
        "providers": providers,
        "time_buckets": time_buckets,
        "weekdays": weekdays,
        "provider_comparison": provider_comparison,
        "best_time_bucket": best_time_bucket,
        "hourly": hourly,
        "provider_hourly": provider_hourly,
        "provider_weekdays": provider_weekdays,
        "provider_day_types": provider_day_types,
        "day_types": day_types,
        "timing_insights": {
            "minimum_reliable_sample": TIMING_MINIMUM_RELIABLE_SAMPLE,
            "best_hour": best_hour,
            "worst_hour": worst_hour,
            "best_weekday": best_weekday,
            "worst_weekday": worst_weekday,
            "by_provider": by_provider,
        },
        "grab_services": grab_services,
        "grab_pricing_types": grab_pricing_types,
        "grab_pricing_hourly": grab_pricing_hourly,
        "grab_pricing_weekdays": grab_pricing_weekdays,
    }


def _cost_per_km_stats(stats: dict[str, Any] | None, distance_km: float) -> dict[str, Any] | None:
    if not stats or distance_km <= 0:
        return None
    output = {"count": int(stats.get("count", 0))}
    for field in ("average", "median", "min", "max", "p10", "p25", "p75", "p90"):
        if stats.get(field) is not None:
            output[field] = round(float(stats[field]) / distance_km, 2)
    return output


def commute_distance(stops, rows):
    """Use only the printed distances of uncorrected, same-direction commutes."""
    if len(stops) != 2 or "HOME" not in stops or not {"OFFICE", "OFFICE_2"}.intersection(stops):
        return None
    values = [r.get("receipt_distance_km") for r in rows
              if not r.get("booked_destination") and not r.get("estimated_distance_km")]
    values = [float(k) for k in values if valid_amount(k) and float(k) > 0]
    if len(values) < MIN_PUBLIC_SAMPLE:
        return None
    rounded = round(float(np.median(values)) * 2) / 2
    if rounded <= 0:
        return None
    return {"distance_km": rounded, "source": "Receipt median", "sample_count": len(values),
            "distance_precision_km": 0.5, "calculated_on": date.today().isoformat(),
            "status": "receipt_median"}


def apply_distance_metrics(analytics: dict[str, Any], distance_data: dict[str, Any] | None) -> int:
    distance_data = distance_data or {}
    distance_routes = distance_data.get("routes", {}) or {}
    enriched = 0
    for route in analytics.get("routes", []):
        prior = route.pop("distance", None) or {}
        route.pop("cost_per_km", None)
        record = distance_routes.get(route["key"])
        # OneMap-only enrichment has no private receipts to recompute this sample.
        if (prior.get("status") == "receipt_median" and prior.get("sample_count", 0) >= MIN_PUBLIC_SAMPLE
                and route.get("journey_type") != "multi_stop"):
            record = prior
        if not record:
            continue
        if route.get("journey_type") == "multi_stop" and record.get("stops") != route.get("stops"):
            continue
        try:
            distance_km = float(record.get("distance_km") or 0)
        except (TypeError, ValueError):
            continue
        if not np.isfinite(distance_km) or distance_km <= 0:
            continue

        route["distance"] = {
            "calculated_on": record.get("calculated_on"),
            "last_attempt_on": record.get("last_attempt_on"),
            "status": record.get("status", "legacy_calculation_date_unknown"),
            "distance_km": distance_km,
            "route_type": record.get("route_type", "drive"),
            "source": record.get("source", "OneMap"),
            "distance_precision_km": record.get(
                "distance_precision_km",
                distance_data.get("distance_rounding_km", 0.5),
            ),
        }
        if record.get("status") == "receipt_median":
            route["distance"]["sample_count"] = record["sample_count"]
        route["cost_per_km"] = {
            "overall": _cost_per_km_stats(route.get("overall"), distance_km),
            "providers": {
                provider: _cost_per_km_stats(stats, distance_km)
                for provider, stats in route.get("providers", {}).items()
            },
            "grab_pricing_types": {
                pricing: _cost_per_km_stats(stats, distance_km)
                for pricing, stats in route.get("grab_pricing_types", {}).items()
            },
        }
        enriched += 1

    routes_by_key = {route["key"]: route for route in analytics.get("routes", [])}
    analytics["core_routes"] = [
        deepcopy(routes_by_key[route["key"]]) if route.get("key") in routes_by_key else route
        for route in analytics.get("core_routes", [])
    ]
    sources = {r["distance"]["source"] for r in analytics["routes"] if r.get("distance")}
    analytics["distance_analysis"] = {
        "generated_on": distance_data.get("generated_on"),
        "fare_metrics_rebuilt_on": date.today().isoformat(),
        "routes_with_distance": enriched,
        "routes_without_distance": len(analytics.get("routes", [])) - enriched,
        "distance_source": ", ".join(sorted(sources)),
        "distance_precision_km": distance_data.get("distance_rounding_km", 0.5),
        "cost_per_km_enabled": enriched > 0,
        "note": (
            "Cost per kilometre is calculated from historical final fares divided by rounded "
            "driving distance. It is an additional comparison signal, not the sole fare predictor."
        ),
    }
    return enriched


def _ride_windows(rides):
    """Compare the same days in the last eight calendar months of SGD rides."""
    if not rides:
        return None
    try:
        dated = [(date.fromisoformat(r["date"]), r) for r in rides]
    except (KeyError, TypeError, ValueError):
        return None
    latest = max(d for d, _ in dated)
    periods, remainder = defaultdict(list), Counter()
    for d, row in dated:
        if (latest.year - d.year) * 12 + latest.month - d.month >= 8:
            continue
        month = d.isoformat()[:7]
        if d.day <= latest.day:
            periods[month].append(Decimal(str(row["amount"])))
        else:
            remainder[month] += 1
    # Subtracting a published window from full-month totals must not expose
    # the fares of just one to four remaining rides.
    safe = [
        {"month": month, "count": len(amounts), "total_spend": float(round(sum(amounts), 2))}
        for month, amounts in sorted(periods.items())
        if len(amounts) >= MIN_PUBLIC_SAMPLE and not 0 < remainder[month] < MIN_PUBLIC_SAMPLE
    ]
    if not safe or safe[-1]["month"] != latest.isoformat()[:7]:
        return None
    return {"through_day": latest.day, "through_date": latest.isoformat(), "periods": safe}


def _ride_batch(rides, details):
    """Accept a reviewed private receipt CSV only when it matches a complete recent window."""
    if not details or len(details) < MIN_PUBLIC_SAMPLE or not rides:
        return None
    fees = ("Platform or partner fee SGD", "Driver fee SGD", "Payment transaction fee SGD",
            "Ride Cover SGD", "Fuel surcharge SGD")
    try:
        start = min(date.fromisoformat(r["Date SGT"]) for r in details).isoformat()
        end = max(date.fromisoformat(r["date"]) for r in rides).isoformat()
        if start[:7] != end[:7]:
            return None
        recent = [r for r in rides if r["date"] >= start]
        earlier = sum(r["date"][:7] == end[:7] and r["date"] < start for r in rides)
        if len(recent) != len(details) or 0 < earlier < MIN_PUBLIC_SAMPLE:
            return None
        by_code = {r["booking_code"]: r for r in recent}
        if len(by_code) != len(details):
            return None
        totals = Counter()
        for row in details:
            ride = by_code.pop(row["Booking code"])
            if (not ride["booking_code"] or ride.get("booked_destination")
                    or not any(s.get("kind") == "email_receipt" for s in ride.get("source_references", []))
                    or (ride["provider"], ride["service"], ride["date"], ride["time"]) !=
                       (row["Provider"], row["Service"], row["Date SGT"], row["Pickup SGT"])):
                return None
            if not all(valid_amount(row[field]) for field in (
                    *fees, "Base fare SGD", "Discount to subtract SGD", "Receipt km", "Receipt minutes")):
                return None
            km, minutes = Decimal(row["Receipt km"]), int(row["Receipt minutes"])
            base, fee = Decimal(row["Base fare SGD"]), sum(Decimal(row[f]) for f in fees)
            discount, paid = Decimal(row["Discount to subtract SGD"]), Decimal(row["Paid SGD"])
            if (km <= 0 or minutes <= 0 or km != Decimal(str(ride["receipt_distance_km"]))
                    or paid != Decimal(str(ride["amount"])) or base + fee - discount != paid):
                return None
            totals.update(km=km, base=base, fees=fee, discounts=discount, total_spend=paid, minutes=minutes)
        return {"count": len(details), "start": start, "end": end,
                **{k: float(round(v, 2)) if k != "minutes" else v for k, v in totals.items()}}
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return None


def build(
    transactions: list[dict[str, Any]],
    trusted_route_keys: set[str] | None = None,
    distance_data: dict[str, Any] | None = None,
    *,
    ride_details: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    trusted_route_keys = set(trusted_route_keys or set())
    if any(not valid_amount(row.get("amount")) for row in transactions):
        raise ValueError("Invalid or missing transaction amount; review locally before rebuilding.")
    sgd = [row for row in transactions if row.get("currency") == "SGD"]
    rides = [row for row in sgd if row.get("category") == "ride"]
    all_rides = [row for row in transactions if row.get("category") == "ride"]
    foods = [row for row in sgd if row.get("category") == "food"]

    source_summary: dict[str, Any] = {}
    for provider in ("Grab", "Gojek"):
        rows = [row for row in transactions if row.get("provider") == provider]
        if not rows:
            continue
        dates = [str(row.get("date")) for row in rows if row.get("date")]
        source_summary[provider] = {
            "transactions": len(rows),
            "period": f"{min(dates)} to {max(dates)}" if dates else None,
            "sgd_total": round(sum(float(row["amount"]) for row in rows if row.get("currency") == "SGD"), 2),
            "myr_total": round(sum(float(row["amount"]) for row in rows if row.get("currency") == "MYR"), 2),
        }

    receipt_coverage = {}
    for provider in ("Grab", "Gojek"):
        backed = [r for r in rides if r["provider"] == provider and
                  any(ref.get("kind") == "email_receipt" for ref in r.get("source_references", []))]
        if len(backed) >= MIN_PUBLIC_SAMPLE:
            dates = [r["date"] for r in backed]
            receipt_coverage[provider] = {
                "count": len(backed), "total_spend": round(sum(r["amount"] for r in backed), 2),
                "start": min(dates), "end": max(dates),
            }

    grab_sgd = [row for row in sgd if row.get("provider") == "Grab"]
    gojek_sgd = [row for row in sgd if row.get("provider") == "Gojek"]
    grab_myr = [row for row in transactions if row.get("provider") == "Grab" and row.get("currency") == "MYR"]

    summary = {
        "total_transactions": len(transactions),
        "ride_transactions": len(all_rides),
        "food_orders": len(foods),
        "total_spend_sgd": round(sum(float(row["amount"]) for row in sgd), 2),
        "ride_spend_sgd": round(sum(float(row["amount"]) for row in rides), 2),
        "food_spend_sgd": round(sum(float(row["amount"]) for row in foods), 2),
        "grab_spend_sgd": round(sum(float(row["amount"]) for row in grab_sgd), 2),
        "gojek_spend_sgd": round(sum(float(row["amount"]) for row in gojek_sgd), 2),
        "grab_myr_spend": round(sum(float(row["amount"]) for row in grab_myr), 2),
        "average_food_order": round(
            sum(float(row["amount"]) for row in foods) / len(foods), 2
        ) if foods else 0.0,
    }

    providers: dict[str, Any] = {}
    for provider in ("Grab", "Gojek"):
        rows = [row for row in sgd if row.get("provider") == provider]
        provider_rides = [row for row in rows if row.get("category") == "ride"]
        if not rows:
            continue
        providers[provider] = {
            "transactions": len(rows),
            "spend_sgd": round(sum(float(row["amount"]) for row in rows), 2),
            "rides": len(provider_rides),
            "ride_spend_sgd": round(sum(float(row["amount"]) for row in provider_rides), 2),
            "average_ride": round(
                sum(float(row["amount"]) for row in provider_rides) / len(provider_rides), 2
            ) if provider_rides else 0.0,
        }

    months = sorted({str(row["date"])[:7] for row in sgd if row.get("date")})
    monthly = []
    for month in months:
        grab_rides = sum(
            float(row["amount"])
            for row in sgd
            if str(row["date"]).startswith(month)
            and row.get("provider") == "Grab"
            and row.get("category") == "ride"
        )
        gojek_rides = sum(
            float(row["amount"])
            for row in sgd
            if str(row["date"]).startswith(month)
            and row.get("provider") == "Gojek"
            and row.get("category") == "ride"
        )
        grabfood = sum(
            float(row["amount"])
            for row in sgd
            if str(row["date"]).startswith(month)
            and row.get("category") == "food"
        )
        monthly.append({
            "month": month,
            "count": sum(str(row["date"]).startswith(month) for row in sgd),
            "component_counts": {
                label: sum(str(row["date"]).startswith(month) and row.get("provider") == provider
                           and row.get("category") == category for row in sgd)
                for label, provider, category in [("Grab rides", "Grab", "ride"),
                    ("Gojek rides", "Gojek", "ride"), ("GrabFood", "Grab", "food")]
            },
            "Grab rides": round(grab_rides, 2),
            "Gojek rides": round(gojek_rides, 2),
            "GrabFood": round(grabfood, 2),
            "total": round(grab_rides + gojek_rides + grabfood, 2),
        })

    route_groups = defaultdict(list)
    for row in rides:
        identity = journey(row)
        if identity is not None:
            route_groups[identity].append(row)

    routes = []
    for (stops, kind), rows in route_groups.items():
        origin, destination = stops[0], stops[-1]
        base_key = "__".join(stops)
        # Unknown legacy stop coverage must not be mixed with confirmed direct trips.
        key = base_key + ("__DIRECT" if kind == "direct" else "")
        if all(is_publishable_location(stop) for stop in stops) and _route_allowed(
                key, origin, destination, len(rows), trusted_route_keys):
            route = _build_route(rows, origin, destination)
            route.update(key=key, stops=list(stops), journey_type=kind)
            estimate = commute_distance(stops, rows)
            if estimate:
                route["distance"] = estimate
            routes.append(route)
    routes.sort(key=lambda route: (-int(route["overall"]["count"]), route["key"]))

    routes_by_key = {route["key"]: route for route in routes}
    core_routes = [deepcopy(routes_by_key[key]) for key in CORE_ROUTE_KEYS if key in routes_by_key]

    restaurant_groups: dict[str, list[float]] = defaultdict(list)
    for row in foods:
        restaurant_groups[str(row.get("origin") or "UNKNOWN")].append(float(row["amount"]))
    top_restaurants = []
    for restaurant, vals in restaurant_groups.items():
        top_restaurants.append({
            "restaurant": restaurant,
            "count": len(vals),
            "total_spend": round(sum(vals), 2),
            "average_order": round(sum(vals) / len(vals), 2),
        })
    top_restaurants.sort(key=lambda item: (-item["count"], -item["total_spend"], item["restaurant"]))

    grab_ride_rows = [row for row in rides if row.get("provider") == "Grab"]
    service_groups: dict[str, list[float]] = defaultdict(list)
    pricing_groups: dict[str, list[float]] = defaultdict(list)
    for row in grab_ride_rows:
        service_groups[str(row.get("service") or "Standard")].append(float(row["amount"]))
        pricing = _pricing_type(row)
        if pricing:
            pricing_groups[pricing].append(float(row["amount"]))

    email_foods = [row for row in foods if any(ref.get("kind") == "email_receipt"
                  for ref in row.get("source_references", []))]
    food_coverage = {}
    if len(email_foods) >= MIN_PUBLIC_SAMPLE:
        dates = [r["date"] for r in email_foods]
        food_coverage = {"email_orders": {"count": len(email_foods),
            "total_spend": round(sum(r["amount"] for r in email_foods), 2),
            "start": min(dates), "end": max(dates)}}

    analytics = {
        "history_basis": "private_source_records",
        "generated_on": date.today().isoformat(),
        "history_refreshed_at": datetime.now(timezone.utc).isoformat(),
        "privacy_note": (
            "Only aggregated analytics are published. Raw reports, exact addresses, phone numbers, "
            "email addresses, booking codes and transaction-level timelines are not included in the website."
        ),
        "source_summary": source_summary,
        "ride_receipt_coverage": receipt_coverage,
        "summary": summary,
        "providers": providers,
        "monthly": monthly,
        "core_routes": core_routes,
        "routes": routes,
        "food": {
            **food_coverage,
            "top_restaurants": top_restaurants,
            "order_count": len(foods),
            "total_spend_sgd": round(sum(float(row["amount"]) for row in foods), 2),
        },
        "analysis_config": {
            "timing_minimum_reliable_sample": TIMING_MINIMUM_RELIABLE_SAMPLE,
            "hourly_analysis_enabled": True,
            "provider_hourly_analysis_enabled": True,
            "weekday_analysis_enabled": True,
            "timing_fallback_order": [
                "route + Grab pricing type + hour",
                "route + provider + hour",
                "route + hour",
                "route + Grab pricing type + weekday",
                "route + provider + weekday",
                "route + weekday",
                "route + Grab pricing type",
                "route + provider",
                "route overall",
            ],
            "grab_service_analysis_enabled": True,
            "grab_pricing_type_analysis_enabled": True,
            "grab_pricing_type_groups": {
                "Fixed": ["Standard", "JustGrab", "Standard 4-seater"],
                "Metered": ["Metered Taxi"],
                "Premium": ["Standard Plus", "Premium"],
            },
        },
        "grab_service_summary": {
            service: _stats(vals) for service, vals in sorted(service_groups.items())
        },
        "grab_pricing_summary": {
            pricing: _stats(vals) for pricing, vals in sorted(pricing_groups.items())
        },
    }

    if windows := _ride_windows(rides):
        analytics["ride_windows"] = windows
    if batch := _ride_batch(rides, ride_details):
        analytics["ride_batch"] = batch
    apply_distance_metrics(analytics, distance_data)
    return public_analytics(analytics)


def find_unpublished_route_candidates(
    transactions: list[dict[str, Any]],
    trusted_route_keys: set[str] | None = None,
) -> list[dict[str, Any]]:
    trusted_route_keys = set(trusted_route_keys or set())
    groups: Counter[tuple[str, str]] = Counter()
    for row in transactions:
        if row.get("currency") != "SGD" or row.get("category") != "ride":
            continue
        origin = str(row.get("origin") or "UNKNOWN").strip()
        destination = str(row.get("destination") or "UNKNOWN").strip()
        key = f"{origin}__{destination}"
        if key in trusted_route_keys:
            continue
        groups[(origin, destination)] += 1

    output = []
    for (origin, destination), count in groups.most_common():
        key = f"{origin}__{destination}"
        if _route_allowed(key, origin, destination, count, trusted_route_keys):
            continue
        output.append({
            "key": key,
            "origin": origin,
            "destination": destination,
            "count": count,
            "reason": "one-off or location label needs review before public route analytics",
        })
    return output
