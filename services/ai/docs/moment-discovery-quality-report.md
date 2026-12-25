# Moment Discovery quality report

Status: technical review package; independent quality evaluation requested. This report makes no production-quality claim.

## Scope and branch

- Branch: `agent2-moment-discovery-quality`
- Base: Agent 1 media-intelligence commit `e5fd8b1`
- Commit: see the final handoff message; the report is committed with the scoped changes
- Scope: candidate discovery, timeline adaptation, evaluation utilities, tests, and integration documentation. No final clip ranking is implemented.

## What changed

The discovery library now carries evidence availability and provenance from `media_timeline.v1`, preserves low-confidence or confidence-free evidence proposals, accepts optional transcript embedding and narrative-arc providers, expands boundaries to available turn context, and only suppresses near duplicates with matching seed provenance. Overlapping candidates with distinct event evidence remain separate. `moment-discovery-examples.json` gives four complete synthetic contract examples.

The benchmark tooling includes a JSONL evaluator and a TVSum50 runner. The evaluator reports interval recall at tIoU 0.3/0.5/0.7, Recall@5/10/20 in generator proposal order, matched boundary errors, category recall, duplicate rate, context completeness when context annotations exist, candidate density, and runtime. Recall@K is proposal order; this subsystem does not rank clips.

## Benchmark methodology and result

The planned real-video run uses the official TVSum50 archive. For each source, it runs the existing media pipeline and Moment Discovery, then defines a reference interval as each contiguous run of two-second shots whose mean of the dataset's 20 human importance ratings meets a predeclared threshold of 4.0/5. It reports source and TVSum category results. The threshold is a benchmark operationalization of human importance annotations, not an existing human clip-boundary label.

**Measured real-video results: not available.** The official archive download was attempted from `https://people.csail.mit.edu/yalesong/tvsum/tvsum50_ver_1_1.tgz`, but the execution environment refused its configured proxy connection. The resulting local archive was zero bytes and was not used. No TVSum run, real-video score, or category recall is claimed. The evaluator must be run after placing the licensed archive locally.

TVSum has 50 short web videos and crowd-rated two-second shot importance. It is a useful, reproducible temporal proposal proxy, but does not label conversational setup/payoff, complete clip context, or the core gaming livestream, podcast/interview, and reaction/IRL domains. Its category results cannot establish Clip Finder production quality. No category score for those missing domains is available. Synthetic fixtures are reported only as tests, never as real-world evidence.

## Verification

Commands run against the AI service virtual environment:

```powershell
.\services\ai\.venv\Scripts\python.exe -m pytest services/ai/tests -q -p no:cacheprovider --basetemp .tmp-agent2\pytest-agent2-final-04
.\services\ai\.venv\Scripts\ruff.exe check services/ai/app/discovery services/ai/tests/test_moment_discovery.py services/ai/tests/test_moment_discovery_pipeline_integration.py services/ai/scripts/evaluate_moment_discovery.py services/ai/scripts/benchmark_tvsum.py
.\services\ai\.venv\Scripts\mypy.exe --strict services/ai/app/discovery services/ai/scripts/evaluate_moment_discovery.py services/ai/scripts/benchmark_tvsum.py
.\services\ai\.venv\Scripts\mypy.exe --strict services/ai/app
```

The suite covers serialized `media_timeline.v1` variants with missing transcript/audio, unavailable diarization/visual providers, failed/partial evidence, and unreliable A/V alignment; plus generated-media pipeline integration, 1,000 transcript spans, setup/payoff links across windows, and overlapping distinct evidence events. These are synthetic and contract/integration checks, not a real-video benchmark.

Final run: pytest **45 passed, 1 skipped**, with one existing Starlette/httpx deprecation warning; full Ruff **passed**; strict mypy on discovery and both benchmark scripts **passed (7 files)**; strict mypy on the full AI app **failed with five errors** outside `app.discovery`: `app/intelligence/evaluation.py:31`, `app/intelligence/postgres.py:252`, `app/intelligence/postgres.py:300`, `app/intelligence/postgres.py:330`, and `app/intelligence/stage.py:39`. These are in Agent 1/shared intelligence files and are left unchanged. The optional SentenceTransformers adapter is deliberately lazy-loaded; no model package or weights are required by discovery tests, and the real model has not been benchmarked. The TVSum CLI `--help` check passed.

## Integration instructions

1. Integrate this branch on top of the Agent 1 `media_timeline.v1` implementation. The adapter imports `app.media_intel.schema.MediaTimelineV1`; integration tests also use `MediaIntelligencePipeline`.
2. In the worker, call `discover_from_timeline(timeline, min_clip_sec=..., max_clip_sec=...)` after the Agent 1 timeline is complete or partially complete. Preserve the returned `evidence_availability`, warnings, provider IDs, evidence references, and candidate provenance in the downstream message.
3. Treat unavailable/failed stage status as unknown evidence, not a negative event conclusion. Group 3 may evaluate proposals but must not infer final ranking semantics from discovery confidence.
4. To reproduce TVSum, obtain its official archive and observe its CC-BY 3.0 terms; extract it into a local directory, then run:

   ```powershell
   .\services\ai\.venv\Scripts\python.exe services/ai/scripts/benchmark_tvsum.py <dataset-root> <output-jsonl>
   ```

5. To evaluate creator content, build a consented and tenant-isolated adjudicated set with source-level splits, independently labeled acceptable boundaries, event types, and setup/payoff/context requirements. Run `scripts/evaluate_moment_discovery.py` on the documented JSONL format. Report category breakdowns, disagreements, runtime, and thresholds; do not merge these labels across creators without authorization.

## Remaining limitations

- No real-world scores are measured in this environment.
- Semantic and narrative providers are replaceable contracts, not validated production models. The optional MiniLM adapter is a local topic-transition baseline, not an event-quality model.
- Audio/visual event quality depends on upstream Agent 1 detectors; no multimodal model comparison has been run on representative real creator media.
- Lexical transitions, discourse cues, and turn-aligned coverage can propose false positives. The generator intentionally favors recall and does not decide what is a good clip.
- Context completeness is only measurable where human context labels exist; TVSum does not supply them.
- The full AI type check remains blocked by five Agent 1/shared intelligence type errors listed above.
- A single synthetic integration fixture cannot establish provider outage or timestamp reliability rates in production.
