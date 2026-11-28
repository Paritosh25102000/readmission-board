"""Build data/readmission.duckdb from the raw CSVs in data/raw/.

Usage: python scripts/ingest.py
All raw columns are read as text, then converted with TRY_CAST so that 'N/A',
'Too Few to Report' and the SVI -999 sentinel become NULL.
"""
import datetime as dt
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
DB = ROOT / "data" / "readmission.duckdb"

F_HRRP = RAW / "FY_2026_Hospital_Readmissions_Reduction_Program_Hospital.csv"
F_UNPL = RAW / "Unplanned_Hospital_Visits-Hospital.csv"
F_GENL = RAW / "Hospital_General_Information_2.csv"
F_SVI = RAW / "SVI_2022_US_county.csv"

# SVI columns kept (raw name -> table column). -999 means missing.
SVI_COLS = {
    "E_TOTPOP": "population", "RPL_THEMES": "svi_overall",
    "RPL_THEME1": "svi_theme1", "RPL_THEME2": "svi_theme2",
    "RPL_THEME3": "svi_theme3", "RPL_THEME4": "svi_theme4",
    "EP_POV150": "pct_poverty_150", "EP_UNINSUR": "pct_uninsured",
    "EP_AGE65": "pct_age65plus", "EP_NOVEH": "pct_no_vehicle",
    "EP_DISABL": "pct_disability", "EP_MINRTY": "pct_minority",
}

