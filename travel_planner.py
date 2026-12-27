"""Multi-agent trip planner. All INR costs are rough estimates, not live quotes."""
import asyncio
import functools
import json
import ssl
from math import asin, ceil, cos, radians, sin, sqrt
from urllib.parse import urlencode
from urllib.request import Request, urlopen

STYLES = {"budget": (1200, 500, 400), "mid": (3500, 1200, 1200), "luxury": (10000, 3500, 3500)}
PRICE_LEVEL = {"IN": 1, "NP": .9, "LK": 1.1, "VN": 1.1, "ID": 1.2, "TH": 1.4, "MY": 1.4, "CN": 1.8, "TR": 1.6, "AE": 2.8, "JP": 2.6, "SG": 3.2, "IT": 3, "ES": 2.7, "FR": 3.5, "DE": 3.2, "GB": 3.8, "US": 3.8, "AU": 3.5, "CH": 4.8}
SIGHT_WORDS = ("temple", "fort", "palace", "museum", "beach", "park", "garden", "church", "cathedral", "mosque", "monument", "lake", "waterfall", "market", "bazaar", "tower", "memorial", "gallery", "zoo", "shrine", "basilica", "castle", "shopping", "mall", "mountain", "viewpoint", "island", "river", "heritage", "historic", "art", "hill", "peak", "trek", "sanctuary")

# Per-spot INR base cost & daily spot pacing per interest category
INTEREST_RULES = {
    "beach":    {"synonyms": ("beach", "beaches", "coast", "coastal", "island", "sea"), "cost_per_spot": 250, "pace": 2},
    "mountain": {"synonyms": ("mountain", "mountains", "hill", "hills", "peak", "trek", "trekking", "valley"), "cost_per_spot": 650, "pace": 1},
    "temple":   {"synonyms": ("temple", "temples", "shrine", "church", "mosque", "cathedral", "spiritual", "monastery"), "cost_per_spot": 150, "pace": 3},
    "museum":   {"synonyms": ("museum", "museums", "gallery", "art", "heritage", "history", "historic", "monument", "fort", "palace"), "cost_per_spot": 400, "pace": 3},
    "shopping": {"synonyms": ("shopping", "mall", "malls", "market", "markets", "bazaar", "street food", "food"), "cost_per_spot": 900, "pace": 2},
    "nature":   {"synonyms": ("park", "parks", "garden", "waterfall", "waterfalls", "lake", "wildlife", "zoo", "sanctuary", "nature"), "cost_per_spot": 350, "pace": 2},
    "adventure":{"synonyms": ("adventure", "safari", "rafting", "diving", "sports", "theme park"), "cost_per_spot": 1200, "pace": 2},
}

def get_json(url, params):
    req = Request(f"{url}?{urlencode(params)}", headers={"User-Agent": "TripPlanner/1.0"})
    try:
        with urlopen(req, timeout=20) as response:
            return json.load(response)
    except ssl.SSLCertVerificationError:
        ctx = ssl._create_unverified_context()
        with urlopen(req, timeout=20, context=ctx) as response:
            return json.load(response)

async def run_blocking(func, *args):
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, functools.partial(func, *args))

def parse_interests(raw_interests):
    tokens = [t.strip().lower() for t in raw_interests.split(",") if t.strip()]
    parsed = []
    for token in tokens:
        matched_key = None
        for key, rule in INTEREST_RULES.items():
            if token == key or token in rule["synonyms"] or any(s in token for s in rule["synonyms"]):
                matched_key = key
                break
        if matched_key:
            rule = INTEREST_RULES[matched_key]
            parsed.append({
                "label": token.title(),
                "key": matched_key,
                "keywords": rule["synonyms"],
                "cost_per_spot": rule["cost_per_spot"],
                "pace": rule["pace"],
            })
        else:
            stem = token[:-2] if token.endswith("es") and len(token) > 4 else (token[:-1] if token.endswith("s") and len(token) > 3 else token)
            parsed.append({
                "label": token.title(),
                "key": stem,
                "keywords": (token, stem),
                "cost_per_spot": 350,
                "pace": 2,
            })
    return parsed

class Agent:
    name = "Agent"
    def log(self, message):
        print(f"[{self.name}] {message}")

