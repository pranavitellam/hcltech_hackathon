-- Step 2: authentication support.

-- Temporary lock after repeated failed sign-ins (the error message stays generic).
ALTER TABLE app_user ADD COLUMN locked_until timestamptz;

-- PIN code prefix -> city/state, so the profile has a city (used by AI-A) without
-- asking the customer for one. Reference data, seeded from db/seed/data/catalog.json.
CREATE TABLE pin_region (
  prefix  char(3) PRIMARY KEY CHECK (prefix ~ '^[1-9][0-9]{2}$'),
  city    text NOT NULL,
  state   text NOT NULL
);
