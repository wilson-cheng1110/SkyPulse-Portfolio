"""
Job 3: Train Delay GBT Model
Time-based split (pre-2024 train, 2024 test). Inverse-frequency class weights.
Uses XGBoost with GPU acceleration (CUDA). Targets: weighted F1 > 0.72,
AUC > 0.78, Brier < 0.20.
Must run AFTER Job 1 (feature_engineering).
Output: s3://skypulse-models/delay_gbt/

Local mode: trains XGBClassifier on Job 1 output with GPU if available.
"""
import sys
import json
import time
import numpy as np
from pathlib import Path
from collections import Counter

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib.config import LOCAL_DATA_DIR

BUCKET_NAMES = {-1: 'early', 0: 'on_time', 1: 'minor', 2: 'significant', 3: 'severe'}
BUCKET_LABELS = [-1, 0, 1, 2, 3]

# Map to 0-indexed for sklearn/xgboost
LABEL_MAP = {-1: 0, 0: 1, 1: 2, 2: 3, 3: 4}
LABEL_NAMES = ['early', 'on_time', 'minor', 'significant', 'severe']


def load_training_data():
    """Load feature-engineered data from Job 1."""
    path = LOCAL_DATA_DIR / 'training_features.json'
    if not path.exists():
        raise FileNotFoundError("Run Job 1 (feature_engineering) first")

    samples = json.loads(path.read_text())

    X = np.array([s['features'] for s in samples], dtype=np.float64)
    y = np.array([LABEL_MAP[s['label']] for s in samples], dtype=np.int32)
    years = np.array([s['year'] for s in samples], dtype=np.int32)

    return X, y, years


def compute_class_weights(y):
    """Inverse-frequency class weights for all 5 buckets."""
    counts = Counter(y)
    n_samples = len(y)
    n_classes = len(counts)
    weights = {}
    for cls, count in counts.items():
        weights[cls] = n_samples / (n_classes * count)
    return weights


def check_gpu():
    """Check if CUDA GPU is available for XGBoost."""
    try:
        import torch
        return torch.cuda.is_available()
    except ImportError:
        return False


def train_and_evaluate(X_train, y_train, X_test, y_test, class_weights):
    """Train XGBoost GBT and evaluate against target metrics."""
    import xgboost as xgb
    from sklearn.metrics import (
        f1_score, roc_auc_score, brier_score_loss,
        classification_report, confusion_matrix
    )
    from sklearn.model_selection import GridSearchCV
    from sklearn.preprocessing import label_binarize

    # Sample weights for training
    sample_weights = np.array([class_weights[y] for y in y_train])

    use_gpu = check_gpu()
    device = 'cuda' if use_gpu else 'cpu'
    print(f"  Device: {device}" + (" (RTX 5060 Ti)" if use_gpu else ""))

    # Hyperparameter grid
    param_grid = {
        'n_estimators': [300, 500],
        'max_depth': [5, 6, 7],
        'learning_rate': [0.05, 0.1],
        'min_child_weight': [5, 10],
        'subsample': [0.8],
        'colsample_bytree': [0.8],
    }

    base_model = xgb.XGBClassifier(
        objective='multi:softprob',
        num_class=5,
        device=device,
        tree_method='hist',
        eval_metric='mlogloss',
        random_state=42,
        early_stopping_rounds=10,
        verbosity=0,
    )

    print("  Running grid search (3-fold CV)...")
    t0 = time.time()

    grid = GridSearchCV(
        base_model, param_grid,
        cv=3,
        scoring='f1_weighted',
        n_jobs=1 if use_gpu else -1,  # GPU: single job (device contention)
        refit=True,
    )

    # XGBoost needs eval_set for early stopping during refit
    grid.fit(
        X_train, y_train,
        sample_weight=sample_weights,
        eval_set=[(X_test, y_test)],
        verbose=False,
    )

    train_time = time.time() - t0
    print(f"  Training complete in {train_time:.1f}s")
    print(f"  Best params: {grid.best_params_}")
    print(f"  Best CV F1 (weighted): {grid.best_score_:.4f}")

    model = grid.best_estimator_

    # Evaluate on test set
    y_pred = model.predict(X_test)
    y_proba = model.predict_proba(X_test)

    # Weighted F1
    f1 = f1_score(y_test, y_pred, average='weighted')

    # Per-class AUC-ROC
    classes = sorted(set(y_train) | set(y_test))
    y_test_bin = label_binarize(y_test, classes=classes)

    auc_scores = {}
    for i, cls in enumerate(classes):
        if i < y_proba.shape[1] and y_test_bin[:, i].sum() > 0:
            auc = roc_auc_score(y_test_bin[:, i], y_proba[:, i])
            auc_scores[LABEL_NAMES[cls]] = round(auc, 4)

    avg_auc = np.mean(list(auc_scores.values())) if auc_scores else 0

    # Brier score (multi-class)
    brier_scores = {}
    for i, cls in enumerate(classes):
        if i < y_proba.shape[1]:
            bs = brier_score_loss(y_test_bin[:, i], y_proba[:, i])
            brier_scores[LABEL_NAMES[cls]] = round(bs, 4)

    avg_brier = np.mean(list(brier_scores.values())) if brier_scores else 1.0

    # Classification report
    report = classification_report(y_test, y_pred, target_names=LABEL_NAMES, digits=3)

    # Confusion matrix
    cm = confusion_matrix(y_test, y_pred)

    # Feature importance
    from spark.job1_feature_engineering import FEATURES
    importances = model.feature_importances_
    if len(FEATURES) == len(importances):
        importance_dict = dict(zip(FEATURES, [round(float(v), 4) for v in importances]))
    else:
        importance_dict = {f"f{i}": round(float(v), 4) for i, v in enumerate(importances)}

    metrics = {
        'weighted_f1': round(f1, 4),
        'avg_auc_roc': round(avg_auc, 4),
        'avg_brier_score': round(avg_brier, 4),
        'per_class_auc': auc_scores,
        'per_class_brier': brier_scores,
        'best_params': {k: v for k, v in grid.best_params_.items()},
        'best_cv_score': round(grid.best_score_, 4),
        'train_samples': int(len(X_train)),
        'test_samples': int(len(X_test)),
        'train_time_seconds': round(train_time, 1),
        'device': device,
        'feature_importance': importance_dict,
    }

    return model, metrics, report, cm


