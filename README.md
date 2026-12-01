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

Use Python 3.12 in a virtual environment. Flask and pytest are included in the requirements. PySpark needs Java; the local web demo does not start Spark.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
python lib/lambda_local.py --port 5052
```

Open [the local journey planner](http://127.0.0.1:5052/). No account, credentials or cloud resources are needed. The adapter defaults to an offline synthetic scenario, seeds only `local_data/demo/`, forces AWS off, and binds to loopback with debug disabled. Existing datasets outside that directory are preserved.

Try **Tokyo** to compare SP101 and SP103, select a flight to see its timeline and illustrative ground transport, then save it and return. Use the arrivals tab with **SIN** for SA201. Route overview links back into destination search; Aircraft shows the sample aircraft scenario. An unknown flight such as SP999 produces a clear empty result.

All sample schedules, weather, demand and aircraft values in `lib/demo.py` are original invented scenarios. The normal handlers still compute timeline, transport choices and risk heuristics from them. They are **not trained model predictions**, measured aviation statistics or travel advice. The schematic route works without map tiles. Optional maps/charts use third-party browser assets; the journey workflow has fallbacks when those assets are unavailable.

`python lib/lambda_local.py --live` opts into external flight/transport APIs and your existing local datasets. Service availability, data currency and credentials are your responsibility. Cloud use additionally requires explicitly configuring `USE_AWS=true`; no deployment is included.

## Validation

```bash
python -m pytest -q
python -m pip check
node tests/frontend_demo_smoke.cjs
```

Verified on Windows / Python 3.12: **137 passed, 35 skipped** out of 172 collected tests. This includes real HTTP checks of first-run offline mode, departure/arrival journey enrichment, supporting APIs, missing-flight handling and linked HTML pages. The fresh baseline had 32 failures, including stale congestion-response expectations, a test cache fixture and absent generated artifacts. The unused, unavailable `python-notam` requirement was removed; the NOTAM module uses its own keyword classifier.

29 legacy tests check already-generated pipeline/model artifacts rather than executing Spark; they require `SKYPULSE_ARTIFACT_TESTS=1` and outputs in `local_data/`. Another 6 skip without optional model/data artifacts. These skips do not demonstrate training or accuracy. Do not create fabricated metrics to satisfy the legacy accuracy thresholds.

Actual local processing exercised separately, with outputs isolated via `SKYPULSE_DATA_DIR`: Job 2 historical statistics (151 routes), Job 5 aircraft intelligence (231 aircraft types), Job 1 feature generation (100,000 synthetic rows), Job 7 carbon calculations (149 routes), and Job 6 demand training (9,972 synthetic training rows / 10,028 synthetic test rows; model and signals saved). XGBoost is included in the requirements; demand training uses two CPU threads. These generated/profile-based datasets do not establish real-world accuracy, and the web demo does not load the trained model.

A real PySpark 3.5.3 / Java 21 `local[1]` aggregation processed ten rows into two groups of five. This verifies Spark engine startup and SQL execution. The jobs listed above use their local Python/XGBoost paths; they were not distributed Spark runs. The full delay-model grid search, Jobs 4/8/9, AWS, external live feeds and operational prediction accuracy remain unverified. First scientific-library imports on this Windows host were slow; the completed demand fit itself took 0.3 seconds. Set `OPENBLAS_NUM_THREADS=2` and `OMP_NUM_THREADS=2` per process when limiting local numerical thread use.

## Author

[Cheng Wui Sum (Wilson Cheng)](https://github.com/wilson-cheng1110) · [LinkedIn](https://www.linkedin.com/in/wui-sum-cheng/)
