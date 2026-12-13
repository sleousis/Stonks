# Forecasting models

A forecasting model guesses the next closes of a ticker as a range, not one
number. Stonks shows it as a fan on the chart and lets a strategy trade on
it. It is research only until a strategy built on it passes the lab.

```mermaid
flowchart LR
  bars[Past closes] --> model[Model]
  model --> fan[Forecast fan on the chart]
  model --> strategy[Strategy in the lab]
```

## Read the fan

Open a chart and scroll to the forecast fan. Pick a model and the days
ahead.

- The middle line is the model's middle guess.
- The inner band holds the outcomes the model finds most likely.
- The outer band is the widest range it gives.

A wide fan means the model is unsure. The fan never says what will
happen. It is one model's guess, labelled with the model's name and the
date its training data ends.

## Pick a model

- `random_walk` and `drift` are the baselines. A model must beat them.
- `theta` and `ets` are fast, simple and need nothing extra.
- `chronos_bolt`, `chronos_2`, `timesfm_2_5` and the Kronos models are
  large pretrained models. An admin installs them first.

## Two rules keep it honest

1. **The cutoff rule.** A pretrained model may have seen prices up to the
   end of its training data. The lab refuses a test window that starts
   before that date.
2. **The skill test.** A model must beat the simple baselines on the test
   window before its backtest counts.

## Learn more

Install steps, every model and its settings are in
[forecasting.md](../forecasting.md).
