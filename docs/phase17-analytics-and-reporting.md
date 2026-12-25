# Phase 17 — Analytics and Reporting

## 1. What already existed (reused, unchanged)

The following were already in place:
* People-analytics sections: headcount trend, distribution, joiners/exits, tenure, attendance,
  leave and overtime.
* The enterprise dashboard: recruitment, payroll cost, performance and learning.
* The report builder: saved and shared reports, filters, grouping, schedules, and CSV/XLSX/PDF
  export as background runs.

All of these keep:
* their definitions;
* k-anonymity suppression;
* plan gates;
* RBAC.

## 2. New: attrition and retention

One more section, `attrition`, is added to `GET /analytics/people`. It uses the **same monthly
rows** as the headcount trend, so the two never disagree.

| Figure | Definition (also returned in `definition`) |
|---|---|
| Monthly attrition % | exits in the month ÷ ((opening headcount + closing headcount) ÷ 2) × 100 |
| Period attrition % | exits in the period ÷ the mean of the monthly averages × 100 |
| Annualised % | period % × 12 ÷ months in the period. A straight-line projection, **not a forecast**. |
| Retention % | employees counted on the day before the start who are still counted on the end date |

* "Counted" uses the same rule as headcount: joined on or before the day, and not separated
  before it.
* A zero denominator gives `null` ("—"), never 0 % or a division artefact.

### Suppression (no small-group disclosure)

The rules apply when a department or location filter is set (`filtered`), with `k` = the
company's minimum group size:
* A month with 0 < exits < k shows its rate as **hidden**.
* Retention is hidden if the cohort is smaller than k, or if 0 < leavers < k under a filter.
* Unfiltered company-wide figures are not suppressed, matching the existing movement section.

### Tests

`tests/test_phase17_analytics.py` has 4 tests:
* the figures match a hand calculation;
* the annualised rate is correct;
* filtered suppression works (FIN department);
* the response contains no names or e-mails, and permission is required.

The vitest strength suite checks the rendered values (2.34 %, 14.04 %, 97.67 %, and "hidden").

## 3. Deliberately not added

* **Diversity analytics.** It was not explicitly authorised, and it needs a legal basis and
  consent handling first. No analytics section aggregates gender or any other protected attribute.
* **Dashboard customisation.** Low value against the risk of changing a dashboard that is
  already used.
* **New "AI insights" over analytics.** There is no provider to evaluate them with (see
  `phase17-ai-governance.md`).

## 4. Exports

* The attrition card has a CSV export of the monthly table. Hidden months are written as
  `hidden (<k exits)`, not as a number.
* The report-builder exports are unchanged.