class LocationAgent(Agent):
    name = "Location Agent"
    async def find(self, city):
        data = await run_blocking(
            get_json,
            "https://geocoding-api.open-meteo.com/v1/search",
            {"name": city, "count": 1, "language": "en"}
        )
        if not data.get("results"):
            raise ValueError(f"Could not find '{city}'. Try entering only the city name.")
        place = data["results"][0]
        self.log(f"Found {place['name']}, {place.get('country', '')}")
        return place

class FlightAgent(Agent):
    name = "Travel Agent"
    async def estimate(self, start, end, people):
        a, b, c, d = map(radians, (start["latitude"], start["longitude"], end["latitude"], end["longitude"]))
        km = 12742 * asin(sqrt(sin((c-a)/2)**2 + cos(a)*cos(c)*sin((d-b)/2)**2))
        abroad = start.get("country_code") != end.get("country_code")
        if abroad:
            mode, one_way = "Estimated flight", 5000 + 5 * km
        elif km > 500:
            mode, one_way = "Estimated flight", 2000 + 4 * km
        else:
            mode, one_way = "Estimated train/bus", 200 + 2 * km
        return {"mode": mode, "distance_km": round(km), "cost": round(one_way * 2 * people, -2)}

class StayAgent(Agent):
    name = "Stay Agent"
    async def estimate(self, end, style, rooms, nights, people, days):
        level = PRICE_LEVEL.get(end.get("country_code"), 2)
        hotel, food, local = STYLES[style]
        costs = {"Stay": hotel * rooms * nights, "Food": food * people * days, "Local travel": local * ceil(people/4) * days}
        return {key: round(value * level, -2) for key, value in costs.items()}

class ActivityAgent(Agent):
    name = "Activity Agent"

    def fetch_geo(self, place):
        params = {
            "action": "query", "format": "json", "generator": "geosearch",
            "ggscoord": f"{place['latitude']}|{place['longitude']}",
            "ggsradius": 10000, "ggslimit": 200, "prop": "description"
        }
        data = get_json("https://en.wikipedia.org/w/api.php", params)
        return list(data.get("query", {}).get("pages", {}).values())

    def fetch_by_query(self, query_text, limit=15):
        params = {
            "action": "query", "format": "json", "generator": "search",
            "gsrsearch": query_text, "gsrlimit": limit, "prop": "description"
        }
        data = get_json("https://en.wikipedia.org/w/api.php", params)
        return list(data.get("query", {}).get("pages", {}).values())

    async def search(self, place, parsed_interests):
        city = place["name"]
        country = place.get("country", "")
        used_titles = set()

        # If no specific interests entered, return general city sights
        if not parsed_interests:
            try:
                pages = await run_blocking(self.fetch_geo, place)
            except Exception as err:
                self.log(f"Could not retrieve sights ({err})")
                return []
            general = []
            for page in sorted(pages, key=lambda x: x.get("index", 0)):
                title, desc = page.get("title", ""), page.get("description", "")
                if any(w in f"{title} {desc}".lower() for w in SIGHT_WORDS) and title not in used_titles:
                    used_titles.add(title)
                    general.append({"title": title, "interest": "General", "cost_per_spot": 300})
            return general

        # Search separately for EACH interest so different interests produce genuinely different spots
        by_interest = []
        for item in parsed_interests:
            spots_for_item = []
            queries = [f"{item['key']} in {city}"]
            if country:
                queries.append(f"{item['key']} in {country}")

            for q in queries:
                try:
                    pages = await run_blocking(self.fetch_by_query, q, 15)
                except Exception:
                    pages = []
                for page in sorted(pages, key=lambda x: x.get("index", 0)):
                    title = page.get("title", "")
                    desc = page.get("description", "")
                    searchable = f"{title} {desc}".lower()
                    # Skip generic list/category pages and already-picked spots
                    if title in used_titles or title.lower().startswith(("list of ", "tourism in ", "category:")):
                        continue
                    if any(kw in searchable for kw in item["keywords"]):
                        used_titles.add(title)
                        spots_for_item.append({
                            "title": f"{title} ({item['label']})",
                            "interest": item["label"],
                            "cost_per_spot": item["cost_per_spot"],
                        })
                if len(spots_for_item) >= 8:
                    break
            by_interest.append(spots_for_item)

        # Interleave spots across all requested interests (e.g., 1 Beach, 1 Mountain, 1 Beach, 1 Mountain...)
        interleaved = []
        max_len = max((len(lst) for lst in by_interest), default=0)
        for idx in range(max_len):
            for lst in by_interest:
                if idx < len(lst):
                    interleaved.append(lst[idx])
        self.log(f"Found {len(interleaved)} interest-matched places")
        return interleaved

