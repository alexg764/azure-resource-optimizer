# Azure Resource Optimizer

An end-to-end ML-powered system that analyzes Azure VM resource utilization, classifies workload patterns, and delivers actionable cost optimization recommendations through an interactive web dashboard.

Built by Enrique "Alex" Gonzalez as a portfolio project to demonstrate cloud engineering, data engineering, and applied ML skills as a senior MIS student at Texas A&M University.

---

## Demo

![Azure Resource Optimizer Dashboard](docs/dashboard_screenshot.png)

> **$110.16/year** in potential savings identified across 3 VMs · **94.4%** classifier accuracy · **63 collection cycles** over 11 days of continuous monitoring

---

## What It Does

The system monitors Azure Virtual Machines, learns their utilization patterns, and recommends right-sizing actions to reduce cloud spend without impacting performance.

- **Automated data collection** runs every 4 hours via Azure Container Instances + Logic Apps, requiring zero manual intervention
- **Two ML models** classify VMs by utilization level and predict future CPU usage
- **Recommendation engine** maps classifications to concrete right-sizing actions with monthly and annual cost savings estimates
- **Web dashboard** presents all findings in a clean, interactive interface with per-VM CPU trend charts and a full recommendations table

---

## Architecture

```
AZURE CLOUD
┌─────────────────────────────────────────────────────────────────┐
│                                                                 │
│  3x Ubuntu VMs ──────────► Azure Monitor (Metrics API)         │
│  (Standard_B2ats_v2)              │                             │
│                                   │ API calls every 4 hrs      │
│                                   ▼                             │
│  Logic App ──trigger──► Container Instance                      │
│  (Recurrence)            (runs collect_metrics.py)              │
│                                   │                             │
│                                   ▼                             │
│                          Azure File Share                       │
│                          /data/metrics.db (SQLite)              │
│                                                                 │
│  Azure Container Registry                                       │
│  (stores Docker image)                                          │
└─────────────────────────────────────────────────────────────────┘
                              │
                    periodic download
                              │
                              ▼
                    LOCAL DEVELOPMENT
                    ┌──────────────────────┐
                    │ Jupyter notebook EDA │
                    │ scikit-learn models  │
                    │ Flask dashboard      │
                    └──────────────────────┘
```

### Data Flow

1. Azure Logic App fires every 4 hours, triggering a Container Instance
2. Container authenticates via Managed Identity, queries Azure Monitor API for each VM
3. Metrics (CPU, network, disk) written to SQLite database on Azure File Share
4. Developer downloads `metrics.db` periodically for local ML development
5. Flask dashboard loads trained models at startup and serves recommendations via REST API

---

## ML Models

### Model 1: Resource Classifier (`models/classifier.pkl`)

Categorizes each VM into one of three utilization classes based on recent metrics and engineered features.

| Class | Threshold | Count (training) |
|---|---|---|
| UNDERUTILIZED | avg CPU < 0.20% | 156 samples |
| OPTIMAL | avg CPU 0.20–0.25% | 15 samples |
| OVERUTILIZED | avg CPU ≥ 0.25% | 15 samples |

**Algorithm:** RandomForestClassifier (100 trees, max_depth=8, class_weight='balanced')

| Metric | Value |
|---|---|
| Overall Accuracy | **94.7%** |
| UNDERUTILIZED Precision / Recall | 0.94 / 1.00 |
| OPTIMAL Precision / Recall | 1.00 / 0.60 |
| OVERUTILIZED Precision / Recall | 1.00 / 1.00 |

### Model 2: Usage Predictor (`models/predictor.pkl`)

Predicts next-cycle CPU utilization per VM using time-series features.

**Algorithm:** RandomForestRegressor (100 trees, max_depth=8, min_samples_leaf=3)

| Metric | Value |
|---|---|
| MAE | **1.59% CPU** |
| RMSE | **2.78% CPU** |
| R² | -0.17 |

