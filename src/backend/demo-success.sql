-- Isolated dashboard scenario. Never enqueue these rows as hardware tasks.
CREATE TABLE IF NOT EXISTS demo_sort_success (
    scenario VARCHAR(48) NOT NULL,
    sample_no INT UNSIGNED NOT NULL,
    simulated_day DATE NOT NULL,
    inserted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (scenario, sample_no)
) COMMENT='Synthetic successes for dashboard demonstrations only';

START TRANSACTION;
INSERT INTO demo_sort_success (scenario, sample_no, simulated_day)
WITH RECURSIVE samples(n) AS (
    SELECT 1 UNION ALL SELECT n+1 FROM samples WHERE n < 301
)
SELECT 'demo-20261225-67', n, DATE_ADD('2026-12-20', INTERVAL MOD(n-1,5) DAY)
FROM samples
WHERE NOT EXISTS (
    SELECT 1 FROM demo_sort_success d
    WHERE d.scenario='demo-20261225-67' AND d.sample_no=samples.n
);
COMMIT;

SELECT JSON_ARRAYAGG(JSON_OBJECT('day', simulated_day, 'successes', successes))
FROM (
    SELECT simulated_day, COUNT(*) AS successes
    FROM demo_sort_success WHERE scenario='demo-20261225-67'
    GROUP BY simulated_day
) AS daily;
