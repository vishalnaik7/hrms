"""Rule-version templates built only from official pages read during Phase 2 (7 Dec 2026).

A template is a *proposal*: importing one creates a **draft** rule version in the company, which
must be submitted and then approved by a different person holding ``payroll:compliance:approve``
before any calculation uses it. Facts that could not be confirmed on an official page are listed
in ``unconfirmed`` and shown to the approver.

Deliberately absent: income-tax rules for any year (the official income-tax sites could not be
reached), LWF for every state, and professional tax for states other than Maharashtra.
"""

from datetime import date
from typing import Any

VERIFIED_ON = "2026-12-07"

EPFO_FAQ = "https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2026/09/EPFO_Wage_Ceiling_FAQs.pdf"
GAZETTE_5109 = "https://pmvbry-cdn.epfindia.gov.in/wp-content/uploads/2026/09/Wage-Ceiling-Circular-28.09.2026.pdf"

_PF_COMMON = {
    "employee_rate": "12",
    "employer_rate": "12",
    "eps_rate": "8.33",
    "edli_rate": "0.5",
    "admin_rate": "0.5",
    "admin_minimum": "500",
    "admin_minimum_no_members": "75",
    "eps_age_limit": 58,
    "edli_on_ceiling_only": False,
    "rounding": "rupee",
}

_PF_SOURCES = [
    {
        "url": EPFO_FAQ,
        "description": "EPFO FAQ, revision of the statutory wage ceiling: EE 12 %, ER 12 % (EPS 8.33 %, EPF "
        "3.67 %), EDLI 0.5 %, admin 0.5 % (minimum ₹500, or ₹75 with no contributing member), worked examples",
        "verified_on": VERIFIED_ON,
    },
    {
        "url": "https://www.epfo.gov.in/pension-scheme-eps/",
        "description": "EPS membership continues until 58 years",
        "verified_on": VERIFIED_ON,
    },
]

TEMPLATES: list[dict[str, Any]] = [
    {
        "key": "pf-2014-09-01",
        "kind": "pf",
        "jurisdiction": "IN",
        "name": "EPF/EPS/EDLI — wage ceiling ₹15,000",
        "effective_from": date(2014, 9, 1),
        "effective_until": date(2026, 9, 16),
        "params": {**_PF_COMMON, "wage_ceiling": "15000"},
        "sources": _PF_SOURCES,
        "unconfirmed": [
            "Rounding to the nearest rupee (EPF Scheme para 29(5)) was read only in a summary, not verbatim.",
            "Reduced 10 % rate for notified establishments is not modelled; such establishments must "
            "change employee_rate/employer_rate before approval.",
        ],
    },
    {
        "key": "pf-2026-09-17",
        "kind": "pf",
        "jurisdiction": "IN",
        "name": "EPF/EPS/EDLI — wage ceiling ₹25,000 (S.O. 5109(E))",
        "effective_from": date(2026, 9, 17),
        "effective_until": None,
        "params": {**_PF_COMMON, "wage_ceiling": "25000"},
        "sources": [
            {
                "url": GAZETTE_5109,
                "description": "Gazette S.O. 5109(E) dated 17 Sep 2026: ₹25,000 per month wage ceiling for "
                "Chapter III of the Code on Social Security, 2020, from the date of publication",
                "verified_on": VERIFIED_ON,
            },
            *_PF_SOURCES,
        ],
        "unconfirmed": [
            "Rounding to the nearest rupee was read only in a summary of the EPF Scheme, not verbatim; the "
            "EPFO FAQ's September 2026 illustration shows paise.",
        ],
    },
    {
        "key": "esi-2019-07-01",
        "kind": "esi",
        "jurisdiction": "IN",
        "name": "ESI — 0.75 % / 3.25 %, ceiling ₹21,000",
        "effective_from": date(2019, 7, 1),
        "effective_until": None,
        "params": {
            "employee_rate": "0.75",
            "employer_rate": "3.25",
            "wage_ceiling": "21000",
            "wage_ceiling_disability": "25000",
            "exempt_daily_wage": "176",
            "contribution_period_start_months": [4, 10],
            "rounding": "up",
            "include_overtime": True,
        },
        "sources": [
            {
                "url": "https://www.esic.gov.in/contribution",
                "description": "Employee 0.75 % and employer 3.25 % w.e.f. 01.07.2019; contribution periods "
                "1 Apr–30 Sep and 1 Oct–31 Mar; daily average wage up to ₹176 exempt from employee share",
                "verified_on": VERIFIED_ON,
            },
            {
                "url": "https://www.esic.gov.in/coverage",
                "description": "Wage ceiling ₹21,000 per month from 01.01.2017; ₹25,000 for persons with disability",
                "verified_on": VERIFIED_ON,
            },
            {
                "url": "https://www.esic.gov.in/wages",
                "description": "Overtime is wage; HRA is wage where paid; leave encashment and gratuity are not",
                "verified_on": VERIFIED_ON,
            },
        ],
        "unconfirmed": [
            "Rounding up to the next rupee was not found on an official page.",
            "Continuation of coverage for the whole contribution period after wages exceed the ceiling "
            "was not found on an official page.",
            "Whether the Code on Social Security, 2020 (in force in 2026) changed the ESI ceiling was not checked.",
        ],
    },
    {
        "key": "pt-mh-2023-04-01",
        "kind": "pt",
        "jurisdiction": "MH",
        "name": "Maharashtra professional tax (salary and wage earners)",
        "effective_from": date(2023, 4, 1),
        "effective_until": None,
        "params": {
            "deduction_months": list(range(1, 13)),
            "annual_cap": "2500",
            "year_start_month": 4,
            "slabs": [
                {"gender": "male", "above": "0", "up_to": "7500", "amount": "0"},
                {"gender": "male", "above": "7500", "up_to": "10000", "amount": "175"},
                {"gender": "male", "above": "10000", "up_to": None, "amount": "200", "month_amounts": {"2": "300"}},
                {"gender": "female", "above": "0", "up_to": "25000", "amount": "0"},
                {"gender": "female", "above": "25000", "up_to": None, "amount": "200", "month_amounts": {"2": "300"}},
            ],
        },
        "sources": [
            {
                "url": "https://www.mahagst.gov.in/public/uploads/menufiles/PT%20Rate%20Schedule%20updated%20upto"
                "%2031.03.2025%20%281%29%20%281%29.pdf",
                "description": "Schedule I entry 1, '1/4/2023 onwards': men ≤ ₹7,500 nil, ≤ ₹10,000 ₹175, above "
                "₹10,000 ₹2,500 a year (₹200 a month, ₹300 in February); women ≤ ₹25,000 nil, above ₹2,500 a year",
                "verified_on": VERIFIED_ON,
            }
        ],
        "unconfirmed": [
            "The schedule is 'as on 31.03.2025'; later amendments were not checked.",
            "The schedule speaks of men and women only; employees recorded otherwise need a decision by the "
            "compliance approver (the engine refuses to guess).",
        ],
    },
]