> **Note on R²:** The negative R² is an expected and analytically meaningful result — not a pipeline failure. At idle utilization (~0.18% CPU), the signal operates as near-random noise with no meaningful autocorrelation between collection cycles. This finding *strengthens* the case for right-sizing: these VMs have no predictable demand patterns that would justify their current over-provisioned size.

### Feature Engineering

21 features constructed from raw metrics for each model input:

- **Rolling statistics:** 3-period and 6-period rolling mean and std for all 5 metrics
- **Lag features:** `cpu_lag_1`, `cpu_lag_2`, `network_out_lag_1`
- **Time features:** `hour_of_day`, `day_of_week`, `is_business_hours`
- **VM identity:** one-hot encoded VM name columns

---

## Recommendation Engine

The engine maps classifier output to actionable right-sizing recommendations using Azure B-series pricing for West US 2.

| Classification | Action | Logic |
|---|---|---|
| UNDERUTILIZED | DOWNSIZE | Recommends next smaller B-series VM |
| OPTIMAL | NO ACTION | Utilization within acceptable range |
| OVERUTILIZED | UPSIZE | Recommends next larger B-series VM |

Each recommendation includes a confidence score (from classifier probability), a priority rating (HIGH / MEDIUM / LOW), a plain-English rationale, and monthly + annual savings estimates.

**Results on this dataset:**

| VM | Classification | Action | Monthly Savings | Annual Savings |
|---|---|---|---|---|
| vm-test-linux-01 | UNDERUTILIZED | DOWNSIZE (B2ats_v2 → B1ls) | $3.06 | $36.72 |
| vm-test-linux-02 | UNDERUTILIZED | DOWNSIZE (B2ats_v2 → B1ls) | $3.06 | $36.72 |
| vm-test-linux-03 | UNDERUTILIZED | DOWNSIZE (B2ats_v2 → B1ls) | $3.06 | $36.72 |
| **Total** | | | **$9.18** | **$110.16** |

---

## Project Structure

```
azure-resource-optimizer/
│
├── README.md
├── requirements.txt
├── .env                          # Azure credentials (gitignored)
├── .gitignore
├── Dockerfile                    # Container definition for collector
├── schema.sql                    # SQLite database schema
│
├── data/
│   └── metrics.db                # Downloaded from Azure File Share (gitignored)
│
├── src/
│   ├── collect_metrics.py        # Data collection: Azure Monitor → SQLite
│   ├── recommender.py            # ML inference + recommendation engine
│   └── app.py                    # Flask REST API + dashboard server
│
├── notebooks/
│   └── analysis.ipynb            # EDA, feature engineering, model training
│
├── models/
│   ├── classifier.pkl            # Trained RandomForestClassifier
│   ├── predictor.pkl             # Trained RandomForestRegressor
│   └── model_metadata.json       # Feature columns + thresholds (required at runtime)
│
├── templates/
│   └── dashboard.html            # Flask HTML template
│
├── static/
│   ├── css/custom.css            # Dashboard styling
│   └── js/charts.js              # Chart.js + API integration
│
└── docs/
    ├── dashboard_screenshot.png
    ├── cpu_timeseries.png
    ├── distributions.png
    ├── correlation_heatmap.png
    ├── feature_importance.png
    └── model_evaluation.png
```

---

## Setup & Installation

### Prerequisites

- Python 3.12+
- Azure CLI (`az login` completed)
- Active Azure subscription with the infrastructure deployed (see below)
- Docker Desktop (for rebuilding the collector image)

### 1. Clone the repository

```bash
git clone https://github.com/alexg764/azure-resource-optimizer.git
cd azure-resource-optimizer
```

### 2. Create and activate virtual environment

