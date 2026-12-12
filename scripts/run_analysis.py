"""Run the full SOLSCOPE analysis pipeline.  python -m scripts.run_analysis"""
import json
import logging
import sys

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    handlers=[logging.StreamHandler(sys.stdout)])

if __name__ == "__main__":
    from backend.analytics.pipeline import run
    s = run()
    print(json.dumps({"coverage": s["coverage"], "selected_k": s["fingerprints"]["selected_k"],
                      "clusters": {k: (v["label"], v["size"]) for k, v in s["fingerprints"]["clusters"].items()},
                      "prediction": [{k: v for k, v in p.items() if k in
                                      ("window_h", "horizon_h", "status", "n", "selected", "beats_baseline",
                                       "positive_rate", "n_test")} |
                                     {"auc": {m: (round(x["roc_auc"], 3), round(x["pr_auc"], 3))
                                              for m, x in p.get("models", {}).items()}}
                                     for p in s["prediction"]["specs"]],
                      "landmark": s["survival"]["landmark"],
                      "anomalies": s["anomalies"]}, indent=1, default=str))
