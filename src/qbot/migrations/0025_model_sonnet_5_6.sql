-- Claude Sonnet 5.6 takes Sonnet 5.5's place: Settings → Model and each Conversation's picker
-- move to it, and so does a message still waiting to start that named Sonnet. A Task that has
-- started keeps the model it ran on, by name and at its price.
UPDATE model_settings SET routine_model = 'claude-sonnet-5-6' WHERE routine_model = 'claude-sonnet-5-5';
UPDATE model_settings SET harder_model = 'claude-sonnet-5-6' WHERE harder_model = 'claude-sonnet-5-5';
UPDATE conversations SET model_choice = 'claude-sonnet-5-6' WHERE model_choice = 'claude-sonnet-5-5';
UPDATE task_origins SET model = 'claude-sonnet-5-6'
WHERE model = 'claude-sonnet-5-5'
  AND task_id NOT IN (SELECT id FROM tasks WHERE run_on IS NOT NULL);
