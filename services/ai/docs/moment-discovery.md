# Moment Discovery: proposal and integration contract

Status: subsystem proposal and first implementation. No shared HTTP API or persistence contract is changed here.

## Scope and boundaries

Moment Discovery consumes a structured timeline produced by ingestion, transcription, and audio/visual analyzers. It proposes broad, evidence-backed intervals with enough context for Group 3 to evaluate. It does not transcribe, fetch media, render clips, make a final quality decision, or sort candidates into a best-to-worst list.

The initial implementation is a pure Python library under `app.discovery`. It can run in a worker once the job contract is agreed. Its versioned Pydantic request/response types are local to this module until the groups agree on a shared API.

## Data flow

```text
transcript turns + timed audio/visual evidence + source duration
                         |
          validate and normalize timeline
                         |
       independent high-recall seed generators
   event spans | topic shifts | conversational spans
                         |
      expand to utterance/context boundaries
                         |
       provenance-aware duplicate suppression
                         |
      candidate set + references + limitations
```

Seeds are retained even when they lack a detector confidence. A missing confidence is `null`, not zero. Supplied detector confidence is carried as evidence and is not treated as calibrated quality or a ranking score.

## Method comparison and decision

| Method | Benefit | Limitation | Use in this subsystem |
| --- | --- | --- | --- |
| Fixed sliding windows | Broad coverage, predictable cost, finds moments without explicit event labels | Boundaries are arbitrary; many redundant windows | Use as overlapping conversational coverage proposals, then align boundaries to transcript turns and deduplicate |
| Lexical semantic segmentation (TextTiling-style) | Finds topical changes without a category classifier | Lexical cohesion misses paraphrase and short turns; topic boundaries are not necessarily clips | Use a lightweight, explainable lexical novelty signal to seed context windows; never use it as the only seed source |
| Embedding change-point detection | Can catch paraphrase and gradual topic shifts | Requires a selected model, inference cost, language and domain validation; embedding distance is not event quality | Implemented behind `TranscriptEmbeddingProvider`; the optional local adapter loads only when explicitly constructed |
| Narrative/setup-payoff detection | Can preserve long arcs across transcript windows and connect setup to a later payoff | Requires discourse understanding; flattening long context can miss references and speaker turns | Implemented as a provenance-bearing `NarrativeArcProvider` contract; no narrative model is selected or claimed |
| Event detectors | Strong evidence for laughter, applause, shouting, game events, or visual changes | Detector coverage and calibration vary by category; isolated cues can be false positives | Accept timestamped evidence from upstream analyzers and create a candidate for every supported evidence span |
| Multimodal fusion | Speech, audio dynamics, and visuals can corroborate events | Modalities may be missing or misaligned; fusion can hide a useful single-modality signal | Preserve each modality and provenance separately; generate from each, then attach nearby corroboration |
| Context-aware boundary expansion | Keeps setup, complete utterances, and reactions | Transcript turns can be inaccurate; expanding too much creates dead time | Expand to adjacent utterance boundaries using gaps, sentence endings, source limits, and requested duration bounds |
| Temporal overlap suppression | Controls duplicate review work | Pure IoU suppression can erase distinct adjacent moments or different evidence | Suppress only near-identical proposals with shared provenance; retain overlapping candidates with distinct evidence or event types |

The classical TextTiling work describes lexical cohesion-based multi-paragraph topic segmentation, not highlight detection. It supports topic-boundary proposals but does not justify treating a topic change as a good clip. Public highlight datasets also have different coverage: TVSum and YouTube Highlights provide small, domain-specific highlight annotations, while QVHighlights provides query-conditioned moment and saliency annotations. Mr. HiSum is substantially larger and addresses highlight saliency, but dataset availability and licensing/redistribution terms must be checked before use. None directly represents the full mix of creator conversational content and context completeness required here.

No event or narrative model is selected. The optional embedding adapter uses `sentence-transformers/all-MiniLM-L6-v2` as a replaceable baseline. Its model card lists Apache-2.0, describes sentence/short-paragraph vectors, and notes 256 wordpiece truncation; local inference has no per-call API price, but adds model storage, RAM/CPU or GPU cost, and package dependencies. That does not establish suitability for temporal discovery. A production choice still needs measured quality by category, latency, hardware, model license, redistribution rights, and provider terms. Narrative arcs can be supplied by a context model using overlapping transcript windows; setup/payoff references and model provenance are retained without adding a ranking score.

## Candidate strategy

