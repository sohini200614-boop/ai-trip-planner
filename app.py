import os
from pathlib import Path
import asyncio
from flask import Flask, jsonify, request
import travel_planner as planner

app = Flask(__name__)

@app.get("/")
def home():
    index_path = Path(__file__).with_name("index.html")
    if not index_path.exists():
        return f"<h1>Error: index.html not found</h1><p>Place index.html in: {index_path.parent}</p>", 500
    return index_path.read_text(encoding="utf-8")

@app.post("/plan")
def plan_trip():
    try:
        data = request.get_json(silent=True) or {}
        origin = str(data.get("origin", "")).strip()
        destination = str(data.get("destination", "")).strip()
        interests = str(data.get("interests", "")).strip()
        style = str(data.get("style", "mid")).strip().lower()
        days = int(data.get("days", 0))
        people = int(data.get("people", 0))
        limit = int(data.get("limit", 0) or 0)

        if not origin or not destination:
            return jsonify(error="Please enter both the starting city and destination."), 400
        if not 2 <= days <= 15:
            return jsonify(error="Days must be between 2 and 15."), 400
        if not 1 <= people <= 20:
            return jsonify(error="People must be between 1 and 20."), 400
        if limit < 0:
            return jsonify(error="Maximum budget cannot be negative."), 400
        if style == "mid-range":
            style = "mid"
        if style not in planner.STYLES:
            style = "mid"

        result = asyncio.run(planner.Coordinator().plan(
            origin, destination, days, people, style, limit, interests
        ))
        return jsonify(result)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    except Exception as error:
        app.logger.exception("Trip planning failed")
        return jsonify(error=f"Trip planning failed ({type(error).__name__}): {error}"), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    app.run(host="0.0.0.0", port=port)