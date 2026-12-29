CREATE TABLE IF NOT EXISTS review_job(
 id INTEGER PRIMARY KEY, plan TEXT NOT NULL REFERENCES plan,
 result INTEGER NOT NULL REFERENCES attempt, rubric TEXT NOT NULL REFERENCES snapshot,
 evaluator TEXT NOT NULL REFERENCES snapshot, request TEXT NOT NULL,
 reserve_usd TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS review_lookup ON review_job(result,rubric,evaluator,id);
CREATE INDEX IF NOT EXISTS review_plan ON review_job(plan);
CREATE TABLE IF NOT EXISTS review_reply(
 job INTEGER PRIMARY KEY REFERENCES review_job, grade INTEGER UNIQUE REFERENCES grade,
 state TEXT NOT NULL, raw BLOB NOT NULL, http_status INTEGER,
 seconds REAL, cost_usd TEXT, note TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
