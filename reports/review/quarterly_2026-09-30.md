QUARTERLY REVIEW PROPOSAL
Period: quarter ending 2026-09-30
PROPOSAL ONLY: live USO, QQQ; repick SLV, XLK

## Comparison
- Live sleeves: USO, QQQ.
- Repick as of 2026-09-30: SLV, XLK.

## Dry rotate checks
- SLV replacing USO: FAIL; problems: ticker is not on the passed-gate bench, correlation with GLD is 0.797.
- SLV replacing QQQ: FAIL; problems: ticker is not on the passed-gate bench, correlation with GLD is 0.797.
- XLK replacing USO: FAIL; problems: correlation with QQQ is 0.972, candidate return per drawdown 1.6325 is below current 1.879.
- XLK replacing QQQ: FAIL; problems: correlation with QQQ is 0.972, candidate return per drawdown 1.8242 is below current 1.879.

## Human decision
- Proposal only. No rotation command was executed and no rule was changed. Wait for human approval.

## Code fixes made
- Implementation-only fix made during this review: added the missing paper dashboard builder and corrected the weekly log scan so ordinary JSON words are not counted as errors. Details in `reports/review/code_fixes.md`. No trading rule was changed.

## Rule-change ideas
- none; any rule idea must pass the Stage 4 gates before adoption
