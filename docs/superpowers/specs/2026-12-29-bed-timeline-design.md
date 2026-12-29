# Časovnica gredic: design and plan

**Why:** the grower wants to see, per bed, what is growing, how long until harvest and what comes next, and to spot beds that will be free without a plan. That data exists but is spread over bed cards and planning lists.

**Goals:** a chart of all beds for 12 months around today or a chosen year, with a line for today; per bed a chart, a dated table and a CSV export.
**Non-goals:** drag and drop, automatic placement, a farm map.
**Constraints:** existing data only, no migration, no new dependency, read-only endpoints, Slovenian copy.

**Approaches:** (1) a read-only endpoint that reuses the succession estimates, plus one React component: chosen, one source for bed release dates. (2) Joining `/api/plans` and `/api/beds/{id}` in the browser: would duplicate the release logic and need one request per bed. (3) A separate Excel file: dates would be maintained twice.

## Rules

- First harvest is not bed release. Release comes from `succession.release_estimate`; when unknown the UI says so and the bar ends at the harvest date.
- An activated plan is shown once, as its planting, and keeps its transplant date.
- The next planting is the earliest open plan. A clash comes from the succession review.
- An overdue harvest is flagged only while nothing has been harvested.
- CSV cells starting with a formula character are escaped, as in the EKO export.

## Tasks

1. `backend/app/bed_timeline.py`: `bed_timeline(state, transplants, first_harvests, today)` and `timeline_csv(report, bed_id)`; routes `/api/planning/bed-timeline` and `.csv`; tests in `backend/tests/test_bed_timeline.py`.
2. `frontend/src/timelineDates.js` (date geometry and labels, node tests), `BedTimeline.jsx`, `bedTimeline.css`; shown at the top of Gredice.
3. Check in the browser on desktop and phone widths.