COMMENTS = {
    "hospitals": ("One row per facility: CMS Hospital General Information plus any HRRP facility missing from it, joined to county SVI by state + normalized county name.", {
        "facility_id": "CMS Certification Number (6 chars, leading zeros kept). Join key to hrrp and unplanned_visits.",
        "facility_name": "Facility name.", "city": "City/town.", "state": "2-letter state/territory code.",
        "zip": "ZIP code.", "county_raw": "County/Parish exactly as reported by CMS (NULL for HRRP-only facilities).",
        "county_fips": "5-char county FIPS from SVI; NULL when the county name could not be matched.",
        "county_name": "County name from SVI; NULL when unmatched.",
        "hospital_type": "CMS hospital type (e.g. Acute Care Hospitals, Critical Access Hospitals).",
        "ownership": "CMS ownership category.", "emergency_services": "Yes/No.",
        "star_rating": "CMS overall star rating 1-5; NULL when not available.",
        "in_general_info": "False for facilities only found in the HRRP file.",
        "population": "County population (ACS 2018-2022).",
        "svi_overall": "County overall SVI percentile rank 0-1 (higher = more vulnerable); NULL if unmatched or missing.",
        "svi_theme1": "SVI theme 1 rank 0-1: socioeconomic status.", "svi_theme2": "SVI theme 2 rank 0-1: household characteristics.",
        "svi_theme3": "SVI theme 3 rank 0-1: racial and ethnic minority status.", "svi_theme4": "SVI theme 4 rank 0-1: housing type and transportation.",
        "pct_poverty_150": "Percent of persons below 150% poverty line.", "pct_uninsured": "Percent uninsured.",
        "pct_age65plus": "Percent aged 65+.", "pct_no_vehicle": "Percent of households with no vehicle.",
        "pct_disability": "Percent with a disability.", "pct_minority": "Percent racial/ethnic minority (SVI definition).",
    }),
    "hrrp": ("CMS Hospital Readmissions Reduction Program, FY2026: one row per hospital x condition. Suppressed rows have NULL numerics.", {
        "facility_id": "Join key to hospitals.", "condition_code": "AMI, HF, PN, COPD, HIP-KNEE or CABG.",
        "condition_label": "Readable condition name.",
        "discharges": "Eligible index discharges in the reporting period; NULL when CMS reports N/A (some rows have an ERR but no count).",
        "err": "Excess Readmission Ratio = predicted / expected rate. Above 1.0 means more readmissions than expected given risk adjustment. NULL when suppressed.",
        "predicted_rate": "Risk-adjusted predicted 30-day readmission rate (%) at this hospital.",
        "expected_rate": "Expected rate (%) for an average hospital with this case mix.",
        "readmissions": "Number of readmissions (NULL when too few to report).",
        "footnote": "CMS footnote code, as published.", "suppressed": "True when ERR is NULL (too few cases or not reported). Never treat as zero.",
    }),
    "unplanned_visits": ("CMS Unplanned Hospital Visits: one row per hospital x measure. Reporting periods differ by measure.", {
        "facility_id": "Join key to hospitals.", "measure_id": "CMS measure id (READM_30_*, EDAC_30_*, Hybrid_HWR, OP_32, OP_35_*, OP_36).",
        "measure_name": "CMS measure description.",
        "score": "Measure score; units differ by measure (rates in %, EDAC in days per 100 discharges, OP_36 a ratio). NULL if not available.",
        "compared_to_national": "Normalized: Better, No different, Worse, Too few cases, Not available.",
        "denominator": "Cases in the measure denominator.", "lower_estimate": "Lower interval estimate.",
        "higher_estimate": "Higher interval estimate.", "patients": "Number of patients (EDAC measures).",
        "patients_returned": "Number of patients who returned (EDAC measures).",
        "period_start": "Measure reporting period start.", "period_end": "Measure reporting period end.",
    }),
    "county_svi": ("CDC/ATSDR Social Vulnerability Index 2022, one row per county (ACS 2018-2022). Percentile ranks 0-1, higher = more vulnerable.", {
        "county_fips": "5-char FIPS.", "state_abbr": "2-letter state code.", "state_name": "State name.", "county_name": "County name.",
        "match_key": "Normalized state+county key used for the hospital join.", "ambiguous_key": "True if another county in the state shares the key (excluded from matching).",
        **{v: f"SVI field {k}. NULL where source was -999." for k, v in SVI_COLS.items()},
    }),
    "state_summary": ("VIEW: state x condition aggregates over non-suppressed HRRP ERR values only.", {
        "state": "2-letter code.", "condition_code": "HRRP condition.", "condition_label": "Readable name.",
        "hospitals_in_state": "All hospitals in the hospitals table for the state.",
        "n_reporting": "Hospitals with a non-suppressed ERR for this condition.",
        "n_err_above_1": "Of those, hospitals with ERR > 1.0.", "share_err_above_1": "n_err_above_1 / n_reporting.",
        "median_err": "Median ERR among reporting hospitals.",
    }),
    "data_sources": ("One row per source dataset: URL, reporting period, grain and lag.", {
        "dataset_id": "hrrp, unplanned, general or svi.", "dataset": "Display name.", "table_name": "Table built from it.",
        "source_url": "Where to get it.", "period_start": "Reporting period start (min across measures).",
        "period_end": "Reporting period end (max across measures).", "grain": "Unit of observation.",
        "lag_note": "Plain-language lag note.", "lag_years": "Years from period_end to loaded_at.",
        "row_count": "Rows in the built table.", "loaded_at": "Date ingest ran.",
    }),
    "data_quality": ("Ingest checks: county match rate, suppression counts, sentinels.", {
        "check_name": "Check identifier.", "n": "Count passing or affected.", "total": "Denominator.",
        "pct": "100 * n / total.", "note": "What the check means.",
    }),
}

SETUP_SQL = r"""
CREATE MACRO norm_county(s) AS regexp_replace(
  regexp_replace(
    regexp_replace(
      regexp_replace(
        regexp_replace(
          regexp_replace(upper(strip_accents(s)), '[.''’]', '', 'g'),
          ' THE ', ' ', 'g'),
        ' (CITY AND BOROUGH|CENSUS AREA|COUNTY|PARISH|BOROUGH|MUNICIPALITY)$', ''),
      '^STE ', 'SAINTE '),
    '^ST ', 'SAINT '),
  '[^A-Z]', '', 'g');
CREATE MACRO num(x) AS TRY_CAST(x AS DOUBLE);
CREATE MACRO int_(x) AS TRY_CAST(TRY_CAST(x AS DOUBLE) AS INTEGER);
"""


def q(path: Path) -> str:
    return f"read_csv('{path.as_posix()}', all_varchar=true, header=true)"


