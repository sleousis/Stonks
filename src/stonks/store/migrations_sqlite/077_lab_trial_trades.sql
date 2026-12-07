-- Round trips each lab trial's backtest made (docs/design/live-progress.md,
-- section 5), so the console can say "no trades in the train window" when
-- every trial scored 0. NULL for trials recorded before the count existed.
ALTER TABLE lab_trials ADD COLUMN n_trades INTEGER;