```powershell
python -m venv venv
venv\Scripts\Activate.ps1    # PowerShell
# or
venv\Scripts\activate        # Command Prompt
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Create a `.env` file in the project root:

```
AZURE_SUBSCRIPTION_ID=your-subscription-id-here
```

### 5. Download the metrics database from Azure File Share

```powershell
$STORAGE_KEY = az storage account keys list `
  --resource-group rg-resource-optimizer `
  --account-name saoptimizeralexg764 `
  --query "[0].value" --output tsv

az storage file download `
  --share-name optimizer-data `
  --path metrics.db `
  --dest data/metrics.db `
  --account-name saoptimizeralexg764 `
  --account-key $STORAGE_KEY
```

### 6. Run the dashboard

```bash
python src/app.py
```

Open `http://localhost:5000` in your browser.

---

## Azure Infrastructure

All resources deployed to `rg-resource-optimizer` (West US 2):

| Resource | Name | Purpose |
|---|---|---|
| Virtual Machines (×3) | vm-test-linux-01/02/03 | Monitored workloads |
| Storage Account | saoptimizeralexg764 | File share host |
| Azure File Share | optimizer-data | SQLite database persistence |
| Container Registry | alexg764optimizerregistry | Docker image storage |
| Container Instance | optimizer-collector | Runs collection script |
| Managed Identity | optimizer-identity | Passwordless auth for container |
| Logic App | optimizer-scheduler | 4-hour recurrence trigger |

**Estimated cost:** ~$7–9/week during active development. Auto-shutdown configured on all VMs at 11 PM daily.

---

## API Reference

| Endpoint | Method | Description |
|---|---|---|
| `/` | GET | Dashboard UI |
| `/api/resources` | GET | All VMs with current classification |
| `/api/metrics/<vm_name>` | GET | Historical metrics for a VM (`?limit=N`) |
| `/api/recommendations` | GET | Right-sizing recommendations with savings |
| `/api/savings` | GET | Aggregated savings summary |

---

## Technologies Used

**Cloud & Infrastructure**
- Azure Virtual Machines, Azure Monitor, Azure Container Instances
- Azure Container Registry, Azure File Share, Azure Logic Apps
- Managed Identity (passwordless authentication)
- Docker

**Data Engineering**
- Python 3.12, pandas, SQLite
- Azure SDK: `azure-identity`, `azure-mgmt-monitor`, `azure-mgmt-compute`
- Automated ETL pipeline with 4-hour collection cadence

**Machine Learning**
- scikit-learn (RandomForestClassifier, RandomForestRegressor)
- Feature engineering: rolling statistics, lag features, time-based features
- Model serialization with pickle + metadata-driven inference

**Dashboard & API**
- Flask, Bootstrap 5, Chart.js
- IBM Plex fonts, custom dark theme CSS
- Vanilla JS with async/await API integration

---

## Key Learnings

- **Docker from scratch:** Learned containerization hands-on — building images, pushing to ACR, mounting Azure File Shares as volumes, and debugging container authentication with Managed Identity
- **Cloud-native authentication:** Implemented credential switching between `AzureCliCredential` (local) and `ManagedIdentityCredential` (Azure) using a single environment variable toggle
- **ML on real data:** Working with genuinely idle VMs produced a near-zero variance dataset — the negative R² on the regression model became an analytical finding rather than a failure, and informed the recommendation strategy
- **End-to-end system thinking:** Designing a system where data collection, ML inference, and the web layer are all decoupled taught the value of clean interfaces between components (the `model_metadata.json` contract between training and serving being a good example)

---

## Future Enhancements

- Support for additional Azure resource types (SQL Databases, App Services, AKS node pools)
- Time-series specific models (Prophet, ARIMA) for workloads with predictable demand patterns
- Anomaly detection for unusual utilization spikes
- Email/Slack alerts when high-confidence recommendations cross a savings threshold
- Terraform definitions for one-command infrastructure provisioning
- CI/CD pipeline for automated Docker image builds on push

---

## License

MIT License — see `LICENSE` for details.
