"""
Resource Optimizer - Recommendation Engine
Generates VM right-sizing recommendations with cost savings estimates
based on ML model classifications and historical utilization data.
"""

import sqlite3
import pickle
import json
import os
import pandas as pd
import numpy as np
from datetime import datetime, timezone


# ---------------------------------------------------------------------------
# Azure VM Pricing Reference (West US 2, Linux, pay-as-you-go, $/month)
# B-series burstable VMs — the series used in this project
# Source: Azure pricing as of early 2026 (approximate)
# ---------------------------------------------------------------------------
VM_PRICING = {
    # (vCPUs, RAM_GB): monthly_cost_usd
    "Standard_B1ls":   {"vcpus": 1,  "ram_gb": 0.5,  "monthly_cost": 3.80},
    "Standard_B1s":    {"vcpus": 1,  "ram_gb": 1,    "monthly_cost": 7.59},
    "Standard_B1ms":   {"vcpus": 1,  "ram_gb": 2,    "monthly_cost": 15.18},
    "Standard_B2ats_v2":{"vcpus": 2, "ram_gb": 1,    "monthly_cost": 6.86},  # current VM
    "Standard_B2s":    {"vcpus": 2,  "ram_gb": 4,    "monthly_cost": 30.37},
    "Standard_B2ms":   {"vcpus": 2,  "ram_gb": 8,    "monthly_cost": 60.74},
    "Standard_B4ms":   {"vcpus": 4,  "ram_gb": 16,   "monthly_cost": 121.47},
    "Standard_B8ms":   {"vcpus": 8,  "ram_gb": 32,   "monthly_cost": 242.94},
}

# Downsizing path: for each VM size, what is the recommended smaller alternative?
# Only defined for sizes where a meaningful downsize exists.
DOWNSIZE_MAP = {
    # B2ats_v2 ($6.86) → B1ls ($3.80): B1s ($7.59) is actually more expensive,
    # so we skip it and go straight to B1ls which is the cheapest B-series option.
    "Standard_B2ats_v2": "Standard_B1ls",
    "Standard_B2s":      "Standard_B2ats_v2",
    "Standard_B2ms":     "Standard_B2s",
    "Standard_B4ms":     "Standard_B2ms",
    "Standard_B8ms":     "Standard_B4ms",
}

# Upsizing path: for OVERUTILIZED VMs
UPSIZE_MAP = {
    "Standard_B1ls":    "Standard_B1s",
    "Standard_B1s":     "Standard_B2ats_v2",
    "Standard_B1ms":    "Standard_B2s",
    "Standard_B2ats_v2":"Standard_B2s",
    "Standard_B2s":     "Standard_B2ms",
    "Standard_B2ms":    "Standard_B4ms",
    "Standard_B4ms":    "Standard_B8ms",
}

# Classification label constants (must match what classifier was trained on)
UNDERUTILIZED = "UNDERUTILIZED"
OPTIMAL       = "OPTIMAL"
OVERUTILIZED  = "OVERUTILIZED"

# Confidence score thresholds
HIGH_CONFIDENCE   = 0.80
MEDIUM_CONFIDENCE = 0.60


