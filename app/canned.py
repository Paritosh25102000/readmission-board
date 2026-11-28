"""Hand-written questions and SQL used in no-key mode (and as a safety net)."""

CANNED = [
    ("Top 10 hospitals by heart failure ERR (at least 100 discharges)",
     """SELECT h.facility_name, h.city, h.state, r.err, r.discharges
FROM hrrp r JOIN hospitals h USING (facility_id)
WHERE r.condition_code = 'HF' AND r.err IS NOT NULL AND r.discharges >= 100
ORDER BY r.err DESC
LIMIT 10"""),
    ("Which states have the highest share of hospitals with pneumonia ERR above 1.0?",
     """SELECT state, n_reporting, n_err_above_1, share_err_above_1
FROM state_summary
WHERE condition_code = 'PN' AND n_reporting >= 10
ORDER BY share_err_above_1 DESC, n_reporting DESC
LIMIT 15"""),
    ("Average heart failure ERR by county SVI quartile",
     """WITH x AS (
  SELECT h.svi_overall, r.err,
         ntile(4) OVER (ORDER BY h.svi_overall) AS svi_quartile
  FROM hrrp r JOIN hospitals h USING (facility_id)
  WHERE r.condition_code = 'HF' AND r.err IS NOT NULL AND h.svi_overall IS NOT NULL)
SELECT svi_quartile AS svi_quartile_1_least_to_4_most_vulnerable, count(*) AS n_hospitals,
       round(avg(err), 4) AS mean_err, round(median(err), 4) AS median_err
FROM x GROUP BY 1 ORDER BY 1"""),
    ("Hospitals with ERR above 1.0 on 4 or more conditions, in high-SVI counties (rank 0.75 or higher)",
     """SELECT h.facility_name, h.city, h.state, h.county_name, round(h.svi_overall, 3) AS svi_overall,
       count(*) FILTER (WHERE r.err > 1) AS conditions_above_1, count(r.err) AS conditions_reporting
FROM hrrp r JOIN hospitals h USING (facility_id)
WHERE h.svi_overall >= 0.75
GROUP BY h.facility_id, h.facility_name, h.city, h.state, h.county_name, h.svi_overall
HAVING count(*) FILTER (WHERE r.err > 1) >= 4
ORDER BY conditions_above_1 DESC, h.svi_overall DESC"""),
    ("ERR by hospital ownership type (all six conditions pooled)",
     """SELECT h.ownership, count(DISTINCT h.facility_id) AS n_hospitals, count(r.err) AS n_condition_rows,
       round(median(r.err), 4) AS median_err,
       round(count(*) FILTER (WHERE r.err > 1) / count(r.err), 3) AS share_above_1
FROM hrrp r JOIN hospitals h USING (facility_id)
WHERE r.err IS NOT NULL
GROUP BY 1 ORDER BY median_err DESC"""),
    ("Median ERR by CMS star rating",
     """SELECT h.star_rating, count(DISTINCT h.facility_id) AS n_hospitals, count(r.err) AS n_condition_rows,
       round(median(r.err), 4) AS median_err
FROM hrrp r JOIN hospitals h USING (facility_id)
WHERE r.err IS NOT NULL AND h.star_rating IS NOT NULL
GROUP BY 1 ORDER BY 1"""),
    ("Which conditions have the worst national median ERR?",
     """SELECT condition_label, count(err) AS n_reporting, round(median(err), 4) AS median_err,
       round(count(*) FILTER (WHERE err > 1) / count(err), 3) AS share_above_1
FROM hrrp WHERE err IS NOT NULL
GROUP BY 1 ORDER BY median_err DESC"""),
    ("Massachusetts hospitals above expected (ERR above 1.0) on both COPD and heart failure",
     """SELECT h.facility_name, h.city,
       max(r.err) FILTER (WHERE r.condition_code = 'COPD') AS copd_err,
       max(r.err) FILTER (WHERE r.condition_code = 'HF') AS hf_err
FROM hrrp r JOIN hospitals h USING (facility_id)
WHERE h.state = 'MA' AND r.condition_code IN ('COPD', 'HF')
GROUP BY h.facility_id, h.facility_name, h.city
HAVING copd_err > 1 AND hf_err > 1
ORDER BY (copd_err + hf_err) DESC"""),
]