def build(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(SETUP_SQL)

    svi_sel = ",\n".join(
        f"NULLIF(num({k}), -999) AS {v}" if k != "E_TOTPOP" else f"int_(NULLIF({k}, '-999')) AS {v}"
        for k, v in SVI_COLS.items()
    )
    con.execute(f"""
    CREATE TABLE county_svi AS
    WITH s AS (
      SELECT FIPS AS county_fips, ST_ABBR AS state_abbr, STATE AS state_name, COUNTY AS county_name,
             ST_ABBR || '|' || norm_county(COUNTY) AS match_key,
             {svi_sel}
      FROM {q(F_SVI)})
    SELECT s.*, count(*) OVER (PARTITION BY match_key) > 1 AS ambiguous_key FROM s
    """)

    con.execute(f"""
    CREATE TABLE hospitals AS
    WITH gi AS (
      SELECT "Facility ID" AS facility_id, "Facility Name" AS facility_name, "City/Town" AS city,
             "State" AS state, "ZIP Code" AS zip, "County/Parish" AS county_raw,
             "Hospital Type" AS hospital_type, "Hospital Ownership" AS ownership,
             "Emergency Services" AS emergency_services,
             int_("Hospital overall rating") AS star_rating, true AS in_general_info
      FROM {q(F_GENL)}),
    extra AS (
      SELECT DISTINCT "Facility ID", "Facility Name", "State"
      FROM {q(F_HRRP)} WHERE "Facility ID" NOT IN (SELECT facility_id FROM gi)),
    allh AS (
      SELECT * FROM gi
      UNION ALL
      SELECT "Facility ID", "Facility Name", NULL, "State", NULL, NULL, NULL, NULL, NULL, NULL, false FROM extra)
    SELECT a.facility_id, a.facility_name, a.city, a.state, a.zip, a.county_raw,
           c.county_fips, c.county_name, a.hospital_type, a.ownership, a.emergency_services,
           a.star_rating, a.in_general_info,
           c.population, c.svi_overall, c.svi_theme1, c.svi_theme2, c.svi_theme3, c.svi_theme4,
           c.pct_poverty_150, c.pct_uninsured, c.pct_age65plus, c.pct_no_vehicle,
           c.pct_disability, c.pct_minority
    FROM allh a
    LEFT JOIN county_svi c
      ON c.match_key = a.state || '|' || norm_county(a.county_raw) AND NOT c.ambiguous_key
    ORDER BY a.facility_id
    """)

    con.execute(f"""
    CREATE TABLE hrrp AS
    SELECT "Facility ID" AS facility_id,
           regexp_extract("Measure Name", 'READM-30-(.*)-HRRP', 1) AS condition_code,
           CASE regexp_extract("Measure Name", 'READM-30-(.*)-HRRP', 1)
             WHEN 'AMI' THEN 'Acute myocardial infarction' WHEN 'HF' THEN 'Heart failure'
             WHEN 'PN' THEN 'Pneumonia' WHEN 'COPD' THEN 'COPD'
             WHEN 'HIP-KNEE' THEN 'Hip/knee replacement' WHEN 'CABG' THEN 'CABG' END AS condition_label,
           int_("Number of Discharges") AS discharges,
           num("Excess Readmission Ratio") AS err,
           num("Predicted Readmission Rate") AS predicted_rate,
           num("Expected Readmission Rate") AS expected_rate,
           int_("Number of Readmissions") AS readmissions,
           NULLIF("Footnote", '') AS footnote,
           num("Excess Readmission Ratio") IS NULL AS suppressed
    FROM {q(F_HRRP)}
    ORDER BY facility_id, condition_code
    """)

    con.execute(f"""
    CREATE TABLE unplanned_visits AS
    SELECT "Facility ID" AS facility_id, "Measure ID" AS measure_id, "Measure Name" AS measure_name,
           num("Score") AS score,
           CASE
             WHEN lower("Compared to National") LIKE 'better%' THEN 'Better'
             WHEN lower("Compared to National") LIKE 'worse%' THEN 'Worse'
             WHEN lower("Compared to National") LIKE 'no different%' THEN 'No different'
             WHEN lower("Compared to National") LIKE '%too small' THEN 'Too few cases'
             ELSE 'Not available' END AS compared_to_national,
           int_("Denominator") AS denominator, num("Lower Estimate") AS lower_estimate,
           num("Higher Estimate") AS higher_estimate, int_("Number of Patients") AS patients,
           int_("Number of Patients Returned") AS patients_returned,
           strptime("Start Date", '%m/%d/%Y')::DATE AS period_start,
           strptime("End Date", '%m/%d/%Y')::DATE AS period_end
    FROM {q(F_UNPL)}
    ORDER BY facility_id, measure_id
    """)

    con.execute("""
    CREATE VIEW state_summary AS
    WITH tot AS (SELECT state, count(*) AS n FROM hospitals GROUP BY state)
    SELECT h.state, r.condition_code, r.condition_label, any_value(t.n) AS hospitals_in_state,
           count(r.err) AS n_reporting,
           count(*) FILTER (WHERE r.err > 1) AS n_err_above_1,
           round(count(*) FILTER (WHERE r.err > 1) / NULLIF(count(r.err), 0), 4) AS share_err_above_1,
           round(median(r.err), 4) AS median_err
    FROM hrrp r JOIN hospitals h USING (facility_id) JOIN tot t ON t.state = h.state
    GROUP BY h.state, r.condition_code, r.condition_label
    """)


def metadata(con: duckdb.DuckDBPyConnection) -> None:
    today = dt.date.today()
    hr = con.execute("""SELECT min(strptime("Start Date",'%m/%d/%Y')), max(strptime("End Date",'%m/%d/%Y'))
                        FROM read_csv(?, all_varchar=true)""", [str(F_HRRP)]).fetchone()
    un = con.execute("SELECT min(period_start), max(period_end) FROM unplanned_visits").fetchone()
    cnt = lambda t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    rows = [
        ("hrrp", "CMS HRRP FY2026", "hrrp", "https://data.cms.gov/provider-data/dataset/9n3s-kdb3",
         hr[0].date(), hr[1].date(), "Hospital x condition, risk-adjusted excess readmission ratio", cnt("hrrp")),
        ("unplanned", "CMS Unplanned Hospital Visits", "unplanned_visits",
         "https://data.cms.gov/provider-data/dataset/632h-zaca", un[0], un[1],
         "Hospital x measure; reporting period differs by measure", cnt("unplanned_visits")),
        ("general", "CMS Hospital General Information", "hospitals",
         "https://data.cms.gov/provider-data/dataset/xubh-q36u", None, None,
         "Hospital directory snapshot (no reporting period)", cnt("hospitals")),
        # SVI 2022 is built on ACS 5-year 2018-2022 (CDC/ATSDR documentation).
        ("svi", "CDC/ATSDR SVI 2022", "county_svi",
         "https://www.atsdr.cdc.gov/place-health/php/svi/svi-data-documentation-download.html",
         dt.date(2018, 1, 1), dt.date(2022, 12, 31), "County, ACS 2018-2022 5-year estimates", cnt("county_svi")),
    ]
    con.execute("""CREATE TABLE data_sources (dataset_id VARCHAR, dataset VARCHAR, table_name VARCHAR,
        source_url VARCHAR, period_start DATE, period_end DATE, grain VARCHAR, lag_note VARCHAR,
        lag_years DOUBLE, row_count INTEGER, loaded_at DATE)""")
    for did, name, tbl, url, ps, pe, grain, n in rows:
        lag = round((today - pe).days / 365.25, 1) if pe else None
        note = (f"Period ends {pe:%m/%d/%Y}; {lag} years before load." if pe
                else "Directory snapshot; no reporting period.")
        con.execute("INSERT INTO data_sources VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    [did, name, tbl, url, ps, pe, grain, note, lag, n, today])

    con.execute("CREATE TABLE data_quality (check_name VARCHAR, n INTEGER, total INTEGER, pct DOUBLE, note VARCHAR)")
    def add(name, n, total, note):
        pct = round(100.0 * n / total, 1) if total else None
        con.execute("INSERT INTO data_quality VALUES (?,?,?,?,?)", [name, n, total, pct, note])
    one = lambda sql: con.execute(sql).fetchone()[0]
    nh = cnt("hospitals")
    add("hospital_county_matched", one("SELECT count(*) FROM hospitals WHERE county_fips IS NOT NULL"), nh,
        "Hospitals joined to an SVI county by state + normalized county name. Unmatched keep NULL county/SVI fields.")
    add("hospital_svi_overall_present", one("SELECT count(*) FROM hospitals WHERE svi_overall IS NOT NULL"), nh,
        "Matched hospitals whose county has a non-missing overall SVI rank.")
    add("hospital_not_in_general_info", one("SELECT count(*) FROM hospitals WHERE NOT in_general_info"), nh,
        "Facilities present in HRRP but absent from Hospital General Information (name and state taken from HRRP).")
    add("svi_ambiguous_county_keys", one("SELECT count(*) FROM county_svi WHERE ambiguous_key"), cnt("county_svi"),
        "SVI counties sharing a normalized key within a state; excluded from matching, not guessed.")
    add("svi_missing_overall", one("SELECT count(*) FROM county_svi WHERE svi_overall IS NULL"), cnt("county_svi"),
        "Counties with RPL_THEMES = -999 (converted to NULL).")
    add("hrrp_suppressed_rows", one("SELECT count(*) FROM hrrp WHERE suppressed"), cnt("hrrp"),
        "Hospital x condition rows with no ERR (too few cases or not reported).")
    add("hrrp_err_without_discharges", one("SELECT count(*) FROM hrrp WHERE err IS NOT NULL AND discharges IS NULL"),
        one("SELECT count(*) FROM hrrp WHERE err IS NOT NULL"),
        "Rows with an ERR but no published discharge count; excluded by any minimum-discharges filter.")
    add("hrrp_facilities_not_in_unplanned", one("SELECT count(DISTINCT facility_id) FROM hrrp WHERE facility_id NOT IN (SELECT facility_id FROM unplanned_visits)"),
        one("SELECT count(DISTINCT facility_id) FROM hrrp"), "HRRP hospitals with no Unplanned Hospital Visits rows.")
    add("unplanned_facilities_not_in_hospitals", one("SELECT count(DISTINCT facility_id) FROM unplanned_visits WHERE facility_id NOT IN (SELECT facility_id FROM hospitals)"),
        one("SELECT count(DISTINCT facility_id) FROM unplanned_visits"), "Unplanned-visit facilities missing from hospitals.")
    for st, n, tot in con.execute("""SELECT state, count(*) FILTER (WHERE county_fips IS NULL), count(*)
            FROM hospitals GROUP BY state HAVING count(*) FILTER (WHERE county_fips IS NULL) > 0
            ORDER BY 2 DESC""").fetchall():
        add(f"county_unmatched:{st}", n, tot, f"Unmatched hospitals in {st} out of all {st} hospitals.")


def describe(con: duckdb.DuckDBPyConnection) -> None:
    for tbl, (tcomment, cols) in COMMENTS.items():
        kind = "VIEW" if tbl == "state_summary" else "TABLE"
        con.execute(f"COMMENT ON {kind} {tbl} IS '{tcomment.replace(chr(39), chr(39)*2)}'")
        for col, text in cols.items():
            con.execute(f"COMMENT ON COLUMN {tbl}.{col} IS '{text.replace(chr(39), chr(39)*2)}'")


def main() -> int:
    missing = [p.name for p in (F_HRRP, F_UNPL, F_GENL, F_SVI) if not p.exists()]
    if missing:
        print("Missing raw files (run scripts/download_data.py):", ", ".join(missing))
        return 1
    DB.unlink(missing_ok=True)
    con = duckdb.connect(str(DB))
    build(con)
    metadata(con)
    describe(con)
    for t in ("hospitals", "hrrp", "unplanned_visits", "county_svi", "data_sources", "data_quality"):
        print(f"{t:18s} {con.execute(f'SELECT count(*) FROM {t}').fetchone()[0]:>7,} rows")
    print(f"{'state_summary':18s} {con.execute('SELECT count(*) FROM state_summary').fetchone()[0]:>7,} rows (view)")
    n, tot, pct = con.execute("SELECT n, total, pct FROM data_quality WHERE check_name='hospital_county_matched'").fetchone()
    print(f"county match rate: {n:,} of {tot:,} hospitals ({pct}%)")
    con.close()
    print(f"{DB.relative_to(ROOT)}: {DB.stat().st_size / 1e6:.2f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
