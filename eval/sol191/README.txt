GPT-6 Sol: 191-photo pipeline comparison

Both arms use gpt-6-sol, temperature=0, reasoning_effort=none.
Basic: original photo + category list; choose major and minor in one call.
Proposed: fresh photo description, detailed major router, category specialist;
shared correction budget of one for reported major-category mismatch.
Prompts, taxonomy and pipeline source used in the experiment are frozen in protocol/.
The experiment stops after classification; it does not publish records.
No original item names, original colors, reviewed labels or reviewer notes enter model inputs.
Arm order alternates by photo. Both arms run fresh; previous model predictions are not reused.

Setup (from repository root)
1. Install requirements.txt into the project virtual environment.
2. Add the fields from eval/sol191/env.example to the repository .env.
   Keep the existing OPENAI_API_KEY private. The app model setting is not changed.
3. Supply a local directory with annotations.json, taxonomy.json, and images/.
   annotations.json must contain exactly 191 unique image hashes, with fields:
   image_name, image_sha256, category, sub_category.
   taxonomy.json must equal protocol/taxonomy.json.
   Source photos and annotations are intentionally not included in Git.

Commands
  python eval/sol191/run.py check
  python eval/sol191/run.py prepare --data /absolute/path/to/reviewed191
  python eval/sol191/run.py run --data /absolute/path/to/reviewed191 --workers 4
  python eval/sol191/run.py score
Use --out /absolute/path/to/new/output for a separate experiment.
Output defaults to eval/sol191/output/, which is ignored by Git.

The first pending photo is tested in both arms before the full batch is scheduled.
Individual results are saved immediately. Running again resumes absent files.
Saved error rows are not silently retried or dropped; use a new output directory
for a fresh attempt after an API/configuration failure.
Source and prompt hashes and model settings are checked before resuming.
The check action verifies local configuration only, not live API availability.

Metrics
Major macro F1 uses the 20 gold-supported major classes.
Qualified minor macro F1 uses the 51 gold-supported major/minor combinations.
All final candidates are included; execution failures count as wrong.
The 62 allowed combinations include 11 without gold samples; these are not
included in macro F1 averages. A result from a partial run is not a final score.
Mean seconds is per-photo elapsed processing time, not serial batch duration.
The pipelines differ in prompts, calls and output fields, so this experiment
measures the combined pipeline difference, not architecture alone.
This dataset was used during prompt development: report as development/validation
results, not as an untouched held-out test set.

Committed results are aggregate metrics and anonymized per-class counts only.
Local comparison.html additionally shows photo-level differences for review.
