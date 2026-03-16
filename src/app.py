"""
Azure Resource Optimizer - Flask API & Dashboard
Serves the web dashboard and REST API endpoints backed by the recommendation engine.

Routes:
    GET /                              -> Dashboard HTML
    GET /api/resources                 -> All monitored VMs with current classification
    GET /api/metrics/<vm_name>         -> Historical metrics for a single VM
    GET /api/recommendations           -> Optimization recommendations with savings
    GET /api/savings                   -> Aggregated savings summary
"""

import os
import sys

# Allow running from project root: python src/app.py
sys.path.insert(0, os.path.dirname(__file__))

from flask import Flask, jsonify, render_template, abort
from recommender import ResourceOptimizer

app = Flask(
    __name__,
    template_folder=os.path.join(os.path.dirname(__file__), '..', 'templates'),
    static_folder=os.path.join(os.path.dirname(__file__), '..', 'static'),
)

# ---------------------------------------------------------------------------
# Initialize the optimizer once at startup (models load into memory once)
# ---------------------------------------------------------------------------
DB_PATH     = os.getenv("DB_PATH", "data/metrics.db")
MODELS_DIR  = os.getenv("MODELS_DIR", "models")

try:
    optimizer = ResourceOptimizer(db_path=DB_PATH, models_dir=MODELS_DIR)
    print("✓ ResourceOptimizer loaded successfully")
except Exception as e:
    print(f"ERROR: Failed to initialize ResourceOptimizer: {e}")
    optimizer = None


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def require_optimizer() -> None:
    """Abort with HTTP 503 if the optimizer failed to initialize at startup."""
    if optimizer is None:
        abort(503, description="Optimizer not available — check model files and database path.")


# ---------------------------------------------------------------------------
# Dashboard route
# ---------------------------------------------------------------------------

@app.route("/")
def dashboard() -> str:
    """Serve the main dashboard page."""
    return render_template("dashboard.html")


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------

@app.route("/api/resources")
def api_resources():
    """
    Return all monitored VMs with their current ML classification.

    Response:
        [
            {
                "resource_id": "...",
                "vm_name": "vm-test-linux-01",
                "vm_size": "Standard_B2ats_v2",
                "classification": "UNDERUTILIZED",
                "confidence": 0.9325,
                "avg_cpu": 0.178,
                "max_cpu": 0.312,
                "data_points": 63,
                "days_monitored": 11.0,
                "monthly_cost": 6.86
            },
            ...
        ]
    """
    require_optimizer()
    try:
        resources = optimizer.get_all_resources()
        return jsonify(resources)
    except Exception as e:
        abort(500, description=str(e))


@app.route("/api/metrics/<vm_name>")
def api_metrics(vm_name: str):
    """
    Return recent metrics history for a single VM by name.

    Args:
        vm_name: VM name (e.g. vm-test-linux-01)

    Query params:
        limit (int): Number of data points to return (default 50)
    """
    require_optimizer()
    try:
        from flask import request
        import sqlite3 as _sqlite3
        limit = int(request.args.get("limit", 50))

        # Look up the full resource_id from the database by vm name
        conn = _sqlite3.connect(optimizer.db_path)
        row = conn.execute(
            "SELECT resource_id FROM resources WHERE resource_name = ? LIMIT 1",
            (vm_name,)
        ).fetchone()
        conn.close()

        if not row:
            abort(404, description=f"VM not found: {vm_name}")

        resource_id = row[0]
        history = optimizer.get_metrics_history(resource_id, limit=limit)
        if not history:
            abort(404, description=f"No metrics found for: {vm_name}")
        return jsonify(history)
    except ValueError:
        abort(400, description="limit must be an integer")
    except Exception as e:
        abort(500, description=str(e))


@app.route("/api/recommendations")
def api_recommendations():
    """
    Return right-sizing recommendations for all VMs.

    Response:
        [
            {
                "vm_name": "vm-test-linux-01",
                "resource_id": "...",
                "current_size": "Standard_B2ats_v2",
                "current_cost": 6.86,
                "classification": "UNDERUTILIZED",
                "confidence": 1.0,
                "confidence_label": "HIGH",
                "avg_cpu_percent": 0.206,
                "max_cpu_percent": 0.312,
                "p95_cpu_percent": 0.271,
                "days_monitored": 11.0,
                "data_points": 63,
                "action": "DOWNSIZE",
                "recommended_size": "Standard_B1ls",
                "recommended_cost": 3.80,
                "monthly_savings": 3.06,
                "annual_savings": 36.72,
                "priority": "HIGH",
                "rationale": "..."
            },
            ...
        ]
    """
    require_optimizer()
    try:
        recommendations = optimizer.generate_recommendations()
        return jsonify(recommendations)
    except Exception as e:
        abort(500, description=str(e))


@app.route("/api/savings")
def api_savings():
    """
    Return aggregated savings summary across all VMs.

    Response:
        {
            "total_monthly_savings": 9.18,
            "total_annual_savings": 110.16,
            "vms_to_downsize": 3,
            "vms_to_upsize": 0,
            "vms_optimal": 0,
            "total_vms": 3,
            "avg_confidence": 0.9441,
            "generated_at": "2026-03-14T..."
        }
    """
    require_optimizer()
    try:
        recommendations = optimizer.generate_recommendations()
        savings = optimizer.calculate_total_savings(recommendations)
        return jsonify(savings)
    except Exception as e:
        abort(500, description=str(e))


# ---------------------------------------------------------------------------
# Error handlers — return JSON for API routes, let Flask handle HTML routes
# ---------------------------------------------------------------------------

@app.errorhandler(404)
def not_found(e) -> tuple:
    return jsonify({"error": "Not found", "message": str(e)}), 404

@app.errorhandler(500)
def server_error(e) -> tuple:
    return jsonify({"error": "Internal server error", "message": str(e)}), 500

@app.errorhandler(503)
def service_unavailable(e) -> tuple:
    return jsonify({"error": "Service unavailable", "message": str(e)}), 503


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    print(f"\n{'='*50}")
    print(f"  Azure Resource Optimizer Dashboard")
    print(f"  http://localhost:{port}")
    print(f"{'='*50}\n")
    app.run(debug=True, host="0.0.0.0", port=port)
