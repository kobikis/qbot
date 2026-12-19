-- What each Task ran on and what it cost (qbot#5): the model's name in words, and the tokens and
-- estimated dollars the gateway counted from the model's answers, as JSON.
ALTER TABLE tasks ADD COLUMN model TEXT;
ALTER TABLE tasks ADD COLUMN cost TEXT;