# Phase 3 (7 Dec 2026). The official sites (indiacode.nic.in, labour.gov.in, pib.gov.in) refused automated
# access (HTTP 403) and incometax.gov.in did not resolve, so NOTHING in this template was read on an official
# page. It is a pending-validation proposal: every value is listed as unconfirmed for the approver.
TEMPLATES.append(
    {
        "key": "gratuity-pga-1972",
        "kind": "gratuity",
        "jurisdiction": "IN",
        "name": "Gratuity (structure of the Payment of Gratuity Act, 1972) — PENDING VALIDATION",
        "effective_from": date(2018, 3, 29),
        "effective_until": None,
        "params": {
            "legal_framework": "Payment of Gratuity Act, 1972 (verify against the Code on Social Security, 2020)",
            "min_service_years": 5,
            "min_service_waived_for": ["death", "disablement"],
            "fixed_term_min_service_years": None,
            "fixed_term_pro_rata": False,
            "days_per_year": "15",
            "divisor": "26",
            "part_year_months_over": 6,
            "wage_bases": ["basic_da"],
            "ceiling": "2000000",
            "rounding": "rupee",
        },
        "sources": [
            {
                "url": "https://labour.gov.in/sites/default/files/ThePaymentofGratuityAct1972.pdf",
                "description": "NOT READ: HTTP 403 on 2026-12-07. Sections 2A (continuous service), 4(1) (five "
                "years; death or disablement), 4(2) (15 days' wages per completed year or part over six "
                "months; monthly-rated ÷ 26), 4(3) (ceiling) must be checked here",
                "verified_on": None,
            },
            {
                "url": "https://www.indiacode.nic.in/handle/123456789/1376",
                "description": "NOT READ: HTTP 403 on 2026-12-07. Current text of the Act and amendments",
                "verified_on": None,
            },
        ],
        "unconfirmed": [
            "No value in this template was read on an official page (sites refused automated access).",
            "Whether the Code on Social Security, 2020 replaces the Act for the exit date, and its commencement "
            "date and rules.",
            "Fixed-term employees: minimum service and pro-rata gratuity under the Code (left as for everyone).",
            "Definition of wages: the Code's rule adding back excluded allowances above a share of remuneration "
            "is NOT modelled; wages are the tagged components only.",
            "Ceiling ₹20,00,000 (recalled from the 2018 notification, not verified) and any later revision.",
            "Continuous service: interruptions and the 240/190-day rule are NOT modelled; service is the calendar "
            "period from joining to the last working day.",
            "Seasonal establishments and daily/piece-rated wages are NOT modelled.",
            "Income-tax exemption of gratuity is not part of this rule: an approver enters any exempt amount.",
        ],
    }
)


def by_key(key: str) -> dict[str, Any] | None:
    return next((t for t in TEMPLATES if t["key"] == key), None)
