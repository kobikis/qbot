-- What each Task ran on and what it cost (qbot#5): the model's name in words (`model`), the model
-- its runs use, chosen when the first started (`run_on`, JSON), and the tokens and estimated
-- dollars the gateway counted from the model's answers (`cost`, JSON).
ALTER TABLE tasks ADD COLUMN model TEXT;
ALTER TABLE tasks ADD COLUMN run_on TEXT;
ALTER TABLE tasks ADD COLUMN cost TEXT;