class ResourceOptimizer:
    """
    Loads trained ML models and generates actionable right-sizing
    recommendations with cost savings estimates for Azure VMs.

    Usage:
        optimizer = ResourceOptimizer()
        recommendations = optimizer.generate_recommendations()
        savings = optimizer.calculate_total_savings(recommendations)
    """

    def __init__(
        self,
        db_path: str = "data/metrics.db",
        models_dir: str = "models",
    ) -> None:
        """
        Initialize the optimizer by loading all ML artifacts from disk.

        Args:
            db_path:    Path to the SQLite metrics database.
            models_dir: Directory containing classifier.pkl, predictor.pkl,
                        and model_metadata.json.

        Raises:
            FileNotFoundError: If any required model or metadata file is missing.
        """
        self.db_path = db_path
        self.models_dir = models_dir

        # Load ML artifacts
        self.classifier = self._load_model("classifier.pkl")
        self.predictor  = self._load_model("predictor.pkl")
        self.metadata   = self._load_metadata("model_metadata.json")

        self.feature_columns = self.metadata["feature_columns"]
        self.label_map       = self.metadata.get("label_map", {0: UNDERUTILIZED, 1: OPTIMAL, 2: OVERUTILIZED})

        print(f"ResourceOptimizer ready — {len(self.feature_columns)} features loaded")

    # ------------------------------------------------------------------
    # Model loading helpers
    # ------------------------------------------------------------------

    def _load_model(self, filename: str) -> object:
        """
        Load a pickled scikit-learn model from the models directory.

        Args:
            filename: Filename of the pickle file (e.g. 'classifier.pkl').

        Returns:
            Deserialized scikit-learn estimator object.

        Raises:
            FileNotFoundError: If the file does not exist at the expected path.
        """
        path = os.path.join(self.models_dir, filename)
        if not os.path.exists(path):
            raise FileNotFoundError(f"Model not found: {path}")
        with open(path, "rb") as f:
            model = pickle.load(f)
        print(f"  Loaded model: {filename}")
        return model

    def _load_metadata(self, filename: str) -> dict:
        """
        Load model metadata from a JSON file.

        The metadata file is generated during model training and contains
        the ordered feature column list, classification thresholds, and
        label mappings required to reproduce inference correctly.

        Args:
            filename: Filename of the JSON metadata file.

        Returns:
            Dictionary containing at minimum a 'feature_columns' key.
        """
        path = os.path.join(self.models_dir, filename)
        if not os.path.exists(path):
            raise FileNotFoundError(f"Metadata not found: {path}")
        with open(path, "r") as f:
            meta = json.load(f)
        print(f"  Loaded metadata: {filename}")
        return meta

    # ------------------------------------------------------------------
    # Data retrieval
    # ------------------------------------------------------------------

    def _get_recent_metrics(self, lookback_cycles: int = 20) -> pd.DataFrame:
        """
        Fetch the most recent N collection cycles from SQLite for all VMs.
        Returns a DataFrame joined with resource metadata (vm_size, etc.).
        """
        conn = sqlite3.connect(self.db_path)

        query = """
            SELECT
                m.id,
                m.resource_id,
                r.resource_name,
                r.vm_size,
                m.timestamp,
                m.cpu_percent,
                m.network_in_bytes,
                m.network_out_bytes,
                m.disk_read_bytes,
                m.disk_write_bytes
            FROM resource_metrics m
            JOIN resources r ON m.resource_id = r.resource_id
            WHERE m.timestamp IN (
                SELECT DISTINCT timestamp
                FROM resource_metrics
                ORDER BY timestamp DESC
                LIMIT ?
            )
            ORDER BY r.resource_name, m.timestamp ASC
        """

        df = pd.read_sql_query(query, conn, params=(lookback_cycles,))
        conn.close()

        df["timestamp"] = pd.to_datetime(df["timestamp"])
        return df

    def _get_all_metrics(self) -> pd.DataFrame:
        """
        Fetch the complete metrics history for all VMs from SQLite.

        Joins resource_metrics with resources to include vm_size and
        resource_name. Returns rows sorted by VM name then timestamp
        ascending, which is required for correct rolling feature computation.

        Returns:
            DataFrame with columns: resource_id, resource_name, vm_size,
            timestamp, cpu_percent, network_in/out_bytes, disk_read/write_bytes.
        """
        conn = sqlite3.connect(self.db_path)

        query = """
            SELECT
                m.resource_id,
                r.resource_name,
                r.vm_size,
                m.timestamp,
                m.cpu_percent,
                m.network_in_bytes,
                m.network_out_bytes,
                m.disk_read_bytes,
                m.disk_write_bytes
            FROM resource_metrics m
            JOIN resources r ON m.resource_id = r.resource_id
            ORDER BY r.resource_name, m.timestamp ASC
        """

        df = pd.read_sql_query(query, conn)
        conn.close()

        df["timestamp"] = pd.to_datetime(df["timestamp"])
        return df

    # ------------------------------------------------------------------
    # Feature engineering (must mirror analysis.ipynb exactly)
    # ------------------------------------------------------------------

    def _engineer_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Reproduce the exact feature engineering from the training notebook.
        The feature order and column names must match self.feature_columns.
        """
        df = df.copy().sort_values(["resource_name", "timestamp"])

        numeric_cols = [
            "cpu_percent",
            "network_in_bytes",
            "network_out_bytes",
            "disk_read_bytes",
            "disk_write_bytes",
        ]

        # Fill any nulls forward then backward within each VM
        df[numeric_cols] = (
            df.groupby("resource_name")[numeric_cols]
            .transform(lambda x: x.ffill().bfill())
        )

        # Rolling statistics (per VM)
        for col in numeric_cols:
            df[f"{col}_rolling_mean_3"] = (
                df.groupby("resource_name")[col]
                .transform(lambda x: x.rolling(3, min_periods=1).mean())
            )
            df[f"{col}_rolling_mean_6"] = (
                df.groupby("resource_name")[col]
                .transform(lambda x: x.rolling(6, min_periods=1).mean())
            )
            df[f"{col}_rolling_std_3"] = (
                df.groupby("resource_name")[col]
                .transform(lambda x: x.rolling(3, min_periods=1).std().fillna(0))
            )

        # Lag features
        df["cpu_lag_1"] = df.groupby("resource_name")["cpu_percent"].shift(1)
        df["cpu_lag_2"] = df.groupby("resource_name")["cpu_percent"].shift(2)
        df["network_out_lag_1"] = df.groupby("resource_name")["network_out_bytes"].shift(1)

        df[["cpu_lag_1", "cpu_lag_2", "network_out_lag_1"]] = (
            df[["cpu_lag_1", "cpu_lag_2", "network_out_lag_1"]].bfill()
        )

        # Time features
        df["hour_of_day"]      = df["timestamp"].dt.hour
        df["day_of_week"]      = df["timestamp"].dt.dayofweek
        df["is_business_hours"] = (
            df["hour_of_day"].between(9, 17) & df["day_of_week"].lt(5)
        ).astype(int)

        # VM identity one-hot encoding
        vm_dummies = pd.get_dummies(df["resource_name"], prefix="vm")
        df = pd.concat([df, vm_dummies], axis=1)

        return df

    def _build_feature_matrix(self, df_engineered: pd.DataFrame) -> pd.DataFrame:
        """
        Select exactly the columns the models expect, in the correct order.
        Adds any missing one-hot columns (e.g. if a VM isn't in this batch).
        """
        for col in self.feature_columns:
            if col not in df_engineered.columns:
                df_engineered[col] = 0  # missing one-hot column → all zeros

        return df_engineered[self.feature_columns]

    # ------------------------------------------------------------------
    # Classification & prediction
    # ------------------------------------------------------------------

    def _classify_vms(self, df: pd.DataFrame) -> dict[str, dict]:
        """
        Run the classifier on the most recent row for each VM.
        Returns a dict keyed by resource_name with classification results.
        """
        df_engineered = self._engineer_features(df)
        X = self._build_feature_matrix(df_engineered)

        # Use only the last (most recent) row per VM
        latest_idx = df_engineered.groupby("resource_name")["timestamp"].idxmax()
        X_latest = X.loc[latest_idx]
        meta_latest = df_engineered.loc[latest_idx, ["resource_name", "resource_id", "vm_size", "cpu_percent"]]

        predictions    = self.classifier.predict(X_latest)
        probabilities  = self.classifier.predict_proba(X_latest)
        classes        = self.classifier.classes_

        results = {}
        for i, (idx, row) in enumerate(meta_latest.iterrows()):
            vm_name = row["resource_name"]
            label   = predictions[i]
            probs   = dict(zip(classes, probabilities[i]))
            confidence = float(probs.get(label, 0.0))

            results[vm_name] = {
                "resource_id":   row["resource_id"],
                "vm_name":       vm_name,
                "vm_size":       row["vm_size"],
                "classification": label,
                "confidence":    round(confidence, 4),
                "probabilities": {k: round(v, 4) for k, v in probs.items()},
                "current_cpu":   round(float(row["cpu_percent"]), 4),
            }

        return results

    def _get_utilization_summary(self, df: pd.DataFrame) -> dict[str, dict]:
        """
        Compute aggregate utilization stats per VM across all collected data.
        Used for richer recommendation context.
        """
        summary = {}
        for vm_name, group in df.groupby("resource_name"):
            summary[vm_name] = {
                "avg_cpu":         round(float(group["cpu_percent"].mean()), 4),
                "max_cpu":         round(float(group["cpu_percent"].max()),  4),
                "p95_cpu":         round(float(group["cpu_percent"].quantile(0.95)), 4),
                "avg_network_out": round(float(group["network_out_bytes"].mean()), 2),
                "data_points":     int(len(group)),
                "days_monitored":  round(
                    (group["timestamp"].max() - group["timestamp"].min()).total_seconds() / 86400, 1
                ),
            }
        return summary

    # ------------------------------------------------------------------
    # Recommendation logic
    # ------------------------------------------------------------------

    def _build_recommendation(
        self,
        vm_name: str,
        classification: dict,
        utilization: dict,
    ) -> dict:
        """
        Generate a single VM recommendation based on its classification
        and utilization summary.
        """
        vm_size        = classification["vm_size"]
        label          = classification["classification"]
        confidence     = classification["confidence"]
        current_info   = VM_PRICING.get(vm_size, {})
        current_cost   = current_info.get("monthly_cost", 0.0)

        recommendation = {
            "vm_name":           vm_name,
            "resource_id":       classification["resource_id"],
            "current_size":      vm_size,
            "current_cost":      current_cost,
            "classification":    label,
            "confidence":        confidence,
            "avg_cpu_percent":   utilization.get("avg_cpu", 0),
            "max_cpu_percent":   utilization.get("max_cpu", 0),
            "p95_cpu_percent":   utilization.get("p95_cpu", 0),
            "days_monitored":    utilization.get("days_monitored", 0),
            "data_points":       utilization.get("data_points", 0),
            "action":            "NO_ACTION",
            "recommended_size":  vm_size,
            "recommended_cost":  current_cost,
            "monthly_savings":   0.0,
            "annual_savings":    0.0,
            "priority":          "LOW",
            "rationale":         "",
            "confidence_label":  self._confidence_label(confidence),
        }

        if label == UNDERUTILIZED:
            target_size = DOWNSIZE_MAP.get(vm_size)
            if target_size and target_size in VM_PRICING:
                target_cost    = VM_PRICING[target_size]["monthly_cost"]
                monthly_savings = round(current_cost - target_cost, 2)
                annual_savings  = round(monthly_savings * 12, 2)

                recommendation.update({
                    "action":           "DOWNSIZE",
                    "recommended_size": target_size,
                    "recommended_cost": target_cost,
                    "monthly_savings":  monthly_savings,
                    "annual_savings":   annual_savings,
                    "priority":         self._priority(monthly_savings, confidence),
                    "rationale": (
                        f"VM is consistently underutilized "
                        f"(avg CPU: {utilization['avg_cpu']:.2f}%, "
                        f"p95 CPU: {utilization['p95_cpu']:.2f}% over "
                        f"{utilization['days_monitored']} days). "
                        f"Downsizing from {vm_size} to {target_size} "
                        f"saves ${monthly_savings:.2f}/month with no "
                        f"expected performance impact."
                    ),
                })
            else:
                # Already at smallest viable size
                recommendation.update({
                    "action":   "NO_ACTION",
                    "rationale": (
                        f"VM is underutilized but is already at or near the "
                        f"smallest available size in this series ({vm_size}). "
                        f"Consider decommissioning if the workload is not needed."
                    ),
                })

        elif label == OVERUTILIZED:
            target_size = UPSIZE_MAP.get(vm_size)
            if target_size and target_size in VM_PRICING:
                target_cost     = VM_PRICING[target_size]["monthly_cost"]
                monthly_increase = round(target_cost - current_cost, 2)

                recommendation.update({
                    "action":           "UPSIZE",
                    "recommended_size": target_size,
                    "recommended_cost": target_cost,
                    "monthly_savings":  -monthly_increase,   # negative = cost increase
                    "annual_savings":   round(-monthly_increase * 12, 2),
                    "priority":         "HIGH",               # performance risk = always high
                    "rationale": (
                        f"VM is consistently overutilized "
                        f"(avg CPU: {utilization['avg_cpu']:.2f}%, "
                        f"p95 CPU: {utilization['p95_cpu']:.2f}% over "
                        f"{utilization['days_monitored']} days). "
                        f"Upsizing from {vm_size} to {target_size} "
                        f"costs an additional ${monthly_increase:.2f}/month "
                        f"but reduces performance risk."
                    ),
                })

        else:  # OPTIMAL
            recommendation.update({
                "action":   "NO_ACTION",
                "priority": "LOW",
                "rationale": (
                    f"VM utilization is within the optimal range "
                    f"(avg CPU: {utilization['avg_cpu']:.2f}%, "
                    f"p95 CPU: {utilization['p95_cpu']:.2f}%). "
                    f"No right-sizing action recommended at this time."
                ),
            })

        return recommendation

    # ------------------------------------------------------------------
    # Confidence & priority helpers
    # ------------------------------------------------------------------

    def _confidence_label(self, score: float) -> str:
        """
        Convert a raw classifier probability score to a human-readable label.

        Args:
            score: Classifier probability for the predicted class (0.0–1.0).

        Returns:
            'HIGH' if score >= 0.80, 'MEDIUM' if >= 0.60, otherwise 'LOW'.
        """
        if score >= HIGH_CONFIDENCE:
            return "HIGH"
        elif score >= MEDIUM_CONFIDENCE:
            return "MEDIUM"
        return "LOW"

    def _priority(self, monthly_savings: float, confidence: float) -> str:
        """
        Priority is a function of both financial impact and model confidence.
        High savings + high confidence = HIGH priority recommendation.
        """
        if monthly_savings >= 10 and confidence >= HIGH_CONFIDENCE:
            return "HIGH"
        elif monthly_savings >= 5 or confidence >= MEDIUM_CONFIDENCE:
            return "MEDIUM"
        return "LOW"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def generate_recommendations(self) -> list[dict]:
        """
        Main entry point. Returns a list of recommendation dicts,
        one per monitored VM, sorted by priority (HIGH → MEDIUM → LOW)
        then by monthly savings descending.
        """
        df = self._get_all_metrics()

        if df.empty:
            print("No metrics found in database.")
            return []

        classifications = self._classify_vms(df)
        utilization     = self._get_utilization_summary(df)

        recommendations = []
        for vm_name, classification in classifications.items():
            util = utilization.get(vm_name, {})
            rec  = self._build_recommendation(vm_name, classification, util)
            recommendations.append(rec)

        # Sort: HIGH priority first, then by savings (absolute value) descending
        priority_order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
        recommendations.sort(
            key=lambda r: (
                priority_order.get(r["priority"], 3),
                -abs(r["monthly_savings"]),
            )
        )

        return recommendations

    def calculate_total_savings(self, recommendations: list[dict]) -> dict:
        """
        Aggregate savings across all DOWNSIZE recommendations.
        UPSIZE recommendations are excluded from savings (they're cost increases).

        Returns a summary dict suitable for the dashboard header card.
        """
        downsize_recs = [r for r in recommendations if r["action"] == "DOWNSIZE"]
        upsize_recs   = [r for r in recommendations if r["action"] == "UPSIZE"]

        total_monthly = sum(r["monthly_savings"] for r in downsize_recs)
        total_annual  = round(total_monthly * 12, 2)
        total_monthly = round(total_monthly, 2)

        return {
            "total_monthly_savings": total_monthly,
            "total_annual_savings":  total_annual,
            "vms_to_downsize":       len(downsize_recs),
            "vms_to_upsize":         len(upsize_recs),
            "vms_optimal":           len([r for r in recommendations if r["action"] == "NO_ACTION"]),
            "total_vms":             len(recommendations),
            "avg_confidence":        round(
                float(np.mean([r["confidence"] for r in recommendations])) if recommendations else 0.0,
                4,
            ),
            "generated_at":          datetime.now(timezone.utc).isoformat(),
        }

    def get_metrics_history(self, resource_id: str, limit: int = 50) -> list[dict]:
        """
        Return recent metrics for a single VM in chronological order.

        Args:
            resource_id: Full Azure resource ID for the VM.
            limit:       Maximum number of data points to return.

        Returns:
            List of dicts with keys: timestamp, cpu_percent,
            network_in_bytes, network_out_bytes, disk_read_bytes,
            disk_write_bytes. Ordered oldest → newest for chart rendering.
        """
        conn = sqlite3.connect(self.db_path)

        query = """
            SELECT
                timestamp,
                cpu_percent,
                network_in_bytes,
                network_out_bytes,
                disk_read_bytes,
                disk_write_bytes
            FROM resource_metrics
            WHERE resource_id = ?
            ORDER BY timestamp DESC
            LIMIT ?
        """

        df = pd.read_sql_query(query, conn, params=(resource_id, limit))
        conn.close()

        df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.strftime("%Y-%m-%dT%H:%M:%S")

        # Return chronological order for charts
        return df.iloc[::-1].to_dict(orient="records")

    def get_all_resources(self) -> list[dict]:
        """
        Return the full VM inventory with current ML classification and
        utilization statistics. Used by the /api/resources endpoint.

        Returns:
            List of dicts with keys: resource_id, vm_name, vm_size,
            classification, confidence, avg_cpu, max_cpu, data_points,
            days_monitored, monthly_cost.
        """
        df = self._get_all_metrics()
        if df.empty:
            return []

        classifications = self._classify_vms(df)
        utilization     = self._get_utilization_summary(df)

        resources = []
        for vm_name, cls in classifications.items():
            util = utilization.get(vm_name, {})
            resources.append({
                "resource_id":    cls["resource_id"],
                "vm_name":        vm_name,
                "vm_size":        cls["vm_size"],
                "classification": cls["classification"],
                "confidence":     cls["confidence"],
                "avg_cpu":        util.get("avg_cpu", 0),
                "max_cpu":        util.get("max_cpu", 0),
                "data_points":    util.get("data_points", 0),
                "days_monitored": util.get("days_monitored", 0),
                "monthly_cost":   VM_PRICING.get(cls["vm_size"], {}).get("monthly_cost", 0),
            })

        return resources