class ItineraryAgent(Agent):
    name = "Itinerary Agent"
    def build(self, sights, days, destination, parsed_interests):
        # Vary daily spot count based on interest pace & number of interests selected
        if not parsed_interests:
            base_daily = 2
        else:
            avg_pace = round(sum(i["pace"] for i in parsed_interests) / len(parsed_interests))
            bonus = 1 if len(parsed_interests) >= 2 else 0
            base_daily = min(4, max(1, avg_pace + bonus))

        remaining = list(sights)
        result = []
        scheduled_sights = []
        for day_num in range(1, days + 1):
            # Lighter schedule on arrival/departure days, fuller schedule on middle days
            count = max(1, base_daily - 1) if day_num in (1, days) else base_daily
            picked, remaining = remaining[:count], remaining[count:]
            scheduled_sights.extend(picked)
            spot_names = [s["title"] for s in picked]
            result.append({
                "town": destination,
                "spots": spot_names or ["Free time / explore local surroundings"],
                "stay_in": destination
            })
        return result, scheduled_sights

class Coordinator(Agent):
    name = "Coordinator"
    async def plan(self, origin, destination, days, people, style, limit=0, interests=""):
        finder = LocationAgent()
        start, end = await asyncio.gather(finder.find(origin), finder.find(destination))
        rooms, nights = ceil(people / 2), days - 1
        levels = list(STYLES)
        parsed_interests = parse_interests(interests)

        travel, sights = await asyncio.gather(
            FlightAgent().estimate(start, end, people),
            ActivityAgent().search(end, parsed_interests)
        )
        day_plan, scheduled_sights = ItineraryAgent().build(sights, days, end["name"], parsed_interests)

        # Calculate activity cost dynamically from the actual scheduled spots & interest tiers
        level = PRICE_LEVEL.get(end.get("country_code"), 2)
        style_mult = {"budget": 0.7, "mid": 1.0, "luxury": 1.6}[style]
        if scheduled_sights:
            raw_activity_cost = sum(s["cost_per_spot"] for s in scheduled_sights) * people * level * style_mult
        else:
            raw_activity_cost = 250 * people * days * level * style_mult
        activity_cost = round(raw_activity_cost, -2)

        while True:
            stay_costs = await StayAgent().estimate(end, style, rooms, nights, people, days)
            style_mult = {"budget": 0.7, "mid": 1.0, "luxury": 1.6}[style]
            if scheduled_sights:
                activity_cost = round(sum(s["cost_per_spot"] for s in scheduled_sights) * people * level * style_mult, -2)
            else:
                activity_cost = round(250 * people * days * level * style_mult, -2)

            costs = {
                travel["mode"]: travel["cost"],
                **stay_costs,
                f"Activities & Sights ({len(scheduled_sights)} spots)": activity_cost,
            }
            subtotal = sum(costs.values())
            buffer_amount = round(subtotal * .10)
            total = subtotal + buffer_amount
            if not limit or total <= limit or style == "budget":
                break
            style = levels[levels.index(style) - 1]
            self.log(f"Budget limit exceeded; trying {style} style")

        return {
            "plan": {
                "origin": f"{start['name']}, {start.get('country', '')}".strip(", "),
                "destination": f"{end['name']}, {end.get('country', '')}".strip(", "),
                "travel": f"{travel['mode']} | approximately {travel['distance_km']:,} km one way (transport estimate is round trip).",
                "days": day_plan,
            },
            "costs": costs, "subtotal": subtotal, "buffer": buffer_amount, "total": total,
            "style": style, "limit": limit, "over_budget": bool(limit and total > limit),
            "budget_difference": abs(limit - total) if limit else 0,
            "note": "These are rough AI estimates, not live quotes. Check actual prices before booking."
        }

def main():
    origin = input("Travelling from: ").strip()
    destination = input("Travelling to: ").strip()
    days = int(input("Number of days: "))
    people = int(input("Number of people: "))
    style = input("Style (budget/mid/luxury): ").strip().lower() or "mid"
    if style == "mid-range": style = "mid"
    limit = int(input("Maximum budget in INR (0 = no limit): ") or 0)
    interests = input("Interests (optional): ").strip()
    result = asyncio.run(Coordinator().plan(origin, destination, days, people, style if style in STYLES else "mid", limit, interests))
    print(json.dumps(result, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    main()