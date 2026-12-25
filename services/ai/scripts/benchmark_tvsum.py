"""Run Moment Discovery on TVSum videos and crowd-labeled 2-second shots.

The video files are not included in this repository. The script reads the
official TVSum archive after the user has downloaded/extracted it locally.
It makes no automatic transcript labels: the current media pipeline is run with
its configured providers, and candidate outputs are evaluated against the 20
human importance annotations per video.
"""

import argparse
import csv
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.discovery import discover_from_timeline
from app.discovery.evaluation import Interval, evaluate_source
from app.media_intel.pipeline import MediaIntelligencePipeline


def _locate_annotations(root: Path) -> Path:
    matches = list(root.rglob("ydata-tvsum50-anno.tsv"))
    if len(matches) != 1:
        raise FileNotFoundError(
            f"Expected one ydata-tvsum50-anno.tsv under {root}, found {len(matches)}"
        )
    return matches[0]


def _load_annotations(path: Path) -> dict[str, tuple[str, list[list[float]]]]:
    grouped: dict[str, tuple[str, list[list[float]]]] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.reader(handle, delimiter="\t"):
            if len(row) < 3 or row[0].casefold() in {"video", "video_id", "youtube_id"}:
                continue
            video_id, category = row[0].strip(), row[1].strip()
            values = [float(value) for value in row[2].split(",") if value.strip()]
            if not video_id or not values:
                continue
            previous_category, raters = grouped.get(video_id, (category, []))
            raters.append(values)
            grouped[video_id] = (previous_category, raters)
    return grouped


def _consensus_references(
    raters: list[list[float]], duration_sec: float, threshold: float
) -> list[dict[str, Any]]:
    score_count = min((len(scores) for scores in raters), default=0)
    if not score_count:
        return []
    means = [statistics.fmean(scores[index] for scores in raters) for index in range(score_count)]
    positive = [score >= threshold for score in means]
    references: list[dict[str, Any]] = []
    start_index: int | None = None
    for index, is_positive in enumerate([*positive, False]):
        if is_positive and start_index is None:
            start_index = index
        elif not is_positive and start_index is not None:
            references.append(
                {
                    "start_sec": start_index * 2.0,
                    "end_sec": min(index * 2.0, duration_sec),
                    "mean_annotator_score": statistics.fmean(means[start_index:index]),
                    "annotator_count": len(raters),
                }
            )
            start_index = None
    return references


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("output_jsonl", type=Path)
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="0 runs all available annotated videos",
    )
    parser.add_argument(
        "--mean-score-threshold",
        type=float,
        default=4.0,
        help="Predeclared human importance threshold on the 1-5 scale",
    )
    parser.add_argument("--min-clip-sec", type=float, default=15)
    parser.add_argument("--max-clip-sec", type=float, default=60)
    args = parser.parse_args()

    annotation_path = _locate_annotations(args.dataset_root)
    annotations = _load_annotations(annotation_path)
    video_files = {path.stem: path for path in args.dataset_root.rglob("*.mp4")}
    selected = [video_id for video_id in sorted(annotations) if video_id in video_files]
    if args.limit > 0:
        selected = selected[: args.limit]
    if not selected:
        raise SystemExit("No annotated TVSum videos with matching local MP4 files were found.")

    args.output_jsonl.parent.mkdir(parents=True, exist_ok=True)
    pipeline = MediaIntelligencePipeline()
    total_duration = 0.0
    total_processing_ms = 0
    per_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with args.output_jsonl.open("w", encoding="utf-8", newline="") as output:
        for video_id in selected:
            category, raters = annotations[video_id]
            started = time.perf_counter()
            timeline = pipeline.analyze_file(
                video_files[video_id],
                project_id="tvsum-benchmark",
                source_id=video_id,
            )
            discovery = discover_from_timeline(
                timeline,
                min_clip_sec=args.min_clip_sec,
                max_clip_sec=args.max_clip_sec,
            )
            processing_ms = round((time.perf_counter() - started) * 1_000)
            references = _consensus_references(
                raters,
                timeline.metadata.duration_ms / 1_000,
                args.mean_score_threshold,
            )
            candidates = sorted(
                [candidate.model_dump(mode="json") for candidate in discovery.candidates],
                key=lambda candidate: candidate["proposal_index"],
            )
            metrics = evaluate_source(
                cast(list[Interval], candidates), cast(list[Interval], references)
            )
            row = {
                "source_id": video_id,
                "content_category": category,
                "duration_sec": timeline.metadata.duration_ms / 1_000,
                "processing_ms": processing_ms,
                "annotation_count": len(raters),
                "annotation_threshold": args.mean_score_threshold,
                "candidate_count": len(candidates),
                "evidence_availability": discovery.evidence_availability.model_dump(mode="json"),
                "candidates": candidates,
                "references": references,
                "metrics": metrics,
            }
            output.write(json.dumps(row, sort_keys=True) + "\n")
            output.flush()
            per_category[category].append(metrics)
            total_duration += timeline.metadata.duration_ms / 1_000
            total_processing_ms += processing_ms
            print(
                json.dumps(
                    {
                        "video_id": video_id,
                        "category": category,
                        "candidate_count": len(candidates),
                        "reference_count": len(references),
                        "recall_tiou_0.5": metrics["recall_tiou_0.5"],
                        "processing_ms": processing_ms,
                    },
                    sort_keys=True,
                ),
                flush=True,
            )

    print(
        json.dumps(
            {
                "summary": {
                    "dataset": "TVSum50",
                    "video_count": len(selected),
                    "category_count": len(per_category),
                    "source_hours": total_duration / 3_600,
                    "milliseconds_per_source_hour": (
                        total_processing_ms / (total_duration / 3_600) if total_duration else None
                    ),
                    "by_category_recall_tiou_0.5": {
                        category: (
                            sum(
                                float(metric["recall_tiou_0.5"])
                                * int(metric["reference_count"])
                                for metric in metrics
                                if metric["recall_tiou_0.5"] is not None
                            )
                            / sum(int(metric["reference_count"]) for metric in metrics)
                            if sum(int(metric["reference_count"]) for metric in metrics)
                            else None
                        )
                        for category, metrics in sorted(per_category.items())
                    },
                    "limitations": [
                        "TVSum labels short-video importance, not conversational clip quality.",
                        "Ground truth is mean crowd importance >= configured 1-5 score threshold.",
                        "TVSum has no human setup/payoff labels; context is unmeasured.",
                        "Gaming, podcast, interview, reaction, and IRL categories are not covered.",
                    ],
                }
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
