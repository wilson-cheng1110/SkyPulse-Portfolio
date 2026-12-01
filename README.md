# SkyPulse — Flight Intelligence & Cloud Data Engineering

A Hong Kong International Airport focused university group project combining Python APIs, PySpark data pipelines, machine learning and a browser dashboard. Public source edition maintained by Cheng Wui Sum (Wilson Cheng).

## Engineering and machine learning

- Python API handlers for flight information, journey planning, demand and disruption analysis.
- PySpark jobs for feature engineering, historical statistics and predictive modelling.
- Data ingestion modules for aviation, weather and other external sources.
- Browser dashboards and a local Flask adapter for API development.
- Test source covering handlers, geospatial utilities, storage and Spark jobs.

## Architecture

```mermaid
flowchart LR
  Sources[External data sources] --> Ingestion[Python ingestion]
  Ingestion --> Pipelines[PySpark pipelines and models]
  Pipelines --> API[Python API handlers]
  API --> UI[Browser dashboard]
```

The original project explored AWS services and synthetic training data. Model outputs are demonstrations, not validated operational forecasts. This repository does not claim that a live cloud deployment is available.

## Source layout

| Directory | Purpose |
| --- | --- |
| `api/` | API handlers |
| `ingestion/` | Source-specific data collection |
| `spark/` | Data processing and modelling jobs |
| `realtime/` | Aggregation and scoring |
| `lib/` | Configuration, local storage and local API adapter |
| `frontend/` | HTML, JavaScript and CSS interface |
| `tests/` | Test source |

## Public source edition

Project reports, presentations, deployment scripts, notebooks, screenshots and original Git history are excluded. The original repository is preserved privately. Credentials and generated local datasets must be supplied separately. External services may require your own accounts and permissions. Bundled aviation reference and advisory data are historical demonstration inputs; verify their provenance and currency independently before other use.

## Local development

Use a Python virtual environment and install `requirements.txt`. The local adapter additionally requires Flask; test execution requires pytest. PySpark requires a compatible Java installation.

```bash
pip install -r requirements.txt Flask pytest
python lib/lambda_local.py
```

The adapter serves on `http://localhost:5000`. Populate the required local data and configuration before exercising data-dependent routes; this source edition does not bundle a ready-to-run deployment.

## Validation

Python source passed syntax parsing when this edition was prepared. Application, Spark and cloud workflows have not been exercised for this edition. Run the included tests in a configured environment before relying on behaviour.

## Author

[Cheng Wui Sum (Wilson Cheng)](https://github.com/wilson-cheng1110) · [LinkedIn](https://www.linkedin.com/in/wui-sum-cheng/)
