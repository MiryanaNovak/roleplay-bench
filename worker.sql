CREATE TABLE IF NOT EXISTS dispatch(
 id INTEGER PRIMARY KEY, sample INTEGER NOT NULL REFERENCES sample,
 plan TEXT NOT NULL REFERENCES plan, request TEXT NOT NULL,
 reserve_usd TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS receipt(
 dispatch INTEGER PRIMARY KEY REFERENCES dispatch,
 attempt INTEGER UNIQUE NOT NULL REFERENCES attempt,
 http_status INTEGER, seconds REAL, cost_usd TEXT, note TEXT);
CREATE INDEX IF NOT EXISTS dispatch_plan ON dispatch(plan);
CREATE INDEX IF NOT EXISTS dispatch_sample ON dispatch(sample);
CREATE VIEW IF NOT EXISTS pending_send AS
 SELECT d.* FROM dispatch d LEFT JOIN receipt r ON d.id=r.dispatch
 WHERE r.dispatch IS NULL;