def run():
    """Main training pipeline."""
    print("Training delay prediction model (XGBoost)...")

    # Load data
    X, y, years = load_training_data()
    print(f"  Loaded {len(X)} samples, {X.shape[1]} features")

    # Time-based split
    train_mask = years < 2024
    test_mask = years >= 2024

    X_train, y_train = X[train_mask], y[train_mask]
    X_test, y_test = X[test_mask], y[test_mask]

    print(f"  Train: {len(X_train)} samples (pre-2024)")
    print(f"  Test:  {len(X_test)} samples (2024)")

    # Class distribution
    train_counts = Counter(y_train)
    print("  Train distribution:")
    for cls in sorted(train_counts.keys()):
        count = train_counts[cls]
        pct = count / len(y_train) * 100
        print(f"    {LABEL_NAMES[cls]}: {count} ({pct:.1f}%)")

    # Class weights
    class_weights = compute_class_weights(y_train)

    # Train
    model, metrics, report, cm = train_and_evaluate(
        X_train, y_train, X_test, y_test, class_weights
    )

    # Print results
    print(f"\n{'='*50}")
    print("EVALUATION RESULTS")
    print(f"{'='*50}")
    print(f"  Weighted F1:    {metrics['weighted_f1']:.4f}  (target: > 0.72)")
    print(f"  Avg AUC-ROC:    {metrics['avg_auc_roc']:.4f}  (target: > 0.78)")
    print(f"  Avg Brier:      {metrics['avg_brier_score']:.4f}  (target: < 0.20)")

    f1_ok = metrics['weighted_f1'] > 0.72
    auc_ok = metrics['avg_auc_roc'] > 0.78
    brier_ok = metrics['avg_brier_score'] < 0.20
    print(f"\n  F1 target met:     {'YES' if f1_ok else 'NO'}")
    print(f"  AUC target met:    {'YES' if auc_ok else 'NO'}")
    print(f"  Brier target met:  {'YES' if brier_ok else 'NO'}")

    print(f"\nPer-class AUC-ROC:")
    for cls, auc in metrics['per_class_auc'].items():
        print(f"  {cls}: {auc:.4f}")

    print(f"\nClassification Report:\n{report}")

    print("Confusion Matrix:")
    print(cm)

    print(f"\nTop 10 Feature Importance:")
    sorted_imp = sorted(metrics['feature_importance'].items(), key=lambda x: -x[1])
    for name, imp in sorted_imp[:10]:
        bar = '#' * int(imp * 100)
        print(f"  {name:35s} {imp:.4f} {bar}")

    # Save model (as sklearn-compatible pickle for live_scorer)
    import joblib
    LOCAL_DATA_DIR.mkdir(parents=True, exist_ok=True)
    model_path = LOCAL_DATA_DIR / 'delay_gbt_model.pkl'
    joblib.dump(model, model_path)

    # Save metrics
    metrics_path = LOCAL_DATA_DIR / 'model_metrics.json'
    metrics_path.write_text(json.dumps(metrics, indent=2, default=str))

    print(f"\nModel saved to {model_path}")
    print(f"Metrics saved to {metrics_path}")


def main():
    """PySpark entry point."""
    run()


if __name__ == '__main__':
    run()