The initial pipeline is a high-recall proposal generator with four independent sources:

1. **Evidence spans:** one seed per supplied audio or visual event. Evidence is never discarded due to a low confidence value.
2. **Topic shifts:** adjacent transcript windows are compared using lexical cohesion. A low-similarity transition proposes a window around the transition; this signal is supplementary, not a semantic model result.
3. **Conversation coverage:** overlapping turn-aligned windows ensure unlabelled explanations, stories, arguments, jokes, and gameplay narration remain reviewable even when no event detector fires.
4. **Question and contrast cues:** punctuation and discourse contrast markers may add a statement/story seed. They are candidate-generation hints only and cannot alone establish a viral or funny moment.
5. **Provider-supplied narrative arcs:** an injected `NarrativeArcProvider` can connect setup spans to payoff spans even when they are separated by many transcript windows. The provider must return stable source span IDs, model/provider identity, and optional detector confidence. This path is not active unless a provider is explicitly configured.

Context expansion aligns starts and ends to available transcript spans, includes adjacent turns around evidence, and avoids crossing source bounds. The request's minimum/maximum durations are preferences: when no plausible bounded expansion satisfies them, the candidate is retained with a boundary warning. This prevents silently losing rare, long setups or short reactions.

## Taxonomy

`event_categories` are multi-label evidence/concept tags: `humor`, `unexpected_statement`, `argument_debate`, `surprise`, `emotional_story`, `strong_reaction`, `explanation`, `gaming_achievement`, `gaming_failure`, `suspense_payoff`, `visual_event`, `question_hook`, `contrast`, and `topic_transition`.

`candidate_type` describes why/how the interval was proposed: `event_evidence`, `topic_transition`, `conversation_window`, `story_or_statement`, or `multi_evidence`. These labels do not assert that the moment is entertaining or high quality.

`context_requirements` reports `needs_prior_context`, `needs_following_context`, `standalone_likely`, and `boundary_warnings`. Context flags are cautious structural hints, not ground truth.

## Contract (`moment-discovery.v1`)

Input: source ID and duration; transcript spans with stable IDs, source-relative start/end seconds, text, and optional speaker/turn IDs; timed audio/visual evidence with stable IDs, event category, detector name/version, optional confidence, and optional speaker IDs; desired duration bounds. `discover_from_timeline` adapts the shared `media_timeline.v1` contract (milliseconds) into this seconds-based local contract without changing that shared schema. It maps transcript segments, supported audio event labels, scene intervals, and point visual observations with their supplied summaries/tags; unsupported audio kinds do not become invented event labels.

Output: source ID; candidate ID; source-relative start/end seconds; candidate type; event categories; transcript span IDs; speaker IDs; attached audio/visual evidence IDs and their supplied confidence; nullable discovery confidence; context requirements; and generator version. Candidate intervals are half-open in the conceptual contract (`start_sec <= t < end_sec`) and values are seconds from source start. Candidate IDs are deterministic for the same source, interval, and generator version.

Errors are raised for malformed source duration or invalid time spans. Source-relative interval ends up to 100 ms past duration are clamped to duration to absorb small container timestamp rounding; larger overruns are rejected. An interval that starts at or past duration is rejected by the direct request validator or dropped by the timeline adapter if its end only has a minor overflow, because clamping would collapse it. RMS loudness spikes remain `audio_energy_spike` evidence and are not promoted to semantic `surprise`; `signal_basis` is preserved. For mapped audio event kinds, only events with `signal_basis=ml_classifier` receive the event-kind semantic category. Empty evidence/transcript is a valid empty result. The service API should later wrap this library in the agreed job envelope rather than turn a long discovery call into a synchronous request.

## Evaluation plan

Create a creator-consented, tenant-isolated gold set spanning gaming/live streams, podcasts/interviews, reaction/IRL, education, and general conversation. Annotators mark acceptable moment intervals, required setup/payoff context, and event tags; use multiple annotators for subjective categories and retain disagreement. Split by creator/source, not by adjacent windows, to prevent leakage. Store raw media only under approved retention and access policies.

Measure:

- **Candidate interval recall:** percentage of gold moments with at least one proposal meeting tIoU thresholds (report 0.3, 0.5, and 0.7); report all candidates before any downstream review cap. Group 3 can later measure recall at its ranked review budgets.
- **Timestamp accuracy:** absolute start/end error to adjudicated boundaries, with median and p90.
- **Boundary quality:** tIoU and overrun/underrun seconds, separately for start and end.
- **Context completeness:** annotator judgment that setup, complete statement, interlocutor response, and payoff/reaction are present; report each dimension.
- **Deduplication:** duplicate rate and distinct-nearby-event retention on deliberately dense intervals.
- **Operational metrics:** candidates per source hour, runtime per source hour, peak memory, and evidence coverage by modality/category.

