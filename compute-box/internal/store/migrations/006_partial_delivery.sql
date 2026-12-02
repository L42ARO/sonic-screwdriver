-- Delivery receipts for captured output from failed jobs do not commit a session
-- navigation checkpoint. Retrying still starts at the last successful checkpoint.
ALTER TABLE jobs ADD COLUMN partial_acknowledged INTEGER NOT NULL DEFAULT 0;