Public datasets can smoke-test generic temporal localization, but cannot replace this creator-content set. No quality target or benchmark result is claimed until data is labeled and measured.

The generic JSONL evaluator is `services/ai/scripts/evaluate_moment_discovery.py`. Each row contains one source's duration, candidates, and human-labeled references; optional `processing_ms` supports runtime reporting. It reports interval recall at tIoU 0.3/0.5/0.7, `Recall@5/10/20` over generator `proposal_index` order (not a final ranker), matched boundary error, duplicate candidate rate, event-category recall, required-context completeness when context intervals are annotated, and candidate/runtime rate per source hour.

`services/ai/scripts/benchmark_tvsum.py` runs the actual media timeline and discovery pipeline over the official TVSum archive. The archive contains 50 short videos and 20 crowd importance ratings per video on two-second shots; the dataset authors state the videos are CC-BY 3.0. The benchmark's reference moments are contiguous two-second shots whose mean crowd score is at least the configured default threshold of 4.0/5. It reports per-TVSum-category recall, `Recall@K`, boundaries, duplicate rate, candidate density, and processing time. This is a real-video benchmark but an imperfect proxy: TVSum is short video summarization and does not provide labeled dialogue setup/payoff or clip context judgments. It does not cover podcasts/interviews, reactions/IRL, or gaming livestreams sufficiently to establish category performance for Clip Finder.

Rhapsody is an interesting podcast benchmark, but its official repository requires access approval and its labels are derived from YouTube replay graphs rather than direct moment boundary annotation. ReactionBench access is restricted to non-commercial academic research. Neither is included in this commercial product evaluation without a separate license/access review. Published Twitch highlight datasets often expose IDs only or make source data available on request, so they also require a rights/access check before use.

## Security and operation

The library accepts data in memory and does not access URLs or files. The future worker must authorize source ownership before reading transcript/evidence, scope every persisted record to the same creator, avoid logging transcript text, and apply the product's retention/deletion policy. Provider calls, if added, need explicit data-processing review and a provider adapter. Model/provider versions belong in provenance. Processing should be chunkable by source timeline with a small overlap so events crossing chunk boundaries are preserved before final deduplication.

## Integration

The current FastAPI `/api/v1/ai/analyze` endpoint remains a 501 placeholder. Do not connect this library to it until Group 1 agrees on job IDs, creator scoping, transcript/evidence ownership, asynchronous lifecycle, error envelope, and persistence. The library includes an adapter for `media_timeline.v1` and returns stage availability for transcript, audio analysis, audio-event model, diarization, visual scene analysis, visual understanding, and timestamp alignment. Missing/failed stages are carried as explicit statuses; they are never converted into negative event evidence. See [moment-discovery-examples.json](moment-discovery-examples.json) for four complete synthetic schema examples. The intended integration is a worker stage that consumes the timeline and writes candidates for Group 3; ranking and final selection remain outside this package.

## Research references

- [TextTiling: Multi-Paragraph Segmentation of Expository Text](https://people.ischool.berkeley.edu/~hearst/papers/tiling-acl94/acl94.html)
- [TVSum50 paper and dataset description](https://openaccess.thecvf.com/content_cvpr_2015/papers/Song_TVSum_Summarizing_Web_2015_CVPR_paper.pdf)
- [QVHighlights, NeurIPS 2021](https://proceedings.neurips.cc/paper_files/paper/2021/file/62e0973455fd26eb03e91d5741a4a3bb-Paper.pdf)
- [Mr. HiSum, NeurIPS 2023 Datasets and Benchmarks](https://papers.nips.cc/paper_files/paper/2023/hash/7f880e3a325b06e3601af1384a653038-Abstract-Datasets_and_Benchmarks.html)
- [all-MiniLM-L6-v2 model card and license](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)
- [TVSum repository, annotation details, and video license](https://github.com/yalesong/tvsum)
- [Rhapsody paper and dataset methodology](https://arxiv.org/abs/2505.19429)
- [ReactionBench access restrictions and human annotations](https://github.com/MIT-MI/ReactionBench/blob/main/hf_dataset/README.md)
